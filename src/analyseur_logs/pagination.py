"""Cahier : résultats rangés sur disque, lus par pages (interface graphique).

Un thread écrit les enregistrements dans l'ordre (dates croissantes) pendant qu'un autre en lit des pages :
la première page s'affiche avant la fin de l'analyse, et on revient en arrière ou on saute à une date sans
rien garder de plus en mémoire que l'index.

- Un enregistrement est un objet `marshal` (tuples d'entiers, flottants, textes, `None`), écrit l'un après
  l'autre dans un seul fichier. Les fichiers sont écrits et relus par le même interpréteur, dans le dossier
  privé d'une session (`suites.DossierSession`), jamais chargés de l'extérieur.
- L'index garde, tous les `pas` enregistrements, la position en octets et la date du premier : 20 millions
  de résultats font 20 000 entrées. `page` se place sur le bloc voulu puis saute au plus `pas - 1`
  enregistrements ; `aller_a_date` cherche par dichotomie dans l'index.
- Visibilité : l'écrivain ne publie un enregistrement qu'après l'avoir vidé sur disque (`flush` tous les
  `lot` enregistrements, et à `terminer`). Le lecteur ne lit jamais au-delà de `publies()`.
- Écrivain : un seul thread. Lecteurs : n'importe quel thread (chacun ouvre son propre descripteur).
"""
import bisect
import marshal
import os
import threading
from operator import itemgetter
from typing import Any, BinaryIO, Callable, List, Optional

from analyseur_logs.suites import ErreurTri

PAS_INDEX = 1000      # un point d'index tous les 1000 enregistrements
LOT_PUBLICATION = 256  # enregistrements entre deux publications (flush)


class Cahier:
    """Fichier d'enregistrements triés par date, écrit en flux et lu par pages.

    `cle` donne la date (entier) d'un enregistrement, par défaut son premier élément (le `t` des événements).
    Les dates doivent arriver dans l'ordre croissant (le flux d'`Analyse` l'est).
    """

    def __init__(self, chemin: str, cle: Callable[[Any], int] = itemgetter(0), pas: int = PAS_INDEX,
                 lot: int = LOT_PUBLICATION) -> None:
        if pas < 1 or lot < 1:
            raise ValueError("pas et lot doivent être positifs")
        self.chemin = chemin
        self._cle = cle
        self._pas = pas
        self._lot = lot
        self._octets = []  # type: List[int]   # position du premier enregistrement de chaque bloc
        self._dates = []   # type: List[int]   # date de ce premier enregistrement
        self._ecrits = 0
        self._publies = 0
        self._termine = False
        self._verrou = threading.Lock()   # protège seulement fermeture / suppression, pas les lectures
        try:
            self._f = open(chemin, "wb")  # type: Optional[BinaryIO]
        except OSError as e:
            raise ErreurTri("cahier de résultats impossible à créer (%s) : %s" % (chemin, e.strerror or e))

    # ---------------------------------------------------------------- écriture

    def ecrire(self, enregistrement: Any) -> None:
        """Ajoute un enregistrement (écrivain seulement)."""
        f = self._f
        if f is None:
            raise RuntimeError("cahier déjà terminé")
        try:
            if self._ecrits % self._pas == 0:
                self._octets.append(f.tell())
                self._dates.append(self._cle(enregistrement))
            marshal.dump(enregistrement, f, 4)
            self._ecrits += 1
            if self._ecrits % self._lot == 0:
                f.flush()
                self._publies = self._ecrits
        except (OSError, ValueError) as e:   # disque plein, valeur non sérialisable
            raise ErreurTri("écriture du cahier de résultats impossible : %s" % (getattr(e, "strerror", None) or e))

    def terminer(self) -> None:
        """Vide le fichier et publie tout (idempotent). À appeler en fin de flux, y compris après une annulation."""
        with self._verrou:
            f, self._f = self._f, None
            if f is not None:
                try:
                    f.flush()
                    f.close()
                except OSError as e:
                    raise ErreurTri("écriture du cahier de résultats impossible : %s" % (e.strerror or e))
                finally:
                    self._publies = self._ecrits
            self._termine = True

    @property
    def termine(self) -> bool:
        return self._termine

    # ---------------------------------------------------------------- lecture

    def publies(self) -> int:
        """Nombre d'enregistrements lisibles maintenant."""
        return self._publies

    def page(self, debut: int, n: int) -> List[Any]:
        """Au plus `n` enregistrements à partir du rang `debut` (0 = le premier) ; liste vide au-delà de la fin."""
        publies = self._publies
        if n <= 0 or debut < 0 or debut >= publies:
            return []
        bloc = debut // self._pas
        resultat = []  # type: List[Any]
        try:
            with open(self.chemin, "rb") as f:
                f.seek(self._octets[bloc])
                for _ in range(debut - bloc * self._pas):
                    marshal.load(f)
                for _ in range(min(n, publies - debut)):
                    resultat.append(marshal.load(f))
        except (OSError, EOFError, ValueError, TypeError) as e:
            raise ErreurTri("lecture du cahier de résultats impossible : %s" % (getattr(e, "strerror", None) or e))
        return resultat

    def aller_a_date(self, t: int) -> int:
        """Rang du premier enregistrement dont la date est ≥ `t` (`publies()` si aucun)."""
        publies = self._publies
        if publies == 0:
            return 0
        blocs = (publies - 1) // self._pas + 1   # blocs dont le premier enregistrement est publié
        k = max(bisect.bisect_left(self._dates, t, 0, blocs) - 1, 0)   # dernier bloc commençant avant t
        rang = k * self._pas
        try:
            with open(self.chemin, "rb") as f:
                f.seek(self._octets[k])
                while rang < publies:
                    if self._cle(marshal.load(f)) >= t:
                        return rang
                    rang += 1
        except (OSError, EOFError, ValueError, TypeError) as e:
            raise ErreurTri("lecture du cahier de résultats impossible : %s" % (getattr(e, "strerror", None) or e))
        return publies

    # ---------------------------------------------------------------- fin de vie

    def supprimer(self) -> None:
        """Ferme et supprime le fichier (idempotent) ; le dossier de session sera supprimé par son propriétaire."""
        try:
            self.terminer()
        finally:
            try:
                os.unlink(self.chemin)
            except FileNotFoundError:
                pass
            except OSError:
                pass   # partage qui ne répond plus : le dossier de session sera purgé au lancement suivant

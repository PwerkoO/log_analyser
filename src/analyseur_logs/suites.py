"""Stockage et tri externe des événements (mémoire bornée, repli sur fichiers temporaires).

Un événement est le tuple `(t, fichier, lineno, regle, role, cle)` de `moteur` ; son préfixe
`(t, fichier, lineno, regle)` est **unique**, donc `role` et `cle` (types mêlés) ne sont
jamais comparés au tri.

- `TrieurFichier` reçoit les événements d'un fichier (dans l'ordre du fichier : `lineno`
  croissant, donc un tri **stable sur `t`** donne l'ordre complet), les trie par blocs et
  écrit sur disque des **suites triées** quand le tampon est plein. Un fichier presque trié
  donne une seule suite ; s'il tient en mémoire, rien n'est écrit.
- `fusionner` fusionne paresseusement suites et listes en mémoire (`heapq.merge`), par
  passes si elles sont nombreuses (descripteurs ouverts et mémoire bornés).
- Format d'une suite : `marshal` par blocs de `BLOC` événements. `marshal` conserve exactement
  `int`, `float`, `str`, `tuple`, `None` ; les fichiers sont écrits et relus par le même
  interpréteur, dans un dossier privé de la session, jamais chargés de l'extérieur.
"""
import heapq
import itertools
import marshal
import os
import shutil
import tempfile
from dataclasses import dataclass
from operator import itemgetter
from typing import Any, BinaryIO, Callable, Iterable, Iterator, List, Optional, Sequence, Tuple

from analyseur_logs.moteur import Evenement

BLOC = 4096                 # événements par bloc marshal (mémoire d'un lecteur de suite)
ENTETE = b"ALSUITE1"
CLE_TRI = Tuple[int, int, int, int]
_par_t = itemgetter(0)


class ErreurTri(Exception):
    """Fichier temporaire abîmé, disque plein, dossier inutilisable : un seul argument (picklable)."""


@dataclass(frozen=True)
class Suite:
    chemin: str
    n: int
    premier: CLE_TRI     # préfixe unique du premier et du dernier événement
    dernier: CLE_TRI


class DossierSession:
    """Dossier temporaire d'une analyse, créé à la première écriture et toujours supprimé."""

    def __init__(self, dossier: Optional[str] = None) -> None:
        self._parent = dossier
        self._chemin = None  # type: Optional[str]
        self._compteur = 0

    @property
    def cree(self) -> bool:
        return self._chemin is not None

    @classmethod
    def existante(cls, chemin: str) -> "DossierSession":
        """Session qui écrit dans le dossier d'un autre processus (le parent le supprimera)."""
        session = cls(None)
        session._chemin = chemin
        return session

    def preparer(self) -> str:
        """Crée le dossier de session maintenant et rend son chemin (analyse parallèle)."""
        if self._chemin is None:
            try:
                self._chemin = tempfile.mkdtemp(prefix="analyseur-logs-", dir=self._parent)
            except OSError as e:
                raise ErreurTri("dossier temporaire inutilisable (%s) : %s" % (self._parent or "défaut", e))
        return self._chemin

    def nouveau(self, prefixe: str) -> str:
        """Chemin d'un nouveau fichier de suite (crée le dossier de session au besoin)."""
        chemin = self.preparer()
        self._compteur += 1
        return os.path.join(chemin, "%s-%05d.suite" % (prefixe, self._compteur))

    def fermer(self) -> Optional[str]:
        """Supprime le dossier et tout ce qu'il contient (idempotent).

        Rend un message si le dossier existe encore après (verrou, partage qui ne répond plus), sinon `None`."""
        if self._chemin is None:
            return None
        chemin, self._chemin = self._chemin, None
        premiere = []  # type: List[BaseException]
        shutil.rmtree(chemin, onerror=lambda f, c, info: premiere.append(info[1]) if not premiere else None)
        if not os.path.lexists(chemin):
            return None
        raison = " (%s)" % premiere[0] if premiere else ""
        return "dossier temporaire non supprimé : %s%s ; il sera retiré au prochain lancement" % (chemin, raison)


class EcrivainSuite:
    """Écrit une suite d'événements déjà triés, bloc par bloc."""

    def __init__(self, chemin: str) -> None:
        self.chemin = chemin
        self.n = 0
        self._premier = None  # type: Optional[CLE_TRI]
        self._dernier = None  # type: Optional[CLE_TRI]
        try:
            self._f = open(chemin, "wb")  # type: Optional[BinaryIO]
            self._f.write(ENTETE)
        except OSError as e:
            raise ErreurTri("écriture impossible dans %s : %s" % (chemin, e))

    def ecrire(self, evenements: List[Evenement]) -> None:
        if not evenements:
            return
        if self._premier is None:
            self._premier = evenements[0][:4]  # type: ignore[assignment]
        self._dernier = evenements[-1][:4]  # type: ignore[assignment]
        try:
            for debut in range(0, len(evenements), BLOC):
                marshal.dump(evenements[debut:debut + BLOC], self._f, 4)  # type: ignore[arg-type]
        except OSError as e:  # disque plein notamment
            self.abandonner()
            raise ErreurTri("écriture impossible dans %s : %s" % (self.chemin, e))
        self.n += len(evenements)

    def fermer(self) -> Suite:
        if self._f is not None:
            try:
                self._f.close()
            except OSError as e:
                raise ErreurTri("écriture impossible dans %s : %s" % (self.chemin, e))
            self._f = None
        zero = (0, 0, 0, 0)
        return Suite(self.chemin, self.n, self._premier or zero, self._dernier or zero)

    def abandonner(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass
            self._f = None


def lire_suite(suite: Suite) -> Iterator[Evenement]:
    """Événements d'une suite, un bloc à la fois ; `ErreurTri` si le fichier est abîmé."""
    try:
        f = open(suite.chemin, "rb")
    except OSError as e:
        raise ErreurTri("fichier temporaire illisible %s : %s" % (suite.chemin, e))
    compte = 0
    try:
        if f.read(len(ENTETE)) != ENTETE:
            raise ErreurTri("fichier temporaire abîmé (en-tête) : %s" % suite.chemin)
        while True:
            try:
                bloc = marshal.load(f)
            except EOFError:
                break
            except (ValueError, TypeError, OSError) as e:
                raise ErreurTri("fichier temporaire abîmé : %s (%s)" % (suite.chemin, e))
            if not isinstance(bloc, list):
                raise ErreurTri("fichier temporaire abîmé : %s (bloc inattendu)" % suite.chemin)
            compte += len(bloc)
            yield from bloc
        if compte != suite.n:
            raise ErreurTri("fichier temporaire abîmé : %s (%d événements lus sur %d)"
                            % (suite.chemin, compte, suite.n))
    finally:
        f.close()


def _premier_non_inferieur(evenements: List[Evenement], borne: CLE_TRI) -> int:
    """Indice du premier événement dont la clé de tri est >= `borne` (liste triée)."""
    bas, haut = 0, len(evenements)
    while bas < haut:
        milieu = (bas + haut) // 2
        if evenements[milieu][:4] < borne:
            bas = milieu + 1
        else:
            haut = milieu
    return bas


class TrieurFichier:
    """Trie les événements d'un fichier avec une mémoire bornée (sélection par blocs).

    À chaque débordement du tampon (capacité `capacite`) : tri stable sur `t`, la moitié
    basse est écrite dans la suite **principale** (sa clé ne recule jamais), les événements
    en retard sur ce qui est déjà écrit vont dans `retard` (écrit en petites suites triées),
    la moitié haute reste en mémoire. `ajouter` est la `Sortie` du `Moteur`.
    """

    def __init__(self, capacite: int, session: DossierSession, fichier: int) -> None:
        self._capacite = max(capacite, 2)
        self._session = session
        self._prefixe = "f%03d" % fichier
        self._tampon = []  # type: List[Evenement]
        self._retard = []  # type: List[Evenement]
        self._principale = None  # type: Optional[EcrivainSuite]
        self._dernier = None  # type: Optional[CLE_TRI]
        self._suites = []  # type: List[Suite]
        self.recus = 0

    def ajouter(self, evenement: Evenement) -> None:
        tampon = self._tampon
        tampon.append(evenement)
        self.recus += 1
        if len(tampon) >= self._capacite:
            self._deborder(len(tampon) // 2)

    def _deborder(self, combien: int) -> None:
        tampon = self._tampon
        tampon.sort(key=_par_t)  # stable : l'ordre du fichier départage les égalités de t
        bas, self._tampon = tampon[:combien], tampon[combien:]
        self._ecrire_bas(bas)
        if len(self._retard) >= self._capacite // 4:
            self._vider_retard()

    def _ecrire_bas(self, bas: List[Evenement]) -> None:
        if self._dernier is not None:
            i = _premier_non_inferieur(bas, self._dernier)
            if i:
                self._retard.extend(bas[:i])
                bas = bas[i:]
        if not bas:
            return
        if self._principale is None:
            self._principale = EcrivainSuite(self._session.nouveau(self._prefixe))
        self._principale.ecrire(bas)
        self._dernier = bas[-1][:4]  # type: ignore[assignment]

    def _vider_retard(self) -> None:
        if not self._retard:
            return
        self._retard.sort()  # préfixe unique : jamais de comparaison de role ni de cle
        ecrivain = EcrivainSuite(self._session.nouveau(self._prefixe + "r"))
        ecrivain.ecrire(self._retard)
        self._suites.append(ecrivain.fermer())
        self._retard = []

    def terminer(self, garder_max: int) -> Tuple[List[Suite], List[Evenement]]:
        """(suites sur disque, événements restés en mémoire triés). Si rien n'a débordé et que
        le reste tient dans `garder_max` événements, rien n'est écrit sur disque."""
        tampon = self._tampon
        tampon.sort(key=_par_t)
        if self._principale is None and not self._suites and len(tampon) <= garder_max:
            self._tampon = []
            return [], tampon
        self._tampon = []
        self._ecrire_bas(tampon)
        self._vider_retard()
        if self._principale is not None:
            self._suites.insert(0, self._principale.fermer())
            self._principale = None
        return self._suites, []

    def abandonner(self) -> None:
        """Ferme le fichier ouvert (erreur, annulation) ; la session supprime les fichiers."""
        if self._principale is not None:
            self._principale.abandonner()
            self._principale = None
        self._tampon, self._retard = [], []


# ------------------------------------------------------------------- fusion

@dataclass
class _Source:
    premier: CLE_TRI
    dernier: CLE_TRI
    ouvrir: Callable[[], Iterator[Evenement]]
    suite: Optional[Suite] = None


def _sources(suites: Sequence[Suite], memoire: Sequence[List[Evenement]]) -> List[_Source]:
    sources = [_Source(s.premier, s.dernier, (lambda s=s: lire_suite(s)), s) for s in suites if s.n]
    for liste in memoire:
        if liste:
            sources.append(_Source(liste[0][:4], liste[-1][:4], (lambda liste=liste: iter(liste))))  # type: ignore[misc]
    return sources


def _disjointes(sources: List[_Source]) -> bool:
    sources.sort(key=lambda s: s.premier)
    return all(a.dernier < b.premier for a, b in zip(sources, sources[1:]))


def _ecrire_flux(flux: Iterable[Evenement], ecrivain: EcrivainSuite) -> Suite:
    flux = iter(flux)
    while True:
        bloc = list(itertools.islice(flux, BLOC))
        if not bloc:
            break
        ecrivain.ecrire(bloc)
    return ecrivain.fermer()


def fusionner(suites: Sequence[Suite], memoire: Sequence[List[Evenement]], session: DossierSession,
              fusion_max: int = 64) -> Iterator[Evenement]:
    """Flux unique trié des suites et des listes triées en mémoire.

    Sources aux intervalles disjoints (rotation de logs ordinaire) : simple concaténation, sans
    tas. Plus de `fusion_max` suites : fusion par passes en suites intermédiaires ; les fichiers
    consommés sont alors supprimés, donc `fusionner` ne se rappelle pas sur les mêmes suites.
    """
    sources = _sources(suites, memoire)
    ouverts = []  # type: List[Iterator[Evenement]]
    try:
        while sum(1 for s in sources if s.suite is not None) > fusion_max:
            groupe = [s for s in sources if s.suite is not None][:fusion_max]
            ecrivain = EcrivainSuite(session.nouveau("fusion"))
            try:
                nouvelle = _ecrire_flux(heapq.merge(*[lire_suite(s.suite) for s in groupe if s.suite]), ecrivain)
            except BaseException:
                ecrivain.abandonner()
                raise
            for s in groupe:
                sources.remove(s)
                if s.suite is not None:
                    try:
                        os.remove(s.suite.chemin)
                    except OSError:
                        pass
            sources.append(_Source(nouvelle.premier, nouvelle.dernier,
                                   (lambda n=nouvelle: lire_suite(n)), nouvelle))
        if not sources:
            return
        if len(sources) == 1:
            ouverts.append(sources[0].ouvrir())
            yield from ouverts[0]
            return
        if _disjointes(sources):
            for source in sources:
                flux = source.ouvrir()
                ouverts.append(flux)
                yield from flux
                ouverts.pop()
            return
        ouverts = [s.ouvrir() for s in sources]
        yield from heapq.merge(*ouverts)
    finally:
        for flux in ouverts:
            close = getattr(flux, "close", None)
            if close is not None:
                close()

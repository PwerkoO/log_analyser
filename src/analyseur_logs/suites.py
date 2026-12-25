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
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from operator import itemgetter
from typing import Any, BinaryIO, Callable, Iterable, Iterator, List, Optional, Sequence, Tuple

from analyseur_logs.moteur import Evenement

BLOC = 4096                 # événements par bloc marshal (mémoire d'un lecteur de suite)
ENTETE = b"ALSUITE1"
PREFIXE_SESSION = "analyseur-logs-"
FICHIER_PID = "pid"
AGE_SANS_PID = 86400.0      # un dossier sans fichier `pid` n'est purgé qu'après 24 h
ESPACE_LIBRE_MIN = 1 << 30  # en dessous, le dossier temporaire est signalé (1 Gio)
SYSTEMES_EN_MEMOIRE = ("tmpfs", "ramfs")
SYSTEMES_RESEAU = ("cifs", "smb3", "smbfs", "nfs", "nfs4", "9p", "drvfs", "afs", "ceph", "glusterfs")
CLE_TRI = Tuple[int, int, int, int]
_par_t = itemgetter(0)


class ErreurTri(Exception):
    """Fichier temporaire abîmé, disque plein, dossier inutilisable : un seul argument (picklable)."""


class ErreurProcessus(ErreurTri):
    """Un processus de lecture n'a pas pu démarrer, est mort ou ne répond plus (≠ problème de disque)."""


@dataclass(frozen=True)
class Suite:
    chemin: str
    n: int
    premier: CLE_TRI     # préfixe unique du premier et du dernier événement
    dernier: CLE_TRI
    octets: int = 0      # taille du fichier (journal : combien le tri a écrit sur disque)


def _debut_processus(pid: int) -> Optional[int]:
    """Date de début du processus (champ 22 de `/proc/<pid>/stat`, en ticks), `None` si illisible."""
    try:
        with open("/proc/%d/stat" % pid, "r", encoding="ascii", errors="replace") as f:
            texte = f.read()
        return int(texte[texte.rindex(")") + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def processus_vivant(pid: int, debut: Optional[int]) -> bool:
    """Le processus `pid` existe-t-il encore ? Un pid réutilisé (autre date de début) compte comme mort."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass      # existe, mais appartient à quelqu'un d'autre
    except (OSError, OverflowError, ValueError):
        return False
    if debut is not None:
        actuel = _debut_processus(pid)
        if actuel is not None and actuel != debut:
            return False
    return True


def _hote() -> str:
    return os.uname().nodename if hasattr(os, "uname") else ""


def _lire_pid(dossier: str) -> Optional[Tuple[int, Optional[int], str]]:
    """(pid, début, hôte) du fichier `pid` d'un dossier de session, `None` s'il manque ou est abîmé."""
    try:
        with open(os.path.join(dossier, FICHIER_PID), "r", encoding="utf-8", errors="replace") as f:
            lignes = f.read(512).split("\n")
        debut = int(lignes[1]) if lignes[1].strip() else None
        pid = int(lignes[0])
        if pid <= 0:   # os.kill(0, 0) et os.kill(-1, 0) réussissent toujours : un tel pid ne prouve rien
            raise ValueError(pid)
        return pid, debut, lignes[2]
    except (OSError, ValueError, IndexError):
        return None


def purger_orphelins(dossier: Optional[str] = None, *, age_sans_pid: float = AGE_SANS_PID,
                     maintenant: Optional[float] = None,
                     vivant: Optional[Callable[[int, Optional[int]], bool]] = None
                     ) -> Tuple[List[str], List[str]]:
    """Supprime les dossiers `analyseur-logs-*` abandonnés par une analyse tuée (SIGKILL, coupure de session).

    Retourne (supprimés, non supprimables). Un dossier n'est touché que s'il est un vrai dossier (pas un
    lien) à nous, écrit par cette machine, dont le processus n'existe plus (ou a une autre date de début) ;
    sans fichier `pid`, seulement s'il a plus de `age_sans_pid` secondes. Un autre hôte n'est jamais touché.
    """
    parent = dossier or tempfile.gettempdir()
    vivant = vivant or processus_vivant
    maintenant = time.time() if maintenant is None else maintenant
    supprimes, echecs = [], []  # type: List[str], List[str]
    try:
        entrees = sorted(os.scandir(parent), key=lambda e: e.name)
    except OSError:
        return supprimes, echecs
    uid = os.getuid() if hasattr(os, "getuid") else None
    for entree in entrees:
        if not entree.name.startswith(PREFIXE_SESSION):
            continue
        try:
            infos = entree.stat(follow_symlinks=False)
        except OSError:
            continue
        if entree.is_symlink() or not stat.S_ISDIR(infos.st_mode) or (uid is not None and infos.st_uid != uid):
            continue
        identite = _lire_pid(entree.path)
        if identite is None:
            if maintenant - infos.st_mtime < age_sans_pid:
                continue
        else:
            pid, debut, hote = identite
            if hote != _hote() or vivant(pid, debut):
                continue
        shutil.rmtree(entree.path, ignore_errors=True)
        (echecs if os.path.lexists(entree.path) else supprimes).append(entree.path)
    return supprimes, echecs


def type_de_montage(chemin_reel: str, texte_montages: str) -> Optional[str]:
    """Type du système de fichiers qui contient `chemin_reel`, d'après le texte de `/proc/mounts`.

    Le point de montage le plus long qui est un préfixe du chemin l'emporte ; les espaces d'un point de
    montage sont écrits `\\040`. `None` si rien ne correspond."""
    meilleur, type_ = -1, None   # type: int, Optional[str]
    for ligne in texte_montages.splitlines():
        morceaux = ligne.split()
        if len(morceaux) < 3:
            continue
        point = morceaux[1].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
        racine = point.rstrip("/")
        if (chemin_reel == point or chemin_reel.startswith(racine + "/")) and len(racine) > meilleur:
            meilleur, type_ = len(racine), morceaux[2]
    return type_


def diagnostiquer_dossier(chemin: str, montages: Optional[str] = None, libre: Optional[int] = None) -> List[str]:
    """Avertissements sur un dossier temporaire : en mémoire (tmpfs), partage réseau, espace libre faible.

    `montages` (texte de `/proc/mounts`) et `libre` (octets) sont lus sur la machine s'ils ne sont pas donnés ;
    tout échec de lecture est silencieux : ce diagnostic ne doit jamais gêner l'analyse."""
    avertissements = []  # type: List[str]
    if montages is None:
        try:
            with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
                montages = f.read()
        except OSError:
            montages = ""
    try:
        systeme = type_de_montage(os.path.realpath(chemin), montages)
    except (OSError, ValueError):
        systeme = None
    if systeme in SYSTEMES_EN_MEMOIRE:
        avertissements.append("dossier temporaire en mémoire (%s) : le tri consomme de la RAM ; "
                              "option --tmp-dir sur un disque local, de la commande ou de « analyseur-logs interface »" % systeme)
    elif systeme is not None and (systeme in SYSTEMES_RESEAU or systeme.startswith("fuse")):
        avertissements.append("dossier temporaire sur un partage réseau ou virtuel (%s) : lent et fragile ; "
                              "option --tmp-dir sur un disque local, de la commande ou de « analyseur-logs interface »" % systeme)
    if libre is None:
        try:
            libre = shutil.disk_usage(chemin).free
        except OSError:
            libre = None
    if libre is not None and libre < ESPACE_LIBRE_MIN:
        avertissements.append("espace libre faible dans le dossier temporaire : %d Mo" % (libre >> 20))
    return avertissements


class DossierSession:
    """Dossier temporaire d'une analyse, créé à la première écriture et toujours supprimé."""

    def __init__(self, dossier: Optional[str] = None) -> None:
        self._parent = dossier
        self._chemin = None  # type: Optional[str]
        self._compteur = 0
        self.avertissements = []  # type: List[str]   # diagnostic du dossier, fait à la première écriture
        self._diagnostique = False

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
                self._chemin = tempfile.mkdtemp(prefix=PREFIXE_SESSION, dir=self._parent)
            except OSError as e:
                raise ErreurTri("dossier temporaire inutilisable (%s) : %s" % (self._parent or "défaut", e))
            self._ecrire_pid()
        return self._chemin

    def _ecrire_pid(self) -> None:
        """Note qui possède le dossier (pid, début du processus, hôte) pour la purge des orphelins."""
        chemin = os.path.join(self._chemin or "", FICHIER_PID)
        try:
            debut = _debut_processus(os.getpid())
            with open(chemin + ".tmp", "w", encoding="utf-8") as f:
                f.write("%d\n%s\n%s\n" % (os.getpid(), "" if debut is None else debut, _hote()))
            os.replace(chemin + ".tmp", chemin)
        except OSError:
            pass   # sans fichier `pid`, la purge attend 24 h : on ne bloque pas l'analyse pour autant

    def nouveau(self, prefixe: str) -> str:
        """Chemin d'un nouveau fichier de suite (crée le dossier de session au besoin)."""
        chemin = self.preparer()
        if not self._diagnostique:   # au premier fichier de suite seulement : une analyse sans débordement n'est pas gênée
            self._diagnostique = True
            self.avertissements.extend(diagnostiquer_dossier(chemin))
        self._compteur += 1
        return os.path.join(chemin, "%s-%05d.suite" % (prefixe, self._compteur))

    def fermer(self) -> Optional[str]:
        """Supprime le dossier et tout ce qu'il contient (idempotent).

        Rend un message si le dossier existe encore après (verrou, partage qui ne répond plus), sinon `None`."""
        if self._chemin is None:
            return None
        chemin, self._chemin = self._chemin, None
        premiere = []  # type: List[BaseException]
        def garder(fonction: Any, chemin_en_erreur: str, info: Any) -> None:
            if not premiere:   # `onerror` reçoit (type, valeur, trace), `onexc` (valeur) : 3.12 a changé de nom
                premiere.append(info[1] if isinstance(info, tuple) else info)

        if sys.version_info >= (3, 12):
            shutil.rmtree(chemin, onexc=garder)   # type: ignore[call-arg]
        else:
            shutil.rmtree(chemin, onerror=garder)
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
        self._octets = 0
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
                self._octets = self._f.tell()
                self._f.close()
            except OSError as e:
                raise ErreurTri("écriture impossible dans %s : %s" % (self.chemin, e))
            self._f = None
        zero = (0, 0, 0, 0)
        return Suite(self.chemin, self.n, self._premier or zero, self._dernier or zero, self._octets)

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


CADENCE_ECHANTILLON = 256   # un événement sur 256 est mesuré (sys.getsizeof) : coût négligeable
CAPACITE_PLANCHER = 1000    # le tampon adapté à la taille réelle ne descend jamais sous ce nombre d'événements
OCTETS_ENTIER = 32          # un entier hors du cache des petits entiers
OCTETS_CASE = 8             # la case de la liste qui contient l'événement


def taille_evenement(evenement: Evenement) -> int:
    """Octets en mémoire d'un événement `(t, fichier, lineno, regle, role, cle)` : le tuple, ses deux grands
    entiers (`t`, `lineno`), sa clé et les valeurs de la clé, plus sa case dans la liste du tampon."""
    cle = evenement[5]
    return (sys.getsizeof(evenement) + 2 * OCTETS_ENTIER + sys.getsizeof(cle)
            + sum([sys.getsizeof(v) for v in cle]) + OCTETS_CASE)


class TrieurFichier:
    """Trie les événements d'un fichier avec une mémoire bornée (sélection par blocs).

    À chaque débordement du tampon (capacité `capacite`) : tri stable sur `t`, la moitié
    basse est écrite dans la suite **principale** (sa clé ne recule jamais), les événements
    en retard sur ce qui est déjà écrit vont dans `retard` (écrit en petites suites triées),
    la moitié haute reste en mémoire. `ajouter` est la `Sortie` du `Moteur`.

    Avec `budget_octets`, la taille réelle des événements (échantillon d'un sur `CADENCE_ECHANTILLON`) corrige
    l'estimation : s'ils pèsent plus que prévu, le tampon déborde plus tôt (jamais sous
    `CAPACITE_PLANCHER` événements) ; il ne grandit jamais au-delà de `capacite`.
    """

    def __init__(self, capacite: int, session: DossierSession, fichier: int,
                 budget_octets: Optional[int] = None) -> None:
        self._capacite = max(capacite, 2)
        self._nominale = self._capacite
        self._budget = budget_octets
        self._somme_echantillons = 0
        self._nb_echantillons = 0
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
        if self._budget is not None and not self.recus % CADENCE_ECHANTILLON:
            self._mesurer(evenement)
        if len(tampon) >= self._capacite:
            self._deborder(len(tampon) // 2)

    def _mesurer(self, evenement: Evenement) -> None:
        self._somme_echantillons += taille_evenement(evenement)
        self._nb_echantillons += 1
        moyenne = max(1, self._somme_echantillons // self._nb_echantillons)
        assert self._budget is not None
        self._capacite = max(min(self._nominale, self._budget // moyenne), min(self._nominale, CAPACITE_PLANCHER), 2)

    @property
    def capacite(self) -> int:
        return self._capacite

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

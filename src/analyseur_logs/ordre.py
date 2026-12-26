"""Analyse de plusieurs fichiers de log : un seul flux d'événements globalement trié.

Les fichiers peuvent se chevaucher ou arriver dans le désordre (le fichier suivant peut être
plus ancien) ; aucun n'est ignoré et une entrée écrite en retard est prise en compte. Chaque
fichier passe par le moteur (`moteur.analyser_fichier`) ; ses événements sont triés avec une
mémoire bornée (`suites.TrieurFichier`, repli sur fichiers temporaires), puis fusionnés à la
demande (`suites.fusionner`). Les fichiers sont lus l'un après l'autre ou, au besoin, en
parallèle, un processus par fichier (`parallele`) : le résultat est le même.

Usage (identique pour la CLI et l'interface graphique) :

    with Analyse(chemins, texte_profil, source_profil, Reglages(), arret=..., progression=...) as a:
        bilan = a.lire()                     # phase 1 : lecture des fichiers, tri par fichier
        if bilan.complet:
            for evenement in a.evenements():  # phase 2 : flux trié, paresseux
                ...

Les fichiers sont numérotés par **chemin absolu trié** (le numéro départage deux événements de
même heure) : le même ensemble de fichiers donne toujours la même analyse.
"""

import fnmatch
import glob
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Generator, Iterator, List, Optional, Sequence, Tuple

from analyseur_logs import moteur
from analyseur_logs.config import Profil, charger_profil_texte
from analyseur_logs.matchers import Predicats, compiler_profil
from analyseur_logs.execution import CalculExecution, DemandeExecution, Retenues
from analyseur_logs.moteur import Evenement, FiltreMulti, analyser_fichier
from analyseur_logs.journal import debit, journal as _journal, secondes
from analyseur_logs.parser import ArretStrict, ErreurLecture, NonReconnu, Statistiques
from analyseur_logs.preanalyse import CalculPreanalyse, Constats, DemandePreanalyse
from analyseur_logs.recherche import DemandeRecherche, Limiteur, Recherche, Trouvaille
from analyseur_logs.stats import Agregat, CalculStats, DemandeStats
from analyseur_logs.suites import DossierSession, ErreurTri, purger_orphelins, Suite, TrieurFichier, fusionner

journal = _journal()

OCTETS_PAR_EVENEMENT = 250  # estimation en mémoire d'un événement (à confirmer par mesure)
OCTETS_PAR_CHAMP = 100  # en plus, par champ affiché d'une recherche (valeurs de l'événement)
MARGE_MEMOIRE = 1.25
FACTEUR_PIC = 2  # pic du tri ≈ tampon + événements en retard (< tampon) : le tampon vaut la moitié du budget
CAPACITE_MIN = 10000
PROCESSUS_MAX = 4
GARDER_MAX_PARALLELE = 8192  # événements gardés en mémoire par fichier, renvoyés au processus parent


@dataclass(frozen=True)
class Reglages:
    processus: int = 0  # 0 = automatique : min(fichiers, processeurs, 4) ; 1 = séquentiel
    memoire: int = 512 * 2**20  # octets de tampon de tri, tous processus confondus
    dossier: Optional[str] = None  # dossier des fichiers temporaires (défaut : celui du système)
    fusion_max: int = 64  # suites fusionnées en même temps (descripteurs ouverts)


@dataclass
class Progression:
    phase: str  # "lecture" ou "fusion"
    fichiers_finis: int = 0
    fichiers_total: int = 0
    octets_lus: int = 0
    octets_total: int = 0
    entrees: int = 0
    evenements: int = 0
    fusionnes: int = 0


@dataclass
class ResultatFichier:
    """Résultat d'un fichier (sérialisable : il peut venir d'un autre processus)."""

    index: int
    stats: Statistiques
    complet: bool
    suites: List[Suite] = field(default_factory=list)
    memoire: List[Evenement] = field(default_factory=list)
    intervalle: Optional[Tuple[int, int]] = None  # (plus petit t, plus grand t) des événements
    erreur: Optional[Exception] = None  # ErreurLecture ou ArretStrict
    agregat: Optional[Agregat] = None  # statistiques du fichier (analyse avec `stats`) ; vidé une fois fusionné
    constats: Optional[Constats] = (
        None  # contrôles d'entrée du fichier (analyse avec `preanalyse`) ; vidé une fois fusionné
    )
    retenues: Optional[Retenues] = (
        None  # entrées retenues par règle (analyse avec `execution`) ; vidé une fois fusionné
    )
    avertissements: List[str] = field(default_factory=list)  # diagnostic du dossier temporaire (voir `DossierSession`)
    duree: float = 0.0  # secondes passées à lire ce fichier (journal)


@dataclass
class Bilan:
    fichiers: Tuple[str, ...]
    par_fichier: List[Statistiques]
    total: Statistiques
    elements: List[Tuple[int, NonReconnu]]  # (index du fichier, élément non reconnu)
    evenements: int
    intervalles: List[Optional[Tuple[int, int]]]
    complet: bool  # False si l'analyse a été annulée
    avertissements: List[str]
    agregat: Optional[Agregat] = None  # statistiques de tous les fichiers fusionnés (analyse avec `stats`)


# ---------------------------------------------------------------- préparation

MOTIF_PAR_DEFAUT = "*.log"


def elargir_dossiers(
    chemins: Sequence[str], motifs: Optional[Sequence[str]] = None, recursif: bool = False
) -> List[str]:
    """Remplace chaque dossier par ses fichiers de log ; les fichiers donnés tels quels sont gardés sans filtre.

    Un dossier donne les fichiers dont le nom correspond à un des `motifs` (`*.log` par défaut ; sans tenir compte
    des majuscules ; jamais les fichiers ni dossiers cachés), dans l'ordre alphabétique ; ses sous-dossiers
    seulement si `recursif`. `ErreurLecture` si un dossier est illisible ou ne contient aucun fichier voulu.
    """
    motifs = [m.lower() for m in (motifs or [MOTIF_PAR_DEFAUT])]
    resultat = []  # type: List[str]
    for chemin in chemins:
        if not os.path.isdir(chemin):
            # joker non développé par le shell (guillemets, Windows) : développé ici, sinon le chemin tel quel
            if not os.path.exists(chemin) and any(c in chemin for c in "*?["):
                resultat.extend(sorted(p for p in glob.glob(chemin) if os.path.isfile(p)) or [chemin])
            else:
                resultat.append(chemin)
            continue
        trouves = []  # type: List[str]
        erreurs = []  # type: List[str]

        def signaler(e: OSError) -> None:
            # appelée seulement par le os.walk qui suit, dans le même tour de boucle
            erreurs.append("%s (%s)" % (e.filename or chemin, e.strerror or e))  # noqa: B023

        for dossier, sous_dossiers, fichiers in os.walk(chemin, onerror=signaler):
            sous_dossiers[:] = sorted(d for d in sous_dossiers if not d.startswith(".")) if recursif else []
            for nom in sorted(fichiers):
                complet = os.path.join(dossier, nom)
                if (
                    not nom.startswith(".")
                    and any(fnmatch.fnmatchcase(nom.lower(), m) for m in motifs)
                    and os.path.isfile(complet)
                ):
                    trouves.append(complet)
        if erreurs:
            raise ErreurLecture(chemin, "dossier illisible : %s" % ", ".join(erreurs))
        if not trouves:
            raise ErreurLecture(
                chemin,
                "aucun fichier correspondant à %s dans ce dossier%s (voir --include%s)"
                % (
                    ", ".join(motifs),
                    "" if recursif else " (sous-dossiers non parcourus)",
                    "" if recursif else " et --recursive",
                ),
            )
        resultat.extend(trouves)
    return resultat


def preparer_fichiers(chemins: Sequence[str]) -> Tuple[Tuple[str, ...], List[str]]:
    """(chemins retenus triés, avertissements) ; `ErreurLecture` si des fichiers sont illisibles.

    Un fichier donné plusieurs fois (même fichier, lien) n'est gardé qu'une fois.
    """
    illisibles = []  # type: List[str]
    vus = {}  # type: dict
    avertissements = []  # type: List[str]
    for chemin in chemins:
        try:
            etat = os.stat(chemin)
        except FileNotFoundError:
            illisibles.append("%s (introuvable)" % chemin)
            continue
        except OSError as e:
            illisibles.append("%s (%s)" % (chemin, e.strerror or e))
            continue
        if os.path.isdir(chemin):
            illisibles.append("%s (c'est un dossier)" % chemin)
            continue
        # Sur certains partages (CIFS, FUSE, drvfs) `st_ino` peut valoir 0 ou se répéter pour des fichiers
        # différents : sans numéro d'inode fiable on compare le chemin réel, sinon on exige aussi la
        # même taille et la même date, pour ne jamais écarter en silence un fichier distinct.
        if etat.st_ino == 0:
            identite = ("chemin", os.path.realpath(chemin))  # type: tuple
        else:
            identite = (etat.st_dev, etat.st_ino, etat.st_size, etat.st_mtime_ns)
        if identite in vus:
            avertissements.append("fichier donné plusieurs fois, gardé une seule fois : %s" % chemin)
            continue
        vus[identite] = os.path.abspath(chemin)
    if illisibles:
        raise ErreurLecture("(fichiers)", "%d fichier(s) illisible(s) : %s" % (len(illisibles), ", ".join(illisibles)))
    return tuple(sorted(vus.values())), avertissements


def agreger(par_fichier: Sequence[Statistiques], limite: int) -> Tuple[Statistiques, List[Tuple[int, NonReconnu]]]:
    """Statistiques cumulées de tous les fichiers + éléments non reconnus (limités à `limite` au total)."""
    total = Statistiques("(%d fichier%s)" % (len(par_fichier), "s" if len(par_fichier) > 1 else ""))
    elements = []  # type: List[Tuple[int, NonReconnu]]
    for index, s in enumerate(par_fichier):
        total.lignes += s.lignes
        total.entrees += s.entrees
        total.tronquees += s.tronquees
        total.lignes_coupees += s.lignes_coupees
        total.cles_coupees += s.cles_coupees
        total.desordre += s.desordre
        total.octets_lus += s.octets_lus
        total.octets_total += s.octets_total
        total.evenements += s.evenements
        total.sans_date += s.sans_date
        if s.horodatage_max is not None and (total.horodatage_max is None or s.horodatage_max > total.horodatage_max):
            total.horodatage_max = s.horodatage_max
        if s.horodatage_min is not None and (total.horodatage_min is None or s.horodatage_min < total.horodatage_min):
            total.horodatage_min = s.horodatage_min
        for nom in ("non_reconnus", "invalides", "selections", "sans_cle"):
            cumul = getattr(total, nom)
            for cle, n in getattr(s, nom).items():
                cumul[cle] = cumul.get(cle, 0) + n
        for element in s.elements:
            if len(elements) < limite:
                elements.append((index, element))
    return total, elements


def _intervalle(suites: Sequence[Suite], memoire: Sequence[Evenement]) -> Optional[Tuple[int, int]]:
    bornes = [(s.premier[0], s.dernier[0]) for s in suites if s.n]
    if memoire:
        bornes.append((memoire[0][0], memoire[-1][0]))
    if not bornes:
        return None
    return min(b[0] for b in bornes), max(b[1] for b in bornes)


def traiter_fichier(
    index: int,
    chemin: str,
    profil: Profil,
    predicats: Predicats,
    capacite: int,
    garder_max: int,
    session: DossierSession,
    arret: Optional[Callable[[], bool]],
    rapport: Optional[Callable[[Statistiques], None]],
    recherche: Optional[Recherche] = None,
    filtre: Optional[FiltreMulti] = None,
    calcul_stats: Optional[CalculStats] = None,
    octets_evenement: int = OCTETS_PAR_EVENEMENT,
    calcul_preanalyse: Optional[CalculPreanalyse] = None,
    calcul_execution: Optional[CalculExecution] = None,
) -> ResultatFichier:
    """Lit un fichier, trie ses événements ; utilisé tel quel par le mode séquentiel et par les processus.

    Avec `recherche`, seuls les événements de la recherche sont produits (ni fenêtres ni séquences) ;
    avec `recherche.demande.limite`, seuls les plus anciens sont gardés (si la limite tient dans
    le tampon), `stats.evenements` comptant tout de même toutes les entrées trouvées.
    """
    debut = time.monotonic()
    trieur = TrieurFichier(capacite, session, index, capacite * octets_evenement)
    stats = Statistiques(chemin)
    agregat = calcul_stats.nouvel_agregat() if calcul_stats is not None else None
    constats = calcul_preanalyse.nouveaux_constats() if calcul_preanalyse is not None else None
    retenues = calcul_execution.nouvelles_retenues() if calcul_execution is not None else None
    limiteur = None  # type: Optional[Limiteur]
    compter = recherche is not None and recherche.demande.compter  # `stats.evenements` compte quand même tout
    sortie = _jeter if compter else trieur.ajouter  # type: Callable[[Evenement], None]
    if (
        recherche is not None
        and not compter
        and recherche.demande.limite is not None
        and recherche.demande.limite <= capacite
    ):
        limiteur = Limiteur(recherche.demande.limite)  # plus anciens seulement : ni tri ni disque
    collecte = (
        recherche.etape
        if recherche is not None
        else calcul_stats.collecte(agregat)
        if calcul_stats is not None and agregat is not None
        else calcul_preanalyse.collecte(constats)
        if calcul_preanalyse is not None and constats is not None
        else None
    )
    observateurs = (
        calcul_preanalyse.observateurs(constats, sortie, index, stats)
        if calcul_preanalyse is not None and constats is not None
        else None
    )
    vider = None  # type: Optional[Callable[[], List[Evenement]]]
    if calcul_execution is not None and retenues is not None:
        observateurs, collecte, vider = calcul_execution.brancher(retenues, capacite)
    try:
        resultat = analyser_fichier(
            chemin,
            profil,
            fichier=index,
            sortie=limiteur.ajouter if limiteur is not None else sortie,
            predicats=predicats,
            arret=arret,
            progression=rapport,
            stats=stats,
            collecte=collecte,
            multi=recherche is None,
            filtre=filtre,
            observateurs=observateurs,
        )
        if limiteur is not None:
            for evenement in limiteur.gardes():
                trieur.ajouter(evenement)
        if vider is not None:
            for evenement in vider():
                trieur.ajouter(evenement)
    except (ErreurLecture, ArretStrict) as erreur:
        trieur.abandonner()
        return ResultatFichier(index, stats, False, erreur=erreur)
    except BaseException:
        trieur.abandonner()
        raise
    suites, memoire = trieur.terminer(garder_max)
    return ResultatFichier(
        index,
        stats,
        resultat.complet,
        suites,
        memoire,
        _intervalle(suites, memoire),
        agregat=agregat,
        constats=constats,
        retenues=retenues,
        avertissements=list(session.avertissements),
        duree=time.monotonic() - debut,
    )


def _jeter(evenement: Evenement) -> None:
    """Sortie d'une recherche qui ne fait que compter (`--count`) : ni tampon, ni tri, ni disque."""


def _taille(chemin: str) -> int:
    """Taille d'un fichier pour la progression ; 0 s'il a disparu (la lecture signalera l'erreur)."""
    try:
        return os.path.getsize(chemin)
    except OSError:
        return 0


def capacite_tampon(memoire: int, processus: int, octets_evenement: int = OCTETS_PAR_EVENEMENT) -> int:
    """Événements du tampon de tri d'un fichier pour un budget de `memoire` octets partagé entre
    `processus` processus : le tampon et les événements en retard (moins d'un tampon) tiennent
    ensemble dans le budget. `octets_evenement` : taille estimée d'un événement (plus grande pour une
    recherche, dont l'événement porte les valeurs affichées)."""
    return max(CAPACITE_MIN, int(memoire / (max(processus, 1) * octets_evenement * MARGE_MEMOIRE * FACTEUR_PIC)))


def processus_effectifs(demandes: int, nb_fichiers: int) -> int:
    if demandes >= 1:
        return min(demandes, max(nb_fichiers, 1))
    try:
        processeurs = len(os.sched_getaffinity(0))
    except AttributeError:
        processeurs = os.cpu_count() or 1
    return max(1, min(nb_fichiers, processeurs, PROCESSUS_MAX))


# -------------------------------------------------------------------- analyse


def noms_fichiers_courts(chemins: Sequence[str]) -> List[str]:
    """Nom court de chaque chemin : `app.log`, ou le plus petit bout de chemin qui le distingue
    des autres (`serveurA/app.log`) quand deux fichiers portent le même nom."""
    morceaux = [[m for m in chemin.replace("\\", "/").split("/") if m] for chemin in chemins]
    profondeur = [1] * len(chemins)

    def nom(i: int) -> str:
        return "/".join(morceaux[i][-profondeur[i] :])

    while True:
        groupes = {}  # type: dict
        for i in range(len(chemins)):
            groupes.setdefault(nom(i), []).append(i)
        agrandi = False
        for indices in groupes.values():
            if len(indices) > 1:
                for i in indices:
                    if profondeur[i] < len(morceaux[i]):
                        profondeur[i] += 1
                        agrandi = True
        if not agrandi:
            return [nom(i) for i in range(len(chemins))]


def lire_sinon_avertir(analyse: "Analyse", avertir: Optional[Callable[[str], None]]) -> Bilan:
    """`analyse.lire()` pour un appelant qui montre le bilan : ses avertissements (`lignes_diagnostic`) y sont
    déjà, on ne les écrit pas une seconde fois. Si la lecture échoue, il n'y aura pas de bilan à montrer : les
    avertissements de la préparation (profil, fichiers en double) passent alors par `avertir`."""
    try:
        return analyse.lire()
    except BaseException:
        if avertir is not None:
            for avertissement in analyse.avertissements:
                avertir(avertissement)
        raise


class Analyse:
    """Analyse d'un ensemble de fichiers (gestionnaire de contexte : nettoie les fichiers temporaires)."""

    def __init__(
        self,
        chemins: Sequence[str],
        texte_profil: str,
        source_profil: str,
        reglages: Reglages = Reglages(),
        *,
        arret: Optional[Callable[[], bool]] = None,
        progression: Optional[Callable[[Progression], None]] = None,
        recherche: Optional[DemandeRecherche] = None,
        filtre: Optional[FiltreMulti] = None,
        stats: Optional[DemandeStats] = None,
        preanalyse: Optional[DemandePreanalyse] = None,
        execution: Optional[DemandeExecution] = None,
        avertir: Optional[Callable[[str], None]] = None,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self.reglages = reglages
        self._horloge = horloge
        self._avertir = avertir
        self._texte_profil, self._source_profil = texte_profil, source_profil
        self.profil = charger_profil_texte(texte_profil, source_profil)  # ErreurConfig si invalide
        self.fichiers, self.avertissements = preparer_fichiers(chemins)
        if reglages.dossier is not None and not os.path.isdir(reglages.dossier):
            raise ErreurTri("dossier temporaire introuvable : %s" % reglages.dossier)
        self.session = DossierSession(reglages.dossier)
        self.predicats = compiler_profil(self.profil)
        if sum(x is not None for x in (recherche, stats, preanalyse, execution)) > 1:
            raise ValueError(
                "une analyse porte une recherche, des statistiques, une pré-analyse ou une exécution "
                "de règles, pas plusieurs"
            )
        self.demande = recherche
        self.demande_stats = stats
        self.calcul_stats = CalculStats(self.profil, stats) if stats is not None else None  # ErreurConfig
        self.demande_preanalyse = preanalyse
        self.calcul_preanalyse = CalculPreanalyse(self.profil, preanalyse) if preanalyse is not None else None
        self.constats = self.calcul_preanalyse.nouveaux_constats() if self.calcul_preanalyse is not None else None
        if stats is not None and filtre is None:
            filtre = FiltreMulti(frozenset())  # des statistiques seules n'ont besoin d'aucun événement
        self.demande_execution = execution
        self.calcul_execution = (
            CalculExecution(self.profil, execution) if execution is not None else None
        )  # ErreurConfig
        self.retenues = self.calcul_execution.nouvelles_retenues() if self.calcul_execution is not None else None
        if self.calcul_execution is not None:
            filtre = (
                self.calcul_execution.filtre()
            )  # seules les fenêtres et séquences choisies produisent des événements
        if self.calcul_preanalyse is not None:
            filtre = (
                self.calcul_preanalyse.filtre()
            )  # seules les règles citées par un contrôle produisent des événements
        self.filtre = filtre
        self._fusion = self.calcul_stats.nouvel_agregat() if self.calcul_stats is not None else None
        self.recherche = Recherche(self.profil, recherche) if recherche is not None else None  # ErreurConfig
        self.octets_evenement = OCTETS_PAR_EVENEMENT + (
            OCTETS_PAR_CHAMP * len(self.recherche.champs)
            if self.recherche is not None
            else OCTETS_PAR_CHAMP * len(self.calcul_execution.champs)
            if self.calcul_execution is not None
            else 0
        )
        for avertissement in self.profil.avertissements:
            self.avertissements.append(
                "%s: %s : avertissement : %s" % (source_profil, avertissement.chemin, avertissement.message)
            )
        critere = (
            self.recherche.selection
            if self.recherche is not None
            else (self.calcul_stats.selection if self.calcul_stats is not None else None)
        )
        if critere is not None:
            for avertissement in critere.avertissements:
                self.avertissements.append("critère de recherche : avertissement : %s" % avertissement.message)
        self._arret = arret
        self._progression = progression
        self.resultats = []  # type: List[ResultatFichier]
        self.complet = True
        self._lu = False
        self._octets_total = None  # type: Optional[int]
        self._lecture_demandee = False
        self._flux_demande = False

    @property
    def texte_profil(self) -> str:
        return self._texte_profil

    @property
    def source_profil(self) -> str:
        return self._source_profil

    def annulee(self) -> bool:
        """L'appelant demande-t-il d'arrêter ? (annulation coopérative, voir `arret`)"""
        return self._arret is not None and self._arret()

    def notifier(self, progression: "Progression") -> None:
        """Transmet une progression à l'appelant (rien s'il n'en a pas demandé)."""
        if self._progression is not None:
            self._progression(progression)

    def octets_total(self) -> int:
        """Taille cumulée des fichiers (calculée une fois) : dénominateur du pourcentage de progression,
        connu dès le départ même quand les fichiers sont lus en parallèle."""
        if self._octets_total is None:
            self._octets_total = sum(_taille(f) for f in self.fichiers)
        return self._octets_total

    @property
    def suit_la_progression(self) -> bool:
        return self._progression is not None

    def __enter__(self) -> "Analyse":
        return self

    def __exit__(self, *exc: object) -> None:
        message = self.session.fermer()
        if message is not None and self._avertir is not None:
            self._avertir(message)

    # -- phase 1

    def lire(self) -> Bilan:
        """Lit tous les fichiers. Lève `ErreurLecture` ou `ArretStrict` pour le premier fichier (dans
        l'ordre des numéros) qui échoue : `self.resultats` garde les compteurs partiels.
        Un seul appel par analyse (une seconde lecture doublerait l'usage disque)."""
        if self._lecture_demandee:
            raise RuntimeError("lire() ne peut être appelé qu'une fois par analyse")
        self._lecture_demandee = True
        debut = self._horloge()
        self._purger_orphelins()
        journal.info(
            "fichiers : %d, %d octets ; processus : %s ; mémoire de tri : %d Mo ; dossier temporaire : %s",
            len(self.fichiers),
            self.octets_total(),
            self.reglages.processus or "automatique",
            self.reglages.memoire >> 20,
            self.reglages.dossier or "défaut",
        )
        processus = processus_effectifs(self.reglages.processus, len(self.fichiers))
        if processus > 1 and len(self.fichiers) > 1:
            from analyseur_logs import parallele

            resultats = parallele.executer(self, processus)
        else:
            resultats = self.lire_sequentiel()
        self.resultats = resultats
        for r in resultats:
            for message in r.avertissements:  # un même dossier peut être signalé par plusieurs fichiers
                if message not in self.avertissements:
                    self.avertissements.append(message)
        self._journaliser_lecture(resultats, self._horloge() - debut)
        for r in resultats:
            if r.erreur is not None:
                raise r.erreur
        self._lu = True
        self.complet = all(r.complet for r in resultats) and len(resultats) == len(self.fichiers)
        total, elements = agreger([r.stats for r in resultats], self.profil.unmatched_limit)
        for r in resultats:  # filet : fusion dans l'ordre des numéros de fichier (déjà faite au fil de l'eau)
            self.absorber(r)
        return Bilan(
            self.fichiers,
            [r.stats for r in resultats],
            total,
            elements,
            total.evenements,
            [r.intervalle for r in resultats],
            self.complet,
            list(self.avertissements),
            self._fusion,
        )

    def _journaliser_lecture(self, resultats: Sequence[ResultatFichier], duree: float) -> None:
        for r in resultats:
            nom = self.fichiers[r.index] if r.index < len(self.fichiers) else "(fichier %d)" % r.index
            disque = sum(s.octets for s in r.suites)
            journal.info(
                "lecture %s : %d octets, %d entrées, %s (%s), %d suite(s) sur disque (%d octets)%s",
                nom,
                r.stats.octets_total,
                r.stats.entrees,
                secondes(0.0, r.duree),
                debit(r.stats.octets_total, r.duree),
                len(r.suites),
                disque,
                "" if r.erreur is None else " — ERREUR : %s" % r.erreur,
            )
        journal.info("phase lecture : %s", secondes(0.0, duree))
        for message in self.avertissements:
            journal.warning("%s", message)

    def _purger_orphelins(self) -> None:
        supprimes, echecs = purger_orphelins(self.reglages.dossier)
        if supprimes:
            self.avertissements.append(
                "%d dossier(s) temporaire(s) abandonné(s) par une analyse interrompue supprimé(s)" % len(supprimes)
            )
        for chemin in echecs:
            self.avertissements.append("dossier temporaire abandonné non supprimable : %s" % chemin)

    def absorber(self, resultat: ResultatFichier) -> None:
        """Fusionne l'agrégat d'un fichier (dans l'ordre des numéros) puis le libère : le parent ne
        garde jamais les agrégats de tous les fichiers à la fois."""
        if resultat.agregat is not None and self._fusion is not None:
            self._fusion.fusionner(resultat.agregat)
            resultat.agregat = None
        if resultat.constats is not None and self.constats is not None:
            self.constats.fusionner(resultat.constats)
            resultat.constats = None
        if resultat.retenues is not None and self.retenues is not None:
            self.retenues.fusionner(resultat.retenues)
            resultat.retenues = None

    def lire_sequentiel(self) -> List[ResultatFichier]:
        capacite = capacite_tampon(self.reglages.memoire, 1, self.octets_evenement)
        restant = capacite // 4  # événements que les fichiers peuvent garder en mémoire sans écrire sur disque
        resultats = []  # type: List[ResultatFichier]
        octets_total = self.octets_total()
        for index, chemin in enumerate(self.fichiers):
            if self._arret is not None and self._arret():
                break
            rapport = self._rapport_sequentiel(index, resultats, octets_total) if self._progression else None
            resultat = traiter_fichier(
                index,
                chemin,
                self.profil,
                self.predicats,
                capacite,
                restant,
                self.session,
                self._arret,
                rapport,
                self.recherche,
                self.filtre,
                self.calcul_stats,
                self.octets_evenement,
                self.calcul_preanalyse,
                self.calcul_execution,
            )
            self.absorber(resultat)
            resultats.append(resultat)
            restant -= len(resultat.memoire)
            if resultat.erreur is not None or not resultat.complet:
                break
        return resultats

    def _rapport_sequentiel(
        self, index: int, finis: List[ResultatFichier], octets_total: int
    ) -> Callable[[Statistiques], None]:
        def rapport(stats: Statistiques) -> None:
            assert self._progression is not None
            self._progression(
                Progression(
                    "lecture",
                    len(finis),
                    len(self.fichiers),
                    sum(r.stats.octets_total for r in finis) + stats.octets_lus,
                    octets_total,
                    sum(r.stats.entrees for r in finis) + stats.entrees,
                    sum(r.stats.evenements for r in finis) + stats.evenements,
                )
            )

        return rapport

    # -- phase 2

    def trouvailles(self) -> Iterator[Trouvaille]:
        """Résultats de la recherche, triés par date puis fichier puis ligne (paresseux, une seule fois)."""
        if self.recherche is None:
            raise RuntimeError("trouvailles() exige une analyse créée avec une recherche")
        if self.recherche.demande.compter:
            raise RuntimeError("trouvailles() est inutilisable pour une recherche qui ne fait que compter")
        decoder = self.recherche.decoder
        for evenement in self.evenements():
            yield decoder(evenement)

    def evenements(self) -> Generator[Evenement, None, None]:
        """Flux des événements triés par `(t, fichier, lineno, regle)` (paresseux).

        À consommer une seule fois (une fusion par passes supprime les suites lues). Annulable
        (`arret`) ; après une annulation, `self.complet` vaut False : les « incomplets »
        de fin de flux ne doivent alors pas être produits.
        """
        if not self._lu or not self.complet:
            raise RuntimeError("evenements() exige une lecture complète : appeler lire() d'abord")
        if self._flux_demande:
            raise RuntimeError("evenements() ne peut être appelé qu'une fois (la fusion consomme les suites)")
        self._flux_demande = True
        debut_fusion = self._horloge()
        suites = [s for r in self.resultats for s in r.suites]
        memoires = [r.memoire for r in self.resultats if r.memoire]
        total = sum(r.stats.evenements for r in self.resultats)
        flux = fusionner(suites, memoires, self.session, self.reglages.fusion_max)
        fusionnes = 0
        try:
            for evenement in flux:
                yield evenement
                fusionnes += 1
                if fusionnes % moteur.CADENCE_ARRET == 0:
                    if self._progression is not None:
                        self._progression(
                            Progression(
                                "fusion", len(self.fichiers), len(self.fichiers), evenements=total, fusionnes=fusionnes
                            )
                        )
                    if self._arret is not None and self._arret():
                        self.complet = False
                        return
        finally:
            flux.close()
            journal.info("phase fusion : %s, %d événements", secondes(debut_fusion, self._horloge()), fusionnes)

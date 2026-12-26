"""Lecture de plusieurs fichiers en parallèle, un processus par fichier (stdlib `multiprocessing`).

Chaque processus recharge le profil depuis son **texte** (un `Profil` n'est pas sérialisable : il
contient des fermetures), lit un fichier avec `ordre.traiter_fichier` (le même code que le mode
séquentiel) et écrit ses suites triées dans le dossier temporaire du parent. Le parent
rassemble les `ResultatFichier` **par numéro de fichier**, quel que soit l'ordre de fin des
processus : le résultat est identique au mode séquentiel.

- Méthode « spawn » partout (Python 3.12 utilise fork par défaut sous Linux, 3.14 forkserver ; l'interface
  graphique lance l'analyse depuis un thread, et fork d'un processus multi-thread est risqué).
- Si le fichier i échoue (`ErreurLecture`, `ArretStrict`), les fichiers de numéro supérieur sont
  annulés, ceux de numéro inférieur continuent : l'erreur rendue est celle du plus petit numéro,
  comme en séquentiel.
- Annulation (`arret` de l'appelant, Ctrl+C, signal) : un événement partagé que les processus
  consultent toutes les `moteur.CADENCE_ARRET` entrées. Elle est coopérative, donc le parent ne
  l'attend que `DELAI_GRACE` secondes : un processus bloqué (regex catastrophique, partage réseau
  gelé) reçoit alors `terminate()` puis, `DELAI_KILL` secondes plus tard, `kill()`. Les processus
  sont lancés à la main (`ctx.Process`, `daemon`) plutôt que par `ProcessPoolExecutor`, dont
  l'arrêt attend sans limite.
- Un processus fils ignore SIGINT et SIGHUP (le parent décide) et s'arrête seul si son parent
  disparaît (`getppid`) ; SIGTERM garde son action par défaut, nécessaire à `terminate()`.
"""

import multiprocessing
import os
import pickle
import queue
import signal
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from analyseur_logs.config import charger_profil_texte
from analyseur_logs.matchers import compiler_profil
from analyseur_logs.moteur import FiltreMulti
from analyseur_logs.ordre import (
    GARDER_MAX_PARALLELE,
    OCTETS_PAR_EVENEMENT,
    Analyse,
    Progression,
    ResultatFichier,
    capacite_tampon,
    traiter_fichier,
)
from analyseur_logs.parser import Statistiques
from analyseur_logs.preanalyse import CalculPreanalyse, DemandePreanalyse
from analyseur_logs.execution import CalculExecution, DemandeExecution
from analyseur_logs.recherche import DemandeRecherche, Recherche
from analyseur_logs.signaux import signaux_differes
from analyseur_logs.stats import CalculStats, DemandeStats
from analyseur_logs.suites import DossierSession, ErreurProcessus, ErreurTri

DELAI_GRACE = 3.0  # secondes laissées aux processus pour s'arrêter d'eux-mêmes après la demande d'arrêt
DELAI_KILL = 1.0  # puis après terminate() avant kill()

_ETAT = {}  # type: Dict[str, Any]   # état d'un processus fils, rempli par _initialiser


def _initialiser(
    texte: str,
    source: str,
    evt_arret: Any,
    file_prog: Any,
    echec: Any,
    capacite: int,
    dossier: Optional[str],
    demande: Optional[DemandeRecherche] = None,
    filtre: Optional[FiltreMulti] = None,
    stats: Optional[DemandeStats] = None,
    parent: Optional[int] = None,
    octets_evenement: int = OCTETS_PAR_EVENEMENT,
    preanalyse: Optional[DemandePreanalyse] = None,
    execution: Optional[DemandeExecution] = None,
) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # le parent décide de l'arrêt et nettoie
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)  # terminate() doit tuer, même si le parent ignorait SIGTERM
    _ETAT["parent"] = parent
    _ETAT["octets_evenement"] = octets_evenement
    file_prog.cancel_join_thread()  # la progression est à perte : ne jamais bloquer la sortie du processus
    profil = charger_profil_texte(texte, source)
    session = DossierSession(None) if dossier is None else DossierSession.existante(dossier)
    _ETAT.update(
        profil=profil,
        predicats=compiler_profil(profil),
        evt_arret=evt_arret,
        file_prog=file_prog,
        echec=echec,
        capacite=capacite,
        session=session,
        recherche=Recherche(profil, demande) if demande is not None else None,
        filtre=filtre,
        calcul_stats=CalculStats(profil, stats) if stats is not None else None,
        calcul_preanalyse=CalculPreanalyse(profil, preanalyse) if preanalyse is not None else None,
        calcul_execution=CalculExecution(profil, execution) if execution is not None else None,
    )


def _travail(index: int, chemin: str) -> ResultatFichier:
    evt_arret, echec, file_prog = _ETAT["evt_arret"], _ETAT["echec"], _ETAT["file_prog"]

    def arret() -> bool:
        if _ETAT["parent"] is not None and os.getppid() != _ETAT["parent"]:
            return True  # le parent est mort (SIGKILL) : inutile de continuer
        return evt_arret.is_set() or echec.value < index  # un fichier de numéro inférieur a échoué

    def rapport(stats: Statistiques) -> None:
        try:
            file_prog.put_nowait((index, stats.octets_lus, stats.octets_total, stats.entrees, stats.evenements))
        except queue.Full:
            pass

    resultat = traiter_fichier(
        index,
        chemin,
        _ETAT["profil"],
        _ETAT["predicats"],
        _ETAT["capacite"],
        GARDER_MAX_PARALLELE,
        _ETAT["session"],
        arret,
        rapport,
        _ETAT["recherche"],
        _ETAT["filtre"],
        _ETAT["calcul_stats"],
        _ETAT["octets_evenement"],
        _ETAT["calcul_preanalyse"],
        _ETAT["calcul_execution"],
    )
    if resultat.erreur is not None:
        with echec.get_lock():
            if index < echec.value:
                echec.value = index
    return resultat


def _vider(file_prog: Any, etat: Dict[int, Tuple[int, int, int, int]]) -> None:
    while True:
        try:
            index, lus, total, entrees, evenements = file_prog.get_nowait()
        except queue.Empty:
            return
        etat[index] = (lus, total, entrees, evenements)


def _notifier(analyse: Analyse, etat: Dict[int, Tuple[int, int, int, int]], finis: int) -> None:
    if not analyse.suit_la_progression:
        return
    valeurs = list(etat.values())
    analyse.notifier(
        Progression(
            "lecture",
            finis,
            len(analyse.fichiers),
            sum(v[0] for v in valeurs),
            analyse.octets_total(),
            sum(v[2] for v in valeurs),
            sum(v[3] for v in valeurs),
        )
    )


def _transportable(erreur: BaseException) -> BaseException:
    """L'erreur si elle survit à `pickle` (aller et retour), sinon une `ErreurTri` qui la décrit."""
    try:
        pickle.loads(pickle.dumps(erreur))
        return erreur
    except Exception:
        return ErreurTri("%s : %s" % (type(erreur).__name__, erreur))


def _ouvrier(initargs: Tuple[Any, ...], chemins: Sequence[str], prochain: Any, resultats: Any) -> None:
    """Corps d'un processus fils : prend les fichiers dans l'ordre des numéros tant qu'il en reste."""
    try:
        _initialiser(*initargs)
    except Exception as erreur:  # profil refusé, mémoire... : le parent le relève au lieu de croire à un fils tué
        resultats.put(("init", -1, _transportable(erreur)))
        return
    while True:
        with prochain.get_lock():
            index = prochain.value
            prochain.value += 1
        if index >= len(chemins):
            return
        try:
            resultats.put(("fini", index, _travail(index, chemins[index])))
        except Exception as erreur:  # remonté au parent, qui le relève comme avec un pool
            resultats.put(("exception", index, _transportable(erreur)))


def _lancer(
    ctx: Any,
    nombre: int,
    initargs: Tuple[Any, ...],
    chemins: Sequence[str],
    prochain: Any,
    resultats: Any,
    ouvriers: List[Any],
) -> None:
    """Lance les fils en les ajoutant à `ouvriers` au fur et à mesure : le `finally` de l'appelant arrête
    ceux déjà partis si un lancement échoue."""
    try:
        for _ in range(nombre):
            ouvrier = ctx.Process(target=_ouvrier, args=(initargs, chemins, prochain, resultats), daemon=True)
            with signaux_differes():  # coupé en plein lancement, le fils écrirait une trace et resterait inconnu
                ouvrier.start()
                ouvriers.append(ouvrier)
    except OSError as e:
        raise ErreurProcessus("impossible de lancer les processus d'analyse (%s) : essayez --processes 1" % e)


def _arreter(
    ouvriers: Sequence[Any],
    vider: Callable[[], None],
    delai: float,
    delai_kill: float,
    horloge: Callable[[], float] = time.monotonic,
    vider_apres: Optional[Callable[[], None]] = None,
) -> List[int]:
    """Arrête les processus : délai de grâce, `terminate()`, `kill()`. Rend les pid qui ont survécu.

    `vider` est appelée à chaque tour du délai de grâce : un fils qui pousse un gros résultat dans une file
    que personne ne lit ne sortirait jamais. Après `terminate()`, un fils peut avoir laissé un message
    à moitié écrit dans la file des résultats, dont la lecture bloquerait : on n'appelle plus que
    `vider_apres` (la file de progression, faite de messages minuscules écrits d'un bloc).
    """
    etape = [vider]

    def attendre(duree: float) -> None:
        fin = horloge() + duree
        while True:
            etape[0]()
            vivants = [o for o in ouvriers if o.is_alive()]
            if not vivants or horloge() >= fin:
                return
            vivants[0].join(0.05)

    attendre(delai)
    etape[0] = vider_apres or (lambda: None)
    for o in ouvriers:
        if o.is_alive():
            o.terminate()
    attendre(delai_kill)
    for o in ouvriers:
        if o.is_alive():
            o.kill()
    attendre(delai_kill)
    return [o.pid for o in ouvriers if o.is_alive()]


def executer(
    analyse: Analyse, processus: int, delai_grace: float = DELAI_GRACE, delai_kill: float = DELAI_KILL
) -> List[ResultatFichier]:
    """Lit tous les fichiers de `analyse` avec `processus` processus ; repli séquentiel si
    `multiprocessing` est indisponible (un avertissement est alors ajouté à l'analyse)."""
    fichiers = analyse.fichiers
    if analyse.annulee():
        return []  # annulé avant de commencer : aucun fichier lu, aucun objet créé
    try:
        ctx = multiprocessing.get_context("spawn")
        evt_arret = ctx.Event()
        file_prog = ctx.Queue()
        file_res = ctx.Queue()
        prochain = ctx.Value("i", 0)
        echec = ctx.Value("i", len(fichiers))
    except (ImportError, OSError) as e:
        analyse.avertissements.append("traitement parallèle indisponible (%s) : lecture séquentielle" % e)
        return analyse.lire_sequentiel()
    capacite = capacite_tampon(analyse.reglages.memoire, processus, analyse.octets_evenement)
    # une recherche qui ne fait que compter n'écrit rien : pas de dossier temporaire du tout
    # (idem pour une exécution de règles qui compte sans fenêtre ni séquence)
    sans_disque = (analyse.demande is not None and analyse.demande.compter) or (
        analyse.calcul_execution is not None
        and analyse.calcul_execution.demande.compter
        and not analyse.calcul_execution.regles_multi
    )
    dossier = None if sans_disque else analyse.session.preparer()
    etat = {}  # type: Dict[int, Tuple[int, int, int, int]]
    recus = {}  # type: Dict[int, ResultatFichier]
    erreurs = {}  # type: Dict[int, BaseException]
    initargs = (
        analyse.texte_profil,
        analyse.source_profil,
        evt_arret,
        file_prog,
        echec,
        capacite,
        dossier,
        analyse.demande,
        analyse.filtre,
        analyse.demande_stats,
        os.getpid(),
        analyse.octets_evenement,
        analyse.demande_preanalyse,
        analyse.demande_execution,
    )
    ouvriers = []  # type: List[Any]

    def vider() -> None:
        _vider(file_prog, etat)
        while True:
            try:
                genre, index, valeur = file_res.get_nowait()
            except (queue.Empty, OSError, EOFError, ValueError):
                return
            (recus if genre == "fini" else erreurs)[index] = valeur

    try:
        _lancer(ctx, min(processus, len(fichiers)), initargs, fichiers, prochain, file_res, ouvriers)
        absorbes = 0
        arret_demande = None  # type: Optional[float]
        # -1 : échec au démarrage d'un fils lu par `vider` ; plus rien n'arrivera peut-être, on le relève après
        while len(recus) + len(erreurs) < len(fichiers) and -1 not in erreurs:
            try:
                genre, index, valeur = file_res.get(timeout=0.1)
                if genre == "init":
                    raise valeur
                (recus if genre == "fini" else erreurs)[index] = valeur
            except queue.Empty:
                if arret_demande is None and any(o.exitcode not in (None, 0) for o in ouvriers):
                    raise ErreurProcessus(
                        "un processus d'analyse s'est arrêté brutalement (échec au démarrage ou mémoire insuffisante ?)"
                    )
            except (OSError, EOFError, ValueError) as e:
                raise ErreurProcessus("échange avec un processus d'analyse impossible : %s" % e)
            while absorbes in recus:
                analyse.absorber(recus[absorbes])  # dans l'ordre des numéros, dès que le préfixe est fini
                absorbes += 1
            vider()
            _notifier(analyse, etat, len(recus) + len(erreurs))
            if arret_demande is None and analyse.annulee():
                evt_arret.set()
                arret_demande = time.monotonic()
            if arret_demande is not None and time.monotonic() - arret_demande > delai_grace:
                break  # un processus ne répond plus : le `finally` le termine
        vider()
        if erreurs and all(i in recus or i in erreurs for i in range(min(erreurs))):
            raise erreurs[min(erreurs)]  # comme en séquentiel : seulement si les fichiers d'avant ont répondu
        return [recus[i] for i in sorted(recus)]
    finally:
        evt_arret.set()
        survivants = _arreter(ouvriers, vider, delai_grace, delai_kill, vider_apres=lambda: _vider(file_prog, etat))
        if survivants:
            analyse.avertissements.append(
                "processus d'analyse impossible à arrêter (pid %s)" % ", ".join(str(p) for p in survivants)
            )
        for q in (file_prog, file_res):
            q.close()
            q.cancel_join_thread()

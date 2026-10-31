"""Lecture de plusieurs fichiers en parallèle, un processus par fichier (stdlib `multiprocessing`).

Chaque processus recharge le profil depuis son **texte** (un `Profil` n'est pas sérialisable : il
contient des fermetures), lit un fichier avec `ordre.traiter_fichier` (le même code que le mode
séquentiel) et écrit ses suites triées dans le dossier temporaire du parent. Le parent
rassemble les `ResultatFichier` **par numéro de fichier**, quel que soit l'ordre de fin des
processus : le résultat est identique au mode séquentiel.

- Méthode « spawn » partout (Python 3.9 utilise fork par défaut, 3.14 forkserver ; l'interface
  graphique lance l'analyse depuis un thread, et fork d'un processus multi-thread est risqué).
- Si le fichier i échoue (`ErreurLecture`, `ArretStrict`), les fichiers de numéro supérieur sont
  annulés, ceux de numéro inférieur continuent : l'erreur rendue est celle du plus petit numéro,
  comme en séquentiel.
- Annulation (`arret` de l'appelant) : un événement partagé que les processus consultent toutes
  les `moteur.CADENCE_ARRET` entrées. Elle est coopérative : une lecture réseau bloquée n'est pas
  interrompue.
"""
import multiprocessing
import queue
import signal
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Dict, List, Optional, Tuple

from analyseur_logs.config import charger_profil_texte
from analyseur_logs.matchers import compiler_profil
from analyseur_logs.moteur import FiltreMulti
from analyseur_logs.ordre import (GARDER_MAX_PARALLELE, Analyse, Progression, ResultatFichier,
                                  capacite_tampon, traiter_fichier)
from analyseur_logs.parser import Statistiques
from analyseur_logs.recherche import DemandeRecherche, Recherche
from analyseur_logs.stats import CalculStats, DemandeStats
from analyseur_logs.suites import DossierSession, ErreurTri

_ETAT = {}  # type: Dict[str, Any]   # état d'un processus fils, rempli par _initialiser


def _initialiser(texte: str, source: str, evt_arret: Any, file_prog: Any, echec: Any, capacite: int,
                 dossier: str, demande: Optional[DemandeRecherche] = None,
                 filtre: Optional[FiltreMulti] = None, stats: Optional[DemandeStats] = None) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # le parent décide de l'arrêt et nettoie
    file_prog.cancel_join_thread()  # la progression est à perte : ne jamais bloquer la sortie du processus
    profil = charger_profil_texte(texte, source)
    _ETAT.update(profil=profil, predicats=compiler_profil(profil), evt_arret=evt_arret, file_prog=file_prog,
                 echec=echec, capacite=capacite, session=DossierSession.existante(dossier),
                 recherche=Recherche(profil, demande) if demande is not None else None, filtre=filtre,
                 calcul_stats=CalculStats(profil, stats) if stats is not None else None)


def _travail(index: int, chemin: str) -> ResultatFichier:
    evt_arret, echec, file_prog = _ETAT["evt_arret"], _ETAT["echec"], _ETAT["file_prog"]

    def arret() -> bool:
        return evt_arret.is_set() or echec.value < index   # un fichier de numéro inférieur a échoué

    def rapport(stats: Statistiques) -> None:
        try:
            file_prog.put_nowait((index, stats.octets_lus, stats.octets_total, stats.entrees, stats.evenements))
        except queue.Full:
            pass

    resultat = traiter_fichier(index, chemin, _ETAT["profil"], _ETAT["predicats"], _ETAT["capacite"],
                               GARDER_MAX_PARALLELE, _ETAT["session"], arret, rapport, _ETAT["recherche"], _ETAT["filtre"], _ETAT["calcul_stats"])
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
    if analyse._progression is None:
        return
    valeurs = list(etat.values())
    analyse._progression(Progression(
        "lecture", finis, len(analyse.fichiers), sum(v[0] for v in valeurs), sum(v[1] for v in valeurs),
        sum(v[2] for v in valeurs), sum(v[3] for v in valeurs)))


def executer(analyse: Analyse, processus: int) -> List[ResultatFichier]:
    """Lit tous les fichiers de `analyse` avec `processus` processus ; repli séquentiel si
    `multiprocessing` est indisponible (un avertissement est alors ajouté à l'analyse)."""
    fichiers = analyse.fichiers
    if analyse._arret is not None and analyse._arret():
        return []  # annulé avant de commencer : aucun fichier lu, aucun objet créé
    try:
        ctx = multiprocessing.get_context("spawn")
        evt_arret = ctx.Event()
        file_prog = ctx.Queue()
        echec = ctx.Value("i", len(fichiers))
    except (ImportError, OSError) as e:
        analyse.avertissements.append("traitement parallèle indisponible (%s) : lecture séquentielle" % e)
        return analyse._lire_sequentiel()
    capacite = capacite_tampon(analyse.reglages.memoire, processus, analyse.octets_evenement)
    dossier = analyse.session.preparer()
    etat = {}  # type: Dict[int, Tuple[int, int, int, int]]
    pool = ProcessPoolExecutor(max_workers=processus, mp_context=ctx, initializer=_initialiser,
                               initargs=(analyse._texte_profil, analyse._source_profil, evt_arret, file_prog,
                                         echec, capacite, dossier, analyse.demande, analyse.filtre,
                                         analyse.demande_stats))
    try:
        futures = [pool.submit(_travail, i, chemin) for i, chemin in enumerate(fichiers)]
        en_attente = set(futures)
        absorbes = 0
        while en_attente:
            _, en_attente = wait(en_attente, timeout=0.1, return_when=FIRST_COMPLETED)
            while absorbes < len(futures) and futures[absorbes].done() and futures[absorbes].exception() is None:
                analyse.absorber(futures[absorbes].result())   # dans l'ordre des numéros, dès que le préfixe est fini
                absorbes += 1
            _vider(file_prog, etat)
            _notifier(analyse, etat, len(futures) - len(en_attente))
            if analyse._arret is not None and analyse._arret():
                evt_arret.set()
        _vider(file_prog, etat)
        try:
            return [f.result() for f in futures]
        except BrokenProcessPool:
            raise ErreurTri("un processus d'analyse s'est arrêté brutalement (échec au démarrage ou mémoire insuffisante ?)")
    finally:
        evt_arret.set()
        pool.shutdown(wait=True, cancel_futures=True)
        file_prog.close()
        file_prog.cancel_join_thread()

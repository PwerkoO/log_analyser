"""Pipeline d'analyse : règles du profil appliquées à chaque entrée du parser.

Pour chaque entrée, le moteur évalue les règles **dans l'ordre du profil** (docs/grammaire.md
§1, §11) : un champ extrait par une règle n'est visible que des règles suivantes. Toutes les
règles d'entrée sont évaluées (il n'y a pas de « première gagnante »). Les règles de fenêtre
et de séquence produisent, pour les entrées visibles des règles multi-entrées
(`Entree.pour_multi`), des **événements compacts** ; elles ne sont pas implémentées ici
(`windows`, `sequences`) : le module `ordre` trie d'abord ces événements, d'un ou plusieurs
fichiers.

Événement : tuple `(t, fichier, lineno, regle, role, cle)`
- `t` : horodatage en microsecondes entières depuis 1970 (datetime naïf, aucun fuseau) ;
- `fichier` : index du fichier dans l'analyse (0 pour un fichier seul) ;
- `lineno` : première ligne de l'entrée ; `regle` : index de la règle dans `profil.rules` ;
- `role` : 0 pour une fenêtre ; pour une séquence, bit 1 = `first`, bit 2 = `then` (3 = les
  deux : un seul événement) ;
- `cle` : valeurs de `group_by` / `correlate`, dans l'ordre du profil ; scalaires `str`,
  `int` et `float` seulement (une date devient des microsecondes), `()` si la liste est vide.
L'ordre naturel du tuple `(t, fichier, lineno, regle)` est unique : au plus un événement par
entrée et par règle, donc `role` et `cle` ne sont jamais comparés au tri.
"""

import datetime
from dataclasses import dataclass
from typing import Any, Callable, Dict, Final, FrozenSet, Iterable, List, Optional, Tuple

from analyseur_logs.actions import compiler_action
from analyseur_logs.config import Profil, RegleEntree, RegleFenetre, RegleSequence
from analyseur_logs.matchers import Predicats, compiler_profil
from analyseur_logs.parser import Entree, Statistiques, lire_fichier

Evenement = Tuple[int, int, int, int, int, Tuple[Any, ...]]
Sortie = Callable[[Evenement], None]
Observateurs = Dict[str, Callable[["Entree"], None]]  # nom de règle d'entrée -> appelé quand elle sélectionne
# Position de chaque élément dans un `Evenement` ; `Final` : mypy connaît alors le type exact de `evenement[T]`
T: Final = 0
FICHIER: Final = 1
LIGNE: Final = 2
REGLE: Final = 3
ROLE: Final = 4
CLE: Final = 5
ROLE_FENETRE, ROLE_FIRST, ROLE_THEN = 0, 1, 2
CADENCE_ARRET = 0x1000  # `arret` et `progression` sont consultés toutes les 4096 entrées

_EPOCH = datetime.datetime(1970, 1, 1)
_UNE_MICROSECONDE = datetime.timedelta(microseconds=1)
_VIDE = ()  # type: Tuple[Any, ...]


@dataclass(frozen=True)
class FiltreMulti:
    """Limite les événements de fenêtres et séquences produits (et donc triés sur disque) :
    règles choisies (index dans `profil.rules`) et période `[depuis, jusqua[` en microsecondes."""

    regles: Optional[FrozenSet[int]] = None  # None : toutes les règles multi-entrées
    depuis: Optional[int] = None
    jusqua: Optional[int] = None


Collecte = Callable[[Statistiques, Sortie, int, Callable[[Entree], int]], Callable[[Entree], bool]]
RegleCompilee = Tuple[
    str, Callable[[Entree], bool], Optional[Callable[[Entree], None]], Optional[Callable[[Entree], None]]
]  # (nom, prédicat, action, observateur)


def microsecondes(horodatage: datetime.datetime) -> int:
    """Microsecondes entières depuis 1970 d'un datetime naïf (jamais `timestamp()` : fuseau local)."""
    return (horodatage - _EPOCH) // _UNE_MICROSECONDE


def horodatage_de(t: int) -> datetime.datetime:
    return _EPOCH + datetime.timedelta(microseconds=t)


class Moteur:
    """Applique les règles du profil aux entrées d'un fichier ; les compteurs vont dans `stats`."""

    def __init__(
        self,
        profil: Profil,
        stats: Statistiques,
        sortie: Optional[Sortie] = None,
        *,
        fichier: int = 0,
        predicats: Optional[Predicats] = None,
        collecte: Optional[Collecte] = None,
        multi: bool = True,
        filtre: Optional[FiltreMulti] = None,
        observateurs: Optional[Observateurs] = None,
    ) -> None:
        self.profil = profil
        self.stats = stats
        self.traiter = _construire(
            profil,
            stats,
            sortie,
            fichier,
            predicats if predicats is not None else compiler_profil(profil),
            collecte,
            multi,
            filtre,
            observateurs,
        )

    def consommer(
        self,
        entrees: Iterable[Entree],
        arret: Optional[Callable[[], bool]] = None,
        progression: Optional[Callable[[Statistiques], None]] = None,
    ) -> bool:
        """Traite toutes les entrées ; rend False si `arret()` a demandé l'annulation.

        `arret` et `progression` sont consultés toutes les `CADENCE_ARRET` entrées.
        """
        traiter = self.traiter
        if arret is None and progression is None:
            for entree in entrees:
                traiter(entree)
            return True
        n = 0
        for entree in entrees:
            traiter(entree)
            n += 1
            if n % CADENCE_ARRET == 0:
                if progression is not None:
                    progression(self.stats)
                if arret is not None and arret():
                    return False
        return True


def _construire(
    profil: Profil,
    stats: Statistiques,
    sortie: Optional[Sortie],
    fichier: int,
    predicats: Predicats,
    collecte: Optional[Collecte] = None,
    multi: bool = True,
    filtre: Optional[FiltreMulti] = None,
    observateurs: Optional[Observateurs] = None,
) -> Callable[[Entree], bool]:
    """Fonction `traiter(entree) -> bool` (vrai si une règle d'entrée a sélectionné l'entrée).

    `observateurs` (pré-analyse) : fonctions appelées, au même endroit que le comptage des
    `selections` et après l'action de la règle, quand la règle d'entrée du même nom sélectionne.
    Sans observateur, le chemin d'exécution est exactement celui d'avant.

    `collecte` (recherche) ajoute une dernière étape, après toutes les règles : elle émet ses
    événements dans `sortie`. `multi=False` n'évalue ni fenêtres ni séquences (recherche seule) ;
    `filtre` limite les règles multi-entrées évaluées et la période de leurs événements.
    """
    choisies = filtre.regles if filtre is not None else None
    if observateurs:
        inconnus = sorted(set(observateurs) - set(r.name for r in profil.regles_entree))
        if inconnus:
            raise ValueError("observateur sur une règle d'entrée inconnue : %s" % ", ".join(inconnus))
    selections, sans_cle = stats.selections, stats.sans_cle
    temps = _temps()  # un cache pour toutes les étapes : un Moteur sert un fichier, un thread
    hors = _hors_periode(filtre, temps) if filtre is not None else None
    etapes = []  # type: List[Callable[[Entree], bool]]
    bloc = []  # type: List[RegleCompilee]
    i_entree = i_fenetre = i_sequence = 0
    for regle in profil.rules:
        if isinstance(regle, RegleEntree):
            selections[regle.name] = 0
            bloc.append(
                (
                    regle.name,
                    predicats.entree[i_entree],
                    compiler_action(regle, stats.invalides),
                    observateurs.get(regle.name) if observateurs else None,
                )
            )
            i_entree += 1
            continue
        if isinstance(regle, RegleFenetre):
            predicat_fenetre = predicats.fenetres[i_fenetre]
            i_fenetre += 1
            etape = (
                _etape_fenetre(profil, regle, predicat_fenetre, stats, sortie, fichier, temps, hors)
                if sortie is not None and multi and (choisies is None or regle.index in choisies)
                else None
            )
        else:
            predicat_first, predicat_then = predicats.sequences[i_sequence]
            i_sequence += 1
            etape = (
                _etape_sequence(profil, regle, predicat_first, predicat_then, stats, sortie, fichier, temps, hors)
                if sortie is not None and multi and (choisies is None or regle.index in choisies)
                else None
            )
        sans_cle[regle.name] = 0
        if etape is not None:
            if bloc:  # les règles d'entrée qui précèdent s'exécutent avant cette règle
                etapes.append(_etape_entrees(tuple(bloc), selections, bool(observateurs)))
                bloc = []
            etapes.append(etape)
    if bloc:
        etapes.append(_etape_entrees(tuple(bloc), selections, bool(observateurs)))
    if collecte is not None:
        if sortie is None:
            raise ValueError("une recherche exige une sortie pour ses événements")
        etapes.append(collecte(stats, sortie, fichier, temps))

    if not etapes:
        return lambda e: False
    if len(etapes) == 1:
        return etapes[0]

    def traiter(e: Entree) -> bool:
        choisie = False
        for etape in etapes:
            if etape(e):
                choisie = True
        return choisie

    return traiter


def _etape_entrees(
    regles: Tuple[RegleCompilee, ...], selections: Dict[str, int], observee: bool = False
) -> Callable[[Entree], bool]:
    """Règles d'entrée consécutives : toutes évaluées, action appliquée si sélectionnée.

    `observee` : au moins une règle du profil a un observateur ; la variante qui l'appelle n'est
    construite que dans ce cas, le chemin rapide reste intact.
    """
    if observee:

        def appliquer_observee(e: Entree) -> bool:
            choisie = False
            for nom, predicat, executeur, observateur in regles:
                if predicat(e):
                    selections[nom] += 1
                    if executeur is not None:
                        executeur(e)
                    if observateur is not None:
                        observateur(e)
                    choisie = True
            return choisie

        return appliquer_observee

    simples = tuple((nom, predicat, executeur) for nom, predicat, executeur, _ in regles)

    def appliquer(e: Entree) -> bool:
        choisie = False
        for nom, predicat, executeur in simples:
            if predicat(e):
                selections[nom] += 1
                if executeur is not None:
                    executeur(e)
                choisie = True
        return choisie

    return appliquer


def _lecteur_cle(
    profil_champs: Any, noms: Tuple[str, ...], max_longueur: int, stats: Statistiques
) -> Callable[[Entree], Optional[Tuple[Any, ...]]]:
    """Clé `group_by` / `correlate` d'une entrée, ou None si un champ manque.

    Une valeur texte de plus de `max_longueur` caractères est coupée (`stats.cles_coupees`) : la clé
    reste en mémoire dans les fenêtres, les séquences et les événements triés."""
    dates = tuple(profil_champs[n].type.nom == "date" for n in noms)
    if not noms:
        return lambda e: _VIDE

    def couper(v: Any) -> Any:
        if v.__class__ is str and len(v) > max_longueur:
            stats.cles_coupees += 1
            return v[:max_longueur]
        return v

    if len(noms) == 1 and not dates[0]:
        nom = noms[0]

        def un_champ(e: Entree) -> Optional[Tuple[Any, ...]]:
            v = e.champs.get(nom)
            return None if v is None else (couper(v),)

        return un_champ
    paires = tuple(zip(noms, dates))

    def plusieurs(e: Entree) -> Optional[Tuple[Any, ...]]:
        valeurs = []
        for nom, est_date in paires:
            v = e.champs.get(nom)
            if v is None:
                return None
            valeurs.append(microsecondes(v) if est_date else couper(v))
        return tuple(valeurs)

    return plusieurs


def _temps() -> Callable[[Entree], int]:
    """Microsecondes de l'horodatage d'une entrée ; le calcul est mis en cache par identité
    (le convertisseur de dates du parser rend le même objet pour un même texte)."""
    dernier = [None, 0]  # type: List[Any]

    def t(e: Entree) -> int:
        h = e.horodatage
        if h is not dernier[0]:
            dernier[0], dernier[1] = h, microsecondes(h)  # type: ignore[arg-type]
        return dernier[1]

    return t


def _hors_periode(filtre: FiltreMulti, temps: Callable[[Entree], int]) -> Optional[Callable[[Entree], bool]]:
    """Fonction « l'entrée (à date valide) est hors de la période du filtre », ou None sans période."""
    depuis, jusqua = filtre.depuis, filtre.jusqua
    if depuis is None and jusqua is None:
        return None

    def hors(e: Entree) -> bool:
        t = temps(e)
        return (depuis is not None and t < depuis) or (jusqua is not None and t >= jusqua)

    return hors


def _etape_fenetre(
    profil: Profil,
    regle: RegleFenetre,
    predicat: Callable[[Entree], bool],
    stats: Statistiques,
    sortie: Sortie,
    fichier: int,
    temps: Callable[[Entree], int],
    hors: Optional[Callable[[Entree], bool]] = None,
) -> Callable[[Entree], bool]:
    nom, index = regle.name, regle.index
    cle = _lecteur_cle(profil.champs, regle.group_by, profil.max_key_length, stats)
    sans_cle = stats.sans_cle

    def fenetre(e: Entree) -> bool:
        if e.pour_multi and (hors is None or not hors(e)) and predicat(e):
            k = cle(e)
            if k is None:
                sans_cle[nom] += 1
            else:
                sortie((temps(e), fichier, e.lineno, index, ROLE_FENETRE, k))
                stats.evenements += 1
        return False  # ne compte pas comme une sélection d'entrée

    return fenetre


def _etape_sequence(
    profil: Profil,
    regle: RegleSequence,
    premier: Callable[[Entree], bool],
    second: Callable[[Entree], bool],
    stats: Statistiques,
    sortie: Sortie,
    fichier: int,
    temps: Callable[[Entree], int],
    hors: Optional[Callable[[Entree], bool]] = None,
) -> Callable[[Entree], bool]:
    nom, index = regle.name, regle.index
    cle = _lecteur_cle(profil.champs, regle.correlate, profil.max_key_length, stats)
    sans_cle = stats.sans_cle

    def sequence(e: Entree) -> bool:
        if e.pour_multi and (hors is None or not hors(e)):
            role = (ROLE_FIRST if premier(e) else 0) | (ROLE_THEN if second(e) else 0)
            if role:
                k = cle(e)
                if k is None:
                    sans_cle[nom] += 1
                else:
                    sortie((temps(e), fichier, e.lineno, index, role, k))
                    stats.evenements += 1
        return False

    return sequence


class _Annulation(Exception):
    """Annulation demandée entre deux entrées (lecture d'un fichier où rien n'est reconnu)."""


@dataclass
class Resultat:
    stats: Statistiques
    complet: bool  # False si l'analyse a été annulée : les compteurs sont partiels


def analyser_fichier(
    chemin: str,
    profil: Profil,
    *,
    fichier: int = 0,
    sortie: Optional[Sortie] = None,
    predicats: Optional[Predicats] = None,
    arret: Optional[Callable[[], bool]] = None,
    progression: Optional[Callable[[Statistiques], None]] = None,
    stats: Optional[Statistiques] = None,
    collecte: Optional[Collecte] = None,
    multi: bool = True,
    filtre: Optional[FiltreMulti] = None,
    observateurs: Optional[Observateurs] = None,
) -> Resultat:
    """Lit un fichier de log et lui applique les règles du profil.

    `sortie` reçoit les événements des fenêtres et séquences (et de la recherche `collecte`, étape
    ajoutée en dernier ; `multi=False` désactive alors fenêtres et séquences) ; `arret()` (annulation) et
    `progression(stats)` sont consultés toutes les `CADENCE_ARRET` entrées, et toutes les
    `parser.CADENCE_SUIVI` lignes si peu d'entrées sont reconnues (pas à la fin : les valeurs
    finales sont dans `Resultat.stats`). Un `Moteur` sert un seul fichier et un seul thread. Lève
    `ErreurLecture` (log illisible) ou `ArretStrict` (mode strict) : c'est l'appelant, CLI
    ou interface, qui les traduit. Le fichier est toujours refermé, même annulé. Pour lire les
    compteurs partiels après une de ces exceptions, passer son propre `Statistiques`.
    """
    if stats is None:
        stats = Statistiques(chemin)
    moteur = Moteur(
        profil,
        stats,
        sortie,
        fichier=fichier,
        predicats=predicats,
        collecte=collecte,
        multi=multi,
        filtre=filtre,
        observateurs=observateurs,
    )

    def veille() -> None:
        if progression is not None:
            progression(stats)
        if arret is not None and arret():
            raise _Annulation

    entrees = lire_fichier(chemin, profil, stats, veille)
    try:
        complet = moteur.consommer(entrees, arret, progression)
    except _Annulation:
        complet = False
    finally:
        entrees.close()
    return Resultat(stats, complet)

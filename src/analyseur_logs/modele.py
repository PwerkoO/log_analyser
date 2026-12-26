"""Profil validé : constantes de la grammaire, erreurs, règles et matchers (dataclasses immuables).

Aucune lecture ni validation ici : `validation` construit ces objets, `config` les rend. Importer depuis `config`.
"""

import datetime
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple, Union


PLAFOND_ERREURS = 50
TAILLE_MAX_PROFIL = 1024 * 1024
PROFONDEUR_MAX = 64
MAX_LIGNE_DEFAUT = 65536  # caractères gardés par ligne de log
MAX_ENTREE_DEFAUT = 1048576  # caractères gardés par entrée (toutes ses lignes)
MAX_CLE_DEFAUT = 200  # caractères d'une valeur de clé group_by / correlate
PLAFOND_ETAT_FENETRES = 10_000_000  # entrées gardées au pire par toutes les fenêtres (count × max_groups, sommé)
OCTETS_PAR_ENTREE_FENETRE = 130  # estimation, pour le message d'erreur seulement
VERSION_GRAMMAIRE = 1

INCONNU = "?"  # type d'un champ dont la définition est invalide (cascade interne)
TYPES = ("str", "int", "float", "date", "duration")
PSEUDO_CHAMPS = {"_raw": "str", "_line": "str", "_lineno": "int"}  # type: Dict[str, str]
MODES_UNMATCHED = ("strict", "liste", "ignore")
KINDS = ("entry", "window", "sequence")
MODES_SEQUENCE = ("followed_by", "missing")
OPERATEURS_LOGIQUES = ("all", "any", "not")
OPERATEURS_TEXTE = ("regex", "contains", "starts_with", "ends_with")
OPERATEURS_ORDRE = ("gt", "gte", "lt", "lte")
OPERATEURS_FEUILLE = OPERATEURS_TEXTE + ("equals", "in", "exists") + OPERATEURS_ORDRE
TYPES_NUMERIQUES = ("int", "float", "duration")  # comparables par gt/gte/lt/lte, résumés par `summary`
TYPES_EGALITE = ("str", "int", "float", "duration")  # equals / in : pas de date (comparaison de dates hors v1)
# Types de champ admis par chaque opérateur de feuille : la validation (`_Validateur.feuille`) et le catalogue de
# l'onglet Règles (`vues_json`) lisent cette table.
TYPES_PAR_OPERATEUR = dict(
    [(op, ("str",)) for op in OPERATEURS_TEXTE]
    + [("equals", TYPES_EGALITE), ("in", TYPES_EGALITE), ("exists", TYPES)]
    + [(op, TYPES_NUMERIQUES) for op in OPERATEURS_ORDRE]
)  # type: Dict[str, Tuple[str, ...]]
CLES_NOEUD = OPERATEURS_LOGIQUES + OPERATEURS_FEUILLE + ("field", "ignore_case")

CLES_RACINE = (
    "version",
    "name",
    "start_line",
    "encoding",
    "fields",
    "timestamp_field",
    "date_format",
    "level_field",
    "levels",
    "unmatched",
    "unmatched_limit",
    "max_entry_lines",
    "max_line_length",
    "max_entry_length",
    "max_key_length",
    "rules",
    "search",
    "stats",
    "preanalyse",
    "trajectories",
)
# Section `trajectories` : positions d'entités (x, y, z) et cônes depuis l'origine, lus dans des champs extraits.
CLES_TRAJECTOIRES = ("unit", "max_points", "max_entities", "max_cones", "positions", "cones")
CLES_POSITIONS = ("rule", "entity", "entity_separator", "x", "y", "z", "break_after")
SEPARATEUR_ENTITE_DEFAUT = "."  # `entity` en liste de champs : valeurs jointes (grammaire §13)
CLES_CONES = (
    "rule",
    "type",
    "azimuth_start",
    "azimuth_end",
    "elevation_start",
    "elevation_end",
    "range",
    "display",
    "types",
    "id",
    "results",
)
CLES_TYPE_CONE = ("label", "color")
# `cones.results` : réponse à un cône joué, rattachée par son id dans une fenêtre de temps (grammaire §13).
CLES_RESULTATS = ("rule", "id", "value", "within", "values", "none")
FENETRE_RESULTAT_DEFAUT = datetime.timedelta(milliseconds=100)
LIBELLE_SANS_REPONSE = "Rien trouvé"
UNITES_DISTANCE = ("m", "km")
MAX_POINTS_DEFAUT = 20000  # points d'une entité envoyés à l'affichage (après réduction)
MAX_ENTITES_DEFAUT = 100
MAX_CONES_DEFAUT = 100000
PLAFOND_POINTS = 5 * 10**6  # max_points × max_entities : borne de la mémoire de la réduction
AFFICHAGE_CONE_DEFAUT = datetime.timedelta(seconds=1)
_COULEUR = re.compile(r"#[0-9A-Fa-f]{6}\Z")
CLES_PREANALYSE = ("checks", "max_details")
CLES_CONTROLE = ("name", "kind", "description", "rule", "match", "max", "min", "max_gap")
KINDS_CONTROLE = ("forbidden", "required")
MAX_DETAILS_DEFAUT = 10
CLES_SEARCH = ("fields",)
CLES_STATS = ("count_by", "summary", "by", "top", "max_keys", "max_buckets")
TYPES_COUNT_BY = ("str", "int")
TYPES_SUMMARY = TYPES_NUMERIQUES
PAS_PAR_DEFAUT = datetime.timedelta(hours=1)
CLES_SELECTION = ("match", "rules", "fields")  # critère de recherche venu de la CLI ou de l'interface
CLES_REGLE = {
    "entry": ("name", "kind", "match", "action"),  # + les clés propres aux actions (ACTIONS)
    "window": ("name", "kind", "match", "count", "within", "group_by", "max_groups"),
    "sequence": ("name", "kind", "mode", "first", "then", "correlate", "within", "max_pending"),
}  # type: Dict[str, Tuple[str, ...]]
CLES_CHAMP_DEBUT = ("type", "format", "unit", "decimal", "exponent")
CLES_CHAMP_EXTRAIT = CLES_CHAMP_DEBUT + ("source", "regex")

_IDENTIFIANT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_ECHAPPEMENTS_312 = "AbBdDsSwWZafnrtvxuUN"  # lettres valides après « \\ » dans une regex 3.12
_MANQUANT = object()


# ------------------------------------------------------------------ erreurs


@dataclass(frozen=True)
class ErreurValidation:
    chemin: str  # "(fichier)", "levels", "rules[0].match.all[1].regex"
    message: str


class ErreurConfig(Exception):
    """Profil refusé : porte toutes les erreurs trouvées (50 au plus)."""

    def __init__(self, source: str, erreurs: List[ErreurValidation], tronque: bool = False) -> None:
        Exception.__init__(self, source)
        self.source = source
        self.erreurs = tuple(erreurs)
        self.tronque = tronque

    def __reduce__(self) -> Any:  # passage entre processus (init à plusieurs arguments)
        return (ErreurConfig, (self.source, list(self.erreurs), self.tronque))

    def lignes(self) -> List[str]:
        lignes = ["%s: %s : %s" % (self.source, e.chemin, e.message) for e in self.erreurs]
        if self.tronque:
            lignes.append("%s: arrêt après %d erreurs, d'autres peuvent exister" % (self.source, PLAFOND_ERREURS))
        return lignes

    def __str__(self) -> str:
        return "\n".join(self.lignes())


class _Arret(Exception):
    """Plafond d'erreurs dépassé : on arrête la validation."""


class _CleDouble(Exception):
    pass


class _ConstanteRefusee(Exception):
    pass


# ------------------------------------------------------------------- modèle


@dataclass(frozen=True)
class TypeChamp:
    nom: str  # un élément de TYPES, ou INCONNU
    format: Optional[str] = None  # date : format effectif (propre au champ, sinon date_format)
    unit: Optional[str] = None  # duration
    decimal: str = "."  # float
    exposant: bool = False  # float : « 1.0E-4 » admis (notation de Java pour les très petits ou grands nombres)


@dataclass(frozen=True)
class ChampConnu:
    nom: str
    type: TypeChamp
    origine: str  # "start_line", "pseudo" ou "rules[3].fields.duree"


@dataclass(frozen=True)
class Et:
    enfants: Tuple["Noeud", ...]
    chemin: str


@dataclass(frozen=True)
class Ou:
    enfants: Tuple["Noeud", ...]
    chemin: str


@dataclass(frozen=True)
class Non:
    enfant: "Noeud"
    chemin: str


@dataclass(frozen=True)
class Feuille:
    operateur: str
    champ: str  # "_raw" si `field` est absent
    type_champ: TypeChamp
    valeur: Any  # littéral normalisé : durée en secondes, `in` en tuple
    regex: Optional["re.Pattern"]  # compilée (re.IGNORECASE si ignore_case)
    ignore_case: bool
    chemin: str


Noeud = Union[Et, Ou, Non, Feuille]


@dataclass(frozen=True)
class ChampExtrait:
    nom: str
    source: str
    regex: "re.Pattern"
    groupe: Union[str, int]  # "v", ou 1 pour une regex à groupe unique
    type: TypeChamp
    chemin: str


@dataclass(frozen=True)
class RegleEntree:
    name: str
    index: int
    chemin: str
    match: Noeud
    action: Optional[str]  # None : la règle sélectionne et compte
    extraits: Tuple[ChampExtrait, ...]
    kind: str = "entry"


@dataclass(frozen=True)
class RegleFenetre:
    name: str
    index: int
    chemin: str
    match: Noeud
    count: int
    within: datetime.timedelta
    group_by: Tuple[str, ...]
    max_groups: int
    kind: str = "window"


@dataclass(frozen=True)
class RegleSequence:
    name: str
    index: int
    chemin: str
    mode: str
    first: Noeud
    then: Noeud
    correlate: Tuple[str, ...]
    within: datetime.timedelta
    max_pending: int
    kind: str = "sequence"


Regle = Union[RegleEntree, RegleFenetre, RegleSequence]


@dataclass(frozen=True)
class Controle:
    """Un contrôle de la section `preanalyse` : « interdit » (`forbidden`) ou « attendu » (`required`)."""

    name: str
    index: int
    chemin: str
    kind: str  # un élément de KINDS_CONTROLE
    description: str
    regle: Optional[Regle]  # règle citée par `rule` ; None si `match` en ligne
    match: Optional[Noeud]  # matcher d'entrée en ligne ; None si `rule`
    seuil: int  # forbidden : maximum toléré (0 par défaut) ; required : minimum (1)
    max_gap: Optional[datetime.timedelta]  # required : plus long silence toléré (bords de période compris)


@dataclass(frozen=True)
class ParamPreanalyse:
    controles: Tuple[Controle, ...]
    max_details: int  # cas listés au plus par contrôle KO


@dataclass(frozen=True)
class ParamPositions:
    """`trajectories.positions` : règle d'entrée qui porte les positions et champs à lire."""

    regle: str
    entite: Tuple[str, ...]  # champs str ou int dont les valeurs, jointes, nomment l'entité
    x: str
    y: str
    z: Optional[str]  # None : trajectoires à plat (z = 0)
    coupure: Optional[datetime.timedelta]  # silence au-delà duquel la trajectoire est coupée
    separateur: str = SEPARATEUR_ENTITE_DEFAUT  # entre les valeurs de `entite` (« A.B.C »)


@dataclass(frozen=True)
class TypeCone:
    cle: str  # valeur du champ `type`
    libelle: str
    couleur: Optional[str]  # « #rrggbb » ; None : couleur choisie par l'affichage


@dataclass(frozen=True)
class ParamResultats:
    """`trajectories.cones.results` : réponse d'un cône, rattachée par son id ; sans réponse dans `fenetre`, rien trouvé."""

    regle: str
    id: str  # champ de l'id dans la ligne de réponse
    valeur: str  # champ du résultat
    fenetre: datetime.timedelta  # au-delà : réponse tardive (encore rattachée tant que le cône est affiché)
    valeurs: Tuple[TypeCone, ...]  # libellé et couleur de chaque valeur connue
    aucun: TypeCone  # libellé et couleur de « pas de réponse »


@dataclass(frozen=True)
class ParamCones:
    """`trajectories.cones` : secteurs partant de l'origine, bornés en azimut et en élévation (degrés)."""

    regle: str
    type: Optional[str]  # champ du type de cône ; None : un seul type
    azimut_debut: str
    azimut_fin: str
    elevation_debut: str
    elevation_fin: str
    portee: float  # dans l'unité des positions
    affichage: datetime.timedelta  # durée d'affichage d'un cône (temps du log)
    types: Tuple[TypeCone, ...]
    id: Optional[str] = None  # champ de l'id du cône (rattache les réponses)
    resultats: Optional[ParamResultats] = None


@dataclass(frozen=True)
class ParamTrajectoires:
    unite: str  # unité des coordonnées et de la portée : « m » ou « km »
    max_points: int
    max_entites: int
    max_cones: int
    positions: ParamPositions
    cones: Optional[ParamCones]


@dataclass(frozen=True)
class Profil:
    source: str
    version: int
    name: str
    start_line: "re.Pattern"
    groupes: Tuple[str, ...]  # groupes nommés de start_line, dans l'ordre
    types_debut: Mapping[str, TypeChamp]  # un type par groupe (str par défaut) ; lecture seule
    encoding: str  # nom normalisé par codecs
    encodage_lecture: str  # "utf-8-sig" si encoding vaut utf-8 (BOM retiré)
    timestamp_field: Optional[str]
    level_field: Optional[str]
    levels: Optional[FrozenSet[str]]
    unmatched: str
    unmatched_limit: int
    max_entry_lines: int
    rules: Tuple[Regle, ...]
    regles_entree: Tuple[RegleEntree, ...]
    fenetres: Tuple[RegleFenetre, ...]
    sequences: Tuple[RegleSequence, ...]
    champs: Mapping[str, ChampConnu]  # registre final ; lecture seule
    besoin_raw: bool  # `_raw` est lu : le parser doit le construire
    search_fields: Tuple[str, ...] = ()  # champs affichés par défaut par `search` (clé `search.fields`)
    stats: Mapping[str, Any] = MappingProxyType({})  # préréglage de `stats` : seulement les clés présentes, validées
    max_line_length: int = MAX_LIGNE_DEFAUT  # une ligne plus longue est coupée (le reste est lu mais ignoré)
    max_entry_length: int = MAX_ENTREE_DEFAUT  # au-delà, les lignes de suite d'une entrée ne sont plus gardées
    max_key_length: int = MAX_CLE_DEFAUT  # valeurs texte de group_by / correlate : coupées à cette longueur
    avertissements: Tuple["ErreurValidation", ...] = ()  # regex à risque de lenteur extrême : le profil reste valide
    preanalyse: Optional["ParamPreanalyse"] = None  # section `preanalyse` (None : le profil ne définit aucun contrôle)
    trajectoires: Optional["ParamTrajectoires"] = None  # section `trajectories` (None : absente)


@dataclass(frozen=True)
class ParamStats:
    """Paramètres de `stats` résolus : options de la ligne de commande > clé `stats` du profil > défauts."""

    count_by: Tuple[str, ...]
    summary: Tuple[str, ...]
    by: Optional[datetime.timedelta]  # None : pas de série
    top: int
    max_keys: int
    max_buckets: int


@dataclass(frozen=True)
class Selection:
    """Critère de recherche validé contre un profil : ET entre `match` et `regles` (OU entre règles)."""

    match: Optional[Noeud]  # None : pas de critère de matcher
    regles: Tuple[RegleEntree, ...]  # vide : pas de critère de règle
    champs: Tuple[str, ...]  # champs affichés ; vide : première ligne de l'entrée
    besoin_raw: bool  # le matcher lit `_raw` : le parser doit le construire
    avertissements: Tuple["ErreurValidation", ...] = ()  # regex à risque de lenteur extrême


@dataclass(frozen=True)
class SpecAction:
    """Grammaire d'une action ; son exécution est dans `actions.py` (qui importe ce module)."""

    nom: str
    cles: FrozenSet[str]  # clés de règle propres à l'action
    validateur: str = ""  # méthode de `_Validateur` qui valide ces clés et rend les champs extraits


ACTIONS = {"extract": SpecAction("extract", frozenset({"fields"}), "extract")}  # type: Dict[str, SpecAction]


def _cles_actions() -> Tuple[str, ...]:
    """Clés de règle propres aux actions du registre (ex. « fields » pour extract)."""
    return tuple(sorted(set().union(*[spec.cles for spec in ACTIONS.values()])))

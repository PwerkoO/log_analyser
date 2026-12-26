"""Chargement et validation du profil JSON (grammaire : docs/grammaire.md).

`charger_profil` lit un profil, le valide entièrement et rend un `Profil` immuable
dont les regex sont déjà compilées. Au moindre défaut, il lève une seule
`ErreurConfig` qui porte toutes les erreurs (50 au plus), chacune avec son chemin
dans le JSON (`rules[2].match.all[0].regex`). Ce module n'appelle jamais
`sys.exit` : l'appelant affiche `ErreurConfig.lignes()` et sort avec le code 2.

Une erreur déjà signalée ne déclenche pas celles qui en dépendent (cascades) :
`start_line` invalide rend les champs inconnus, donc on ne vérifie plus qui les
utilise ; un champ au type invalide devient « indéterminé », etc.
"""

import codecs
import datetime
import difflib
import hashlib
import json
import math
import os
import re
import stat
import warnings
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple, Union

from analyseur_logs.regex_lentes import risque_redos
from analyseur_logs.valeurs import UNITES_CHAMP, lire_duree, valider_format_date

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


# ------------------------------------------------------------------ lecture


def charger_profil(chemin: str) -> Profil:
    """Lit, valide et rend le profil du fichier `chemin` ; lève `ErreurConfig`."""
    return charger_profil_texte(lire_texte_profil(chemin), chemin)


@dataclass(frozen=True)
class ProfilLu:
    texte: str  # UTF-8, BOM retiré
    sha256: str  # empreinte des octets exacts du fichier (BOM compris) : celle de `sha256sum profil.json`


def lire_texte_profil(chemin: str) -> str:
    """Texte du fichier de profil (UTF-8, BOM retiré) ; lève `ErreurConfig` s'il est illisible.

    Séparé de `charger_profil` pour transmettre le **texte** aux processus d'une analyse
    parallèle : chacun le valide lui-même (un `Profil` n'est pas sérialisable) et tous
    voient le même profil même si le fichier change entre-temps.
    """
    return lire_profil(chemin).texte


def lire_profil(chemin: str) -> ProfilLu:
    """Texte et empreinte SHA-256 du fichier de profil, lus en une seule fois ; mêmes erreurs que `lire_texte_profil`."""
    try:
        etat = os.stat(chemin)
    except FileNotFoundError:
        raise _erreur_fichier(
            chemin,
            "profil JSON introuvable : le premier argument de la commande doit être le "
            "fichier de profil (exemple : profiles/exemple.json), suivi des fichiers de log",
        )
    except OSError as e:
        raise _erreur_fichier(chemin, "lecture impossible : %s" % (e.strerror or e))
    if stat.S_ISDIR(etat.st_mode):
        raise _erreur_fichier(chemin, "c'est un dossier, pas un fichier de profil JSON")
    if not stat.S_ISREG(etat.st_mode):
        raise _erreur_fichier(chemin, "ce n'est pas un fichier ordinaire")
    if etat.st_size > TAILLE_MAX_PROFIL:
        raise _erreur_fichier(chemin, "profil trop gros (%d octets, maximum %d)" % (etat.st_size, TAILLE_MAX_PROFIL))
    try:
        with open(chemin, "rb") as f:
            octets = f.read()
        texte = octets.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _erreur_fichier(chemin, "le profil n'est pas de l'UTF-8")
    except OSError as e:
        raise _erreur_fichier(chemin, "lecture impossible : %s" % (e.strerror or e))
    return ProfilLu(texte, hashlib.sha256(octets).hexdigest())


def charger_profil_texte(texte: str, source: str = "<texte>") -> Profil:
    """Comme `charger_profil` sur un texte déjà lu (retire un BOM de tête)."""
    if texte.startswith("\ufeff"):
        texte = texte[1:]
    if not texte.strip():
        raise _erreur_fichier(source, "profil vide")
    try:
        texte.encode("utf-8")
    except UnicodeEncodeError as e:  # texte reçu de l'interface (un fichier est décodé strictement)
        ligne, colonne = texte.count("\n", 0, e.start) + 1, e.start - texte.rfind("\n", 0, e.start)
        raise _erreur_fichier(
            source, "caractère Unicode invalide (demi-caractère isolé), ligne %d, colonne %d" % (ligne, colonne)
        )
    try:
        donnees = json.loads(texte, object_pairs_hook=_sans_doublon, parse_constant=_refuser_constante)
    except json.JSONDecodeError as e:
        indice = ""
        if not texte.lstrip().startswith("{"):  # souvent : un log (ou autre chose) donné à la place du profil
            indice = (
                " ; ce fichier ne ressemble pas à un profil JSON : le premier argument de la commande doit être "
                "le profil (exemple : profiles/exemple.json), les fichiers de log viennent ensuite"
            )
        raise _erreur_fichier(
            source, "JSON mal formé, ligne %d, colonne %d : %s%s" % (e.lineno, e.colno, e.msg, indice)
        )
    except ValueError as e:  # ex. entier de plusieurs milliers de chiffres
        raise _erreur_fichier(source, "JSON inutilisable : %s" % e)
    except _CleDouble as e:
        raise _erreur_fichier(source, "clé en double « %s »" % e)
    except _ConstanteRefusee as e:
        raise _erreur_fichier(source, "valeur JSON non standard « %s »" % e)
    except RecursionError:
        raise _erreur_fichier(source, "imbrication trop profonde")
    return valider_profil(donnees, source)


def valider_profil(donnees: Any, source: str = "<objet>") -> Profil:
    """Valide un profil déjà décodé et rend le `Profil` ; lève `ErreurConfig`."""
    if not isinstance(donnees, dict):
        raise _erreur_fichier(source, "la racine doit être un objet JSON")
    validateur = _Validateur(source)
    profil = None
    try:
        profil = validateur.profil(donnees)
    except _Arret:
        pass
    if validateur.erreurs or profil is None:
        raise ErreurConfig(source, validateur.erreurs, validateur.tronque)
    return profil


def champs_par_defaut(profil: Profil, regles: Sequence[RegleEntree]) -> Tuple[str, ...]:
    """Colonnes d'une recherche sans `fields` : avec des règles choisies, les champs qu'elles extraient
    (dans l'ordre, sans doublon) puis la première ligne de l'entrée ; sans règle, `profil.search_fields`.
    `search.fields` n'est pas repris quand des règles sont choisies : il peut nommer les champs d'une
    autre règle, vides sur ces entrées."""
    if not regles:
        return profil.search_fields
    champs = []  # type: List[str]
    for r in regles:
        champs.extend(c.nom for c in r.extraits if c.nom not in champs)
    return tuple(champs) + ("_line",)


def valider_selection(profil: Profil, donnees: Any, origine: str = "<recherche>") -> Selection:
    """Valide un critère de recherche (CLI ou interface) contre `profil` ; lève `ErreurConfig`.

    `donnees` : objet avec les clés facultatives `match` (nœud de matcher, même grammaire que
    `rules[].match`), `rules` (noms de règles d'entrée, en OU) et `fields` (champs affichés ; à
    défaut ceux de `profil.search_fields`). Les chemins d'erreur sont ceux de `donnees`.
    """
    if not isinstance(donnees, dict):
        raise _erreur_fichier(origine, "la sélection doit être un objet")
    validateur = _Validateur(origine)
    validateur.champs = dict(profil.champs)  # tout est visible : la recherche suit toutes les règles
    validateur.groupes_connus = True
    selection = None
    try:
        selection = validateur.selection(profil, donnees)
    except _Arret:
        pass
    if validateur.erreurs or selection is None:
        raise ErreurConfig(origine, validateur.erreurs, validateur.tronque)
    return selection


def valider_stats(profil: Profil, donnees: Any, origine: str = "<stats>") -> ParamStats:
    """Résout les paramètres de `stats` : `donnees` (ligne de commande ou interface : clés de
    `CLES_STATS`, toutes facultatives) l'emportent sur la clé `stats` du profil, puis les défauts.
    `by` vaut `None` pour supprimer la série, la valeur par défaut est 1 h s'il y a un horodatage.
    Lève `ErreurConfig`, chemins de `donnees`."""
    if not isinstance(donnees, dict):
        raise _erreur_fichier(origine, "les paramètres doivent former un objet")
    validateur = _Validateur(origine)
    validateur.champs = dict(profil.champs)
    validateur.groupes_connus = True
    validateur.timestamp_field = profil.timestamp_field
    valeurs = {}  # type: Dict[str, Any]
    try:
        valeurs = validateur.parametres_stats(donnees, "")
    except _Arret:
        pass
    top = valeurs.get("top", profil.stats.get("top", 10))
    max_keys = valeurs.get("max_keys", profil.stats.get("max_keys", 10000))
    if max_keys < top and not validateur.erreurs:
        validateur.err("max_keys", "doit être supérieur ou égal à top (%d)" % top)
    if validateur.erreurs:
        raise ErreurConfig(origine, validateur.erreurs, validateur.tronque)
    fusion = dict(profil.stats)
    fusion.update(valeurs)
    by = fusion["by"] if "by" in fusion else (PAS_PAR_DEFAUT if profil.timestamp_field is not None else None)
    return ParamStats(
        fusion.get("count_by", ()), fusion.get("summary", ()), by, top, max_keys, fusion.get("max_buckets", 100000)
    )


def _erreur_fichier(source: str, message: str) -> ErreurConfig:
    return ErreurConfig(source, [ErreurValidation("(fichier)", message)])


def _sans_doublon(paires: List[Tuple[str, Any]]) -> Dict[str, Any]:
    vues = set()  # type: set
    for cle, _ in paires:
        if cle in vues:
            raise _CleDouble(cle)
        vues.add(cle)
    return dict(paires)


def _refuser_constante(nom: str) -> Any:
    raise _ConstanteRefusee(nom)


# ------------------------------------------------------------------ outils


def _espaces(n: int) -> str:
    return "{:,}".format(n).replace(",", " ")


def _taille_estimee(entrees: int) -> str:
    octets = entrees * OCTETS_PAR_ENTREE_FENETRE
    return "%.1f Go" % (octets / 2**30) if octets >= 2**30 else "%d Mo" % max(1, octets // 2**20)


def _cle(chemin: str, nom: str) -> str:
    nom = str(nom)
    if _IDENTIFIANT.match(nom):
        return nom if not chemin else chemin + "." + nom
    return chemin + "[" + json.dumps(nom) + "]"


def _montrer(valeur: Any) -> str:
    """Valeur fautive en JSON pour un message, tronquée (le profil peut en contenir de gros blocs)."""
    texte = json.dumps(valeur, ensure_ascii=False)
    return texte if len(texte) <= 60 else texte[:57] + "..."


def mot_proche(mot: Any, candidats: Any) -> Optional[str]:
    """Candidat le plus proche d'une faute de frappe (`difflib`), sinon None. Seule règle de proximité de l'outil :
    profil, options de la CLI, règles et contrôles demandés."""
    if not isinstance(mot, str):
        return None
    proches = difflib.get_close_matches(mot, list(candidats), n=1, cutoff=0.6)
    return proches[0] if proches else None


def suggestion_proche(valeur: Any, admises: Any) -> str:
    """« (vouliez-vous dire « x » ?) », à ajouter à un message d'erreur ; rien si aucun candidat n'est proche."""
    proche = mot_proche(valeur, admises)
    return " (vouliez-vous dire « %s » ?)" % proche if proche is not None else ""


def _est_entier(valeur: Any) -> bool:
    return isinstance(valeur, int) and not isinstance(valeur, bool)


def _est_nombre(valeur: Any) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and math.isfinite(valeur)


def _construction_posterieure(motif: str) -> Optional[str]:
    """Repère un échappement inconnu de Python 3.12 (la cible) mais accepté par une version plus récente (`\\z` en 3.14)."""
    i, n = 0, len(motif)
    while i < n:
        if motif[i] == "\\":
            suivant = motif[i + 1 : i + 2]
            if suivant.isascii() and suivant.isalpha() and suivant not in _ECHAPPEMENTS_312:
                return (
                    "échappement « \\%s » inconnu de Python 3.12 (accepté seulement par des versions plus récentes)"
                    % suivant
                )
            i += 2
            continue
        i += 1
    return None


def _compiler(motif: str, flags: int = 0) -> Tuple[Optional["re.Pattern"], Optional[str]]:
    """(regex compilée, None) ou (None, message). Les avertissements `re` sont des erreurs."""
    message = _construction_posterieure(motif)
    if message:
        return None, message
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        warnings.simplefilter("error", FutureWarning)
        try:
            return re.compile(motif, flags), None
        except re.error as e:
            return None, "%s (position %s)" % (e.msg, e.pos)
        except (DeprecationWarning, FutureWarning, RecursionError, OverflowError) as e:
            return None, str(e) or e.__class__.__name__


# -------------------------------------------------------------- validation


class _Validateur:
    def __init__(self, source: str) -> None:
        self.source = source
        self.erreurs = []  # type: List[ErreurValidation]
        self.avertissements = []  # type: List[ErreurValidation]   # heuristique ReDoS : jamais bloquant
        self.tronque = False
        self.champs = {nom: ChampConnu(nom, TypeChamp(type_), "pseudo") for nom, type_ in PSEUDO_CHAMPS.items()}  # type: Dict[str, ChampConnu]
        self.groupes_connus = False  # start_line valide : l'ensemble des champs est fiable
        self.date_format = None  # type: Optional[str]
        self.date_format_ok = True
        self.horodatage_en_erreur = False
        self.niveau_en_erreur = False
        self.regle_courante = -1
        self.besoin_raw = False
        self.definis_plus_loin = {}  # type: Dict[str, int]
        self.extraits_vus = {}  # type: Dict[str, Tuple[str, int]]
        self.timestamp_field = None  # type: Optional[str]

    def err(self, chemin: str, message: str) -> None:
        if len(self.erreurs) >= PLAFOND_ERREURS:
            self.tronque = True
            raise _Arret()
        self.erreurs.append(ErreurValidation(chemin, message))

    def avertir_regex(self, chemin: str, motif: str, flags: int = 0) -> None:
        message = risque_redos(motif, flags)
        if message:
            self.avertissements.append(ErreurValidation(chemin, message))

    # -- racine

    def profil(self, d: Dict[str, Any]) -> Optional[Profil]:
        for cle in d:
            if cle not in CLES_RACINE:
                self.err(_cle("", cle), "clé inconnue" + suggestion_proche(cle, CLES_RACINE))
        version = self.version(d)
        name = self.texte_non_vide(d, "name", "")
        encoding, encodage_lecture = self.encoding(d)
        start_line, groupes = self.start_line(d)
        self.date_format_racine(d)
        types_debut = self.fields(d, groupes)
        timestamp_field = self.champ_special(d, "timestamp_field", "date", types_debut, exige_date=True)
        level_field = self.champ_special(d, "level_field", "level", types_debut, exige_date=False)
        levels = self.levels(d, level_field, types_debut)
        unmatched = self.unmatched(d)
        unmatched_limit = self.entier(d, "unmatched_limit", "", 1000, 1)
        max_entry_lines = self.entier(d, "max_entry_lines", "", 1000, 1)
        max_line_length = self.entier(d, "max_line_length", "", MAX_LIGNE_DEFAUT, 1)
        max_entry_length = self.entier(d, "max_entry_length", "", MAX_ENTREE_DEFAUT, 1)
        max_key_length = self.entier(d, "max_key_length", "", MAX_CLE_DEFAUT, 1)
        if (
            max_line_length is not None
            and max_entry_length is not None
            and max_entry_length < max_line_length
            and "max_entry_length" in d
        ):
            self.err("max_entry_length", "doit être supérieur ou égal à max_line_length (%d)" % max_line_length)
        regles = self.regles(d, timestamp_field)
        search_fields = self.search(d)
        self.timestamp_field = timestamp_field
        stats = self.stats_racine(d)
        preanalyse = self.preanalyse(d, regles, timestamp_field)
        trajectoires = self.trajectoires(d, regles, timestamp_field)
        if self.erreurs or regles is None or start_line is None:
            return None
        return Profil(
            source=self.source,
            version=version or VERSION_GRAMMAIRE,
            name=name or "",
            start_line=start_line,
            groupes=groupes,
            types_debut=MappingProxyType(types_debut),
            encoding=encoding or "utf-8",
            encodage_lecture=encodage_lecture or "utf-8-sig",
            timestamp_field=timestamp_field,
            level_field=level_field,
            levels=levels,
            unmatched=unmatched or "liste",
            unmatched_limit=unmatched_limit or 1000,
            max_entry_lines=max_entry_lines or 1000,
            rules=regles,
            regles_entree=tuple(r for r in regles if isinstance(r, RegleEntree)),
            fenetres=tuple(r for r in regles if isinstance(r, RegleFenetre)),
            sequences=tuple(r for r in regles if isinstance(r, RegleSequence)),
            champs=MappingProxyType(self.champs),
            besoin_raw=self.besoin_raw,
            search_fields=search_fields,
            stats=MappingProxyType(stats),
            max_line_length=max_line_length or MAX_LIGNE_DEFAUT,
            max_key_length=max_key_length or MAX_CLE_DEFAUT,
            max_entry_length=max(max_entry_length or MAX_ENTREE_DEFAUT, max_line_length or MAX_LIGNE_DEFAUT),
            avertissements=tuple(self.avertissements),
            preanalyse=preanalyse,
            trajectoires=trajectoires,
        )

    def version(self, d: Dict[str, Any]) -> Optional[int]:
        v = d.get("version", _MANQUANT)
        if v is _MANQUANT:
            self.err("version", "obligatoire (valeur attendue : %d)" % VERSION_GRAMMAIRE)
        elif not _est_entier(v) or v != VERSION_GRAMMAIRE:
            self.err("version", "valeur attendue : %d (trouvé %s)" % (VERSION_GRAMMAIRE, _montrer(v)))
        else:
            return v
        return None

    def texte_non_vide(self, d: Dict[str, Any], cle: str, parent: str) -> Optional[str]:
        chemin = _cle(parent, cle)
        v = d.get(cle, _MANQUANT)
        if v is _MANQUANT:
            self.err(chemin, "obligatoire")
        elif not isinstance(v, str) or not v.strip():
            self.err(chemin, "texte non vide attendu")
        else:
            return v
        return None

    def entier(
        self, d: Dict[str, Any], cle: str, parent: str, defaut: Optional[int], minimum: int, obligatoire: bool = False
    ) -> Optional[int]:
        chemin = _cle(parent, cle)
        if cle not in d:
            if obligatoire:
                self.err(chemin, "obligatoire")
                return None
            return defaut
        v = d[cle]
        if not _est_entier(v) or v < minimum:
            self.err(chemin, "entier supérieur ou égal à %d attendu" % minimum)
            return None
        return v

    def encoding(self, d: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        v = d.get("encoding", "utf-8")
        if not isinstance(v, str):
            self.err("encoding", "texte attendu (ex. « utf-8 », « cp1252 »)")
            return None, None
        try:
            nom = codecs.lookup(v).name
            b"a".decode(nom)  # LookupError si ce n'est pas un encodage de texte (rot13, base64…)
        except LookupError:
            self.err("encoding", "encodage inconnu ou qui n'est pas un encodage de texte « %s »" % v)
            return None, None
        except ValueError:
            pass  # octet isolé non décodable (ex. utf-16) : l'encodage existe bien
        return nom, ("utf-8-sig" if nom == "utf-8" else nom)

    def start_line(self, d: Dict[str, Any]) -> Tuple[Optional["re.Pattern"], Tuple[str, ...]]:
        v = d.get("start_line", _MANQUANT)
        if v is _MANQUANT:
            self.err("start_line", "obligatoire")
            return None, ()
        if not isinstance(v, str):
            self.err("start_line", "texte (regex) attendu")
            return None, ()
        motif, message = _compiler(v)
        if motif is None:
            self.err("start_line", "regex invalide : %s" % message)
            return None, ()
        self.avertir_regex("start_line", v)
        groupes = tuple(sorted(motif.groupindex, key=lambda nom: motif.groupindex[nom]))
        if not groupes:
            self.err("start_line", "au moins un groupe nommé « (?P<nom>…) » est nécessaire")
            return None, ()
        reserves = [g for g in groupes if g.startswith("_")]
        for g in reserves:
            self.err("start_line", "groupe « %s » : le préfixe « _ » est réservé aux pseudo-champs" % g)
        if reserves:
            return None, ()
        self.groupes_connus = True
        return motif, groupes

    def date_format_racine(self, d: Dict[str, Any]) -> None:
        if "date_format" not in d:
            return
        v = d["date_format"]
        if not isinstance(v, str):
            self.err("date_format", "texte (format strptime) attendu")
            self.date_format_ok = False
            return
        message = valider_format_date(v)
        if message:
            self.err("date_format", message)
            self.date_format_ok = False
        else:
            self.date_format = v

    def fields(self, d: Dict[str, Any], groupes: Tuple[str, ...]) -> Dict[str, TypeChamp]:
        types = {g: TypeChamp("str") for g in groupes}  # type: Dict[str, TypeChamp]
        if "fields" in d:
            fields = d["fields"]
            if not isinstance(fields, dict):
                self.err("fields", "objet attendu (nom de groupe -> définition de type)")
            else:
                for nom, definition in fields.items():
                    chemin = _cle("fields", nom)
                    if self.groupes_connus and nom not in groupes:
                        self.err(
                            chemin,
                            "« %s » n'est pas un groupe nommé de start_line%s" % (nom, suggestion_proche(nom, groupes)),
                        )
                        continue
                    type_ = self.definition_type(chemin, definition, CLES_CHAMP_DEBUT)
                    if self.groupes_connus:
                        types[nom] = type_
        for g in groupes:
            self.champs[g] = ChampConnu(g, types[g], "start_line")
        return types

    def definition_type(self, chemin: str, definition: Any, admises: Tuple[str, ...]) -> TypeChamp:
        """Valide `{"type": …, options}` ; rend un type INCONNU si la définition est fautive."""
        if not isinstance(definition, dict):
            self.err(chemin, 'objet attendu (ex. {"type": "int"})')
            return TypeChamp(INCONNU)
        avant = len(self.erreurs)
        for cle in definition:
            if cle not in admises:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, admises))
        nom = None  # type: Optional[str]
        t = definition.get("type", _MANQUANT)
        if t is _MANQUANT:
            self.err(_cle(chemin, "type"), "obligatoire (%s)" % ", ".join(TYPES))
        elif not isinstance(t, str) or t not in TYPES:
            self.err(_cle(chemin, "type"), "type inconnu %s%s" % (_montrer(t), suggestion_proche(t, TYPES)))
        else:
            nom = t
        format_ = unit = None  # type: Optional[str]
        decimal = "."
        if "format" in definition:
            c = _cle(chemin, "format")
            v = definition["format"]
            if nom is not None and nom != "date":
                self.err(c, "option réservée au type date")
            elif not isinstance(v, str):
                self.err(c, "texte (format strptime) attendu")
            else:
                message = valider_format_date(v)
                if message:
                    self.err(c, message)
                else:
                    format_ = v
        if "unit" in definition:
            c = _cle(chemin, "unit")
            v = definition["unit"]
            if nom is not None and nom != "duration":
                self.err(c, "option réservée au type duration")
            elif not isinstance(v, str) or v not in UNITES_CHAMP:
                self.err(
                    c,
                    "unité inconnue %s (attendu : %s)%s"
                    % (_montrer(v), ", ".join(UNITES_CHAMP), suggestion_proche(v, UNITES_CHAMP)),
                )
            else:
                unit = v
        if "decimal" in definition:
            c = _cle(chemin, "decimal")
            v = definition["decimal"]
            if nom is not None and nom != "float":
                self.err(c, "option réservée au type float")
            elif v not in (".", ","):
                self.err(c, "séparateur décimal attendu : « . » ou « , »")
            else:
                decimal = v
        exposant = False
        if "exponent" in definition:
            c = _cle(chemin, "exponent")
            v = definition["exponent"]
            if nom is not None and nom != "float":
                self.err(c, "option réservée au type float")
            elif not isinstance(v, bool):
                self.err(c, "vrai ou faux attendu")
            else:
                exposant = v
        if nom == "date" and "format" not in definition and self.date_format_ok:
            if self.date_format is None:
                self.err(chemin, "type date : « format » ou « date_format » (racine) obligatoire")
            else:
                format_ = self.date_format
        if nom == "duration" and unit is None and "unit" not in definition:
            unit = "s"
        if nom is None or len(self.erreurs) > avant:
            return TypeChamp(INCONNU)
        return TypeChamp(nom, format_, unit, decimal, exposant)

    def champ_special(
        self, d: Dict[str, Any], cle: str, defaut: str, types: Dict[str, TypeChamp], exige_date: bool
    ) -> Optional[str]:
        """`timestamp_field` ou `level_field` : un groupe de start_line (de type date pour le premier)."""
        if cle not in d:
            if self.groupes_connus and defaut in types and (not exige_date or types[defaut].nom == "date"):
                return defaut
            return None
        v = d[cle]
        if not isinstance(v, str):
            self.err(cle, "nom de champ (texte) attendu")
        elif not self.groupes_connus:
            pass  # start_line invalide : on ne peut pas vérifier
        elif v not in types:
            self.err(cle, "« %s » n'est pas un groupe nommé de start_line%s" % (v, suggestion_proche(v, types)))
        elif exige_date and types[v].nom == INCONNU:
            pass  # sa définition est déjà signalée
        elif exige_date and types[v].nom != "date":
            self.err(cle, "le champ « %s » doit être de type date (type actuel : %s)" % (v, types[v].nom))
        else:
            return v
        if cle == "timestamp_field":
            self.horodatage_en_erreur = True
        else:
            self.niveau_en_erreur = True
        return None

    def levels(
        self, d: Dict[str, Any], level_field: Optional[str], types: Dict[str, TypeChamp]
    ) -> Optional[FrozenSet[str]]:
        if "levels" not in d:
            return None
        v = d["levels"]
        if not isinstance(v, list) or not v:
            self.err("levels", "liste de textes non vide attendue")
            return None
        avant = len(self.erreurs)
        for k, niveau in enumerate(v):
            if not isinstance(niveau, str):
                self.err("levels[%d]" % k, "texte attendu")
        if len(self.erreurs) == avant and len(set(v)) != len(v):
            self.err("levels", "doublons interdits")
        if len(self.erreurs) > avant:
            return None
        if level_field is None:
            if not self.niveau_en_erreur and self.groupes_connus:
                self.err("levels", "« levels » exige un level_field (groupe « level » ou clé level_field)")
            return None
        if types[level_field].nom not in ("str", INCONNU):
            self.err("levels", "le champ « %s » doit être de type str" % level_field)
            return None
        return frozenset(v)

    def unmatched(self, d: Dict[str, Any]) -> Optional[str]:
        v = d.get("unmatched", "liste")
        if not isinstance(v, str) or v not in MODES_UNMATCHED:
            self.err(
                "unmatched",
                "valeur attendue : %s%s" % (", ".join(MODES_UNMATCHED), suggestion_proche(v, MODES_UNMATCHED)),
            )
            return None
        return v

    # -- recherche

    def search(self, d: Dict[str, Any]) -> Tuple[str, ...]:
        """Clé facultative `search` : préréglage des champs affichés par `search`."""
        if "search" not in d:
            return ()
        v = d["search"]
        if not isinstance(v, dict):
            self.err("search", "objet attendu")
            return ()
        for cle in v:
            if cle not in CLES_SEARCH:
                self.err(_cle("search", cle), "clé inconnue" + suggestion_proche(cle, CLES_SEARCH))
        if "fields" not in v:
            return ()
        return self.champs_affiches(v["fields"], "search.fields") or ()

    def stats_racine(self, d: Dict[str, Any]) -> Dict[str, Any]:
        """Clé facultative `stats` : préréglage de la sous-commande `stats`."""
        if "stats" not in d:
            return {}
        v = d["stats"]
        if not isinstance(v, dict):
            self.err("stats", "objet attendu")
            return {}
        valeurs = self.parametres_stats(v, "stats")
        top, max_keys = valeurs.get("top", 10), valeurs.get("max_keys", 10000)
        if ("max_keys" in valeurs or "top" in valeurs) and max_keys < top:
            self.err("stats.max_keys", "doit être supérieur ou égal à top (%d)" % top)
        return valeurs

    def parametres_stats(self, v: Dict[str, Any], chemin: str) -> Dict[str, Any]:
        """Valide les clés présentes de `v` (profil ou ligne de commande) ; rend les valeurs normalisées."""
        valeurs = {}  # type: Dict[str, Any]
        for cle in v:
            if cle not in CLES_STATS:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, CLES_STATS))
        for cle, types, ailleurs in (("count_by", TYPES_COUNT_BY, "summary"), ("summary", TYPES_SUMMARY, "count_by")):
            if cle in v:
                liste = self.champs_stats(v[cle], _cle(chemin, cle), types, ailleurs)
                if liste is not None:
                    valeurs[cle] = liste
        if "by" in v:
            cb = _cle(chemin, "by")
            if v["by"] is None:
                valeurs["by"] = None
            elif self.timestamp_field is None and self.groupes_connus and not self.horodatage_en_erreur:
                self.err(cb, "le profil n'a pas d'horodatage (timestamp_field)")
            else:
                pas = self.duree(v, "by", chemin)
                if pas is not None and pas > datetime.timedelta(days=366):
                    self.err(cb, "pas trop grand (366 jours au plus)")
                elif pas is not None:
                    valeurs["by"] = pas
        top = self.entier(v, "top", chemin, None, 1)
        if top is not None:
            valeurs["top"] = top
        max_keys = self.entier(v, "max_keys", chemin, None, 1)
        if max_keys is not None:
            valeurs["max_keys"] = max_keys
        max_buckets = self.entier(v, "max_buckets", chemin, None, 1)
        if max_buckets is not None:
            valeurs["max_buckets"] = max_buckets
        return valeurs

    def champs_stats(self, v: Any, chemin: str, types: Tuple[str, ...], ailleurs: str) -> Optional[Tuple[str, ...]]:
        """Liste de champs connus, sans doublon, d'un type admis (pseudo-champs refusés)."""
        if not isinstance(v, list):
            self.err(chemin, "liste de noms de champs attendue")
            return None
        avant = len(self.erreurs)
        vus = set()  # type: set
        for k, nom in enumerate(v):
            ck = "%s[%d]" % (chemin, k)
            if not isinstance(nom, str):
                self.err(ck, "nom de champ (texte) attendu")
                continue
            if nom in vus:
                self.err(ck, "« %s » est déjà dans la liste" % nom)
            vus.add(nom)
            if nom.startswith("_"):
                self.err(ck, "pseudo-champ « %s » interdit ici" % nom)
                continue
            champ = self.verifier_champ(ck, nom) if (self.groupes_connus or nom in self.champs) else None
            if champ is None or champ.type.nom == INCONNU:
                continue
            if champ.type.nom not in types:
                conseil = ""
                if champ.type.nom == "date":
                    conseil = " (la série par pas de temps se règle avec « by »)"
                elif champ.type.nom in TYPES_SUMMARY and types == TYPES_COUNT_BY:
                    conseil = " (le mettre dans « %s »)" % ailleurs
                elif champ.type.nom in TYPES_COUNT_BY and types == TYPES_SUMMARY:
                    conseil = " (le mettre dans « %s »)" % ailleurs
                self.err(
                    ck,
                    "champ « %s » de type %s : types admis ici : %s%s"
                    % (nom, champ.type.nom, ", ".join(types), conseil),
                )
        return tuple(v) if len(self.erreurs) == avant else None

    def champs_affiches(self, v: Any, chemin: str) -> Optional[Tuple[str, ...]]:
        """Liste de champs connus à afficher : sans doublon, `_raw` refusé (texte sur plusieurs lignes)."""
        if not isinstance(v, list):
            self.err(chemin, "liste de noms de champs attendue")
            return None
        avant = len(self.erreurs)
        vus = set()  # type: set
        for k, nom in enumerate(v):
            ck = "%s[%d]" % (chemin, k)
            if not isinstance(nom, str):
                self.err(ck, "nom de champ (texte) attendu")
            elif nom == "_raw":
                self.err(ck, "« _raw » n'est pas affichable (entrée sur plusieurs lignes) : utiliser « _line »")
            elif nom in vus:
                self.err(ck, "« %s » est déjà dans la liste" % nom)
            elif self.groupes_connus or nom in self.champs:
                self.verifier_champ(ck, nom)
            vus.add(nom)
        return tuple(v) if len(self.erreurs) == avant else None

    def selection(self, profil: Profil, d: Dict[str, Any]) -> Optional[Selection]:
        for cle in d:
            if cle not in CLES_SELECTION:
                self.err(_cle("", cle), "clé inconnue" + suggestion_proche(cle, CLES_SELECTION))
        match = self.noeud(d["match"], "match", 0) if d.get("match") is not None else None
        regles = self.regles_choisies(profil, d.get("rules"))
        champs = (
            self.champs_affiches(d["fields"], "fields")
            if d.get("fields") is not None
            else champs_par_defaut(profil, regles or ())
        )
        if self.erreurs or champs is None or regles is None:
            return None
        return Selection(match, regles, champs, self.besoin_raw, tuple(self.avertissements))

    def regles_choisies(self, profil: Profil, v: Any) -> Optional[Tuple[RegleEntree, ...]]:
        if v is None:
            return ()
        if not isinstance(v, list):
            self.err("rules", "liste de noms de règles attendue")
            return None
        par_nom = {r.name: r for r in profil.rules}
        avant = len(self.erreurs)
        choisies = []  # type: List[RegleEntree]
        for k, nom in enumerate(v):
            ck = "rules[%d]" % k
            regle = par_nom.get(nom) if isinstance(nom, str) else None
            if not isinstance(nom, str):
                self.err(ck, "nom de règle (texte) attendu")
            elif regle is None:
                self.err(ck, "règle inconnue « %s »%s" % (nom, suggestion_proche(nom, par_nom)))
            elif not isinstance(regle, RegleEntree):
                self.err(
                    ck,
                    "« %s » est une règle « %s » : seules les règles d'entrée (kind « entry ») "
                    "peuvent servir de critère" % (nom, regle.kind),
                )
            elif regle not in choisies:
                choisies.append(regle)
        return tuple(choisies) if len(self.erreurs) == avant else None

    # -- règles

    def regles(self, d: Dict[str, Any], timestamp_field: Optional[str]) -> Optional[Tuple[Regle, ...]]:
        liste = d.get("rules", _MANQUANT)
        if liste is _MANQUANT:
            self.err("rules", "obligatoire (liste, éventuellement vide)")
            return None
        if not isinstance(liste, list):
            self.err("rules", "liste attendue")
            return None
        for i, r in enumerate(liste):  # pré-passe : champs définis plus loin
            if isinstance(r, dict) and r.get("kind", "entry") == "entry" and isinstance(r.get("fields"), dict):
                for nom in r["fields"]:
                    self.definis_plus_loin.setdefault(nom, i)
        resultat = []  # type: List[Regle]
        noms = {}  # type: Dict[str, int]
        for i, r in enumerate(liste):
            regle = self.regle(i, r, noms, timestamp_field)
            if regle is not None:
                resultat.append(regle)
        fenetres = [r for r in resultat if isinstance(r, RegleFenetre)]
        total = sum(r.count * r.max_groups for r in fenetres)
        if (
            total > PLAFOND_ETAT_FENETRES
            and len(fenetres) > 1
            and all(r.count * r.max_groups <= PLAFOND_ETAT_FENETRES for r in fenetres)
        ):
            self.err(
                "rules",
                "les fenêtres gardent ensemble au plus %s entrées (somme des count × max_groups), "
                "plafond %s (≈ %s) : réduire count ou max_groups"
                % (_espaces(total), _espaces(PLAFOND_ETAT_FENETRES), _taille_estimee(total)),
            )
        return tuple(resultat)

    def regle(self, i: int, r: Any, noms: Dict[str, int], timestamp_field: Optional[str]) -> Optional[Regle]:
        chemin = "rules[%d]" % i
        self.regle_courante = i
        if not isinstance(r, dict):
            self.err(chemin, "objet attendu")
            return None
        avant = len(self.erreurs)
        name = r.get("name", _MANQUANT)
        if name is _MANQUANT:
            self.err(_cle(chemin, "name"), "obligatoire")
        elif not isinstance(name, str) or not name.strip():
            self.err(_cle(chemin, "name"), "texte non vide attendu")
        elif name in noms:
            self.err(_cle(chemin, "name"), "nom déjà pris par rules[%d]" % noms[name])
        else:
            noms[name] = i
        kind = r.get("kind", "entry")
        if not isinstance(kind, str) or kind not in KINDS:
            self.err(
                _cle(chemin, "kind"),
                "kind inconnu %s (attendu : %s)%s" % (_montrer(kind), ", ".join(KINDS), suggestion_proche(kind, KINDS)),
            )
            self.declarer_inconnus(i, r)
            return None
        admises = CLES_REGLE[kind] + (_cles_actions() if kind == "entry" else ())
        for cle in r:
            if cle not in admises:
                if cle == "action" or cle in _cles_actions():
                    self.err(_cle(chemin, cle), "« %s » n'existe que sur une règle d'entrée (kind « entry »)" % cle)
                else:
                    self.err(
                        _cle(chemin, cle),
                        "clé inconnue pour une règle « %s »%s" % (kind, suggestion_proche(cle, admises)),
                    )
        regle = None  # type: Optional[Regle]
        if kind == "entry":
            regle = self.regle_entree(i, r, name if isinstance(name, str) else "")
        elif kind == "window":
            regle = self.regle_fenetre(i, r, name if isinstance(name, str) else "", timestamp_field)
        else:
            regle = self.regle_sequence(i, r, name if isinstance(name, str) else "", timestamp_field)
        return regle if len(self.erreurs) == avant else None

    def declarer_inconnus(self, i: int, r: Dict[str, Any]) -> None:
        """Règle inutilisable : ses champs extraits restent déclarés (type indéterminé)."""
        fields = r.get("fields")
        if isinstance(fields, dict):
            for nom in fields:
                if nom not in self.champs and isinstance(nom, str):
                    self.champs[nom] = ChampConnu(nom, TypeChamp(INCONNU), "rules[%d].fields.%s" % (i, nom))

    def horodatage_requis(self, chemin: str, timestamp_field: Optional[str]) -> None:
        if timestamp_field is None and not self.horodatage_en_erreur and self.groupes_connus:
            self.err(
                _cle(chemin, "kind"),
                "cette règle exige un timestamp_field de type date (groupe « date » typé date, ou clé timestamp_field)",
            )

    def regle_entree(self, i: int, r: Dict[str, Any], name: str) -> Optional[RegleEntree]:
        chemin = "rules[%d]" % i
        action = r.get("action")
        action_ok = True
        if "action" in r and (not isinstance(action, str) or action not in ACTIONS):
            self.err(
                _cle(chemin, "action"),
                "action inconnue %s (attendu : %s)%s"
                % (_montrer(action), ", ".join(sorted(ACTIONS)), suggestion_proche(action, ACTIONS)),
            )
            action_ok = False
            self.declarer_inconnus(i, r)
        elif "action" not in r and "fields" in r:
            self.err(_cle(chemin, "fields"), "« fields » exige « action »: « extract »")
            self.declarer_inconnus(i, r)
        match = self.noeud_obligatoire(r, "match", chemin)
        extraits = ()  # type: Tuple[ChampExtrait, ...]
        if (
            action_ok and action in ACTIONS
        ):  # chaque action porte son validateur : ajouter une action = ACTIONS + sa méthode
            extraits = getattr(self, ACTIONS[action].validateur)(i, r)
        if match is None:
            return None
        return RegleEntree(name, i, chemin, match, action if action_ok else None, extraits)

    def regle_fenetre(
        self, i: int, r: Dict[str, Any], name: str, timestamp_field: Optional[str]
    ) -> Optional[RegleFenetre]:
        chemin = "rules[%d]" % i
        self.horodatage_requis(chemin, timestamp_field)
        match = self.noeud_obligatoire(r, "match", chemin)
        count = self.entier(r, "count", chemin, None, 2, obligatoire=True)
        within = self.duree(r, "within", chemin)
        group_by = self.liste_champs(r, "group_by", chemin)
        max_groups = self.entier(r, "max_groups", chemin, 10000, 1)
        if match is None or count is None or within is None or group_by is None or max_groups is None:
            return None
        if count * max_groups > PLAFOND_ETAT_FENETRES:
            self.err(
                _cle(chemin, "max_groups" if "max_groups" in r else "count"),
                "count × max_groups = %s dépasse le plafond de %s entrées gardées en mémoire (≈ %s) : "
                "réduire count ou max_groups"
                % (_espaces(count * max_groups), _espaces(PLAFOND_ETAT_FENETRES), _taille_estimee(count * max_groups)),
            )
            return None
        return RegleFenetre(name, i, chemin, match, count, within, group_by, max_groups)

    def regle_sequence(
        self, i: int, r: Dict[str, Any], name: str, timestamp_field: Optional[str]
    ) -> Optional[RegleSequence]:
        chemin = "rules[%d]" % i
        self.horodatage_requis(chemin, timestamp_field)
        mode = r.get("mode", _MANQUANT)
        if mode is _MANQUANT:
            self.err(_cle(chemin, "mode"), "obligatoire (%s)" % ", ".join(MODES_SEQUENCE))
        elif not isinstance(mode, str) or mode not in MODES_SEQUENCE:
            self.err(
                _cle(chemin, "mode"),
                "mode inconnu %s (attendu : %s)%s"
                % (_montrer(mode), ", ".join(MODES_SEQUENCE), suggestion_proche(mode, MODES_SEQUENCE)),
            )
            mode = None
        first = self.noeud_obligatoire(r, "first", chemin)
        then = self.noeud_obligatoire(r, "then", chemin)
        correlate = self.liste_champs(r, "correlate", chemin)
        within = self.duree(r, "within", chemin)
        max_pending = self.entier(r, "max_pending", chemin, 10000, 1)
        if (
            not isinstance(mode, str)
            or first is None
            or then is None
            or correlate is None
            or within is None
            or max_pending is None
        ):
            return None
        return RegleSequence(name, i, chemin, mode, first, then, correlate, within, max_pending)

    def noeud_obligatoire(self, r: Dict[str, Any], cle: str, chemin: str) -> Optional[Noeud]:
        if cle not in r:
            self.err(_cle(chemin, cle), "obligatoire")
            return None
        return self.noeud(r[cle], _cle(chemin, cle), 0)

    # -- pré-analyse

    def preanalyse(
        self, d: Dict[str, Any], regles: Optional[Tuple[Regle, ...]], timestamp_field: Optional[str]
    ) -> Optional[ParamPreanalyse]:
        """Section `preanalyse` : contrôles « interdit » / « attendu » sur des règles ou des matchers en ligne."""
        v = d.get("preanalyse", _MANQUANT)
        if v is _MANQUANT:
            return None
        if not isinstance(v, dict):
            self.err("preanalyse", "objet attendu")
            return None
        for cle in v:
            if cle not in CLES_PREANALYSE:
                self.err(_cle("preanalyse", cle), "clé inconnue" + suggestion_proche(cle, CLES_PREANALYSE))
        max_details = self.entier(v, "max_details", "preanalyse", MAX_DETAILS_DEFAUT, 1)
        liste = v.get("checks", _MANQUANT)
        if liste is _MANQUANT:
            self.err("preanalyse.checks", "obligatoire (liste non vide de contrôles)")
            return None
        if not isinstance(liste, list) or not liste:
            self.err("preanalyse.checks", "liste non vide attendue")
            return None
        self.definis_plus_loin = {}  # les règles sont toutes lues : tous les champs extraits sont visibles
        self.regle_courante = -1
        brutes = d.get("rules")
        noms_regles = (
            set(r["name"] for r in brutes if isinstance(r, dict) and isinstance(r.get("name"), str))
            if isinstance(brutes, list)
            else set()
        )
        par_nom = {r.name: r for r in regles or ()}
        noms = {}  # type: Dict[str, int]
        controles = []  # type: List[Controle]
        for i, c in enumerate(liste):
            controle = self.controle(i, c, noms, noms_regles, par_nom, timestamp_field)
            if controle is not None:
                controles.append(controle)
        if max_details is None or len(controles) != len(liste):
            return None
        return ParamPreanalyse(tuple(controles), max_details)

    def controle(
        self,
        i: int,
        c: Any,
        noms: Dict[str, int],
        noms_regles: Any,
        par_nom: Dict[str, Regle],
        timestamp_field: Optional[str],
    ) -> Optional[Controle]:
        chemin = "preanalyse.checks[%d]" % i
        if not isinstance(c, dict):
            self.err(chemin, "objet attendu")
            return None
        avant = len(self.erreurs)
        for cle in c:
            if cle not in CLES_CONTROLE:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, CLES_CONTROLE))
        name = c.get("name", _MANQUANT)
        if name is _MANQUANT:
            self.err(_cle(chemin, "name"), "obligatoire")
        elif not isinstance(name, str) or not name.strip():
            self.err(_cle(chemin, "name"), "texte non vide attendu")
        elif name in noms:
            self.err(_cle(chemin, "name"), "nom déjà pris par preanalyse.checks[%d]" % noms[name])
        else:
            noms[name] = i
        kind = c.get("kind", _MANQUANT)
        if kind is _MANQUANT:
            self.err(_cle(chemin, "kind"), "obligatoire (%s)" % ", ".join(KINDS_CONTROLE))
            kind = None
        elif not isinstance(kind, str) or kind not in KINDS_CONTROLE:
            self.err(
                _cle(chemin, "kind"),
                "kind inconnu %s (attendu : %s)%s"
                % (_montrer(kind), ", ".join(KINDS_CONTROLE), suggestion_proche(kind, KINDS_CONTROLE)),
            )
            kind = None
        description = c.get("description", "")
        if not isinstance(description, str):
            self.err(_cle(chemin, "description"), "texte attendu")
            description = ""
        regle = None  # type: Optional[Regle]
        match = None  # type: Optional[Noeud]
        if "rule" not in c and "match" not in c:
            self.err(chemin, "indiquer « rule » (règle du profil) ou « match » (matcher en ligne)")
        elif "rule" in c and "match" in c:
            self.err(chemin, "« rule » et « match » s'excluent")
        elif "rule" in c:
            nom_regle = c["rule"]
            if not isinstance(nom_regle, str) or nom_regle not in noms_regles:
                self.err(
                    _cle(chemin, "rule"),
                    "règle inconnue %s%s" % (_montrer(nom_regle), suggestion_proche(nom_regle, noms_regles)),
                )
            else:
                regle = par_nom.get(nom_regle)  # None : règle elle-même invalide, déjà signalée
        else:
            match = self.noeud(c["match"], _cle(chemin, "match"), 0)
        seuil = 0
        if kind is not None:
            propre, etranger = ("max", "min") if kind == "forbidden" else ("min", "max")
            seuil = 0 if kind == "forbidden" else 1
            if etranger in c:
                self.err(
                    _cle(chemin, etranger),
                    "réservé aux contrôles « %s »" % ("required" if kind == "forbidden" else "forbidden"),
                )
            if propre in c:
                lu = self.entier(c, propre, chemin, seuil, 0 if kind == "forbidden" else 1)
                seuil = seuil if lu is None else lu
        max_gap = None  # type: Optional[datetime.timedelta]
        if "max_gap" in c:
            ch_gap = _cle(chemin, "max_gap")
            if kind == "forbidden":
                self.err(ch_gap, "réservé aux contrôles « required »")
            elif regle is not None and not isinstance(regle, RegleEntree):
                self.err(
                    ch_gap,
                    "ne s'applique pas à une règle de fenêtre ou de séquence (règle d'entrée ou « match » attendu)",
                )
            elif timestamp_field is None and not self.horodatage_en_erreur and self.groupes_connus:
                self.err(
                    ch_gap, "exige un timestamp_field de type date (groupe « date » typé date, ou clé timestamp_field)"
                )
            max_gap = self.duree(c, "max_gap", chemin)
        if len(self.erreurs) != avant or not isinstance(name, str) or kind is None:
            return None
        return Controle(name, i, chemin, kind, description, regle, match, seuil, max_gap)

    # -- trajectoires

    def trajectoires(
        self, d: Dict[str, Any], regles: Optional[Tuple[Regle, ...]], timestamp_field: Optional[str]
    ) -> Optional[ParamTrajectoires]:
        """Section `trajectories` : positions d'entités et cônes, lus dans des champs extraits par des règles d'entrée."""
        v = d.get("trajectories", _MANQUANT)
        if v is _MANQUANT:
            return None
        if not isinstance(v, dict):
            self.err("trajectories", "objet attendu")
            return None
        avant = len(self.erreurs)
        for cle in v:
            if cle not in CLES_TRAJECTOIRES:
                self.err(_cle("trajectories", cle), "clé inconnue" + suggestion_proche(cle, CLES_TRAJECTOIRES))
        if timestamp_field is None and not self.horodatage_en_erreur and self.groupes_connus:
            self.err(
                "trajectories",
                "exige un timestamp_field de type date (une position sans date ne se place pas dans le temps)",
            )
        unite = v.get("unit", "km")
        if not isinstance(unite, str) or unite not in UNITES_DISTANCE:
            self.err(
                "trajectories.unit", "unité inconnue %s (attendu : %s)" % (_montrer(unite), ", ".join(UNITES_DISTANCE))
            )
        max_points = self.entier(v, "max_points", "trajectories", MAX_POINTS_DEFAUT, 100)
        max_entites = self.entier(v, "max_entities", "trajectories", MAX_ENTITES_DEFAUT, 1)
        max_cones = self.entier(v, "max_cones", "trajectories", MAX_CONES_DEFAUT, 1)
        if max_points is not None and max_entites is not None and max_points * max_entites > PLAFOND_POINTS:
            self.err(
                "trajectories.max_points",
                "max_points × max_entities = %d dépasse %d (mémoire de l'affichage) : "
                "réduire l'un des deux" % (max_points * max_entites, PLAFOND_POINTS),
            )
        self.definis_plus_loin = {}  # les règles sont toutes lues : tous les champs extraits sont visibles
        self.regle_courante = -1
        par_nom = {r.name: r for r in regles or ()}
        positions = None  # type: Optional[ParamPositions]
        if "positions" not in v:
            self.err("trajectories.positions", "obligatoire (règle et champs des positions)")
        else:
            positions = self.positions(v["positions"], par_nom)
        cones = self.cones(v["cones"], par_nom) if "cones" in v else None
        if len(self.erreurs) != avant or positions is None or ("cones" in v and cones is None):
            return None
        return ParamTrajectoires(
            unite,
            max_points or MAX_POINTS_DEFAUT,
            max_entites or MAX_ENTITES_DEFAUT,
            max_cones or MAX_CONES_DEFAUT,
            positions,
            cones,
        )

    def regle_d_entree(self, v: Dict[str, Any], chemin: str, par_nom: Dict[str, Regle]) -> Optional[str]:
        nom = v.get("rule", _MANQUANT)
        c = _cle(chemin, "rule")
        if nom is _MANQUANT:
            self.err(c, "obligatoire (nom d'une règle d'entrée du profil)")
            return None
        if not isinstance(nom, str) or nom not in par_nom:
            if isinstance(nom, str) and self.erreurs_dans_regles():
                return None  # la règle est peut-être invalide, déjà signalée
            self.err(c, "règle inconnue %s%s" % (_montrer(nom), suggestion_proche(nom, list(par_nom))))
            return None
        if not isinstance(par_nom[nom], RegleEntree):
            self.err(c, "« %s » n'est pas une règle d'entrée (kind « entry » attendu)" % nom)
            return None
        return nom

    def erreurs_dans_regles(self) -> bool:
        return any(e.chemin.startswith("rules") for e in self.erreurs)

    def champ_lu(
        self,
        v: Dict[str, Any],
        cle: str,
        chemin: str,
        types: Tuple[str, ...],
        obligatoire: bool = True,
        chemin_complet: Optional[str] = None,
    ) -> Optional[str]:
        """Nom d'un champ connu (de start_line ou extrait par une règle), d'un des `types`. `chemin_complet` :
        chemin d'erreur à utiliser tel quel (élément de liste, `entity[1]`)."""
        c = chemin_complet or _cle(chemin, cle)
        if cle not in v:
            if obligatoire:
                self.err(c, "obligatoire (nom d'un champ)")
            return None
        nom = v[cle]
        if not isinstance(nom, str) or not nom:
            self.err(c, "nom de champ (texte) attendu")
            return None
        if nom.startswith("_"):
            self.err(c, "pseudo-champ « %s » interdit ici" % nom)
            return None
        connu = self.champs.get(nom)
        if connu is None:
            if self.groupes_connus and not self.erreurs_dans_regles():
                self.err(
                    c,
                    "champ inconnu « %s »%s"
                    % (nom, suggestion_proche(nom, [n for n in self.champs if not n.startswith("_")])),
                )
            return None
        if connu.type.nom != INCONNU and connu.type.nom not in types:
            self.err(c, "le champ « %s » est de type %s (attendu : %s)" % (nom, connu.type.nom, " ou ".join(types)))
            return None
        return nom

    def positions(self, v: Any, par_nom: Dict[str, Regle]) -> Optional[ParamPositions]:
        chemin = "trajectories.positions"
        if not isinstance(v, dict):
            self.err(chemin, "objet attendu")
            return None
        avant = len(self.erreurs)
        for cle in v:
            if cle not in CLES_POSITIONS:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, CLES_POSITIONS))
        regle = self.regle_d_entree(v, chemin, par_nom)
        entite = self.champs_entite(v, chemin)
        separateur = v.get("entity_separator", SEPARATEUR_ENTITE_DEFAUT)
        if not isinstance(separateur, str):
            self.err(_cle(chemin, "entity_separator"), "texte attendu (ex. « . »)")
        x = self.champ_lu(v, "x", chemin, ("int", "float"))
        y = self.champ_lu(v, "y", chemin, ("int", "float"))
        z = self.champ_lu(v, "z", chemin, ("int", "float"), obligatoire=False)
        coupure = self.duree(v, "break_after", chemin) if "break_after" in v else None
        if len(self.erreurs) != avant or None in (regle, entite, x, y):
            return None
        return ParamPositions(regle, entite, x, y, z, coupure, separateur)  # type: ignore[arg-type]

    def champs_entite(self, v: Dict[str, Any], chemin: str) -> Optional[Tuple[str, ...]]:
        """`entity` : un nom de champ, ou une liste non vide de noms (valeurs jointes par `entity_separator`)."""
        valeur = v.get("entity")
        if not isinstance(valeur, list):
            nom = self.champ_lu(v, "entity", chemin, ("str", "int"))
            return (nom,) if nom is not None else None
        if not valeur:
            self.err(_cle(chemin, "entity"), "liste non vide de noms de champs attendue")
            return None
        noms = []  # type: List[str]
        for j, nom in enumerate(valeur):
            c = "%s[%d]" % (_cle(chemin, "entity"), j)
            lu = self.champ_lu({"entity": nom}, "entity", chemin, ("str", "int"), chemin_complet=c)
            if lu is not None and lu in noms:
                self.err(c, "champ « %s » déjà cité" % lu)
            elif lu is not None:
                noms.append(lu)
        return tuple(noms) if len(noms) == len(valeur) else None

    def cones(self, v: Any, par_nom: Dict[str, Regle]) -> Optional[ParamCones]:
        chemin = "trajectories.cones"
        if not isinstance(v, dict):
            self.err(chemin, "objet attendu")
            return None
        avant = len(self.erreurs)
        for cle in v:
            if cle not in CLES_CONES:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, CLES_CONES))
        regle = self.regle_d_entree(v, chemin, par_nom)
        type_ = self.champ_lu(v, "type", chemin, ("str", "int"), obligatoire=False)
        azimut_debut = self.champ_lu(v, "azimuth_start", chemin, ("int", "float"))
        azimut_fin = self.champ_lu(v, "azimuth_end", chemin, ("int", "float"))
        elevation_debut = self.champ_lu(v, "elevation_start", chemin, ("int", "float"))
        elevation_fin = self.champ_lu(v, "elevation_end", chemin, ("int", "float"))
        portee = v.get("range", _MANQUANT)
        if portee is _MANQUANT:
            self.err(_cle(chemin, "range"), "obligatoire (portée des cônes, dans l'unité des positions)")
        elif (
            isinstance(portee, bool) or not isinstance(portee, (int, float)) or not math.isfinite(portee) or portee <= 0
        ):
            self.err(_cle(chemin, "range"), "nombre strictement positif attendu")
        affichage = self.duree(v, "display", chemin) if "display" in v else AFFICHAGE_CONE_DEFAUT
        types = self.types_cones(v.get("types", {}), _cle(chemin, "types"))
        if "types" in v and type_ is None and "type" not in v:
            self.err(_cle(chemin, "types"), "exige « type » (champ qui porte le type de chaque cône)")
        id_ = self.champ_lu(v, "id", chemin, ("str", "int"), obligatoire=False)
        resultats = None  # type: Optional[ParamResultats]
        if "results" in v:
            if "id" not in v:
                self.err(_cle(chemin, "results"), "exige « id » (champ qui porte l'id de chaque cône)")
            resultats = self.resultats_cones(v["results"], _cle(chemin, "results"), par_nom)
        if len(self.erreurs) != avant or regle is None or affichage is None:
            return None
        if azimut_debut is None or azimut_fin is None or elevation_debut is None or elevation_fin is None:
            return None
        return ParamCones(
            regle,
            type_,
            azimut_debut,
            azimut_fin,
            elevation_debut,
            elevation_fin,
            float(portee),
            affichage,
            types,
            id_,
            resultats,
        )

    def resultats_cones(self, v: Any, chemin: str, par_nom: Dict[str, Regle]) -> Optional[ParamResultats]:
        """`cones.results` : règle de la réponse, champs de l'id et du résultat, fenêtre, libellés des valeurs."""
        if not isinstance(v, dict):
            self.err(chemin, "objet attendu (« rule », « id », « value »…)")
            return None
        avant = len(self.erreurs)
        for cle in v:
            if cle not in CLES_RESULTATS:
                self.err(_cle(chemin, cle), "clé inconnue" + suggestion_proche(cle, CLES_RESULTATS))
        regle = self.regle_d_entree(v, chemin, par_nom)
        id_ = self.champ_lu(v, "id", chemin, ("str", "int"))
        valeur = self.champ_lu(v, "value", chemin, ("str", "int"))
        fenetre = self.duree(v, "within", chemin) if "within" in v else FENETRE_RESULTAT_DEFAUT
        valeurs = self.types_cones(v.get("values", {}), _cle(chemin, "values"))
        aucun = TypeCone("", LIBELLE_SANS_REPONSE, None)
        if "none" in v:
            lus = self.types_cones({"none": v["none"]}, chemin)
            aucun = TypeCone("", lus[0].libelle, lus[0].couleur) if lus else aucun
        if len(self.erreurs) != avant or None in (regle, id_, valeur, fenetre):
            return None
        return ParamResultats(regle, id_, valeur, fenetre, valeurs, aucun)  # type: ignore[arg-type]

    def types_cones(self, v: Any, chemin: str) -> Tuple[TypeCone, ...]:
        if not isinstance(v, dict):
            self.err(chemin, "objet attendu (valeur du type -> libellé et couleur)")
            return ()
        types = []  # type: List[TypeCone]
        for cle, d in v.items():
            c = _cle(chemin, cle)
            if not isinstance(d, dict):
                self.err(c, "objet attendu (« label », « color »)")
                continue
            for k in d:
                if k not in CLES_TYPE_CONE:
                    self.err(_cle(c, k), "clé inconnue" + suggestion_proche(k, CLES_TYPE_CONE))
            libelle = d.get("label", cle)
            if not isinstance(libelle, str) or not libelle.strip():
                self.err(_cle(c, "label"), "texte non vide attendu")
                continue
            couleur = d.get("color")
            if couleur is not None and (not isinstance(couleur, str) or not _COULEUR.match(couleur)):
                self.err(_cle(c, "color"), "couleur « #rrggbb » attendue (ex. « #ffb547 »)")
                continue
            types.append(TypeCone(cle, libelle, couleur))
        return tuple(types)

    def duree(self, r: Dict[str, Any], cle: str, chemin: str) -> Optional[datetime.timedelta]:
        c = _cle(chemin, cle)
        v = r.get(cle, _MANQUANT)
        if v is _MANQUANT:
            self.err(c, "obligatoire (durée avec unité, ex. « 30s », « 1min »)")
            return None
        secondes = lire_duree(v) if isinstance(v, str) else None
        if secondes is None:
            self.err(c, "durée mal formée %s : nombre + unité (ms, s, min, h, d) attendu, ex. « 30s »" % _montrer(v))
            return None
        try:
            delta = datetime.timedelta(seconds=secondes)
        except OverflowError:
            self.err(c, "durée trop grande")
            return None
        if delta <= datetime.timedelta(0):
            self.err(c, "la durée doit être strictement positive")
            return None
        return delta

    def liste_champs(self, r: Dict[str, Any], cle: str, chemin: str) -> Optional[Tuple[str, ...]]:
        """`group_by` / `correlate` : liste facultative de champs connus, sans doublon."""
        c = _cle(chemin, cle)
        if cle not in r:
            return ()
        v = r[cle]
        if not isinstance(v, list):
            self.err(c, "liste de noms de champs attendue")
            return None
        avant = len(self.erreurs)
        vus = set()  # type: set
        for k, nom in enumerate(v):
            ck = "%s[%d]" % (c, k)
            if not isinstance(nom, str):
                self.err(ck, "nom de champ (texte) attendu")
                continue
            if nom.startswith("_"):
                self.err(ck, "pseudo-champ « %s » interdit ici (la clé garderait le texte de l'entrée)" % nom)
            elif nom in vus:
                self.err(ck, "« %s » est déjà dans la liste" % nom)
            elif self.groupes_connus or nom in self.champs:
                self.verifier_champ(ck, nom)
            vus.add(nom)
        return tuple(v) if len(self.erreurs) == avant else None

    def verifier_champ(self, chemin: str, nom: str) -> Optional[ChampConnu]:
        """Le champ `nom` est-il connu à ce point des règles ? Signale sinon."""
        champ = self.champs.get(nom)
        if champ is not None:
            return champ
        if nom in self.definis_plus_loin and self.definis_plus_loin[nom] == self.regle_courante:
            self.err(
                chemin, "champ « %s » extrait par cette même règle : il n'est visible qu'aux règles suivantes" % nom
            )
        elif nom in self.definis_plus_loin:
            self.err(
                chemin,
                "champ « %s » défini plus loin, par rules[%d] : il doit être extrait avant"
                % (nom, self.definis_plus_loin[nom]),
            )
        else:
            self.err(chemin, "champ inconnu « %s »%s" % (nom, suggestion_proche(nom, self.champs)))
        return None

    # -- matchers

    def noeud(self, d: Any, chemin: str, profondeur: int) -> Optional[Noeud]:
        if not isinstance(d, dict):
            self.err(chemin, "objet attendu (nœud de matcher)")
            return None
        if profondeur > PROFONDEUR_MAX:
            self.err(chemin, "imbrication trop profonde (maximum %d niveaux)" % PROFONDEUR_MAX)
            return None
        inconnues = [cle for cle in d if cle not in CLES_NOEUD]
        for cle in inconnues:
            self.err(_cle(chemin, cle), "opérateur ou clé inconnu" + suggestion_proche(cle, CLES_NOEUD))
        if inconnues:
            return None
        operateurs = [cle for cle in d if cle in OPERATEURS_LOGIQUES + OPERATEURS_FEUILLE]
        if not operateurs:
            self.err(
                chemin,
                "nœud sans opérateur (attendu : un parmi %s)" % ", ".join(OPERATEURS_LOGIQUES + OPERATEURS_FEUILLE),
            )
            return None
        if len(operateurs) > 1:
            self.err(chemin, "un seul opérateur par nœud (trouvé : %s)" % ", ".join(operateurs))
            return None
        operateur = operateurs[0]
        if operateur in OPERATEURS_LOGIQUES:
            return self.noeud_logique(d, operateur, chemin, profondeur)
        return self.feuille(d, operateur, chemin)

    def noeud_logique(self, d: Dict[str, Any], operateur: str, chemin: str, profondeur: int) -> Optional[Noeud]:
        for cle in ("field", "ignore_case"):
            if cle in d:
                self.err(_cle(chemin, cle), "« %s » est réservé aux feuilles, pas à « %s »" % (cle, operateur))
        if "field" in d or "ignore_case" in d:
            return None
        cop = _cle(chemin, operateur)
        if operateur == "not":
            enfant = self.noeud(d["not"], cop, profondeur + 1)
            return Non(enfant, chemin) if enfant is not None else None
        liste = d[operateur]
        if not isinstance(liste, list) or not liste:
            self.err(cop, "liste non vide de nœuds attendue")
            return None
        enfants = [self.noeud(e, "%s[%d]" % (cop, k), profondeur + 1) for k, e in enumerate(liste)]
        if any(e is None for e in enfants):
            return None
        classe = Et if operateur == "all" else Ou
        return classe(tuple(e for e in enfants if e is not None), chemin)

    def feuille(self, d: Dict[str, Any], operateur: str, chemin: str) -> Optional[Feuille]:
        avant = len(self.erreurs)
        cop = _cle(chemin, operateur)
        nom_champ = "_raw"  # type: Optional[str]
        champ = None  # type: Optional[ChampConnu]
        if "field" in d:
            nom_champ = d["field"]
            if not isinstance(nom_champ, str):
                self.err(_cle(chemin, "field"), "nom de champ (texte) attendu")
                nom_champ = None
            elif self.groupes_connus or nom_champ in self.champs or nom_champ in self.definis_plus_loin:
                champ = self.verifier_champ(_cle(chemin, "field"), nom_champ)
            # start_line invalide : on ne peut pas dire si le champ existe (cascade)
        else:
            champ = self.champs["_raw"]
        if nom_champ == "_raw":
            self.besoin_raw = True
        type_ = champ.type if champ is not None else TypeChamp(INCONNU)
        indetermine = type_.nom == INCONNU
        valeur = d[operateur]
        regex = None  # type: Optional[re.Pattern]
        ignore_case = d.get("ignore_case", False)
        if "ignore_case" in d and not isinstance(ignore_case, bool):
            self.err(_cle(chemin, "ignore_case"), "booléen attendu")
            ignore_case = False

        if operateur in OPERATEURS_TEXTE:
            if not indetermine and type_.nom != "str":
                self.err(cop, "opérateur de texte, mais le champ « %s » est de type %s" % (nom_champ, type_.nom))
            elif not isinstance(valeur, str):
                self.err(cop, "texte attendu")
            elif operateur == "regex":
                regex, message = _compiler(valeur, re.IGNORECASE if ignore_case else 0)
                if regex is None:
                    self.err(cop, "regex invalide : %s" % message)
                else:
                    self.avertir_regex(cop, valeur, re.IGNORECASE if ignore_case else 0)
        elif operateur == "exists":
            if not isinstance(valeur, bool):
                self.err(cop, "booléen attendu")
        elif operateur == "in":
            if not isinstance(valeur, list) or not valeur:
                self.err(cop, "liste non vide de valeurs attendue")
            else:
                valeur = tuple(self.litteral("%s[%d]" % (cop, k), type_, v) for k, v in enumerate(valeur))
        elif operateur in OPERATEURS_ORDRE:
            if not indetermine and type_.nom not in TYPES_NUMERIQUES:
                self.err(
                    cop,
                    "comparaison réservée aux champs int, float ou duration "
                    "(le champ « %s » est de type %s)" % (nom_champ, type_.nom),
                )
            else:
                valeur = self.litteral(cop, type_, valeur)
        else:  # equals
            valeur = self.litteral(cop, type_, valeur)

        if ignore_case:
            texte = operateur in OPERATEURS_TEXTE + ("equals", "in")
            if not texte or (not indetermine and type_.nom != "str"):
                self.err(
                    _cle(chemin, "ignore_case"),
                    "« ignore_case » s'applique aux opérateurs de texte sur un champ de type str",
                )
        if len(self.erreurs) > avant or nom_champ is None:
            return None
        return Feuille(operateur, nom_champ, type_, valeur, regex, ignore_case, chemin)

    def litteral(self, chemin: str, type_: TypeChamp, valeur: Any) -> Any:
        """Valide un littéral face au type du champ ; rend sa forme normalisée."""
        nom = type_.nom
        if nom == INCONNU:
            return valeur
        if nom == "str":
            if not isinstance(valeur, str):
                self.err(chemin, "texte attendu (le champ est de type str)")
        elif nom == "int":
            if not _est_entier(valeur):
                self.err(chemin, "entier attendu (le champ est de type int)")
        elif nom == "float":
            if not _est_nombre(valeur):
                self.err(chemin, "nombre attendu (le champ est de type float)")
            else:
                return float(valeur)
        elif nom == "duration":
            if _est_nombre(valeur):
                return float(valeur)
            secondes = lire_duree(valeur) if isinstance(valeur, str) else None
            if secondes is None:
                self.err(chemin, "durée attendue : nombre de secondes ou texte avec unité (ex. « 500ms »)")
            else:
                return secondes
        else:  # date
            self.err(chemin, "comparaison de dates hors v1 (filtrer par période avec la CLI)")
        return valeur

    # -- action extract

    def extract(self, i: int, r: Dict[str, Any]) -> Tuple[ChampExtrait, ...]:
        chemin = "rules[%d]" % i
        cf = _cle(chemin, "fields")
        fields = r.get("fields", _MANQUANT)
        if fields is _MANQUANT or not isinstance(fields, dict) or not fields:
            self.err(cf, "objet non vide attendu (nom du champ extrait -> définition)")
            return ()
        extraits = []  # type: List[ChampExtrait]
        nouveaux = {}  # type: Dict[str, ChampConnu]
        for nom, definition in fields.items():
            cn = _cle(cf, nom)
            if not _IDENTIFIANT.match(nom) or nom.startswith("_"):
                self.err(cn, "nom de champ invalide : identifiant sans « _ » initial attendu")
                continue
            if nom in self.champs and self.champs[nom].origine == "start_line":
                self.err(cn, "« %s » est déjà un groupe de start_line" % nom)
                continue
            if not isinstance(definition, dict):
                self.err(cn, "objet attendu")
                nouveaux[nom] = ChampConnu(nom, TypeChamp(INCONNU), cn)
                continue
            type_ = self.definition_type(cn, definition, CLES_CHAMP_EXTRAIT)
            source = self.source_extraction(cn, definition)
            groupe = self.regex_extraction(cn, definition)
            precedent = self.extraits_vus.get(nom)
            if precedent is not None and type_.nom not in (INCONNU, precedent[0]):
                self.err(
                    _cle(cn, "type"),
                    "type %s différent de celui de rules[%d] (%s)" % (type_.nom, precedent[1], precedent[0]),
                )
            elif type_.nom != INCONNU:
                self.extraits_vus.setdefault(nom, (type_.nom, i))
            nouveaux[nom] = ChampConnu(nom, type_, cn)
            if source is not None and groupe is not None and type_.nom != INCONNU:
                extraits.append(ChampExtrait(nom, source, groupe[0], groupe[1], type_, cn))
        self.champs.update(nouveaux)  # visibles des règles suivantes seulement
        return tuple(extraits)

    def source_extraction(self, chemin: str, definition: Dict[str, Any]) -> Optional[str]:
        c = _cle(chemin, "source")
        source = definition.get("source", "_raw")
        if not isinstance(source, str):
            self.err(c, "nom de champ (texte) attendu")
            return None
        if source == "_raw":
            self.besoin_raw = True
        if not (self.groupes_connus or source in self.champs):
            return source  # start_line invalide : non vérifiable
        champ = self.verifier_champ(c, source)
        if champ is None:
            return None
        if champ.type.nom not in ("str", INCONNU):
            self.err(c, "la source « %s » doit être de type str (type actuel : %s)" % (source, champ.type.nom))
            return None
        return source

    def regex_extraction(
        self, chemin: str, definition: Dict[str, Any]
    ) -> Optional[Tuple["re.Pattern", Union[str, int]]]:
        c = _cle(chemin, "regex")
        v = definition.get("regex", _MANQUANT)
        if v is _MANQUANT:
            self.err(c, "obligatoire")
            return None
        if not isinstance(v, str):
            self.err(c, "texte (regex) attendu")
            return None
        regex, message = _compiler(v)
        if regex is None:
            self.err(c, "regex invalide : %s" % message)
            return None
        self.avertir_regex(c, v)
        if "v" in regex.groupindex:
            return regex, "v"
        if regex.groups == 1:
            return regex, 1
        self.err(c, "un groupe nommé « (?P<v>…) » ou un groupe unique est attendu (trouvé : %d groupes)" % regex.groups)
        return None


# ------------------------------------------------------------------ lectures du profil validé (rendus, synthèses)

ClesRegles = Dict[int, Tuple[Tuple[str, ...], Tuple[str, ...]]]  # index de règle -> (noms, types) de la clé


def cles_des_regles(profil: Profil) -> ClesRegles:
    """Noms et types des champs de clé (`group_by` / `correlate`) de chaque règle multi-entrées."""
    cles = {}  # type: ClesRegles
    for regle in profil.rules:
        if isinstance(regle, RegleFenetre):
            noms = regle.group_by
        elif isinstance(regle, RegleSequence):
            noms = regle.correlate
        else:
            continue
        cles[regle.index] = (noms, tuple(profil.champs[n].type.nom for n in noms))
    return cles


def date_a_millisecondes(profil: Profil) -> bool:
    """Le format de l'horodatage du profil contient-il `%f` ? Alors l'affichage garde les millisecondes."""
    nom = profil.timestamp_field
    if nom is None:
        return False
    format_date = profil.champs[nom].type.format
    return format_date is not None and "%f" in format_date

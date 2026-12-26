"""Chargement et validation du profil JSON (grammaire : docs/grammaire.md).

`charger_profil` lit un profil, le valide entièrement et rend un `Profil` immuable
dont les regex sont déjà compilées. Au moindre défaut, il lève une seule
`ErreurConfig` qui porte toutes les erreurs (50 au plus), chacune avec son chemin
dans le JSON (`rules[2].match.all[0].regex`). Ce module n'appelle jamais
`sys.exit` : l'appelant affiche `ErreurConfig.lignes()` et sort avec le code 2.

Une erreur déjà signalée ne déclenche pas celles qui en dépendent (cascades) :
`start_line` invalide rend les champs inconnus, donc on ne vérifie plus qui les
utilise ; un champ au type invalide devient « indéterminé », etc.

Point d'entrée unique : le reste du code importe d'ici. Le modèle est dans `modele`, les contrôles dans
`validation` ; `__all__` liste ce qui est rendu.
"""

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from analyseur_logs.modele import (
    ACTIONS,
    ChampExtrait,
    Controle,
    ErreurConfig,
    ErreurValidation,
    Et,
    Feuille,
    INCONNU,
    Noeud,
    Non,
    OPERATEURS_FEUILLE,
    OPERATEURS_ORDRE,
    OPERATEURS_TEXTE,
    Ou,
    PAS_PAR_DEFAUT,
    PLAFOND_ETAT_FENETRES,
    ParamStats,
    ParamTrajectoires,
    Profil,
    Regle,
    RegleEntree,
    RegleFenetre,
    RegleSequence,
    Selection,
    TAILLE_MAX_PROFIL,
    TYPES,
    TYPES_NUMERIQUES,
    TYPES_PAR_OPERATEUR,
    TypeChamp,
    VERSION_GRAMMAIRE,
    _Arret,
    _CleDouble,
    _ConstanteRefusee,
)
from analyseur_logs.validation import _Validateur, mot_proche, suggestion_proche

__all__ = [
    "ACTIONS",
    "ChampExtrait",
    "ClesRegles",
    "Controle",
    "ErreurConfig",
    "ErreurValidation",
    "Et",
    "Feuille",
    "INCONNU",
    "Noeud",
    "Non",
    "OPERATEURS_FEUILLE",
    "OPERATEURS_ORDRE",
    "OPERATEURS_TEXTE",
    "Ou",
    "PLAFOND_ETAT_FENETRES",
    "ParamStats",
    "ParamTrajectoires",
    "Profil",
    "ProfilLu",
    "Regle",
    "RegleEntree",
    "RegleFenetre",
    "RegleSequence",
    "Selection",
    "TAILLE_MAX_PROFIL",
    "TYPES",
    "TYPES_NUMERIQUES",
    "TYPES_PAR_OPERATEUR",
    "TypeChamp",
    "VERSION_GRAMMAIRE",
    "_Validateur",
    "charger_profil",
    "charger_profil_texte",
    "cles_des_regles",
    "date_a_millisecondes",
    "lire_profil",
    "lire_texte_profil",
    "mot_proche",
    "suggestion_proche",
    "valider_profil",
    "valider_selection",
    "valider_stats",
]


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

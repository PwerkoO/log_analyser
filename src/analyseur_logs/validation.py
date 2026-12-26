"""Validation du profil JSON : `_Validateur` relit chaque clé et construit les objets de `modele`.

Une erreur est ajoutée à la liste avec son chemin dans le JSON (`rules[2].match.all[0].regex`), jamais levée une à
une : `config` lève une seule `ErreurConfig` à la fin.
"""

import codecs
import datetime
import difflib
import json
import math
import re
import warnings
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

from analyseur_logs.modele import (
    ACTIONS,
    AFFICHAGE_CONE_DEFAUT,
    CLES_CHAMP_DEBUT,
    CLES_CHAMP_EXTRAIT,
    CLES_CONES,
    CLES_CONTROLE,
    CLES_NOEUD,
    CLES_POSITIONS,
    CLES_PREANALYSE,
    CLES_RACINE,
    CLES_REGLE,
    CLES_RESULTATS,
    CLES_SEARCH,
    CLES_SELECTION,
    CLES_STATS,
    CLES_TRAJECTOIRES,
    CLES_TYPE_CONE,
    ChampConnu,
    ChampExtrait,
    Controle,
    ErreurValidation,
    Et,
    FENETRE_RESULTAT_DEFAUT,
    Feuille,
    INCONNU,
    KINDS,
    KINDS_CONTROLE,
    LIBELLE_SANS_REPONSE,
    MAX_CLE_DEFAUT,
    MAX_CONES_DEFAUT,
    MAX_DETAILS_DEFAUT,
    MAX_ENTITES_DEFAUT,
    MAX_ENTREE_DEFAUT,
    MAX_LIGNE_DEFAUT,
    MAX_POINTS_DEFAUT,
    MODES_SEQUENCE,
    MODES_UNMATCHED,
    Noeud,
    Non,
    OCTETS_PAR_ENTREE_FENETRE,
    OPERATEURS_FEUILLE,
    OPERATEURS_LOGIQUES,
    OPERATEURS_ORDRE,
    OPERATEURS_TEXTE,
    Ou,
    PLAFOND_ERREURS,
    PLAFOND_ETAT_FENETRES,
    PLAFOND_POINTS,
    PROFONDEUR_MAX,
    PSEUDO_CHAMPS,
    ParamCones,
    ParamPositions,
    ParamPreanalyse,
    ParamResultats,
    ParamTrajectoires,
    Profil,
    Regle,
    RegleEntree,
    RegleFenetre,
    RegleSequence,
    SEPARATEUR_ENTITE_DEFAUT,
    Selection,
    TYPES,
    TYPES_COUNT_BY,
    TYPES_NUMERIQUES,
    TYPES_SUMMARY,
    TypeChamp,
    TypeCone,
    UNITES_DISTANCE,
    VERSION_GRAMMAIRE,
    _Arret,
    _COULEUR,
    _ECHAPPEMENTS_312,
    _IDENTIFIANT,
    _MANQUANT,
    _cles_actions,
)
from analyseur_logs.regex_lentes import risque_redos
from analyseur_logs.valeurs import UNITES_CHAMP, lire_duree, valider_format_date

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

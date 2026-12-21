"""Demandes d'analyse construites à partir de valeurs simples : options de la CLI ou formulaire de l'interface.

Logique pure, sans `argparse` ni réseau. Les deux interfaces décrivent la même recherche (regex, condition
JSON, règles, champs, période, limite) ; seul le **nom** d'un réglage diffère dans les messages d'erreur
(`--regex` pour la CLI, `regex` pour le formulaire, que la page relie à son champ). `Noms` porte cette
origine : un chemin d'erreur du critère (`match.all[1].field`) est traduit vers le réglage qui l'a produit.
"""
import datetime
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation
from analyseur_logs.moteur import microsecondes
from analyseur_logs.recherche import DemandeRecherche

SOURCE_RECHERCHE = "recherche"
SOURCE_FORMULAIRE = "formulaire"
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?)?")


@dataclass(frozen=True)
class Noms:
    """Nom de chaque réglage dans les messages d'erreur."""
    regex: str
    ignorer_casse: str
    dans: str
    match: str
    regles: str
    champs: str
    depuis: str
    jusqua: str
    limite: str


NOMS_CLI = Noms("--regex", "-i", "--in", "--match", "--rule", "--fields", "--from", "--to", "--limit")
NOMS_FORMULAIRE = Noms("regex", "ignore_case", "in", "match", "rules", "fields", "from", "to", "limit")


def erreur_option(option: str, message: str, source: str = SOURCE_RECHERCHE) -> ErreurConfig:
    return ErreurConfig(source, [ErreurValidation(option, message)])


def lire_date(texte: str, option: str, source: str = SOURCE_RECHERCHE) -> int:
    """`AAAA-MM-JJ[ HH:MM[:SS]]` -> microsecondes depuis 1970 (même forme sur tous les Python 3.x)."""
    if _DATE.fullmatch(texte):
        entier, point, fraction = texte.partition(".")
        try:   # fraction complétée à 6 chiffres (même résultat quelle que soit la version)
            return microsecondes(datetime.datetime.fromisoformat(entier + point + fraction.ljust(6, "0") if point else texte))
        except ValueError:
            pass   # jour ou heure impossible : même message que pour une forme incorrecte
    raise erreur_option(option, "date invalide « %s » (attendu AAAA-MM-JJ[ HH:MM[:SS]])" % texte, source)


def bornes_periode(depuis: Optional[str], jusqua: Optional[str], noms: Noms = NOMS_CLI,
                   source: str = SOURCE_RECHERCHE) -> Tuple[Optional[int], Optional[int]]:
    """Début et fin de période (texte) -> microsecondes ; `ErreurConfig` si une date est invalide ou si la
    première n'est pas antérieure à la seconde."""
    d = lire_date(depuis, noms.depuis, source) if depuis is not None else None
    j = lire_date(jusqua, noms.jusqua, source) if jusqua is not None else None
    if d is not None and j is not None and d >= j:
        raise erreur_option(noms.depuis, "doit être antérieure à %s" % noms.jusqua, source)
    return d, j


def critere(regex: Optional[str], ignorer_casse: bool, dans: Optional[str], match_texte: Optional[str],
            noms: Noms = NOMS_CLI) -> Optional[Dict[str, Any]]:
    """Nœud de matcher combinant la regex (avec champ et casse) et la condition JSON (en ET) ; None si aucun."""
    noeuds = []  # type: List[Dict[str, Any]]
    if regex is not None:
        noeud = {"regex": regex}   # type: Dict[str, Any]
        if dans is not None:
            noeud["field"] = dans
        if ignorer_casse:
            noeud["ignore_case"] = True
        noeuds.append(noeud)
    elif dans is not None or ignorer_casse:
        raise erreur_option(noms.dans if dans is not None else noms.ignorer_casse, "exige %s" % noms.regex)
    if match_texte is not None:
        try:
            noeud_json = json.loads(match_texte)
        except json.JSONDecodeError as erreur:
            raise erreur_option(noms.match, "JSON mal formé (ligne %d, colonne %d)" % (erreur.lineno, erreur.colno))
        if not isinstance(noeud_json, dict):
            raise erreur_option(noms.match, "objet JSON attendu (nœud de matcher)")
        noeuds.append(noeud_json)
    return noeuds[0] if len(noeuds) == 1 else {"all": noeuds} if noeuds else None


def demande_recherche(regex: Optional[str] = None, ignorer_casse: bool = False, dans: Optional[str] = None,
                      match_texte: Optional[str] = None, regles: Sequence[str] = (), champs: Sequence[str] = (),
                      depuis: Optional[str] = None, jusqua: Optional[str] = None, limite: Optional[int] = None,
                      compter: bool = False, noms: Noms = NOMS_CLI) -> DemandeRecherche:
    """Critère de recherche ; `ErreurConfig` (source « recherche ») si une valeur est incorrecte.

    `limite` est le nombre de résultats voulus : la demande en garde un de plus par fichier, pour savoir
    s'il en restait d'autres (« limite atteinte »)."""
    noeud = critere(regex, ignorer_casse, dans, match_texte, noms)
    debut, fin = bornes_periode(depuis, jusqua, noms)
    return DemandeRecherche(match=noeud, regles=tuple(regles), champs=tuple(champs), depuis=debut, jusqua=fin,
                            limite=limite + 1 if limite is not None else None, compter=compter)


def traduire_chemins(erreur: ErreurConfig, noms: Noms, match_donne: bool, regex_donne: bool) -> ErreurConfig:
    """Chemins de la validation du critère (`match.regex`, `rules[0]`, `fields[1]`) -> réglages d'origine."""
    def option(chemin: str) -> str:
        if chemin.startswith("rules"):
            return noms.regles + chemin[len("rules"):]
        if chemin.startswith("fields"):
            return noms.champs + chemin[len("fields"):]
        if match_donne and regex_donne:   # critère = {"all": [regex, match]}
            if chemin.startswith("match.all[1]"):
                return noms.match + chemin[len("match.all[1]"):]
            chemin = "match" + chemin[len("match.all[0]"):]   # all[0] : le nœud construit à partir de la regex
        elif match_donne:
            return noms.match + chemin[len("match"):]
        return noms.dans if chemin.endswith(".field") else noms.ignorer_casse if chemin.endswith(".ignore_case") \
            else noms.regex
    return ErreurConfig(erreur.source, [ErreurValidation(option(e.chemin), e.message) for e in erreur.erreurs],
                        erreur.tronque)


# ------------------------------------------------------------------ formulaire de l'interface

@dataclass(frozen=True)
class FormulaireRecherche:
    """Recherche demandée par l'interface : profil, fichiers (chemins ou motifs), critère."""
    profil: str
    fichiers: Tuple[str, ...]
    recursif: bool
    demande: DemandeRecherche
    limite: Optional[int]
    regex_donne: bool
    match_donne: bool
    texte_profil: Optional[str] = None   # profil en cours d'édition (onglet Règles) : lu à la place du fichier


def _texte(donnees: Mapping[str, Any], cle: str, erreurs: List[ErreurValidation]) -> Optional[str]:
    """Texte facultatif : absent, null ou vide (espaces) = non donné."""
    valeur = donnees.get(cle)
    if valeur is None:
        return None
    if not isinstance(valeur, str):
        erreurs.append(ErreurValidation(cle, "texte attendu"))
        return None
    return valeur if valeur.strip() else None


def _textes(donnees: Mapping[str, Any], cle: str, erreurs: List[ErreurValidation]) -> Tuple[str, ...]:
    """Liste de textes (les vides sont ignorés) ; un texte seul est découpé aux virgules."""
    valeur = donnees.get(cle)
    if valeur is None:
        return ()
    if isinstance(valeur, str):
        valeur = valeur.split(",")
    if not isinstance(valeur, list) or not all(isinstance(v, str) for v in valeur):
        erreurs.append(ErreurValidation(cle, "liste de textes attendue"))
        return ()
    return tuple(v.strip() for v in valeur if v.strip())


def _booleen(donnees: Mapping[str, Any], cle: str, erreurs: List[ErreurValidation]) -> bool:
    valeur = donnees.get(cle, False)
    if not isinstance(valeur, bool):
        erreurs.append(ErreurValidation(cle, "vrai ou faux attendu"))
        return False
    return valeur


def formulaire_recherche(donnees: Any) -> FormulaireRecherche:
    """Corps JSON de l'interface -> `FormulaireRecherche` ; `ErreurConfig` (source « formulaire ») qui nomme
    chaque champ fautif. Clés : `profile`, `files`, `recursive`, `regex`, `ignore_case`, `in`, `match`,
    `rules`, `fields`, `from`, `to`, `limit`, `count`."""
    if not isinstance(donnees, dict):
        raise erreur_option("(formulaire)", "objet JSON attendu", SOURCE_FORMULAIRE)
    erreurs = []  # type: List[ErreurValidation]
    profil = _texte(donnees, "profile", erreurs)
    if profil is None and not erreurs:
        erreurs.append(ErreurValidation("profile", "choisissez un profil JSON"))
    fichiers = _textes(donnees, "files", erreurs)
    if not fichiers and not any(e.chemin == "files" for e in erreurs):
        erreurs.append(ErreurValidation("files", "ajoutez au moins un fichier ou un dossier"))
    limite = donnees.get("limit")
    if limite is not None and (isinstance(limite, bool) or not isinstance(limite, int) or limite < 1):
        erreurs.append(ErreurValidation("limit", "entier ≥ 1 attendu"))
        limite = None
    recursif = _booleen(donnees, "recursive", erreurs)
    ignorer_casse = _booleen(donnees, "ignore_case", erreurs)
    compter = _booleen(donnees, "count", erreurs)
    regex, dans, match = _texte(donnees, "regex", erreurs), _texte(donnees, "in", erreurs), _texte(donnees, "match", erreurs)
    regles, champs = _textes(donnees, "rules", erreurs), _textes(donnees, "fields", erreurs)
    depuis, jusqua = _texte(donnees, "from", erreurs), _texte(donnees, "to", erreurs)
    if not erreurs:
        try:
            demande = demande_recherche(regex, ignorer_casse, dans.strip() if dans else None, match, regles, champs,
                                        depuis.strip() if depuis else None, jusqua.strip() if jusqua else None,
                                        limite, compter, NOMS_FORMULAIRE)
        except ErreurConfig as erreur:
            erreurs.extend(erreur.erreurs)
    if erreurs:
        raise ErreurConfig(SOURCE_FORMULAIRE, erreurs)
    assert profil is not None
    return FormulaireRecherche(profil.strip(), fichiers, recursif, demande, limite, regex is not None,
                               match is not None)


@dataclass(frozen=True)
class FormulaireFichiers:
    """Profil, fichiers et période d'une analyse lancée par l'interface (trajectoires...)."""
    profil: str
    fichiers: Tuple[str, ...]
    recursif: bool
    depuis: Optional[int]   # µs, inclus
    jusqua: Optional[int]   # µs, exclu


@dataclass(frozen=True)
class FormulaireAnomalies:
    """Analyse d'anomalies demandée par l'interface : formulaire commun, règles, options."""
    commun: FormulaireFichiers
    regles: Tuple[str, ...]     # vide : toutes les fenêtres et séquences du profil
    compter: bool
    sans_incomplets: bool
    details: bool               # rafales : jusqu'à `windows.GARDER_DETAILS` entrées au lieu de la première et la dernière


def formulaire_anomalies(donnees: Any) -> FormulaireAnomalies:
    """Corps JSON de l'onglet Anomalies : partie commune plus `anomaly_rules` (liste de noms), `count`,
    `no_incomplete`, `details` ; `ErreurConfig` (source « formulaire ») qui nomme chaque champ fautif."""
    erreurs = []  # type: List[ErreurValidation]
    try:
        commun = formulaire_fichiers(donnees)   # type: Optional[FormulaireFichiers]
    except ErreurConfig as erreur:
        if not isinstance(donnees, dict):
            raise
        commun = None
        erreurs.extend(erreur.erreurs)
    regles = _textes(donnees, "anomaly_rules", erreurs)
    compter = _booleen(donnees, "count", erreurs)
    sans_incomplets = _booleen(donnees, "no_incomplete", erreurs)
    details = _booleen(donnees, "details", erreurs)
    if erreurs or commun is None:
        raise ErreurConfig(SOURCE_FORMULAIRE, erreurs)
    return FormulaireAnomalies(commun, regles, compter, sans_incomplets, details)


DETAILS_PREANALYSE_MAX = 1000   # cas listés par contrôle au plus dans l'interface (la page les affiche tous)


@dataclass(frozen=True)
class FormulairePreanalyse:
    """Pré-analyse demandée par l'interface : formulaire commun, contrôles retenus, cas listés au plus."""
    commun: FormulaireFichiers
    controles: Tuple[str, ...]   # vide : tous les contrôles du profil
    details: Optional[int]       # None : `max_details` du profil


def formulaire_preanalyse(donnees: Any) -> FormulairePreanalyse:
    """Corps JSON de l'onglet Pré-analyse : partie commune plus `checks` (liste de noms) et `details`
    (entier ≥ 1 ou absent) ; `ErreurConfig` (source « formulaire ») qui nomme chaque champ fautif."""
    erreurs = []  # type: List[ErreurValidation]
    try:
        commun = formulaire_fichiers(donnees)   # type: Optional[FormulaireFichiers]
    except ErreurConfig as erreur:
        if not isinstance(donnees, dict):
            raise
        commun = None
        erreurs.extend(erreur.erreurs)
    controles = _textes(donnees, "checks", erreurs)
    details = donnees.get("details")
    if details is not None and (isinstance(details, bool) or not isinstance(details, int)
                                or not 1 <= details <= DETAILS_PREANALYSE_MAX):
        erreurs.append(ErreurValidation("details", "entier de 1 à %d attendu (cas listés par contrôle)"
                                        % DETAILS_PREANALYSE_MAX))
    if erreurs or commun is None:
        raise ErreurConfig(SOURCE_FORMULAIRE, erreurs)
    return FormulairePreanalyse(commun, controles, details)


def formulaire_fichiers(donnees: Any) -> FormulaireFichiers:
    """Partie commune du formulaire (`profile`, `files`, `recursive`, `from`, `to`) ; les autres clés sont ignorées.
    `ErreurConfig` (source « formulaire ») qui nomme chaque champ fautif."""
    if not isinstance(donnees, dict):
        raise erreur_option("(formulaire)", "objet JSON attendu", SOURCE_FORMULAIRE)
    erreurs = []  # type: List[ErreurValidation]
    profil = _texte(donnees, "profile", erreurs)
    if profil is None and not erreurs:
        erreurs.append(ErreurValidation("profile", "choisissez un profil JSON"))
    fichiers = _textes(donnees, "files", erreurs)
    if not fichiers and not any(e.chemin == "files" for e in erreurs):
        erreurs.append(ErreurValidation("files", "ajoutez au moins un fichier ou un dossier"))
    recursif = _booleen(donnees, "recursive", erreurs)
    depuis, jusqua = _texte(donnees, "from", erreurs), _texte(donnees, "to", erreurs)
    debut = fin = None  # type: Optional[int]
    if not erreurs:
        try:
            debut, fin = bornes_periode(depuis.strip() if depuis else None, jusqua.strip() if jusqua else None,
                                        NOMS_FORMULAIRE, SOURCE_FORMULAIRE)
        except ErreurConfig as erreur:
            erreurs.extend(erreur.erreurs)
    if erreurs:
        raise ErreurConfig(SOURCE_FORMULAIRE, erreurs)
    assert profil is not None
    return FormulaireFichiers(profil.strip(), fichiers, recursif, debut, fin)

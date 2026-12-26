"""Ligne de commande : analyse des arguments et appel des modules (aucune logique ici).

Sous-commandes : `check` (valide un profil), `profils` (profils retrouvables par leur nom), `run` (règles du
profil, un résultat par règle), `search` (recherche condensée sur plusieurs fichiers), `stats` (comptages,
résumés, série), `anomalies` (rafales et séquences), `pre-analyse` (contrôles « interdit » / « attendu »),
`report` (bilan, statistiques et anomalies en texte, CSV ou HTML autonome), `trajectoires` (positions et cônes)
et `interface` (serveur local et Chrome). Textes d'aide : `aide`.
"""

import argparse
import contextlib
import csv
import errno
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from typing import Any, Callable, Dict, Iterator, List, Optional, TextIO, Tuple

from analyseur_logs import __version__
from analyseur_logs.anomalies import Detecteur, filtre_anomalies, regles_anomalies
from analyseur_logs.aide import (
    AIDE_COMMANDES,
    DESCRIPTION_GENERALE,
    DESCRIPTIONS,
    EPILOGUE_GENERAL,
    PROG,
    ParseurFr,
    suggestion,
)
from analyseur_logs.profils import (
    VARIABLE as VARIABLE_PROFILS,
    avertissement_ancienne_variable,
    dossiers_profils,
    est_un_chemin,
    lister_profils,
    resoudre_profil,
)
from analyseur_logs.config import (
    VERSION_GRAMMAIRE,
    ErreurConfig,
    ErreurValidation,
    Profil,
    charger_profil_texte,
    lire_profil,
    lire_texte_profil,
)
from analyseur_logs.detection import INCOMPLET, Detection
from analyseur_logs import interaction
from analyseur_logs.ordre import Analyse, Progression, Reglages, elargir_dossiers
from analyseur_logs.parser import ErreurLecture
from analyseur_logs.recherche import DemandeRecherche, Trouvaille
from analyseur_logs.demandes import bornes_periode
from analyseur_logs.vues_json import vue_scene
from analyseur_logs.demandes import NOMS_CLI, demande_recherche, erreur_option as _erreur_option, traduire_chemins
from analyseur_logs.relecture import Relecteur
from analyseur_logs.erreurs import (
    CODE_CONFIG_INVALIDE,
    CODE_ECRITURE,
    CODE_INTERNE,
    CODE_INTERROMPU,
    CODE_OK,
    classer_erreur,
)
from analyseur_logs.execution import DemandeExecution, regles_voulues
from analyseur_logs.sections import compter, sections
from analyseur_logs.preanalyse import KO, DemandePreanalyse, controles_voulus
from analyseur_logs.verification import synthese_preanalyse
from analyseur_logs.report import (
    couleur_active,
    ecrire_csv,
    ecrire_csv_detections,
    ecrire_csv_preanalyse,
    ecrire_csv_stats,
    ecrire_csv_synthese,
    ligne_condensee,
    ligne_detection,
    lignes_bilan,
    lignes_preanalyse,
    lignes_bilan_anomalies,
    lignes_bilan_stats,
    lignes_diagnostic,
    lignes_entree_complete,
    texte_progression,
    lignes_rapport,
    lignes_stats,
    nettoyer,
    colonnes_csv_execution,
    ligne_csv_execution,
    ligne_entete_section,
    ligne_pied_section,
    lignes_bilan_run,
    lignes_trajectoires,
    lignes_bilan_trajectoires,
    ecrire_csv_trajectoires,
)
from analyseur_logs.config import cles_des_regles, date_a_millisecondes
from analyseur_logs.ordre import noms_fichiers_courts
from analyseur_logs.journal import configurer_journal, fermer_journal, journal as _journal, secondes
from analyseur_logs.provenance import construire_provenance, date_generation, ligne_commande
from analyseur_logs.rendu_html import page_html, page_html_preanalyse
from analyseur_logs.stats import DemandeStats
from analyseur_logs.synthese import construire_synthese
from analyseur_logs.signaux import ArretSignal, arret_sur_signal
from analyseur_logs.windows import GARDER_DETAILS, GARDER_EXTREMITES, GARDER_TOUT

journal = _journal()
CODE_DETECTION = 1  # anomalies --fail-on-detection : au moins une détection ; pre-analyse --fail-on-ko : un contrôle KO
PORT_INTERFACE = 47615  # `interface` : port habituel (Chrome retient les champs remplis par site, donc par port)
ATTENTE_FIN_TRAVAIL = 30  # `interface` : secondes accordées à l'analyse en cours pour s'arrêter à la fermeture
GARDER_DETAILS_RAPPORT = GARDER_DETAILS  # `report --details` : lignes gardées par rafale (rapport tenu en mémoire)
SOURCE_RECHERCHE = "recherche"
SOURCE_ANOMALIES = "anomalies"
SOURCE_STATS = "stats"
SOURCE_REPORT = "report"
SOURCE_PREANALYSE = "pre-analyse"
SOURCE_RUN = "run"
SOURCE_TRAJECTOIRES = "trajectoires"
_TAILLE = re.compile(r"([0-9]+)([KMG]?)", re.IGNORECASE)
_MULTIPLES = {"": 1, "K": 2**10, "M": 2**20, "G": 2**30}


def lire_taille(texte: str) -> int:
    """`512M`, `2G`, `64K` ou un nombre d'octets (type d'argument argparse)."""
    trouve = _TAILLE.fullmatch(texte)
    if trouve is None or int(trouve.group(1)) == 0:
        raise argparse.ArgumentTypeError("taille invalide « %s » (exemples : 512M, 2G, 65536)" % texte)
    return int(trouve.group(1)) * _MULTIPLES[trouve.group(2).upper()]


def _entier_min(minimum: int) -> Callable[[str], int]:
    def lire(texte: str) -> int:
        try:
            valeur = int(texte)
        except ValueError:
            valeur = minimum - 1
        if valeur < minimum:
            raise argparse.ArgumentTypeError("entier ≥ %d attendu (reçu « %s »)" % (minimum, texte))
        return valeur

    return lire


def construire_demande(args: argparse.Namespace) -> DemandeRecherche:
    """Critère de `search` à partir des options ; `ErreurConfig` (source « recherche ») si incorrect."""
    fields, limit = getattr(args, "fields", None), getattr(args, "limit", None)  # absents de `stats`
    if getattr(args, "in_retire", None) is not None:
        raise _erreur_option(
            "--in",
            "option retirée ; pour chercher dans un seul champ : "
            '--match \'{"field": "%s", "regex": "…"}\'' % args.in_retire,
        )
    return demande_recherche(
        args.regex,
        args.ignorer_casse,
        args.match,
        tuple(args.rule or ()),
        tuple(_liste(fields)) if fields else (),
        args.depuis,
        args.jusqua,
        limit,
        bool(getattr(args, "count", False)),
        NOMS_CLI,
    )  # `count` absent de `stats`


def _traduire_chemins(erreur: ErreurConfig, args: argparse.Namespace) -> ErreurConfig:
    """Chemins de `valider_selection` (`match.regex`, `rules[0]`) -> options de la ligne de commande."""
    stats = ("count_by", "summary", "by", "top", "max_keys", "max_buckets")  # paramètres de `stats`
    a_traduire = [e for e in erreur.erreurs if not e.chemin.startswith(stats)]
    traduites = iter(
        traduire_chemins(
            ErreurConfig(erreur.source, a_traduire),
            NOMS_CLI,
            getattr(args, "match", None) is not None,  # absents de `report`
            getattr(args, "regex", None) is not None,
        ).erreurs
    )
    resultat = []  # type: List[ErreurValidation]
    for e in erreur.erreurs:
        cle = next((c for c in stats if e.chemin.startswith(c)), None)
        resultat.append(
            ErreurValidation("--" + cle.replace("_", "-") + e.chemin[len(cle) :], e.message)
            if cle is not None
            else next(traduites)
        )
    return ErreurConfig(erreur.source, resultat, erreur.tronque)


def _critere() -> argparse.ArgumentParser:
    """Options de critère communes à `search` et `stats`."""
    critere = argparse.ArgumentParser(add_help=False)
    g = critere.add_argument_group("critère de sélection (facultatif ; les critères se combinent en ET)")
    g.add_argument(
        "--regex",
        metavar="MOTIF",
        help="expression régulière Python, cherchée dans tout le texte de l'entrée (lignes de suite "
        "comprises) ; évitez les répétitions imbriquées comme "
        "(\\w+\\s?)+, qui peuvent figer l'analyse sur certaines lignes (un avertissement les signale)",
    )
    g.add_argument("-i", dest="ignorer_casse", action="store_true", help="--regex sans tenir compte des majuscules")
    # Option retirée (2026-12-26), gardée cachée : sans elle, argparse lirait « --in » comme l'abréviation de
    # « --include » et filtrerait les fichiers sans rien dire.
    g.add_argument("--in", dest="in_retire", metavar="CHAMP", help=argparse.SUPPRESS)
    g.add_argument(
        "--rule",
        action="append",
        metavar="NOM",
        help="garde les entrées retenues par cette règle du profil (clé « rules ») ; répétable : l'une OU l'autre",
    )
    g.add_argument(
        "--match",
        metavar="JSON",
        help="condition en JSON, même syntaxe que « match » dans le profil ; exemple : "
        '\'{"field": "code", "gte": 500}\'',
    )
    return critere


def _options_performance(perf: Any) -> None:
    """Ressources d'une analyse : communes aux commandes de lecture et à `interface` (toutes ses analyses)."""
    perf.add_argument(
        "--processes",
        type=_entier_min(0),
        default=0,
        metavar="N",
        help="processus de lecture en parallèle, un par fichier (0 = automatique, 1 = séquentiel)",
    )
    perf.add_argument(
        "--memory",
        type=lire_taille,
        default=Reglages().memoire,
        metavar="TAILLE",
        help="mémoire du tri avant d'écrire sur disque : 256M, 2G... (défaut 512M)",
    )
    perf.add_argument(
        "--tmp-dir",
        metavar="DOSSIER",
        help="dossier des fichiers temporaires du tri (défaut : celui du système) ; un disque local "
        "avec de la place, jamais un partage réseau ni un dossier en mémoire (tmpfs)",
    )


def _parent() -> argparse.ArgumentParser:
    """Arguments et options communes aux sous-commandes qui analysent des fichiers."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "profil",
        help="profil JSON qui décrit le format des logs (exemple : profiles/exemple.json), ou son nom si SENTINELLE_PROFILS est défini (voir la commande « profils »)",
    )
    parent.add_argument(
        "fichiers",
        nargs="+",
        metavar="fichier",
        help="fichiers de log (jokers acceptés : app-*.log) ou dossiers (tous leurs *.log) ; "
        "plusieurs fichiers sont fusionnés et triés par date",
    )
    d = parent.add_argument_group("dossiers (si un dossier est donné à la place de fichiers)")
    d.add_argument(
        "--include",
        action="append",
        metavar="MOTIF",
        help="noms de fichiers pris dans un dossier : *.log (défaut), *.log*, app-*.txt... ; répétable",
    )
    d.add_argument("--recursive", action="store_true", help="descend aussi dans les sous-dossiers")
    p = parent.add_argument_group("période (facultatif ; seules les entrées de la période comptent)")
    p.add_argument("--from", dest="depuis", metavar="DATE", help="début de période, inclus : AAAA-MM-JJ[ HH:MM[:SS]]")
    p.add_argument("--to", dest="jusqua", metavar="DATE", help="fin de période, exclue (même format)")
    _options_performance(parent.add_argument_group("performance"))
    sortie = parent.add_argument_group("affichage")
    sortie.add_argument("--quiet", action="store_true", help="n'écrit ni progression ni bilan sur la sortie d'erreur")
    sortie.add_argument(
        "--color",
        dest="color",
        action="store_const",
        const=True,
        default=None,
        help="force les couleurs (par défaut : seulement dans un terminal)",
    )
    sortie.add_argument("--no-color", dest="color", action="store_const", const=False, help="aucune couleur")
    _option_debug(sortie)
    _option_log(sortie)
    return parent


def _option_log(groupe: Any) -> None:
    groupe.add_argument(
        "--log",
        metavar="FICHIER",
        help="ajoute à ce fichier un journal de l'exécution (version, commande, durée et débit par "
        "fichier, débordements sur disque, avertissements, code de sortie)",
    )


def _option_debug(groupe: Any) -> None:
    groupe.add_argument(
        "--debug",
        action="store_true",
        help="détail technique : journal complet sur la sortie d'erreur (sans --log) et trace en cas d'erreur "
        "interne (à joindre à un signalement)",
    )


def _options_stats(parseur: argparse.ArgumentParser) -> None:
    """Réglages des statistiques, communs à `stats` et `report`."""
    g = parseur.add_argument_group("statistiques (facultatif ; sinon les valeurs de la clé « stats » du profil)")
    g.add_argument(
        "--count-by", metavar="A,B", help="champs dont on compte les valeurs (texte ou entiers) ; exemple : level,host"
    )
    g.add_argument(
        "--summary",
        metavar="A,B",
        help="champs numériques ou durées à résumer (min, max, moyenne, percentiles) ; exemple : duree",
    )
    g.add_argument(
        "--by",
        metavar="PAS",
        help="pas de la série d'entrées par tranche de temps : 15min, 1h, 1d... (défaut 1h) ; "
        "« none » pour ne pas la calculer",
    )
    g.add_argument("--top", type=_entier_min(1), metavar="N", help="valeurs affichées par champ (défaut 10)")
    g.add_argument(
        "--max-keys",
        type=_entier_min(1),
        metavar="N",
        help="valeurs différentes gardées par champ avant de passer en comptage approché (défaut 10000)",
    )
    g.add_argument(
        "--max-buckets",
        type=_entier_min(1),
        metavar="N",
        help="tranches de temps gardées au plus dans la série (défaut 100000)",
    )


_ORDRE_GROUPES = (
    "arguments obligatoires",
    "interface",
    "règles",
    "critère",
    "résultat",
    "statistiques",
    "anomalies",
    "pré-analyse",
    "rapport",
    "période",
    "dossiers",
    "performance",
    "affichage",
    "aide",
)


def _ordonner_groupes(parseur: ParseurFr) -> None:
    """Dans l'aide, ce qui sert le plus (critère, résultat) avant les réglages (performance, affichage)."""

    def rang(groupe: Any) -> int:
        for i, debut in enumerate(_ORDRE_GROUPES):
            if (groupe.title or "").startswith(debut):
                return i
        return len(_ORDRE_GROUPES)

    parseur.trier_groupes(rang)


def _sous_commande(sous: Any, nom: str, parents: List[argparse.ArgumentParser]) -> ParseurFr:
    description, epilogue = DESCRIPTIONS[nom]
    return sous.add_parser(nom, parents=parents, help=AIDE_COMMANDES[nom], description=description, epilog=epilogue)


def texte_version() -> str:
    return "%s %s (Python %s, grammaire de profil %d)" % (
        PROG,
        __version__,
        ".".join(str(n) for n in sys.version_info[:3]),
        VERSION_GRAMMAIRE,
    )


def construire_parseur() -> argparse.ArgumentParser:
    parseur = ParseurFr(prog=PROG, description=DESCRIPTION_GENERALE, epilog=EPILOGUE_GENERAL)
    parseur.add_argument(
        "--version", action="version", version=texte_version(), help="affiche la version de l'outil et quitte"
    )
    sous = parseur.add_subparsers(dest="commande", metavar="COMMANDE", title="commandes", parser_class=ParseurFr)
    sous.required = True
    check = _sous_commande(sous, "check", [])
    check.add_argument("profil", help="profil JSON à vérifier (chemin, ou nom d'un profil de SENTINELLE_PROFILS)")
    g_check = check.add_argument_group("affichage")
    _option_debug(g_check)
    _option_log(g_check)
    check.set_defaults(fonction=commande_check)

    profils = _sous_commande(sous, "profils", [])
    profils.set_defaults(fonction=commande_profils)

    run = _sous_commande(sous, "run", [_parent()])
    g = run.add_argument_group("règles")
    g.add_argument(
        "--rule",
        action="append",
        metavar="NOM",
        help="règle du profil à exécuter, de n'importe quel type ; répétable ; les sections suivent cet "
        "ordre (défaut : toutes, dans l'ordre du profil)",
    )
    g.add_argument(
        "--fields",
        metavar="A,B,C",
        help="champs affichés pour les règles d'entrée (défaut : avec --rule, les champs extraits par ces "
        "règles puis la première ligne ; sinon ceux de la clé « search » du profil, "
        "sinon la première ligne de l'entrée)",
    )
    g.add_argument("--full", action="store_true", help="règles d'entrée : affiche l'entrée entière (pile d'appels...)")
    g.add_argument(
        "--limit",
        type=_entier_min(1),
        metavar="N",
        help="n'affiche que les N premiers résultats de chaque règle (les totaux restent exacts)",
    )
    g.add_argument(
        "--details", action="store_true", help="rafales : toutes les lignes (défaut : la première et la dernière)"
    )
    g.add_argument(
        "--no-incomplete",
        dest="sans_incomplets",
        action="store_true",
        help="n'affiche pas les « incomplets » des séquences",
    )
    g.add_argument("--count", action="store_true", help="affiche seulement le nombre de résultats de chaque règle")
    g.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="n'interroge pas avant d'afficher un très grand nombre de résultats dans le terminal",
    )
    g.add_argument("--format", choices=("texte", "csv"), default="texte", help="texte (défaut) ou csv pour un tableur")
    run.set_defaults(fonction=commande_run)

    search = _sous_commande(sous, "search", [_parent(), _critere()])
    g = search.add_argument_group("résultat")
    g.add_argument(
        "--fields",
        metavar="A,B,C",
        help="champs à afficher après fichier:ligne (défaut : avec --rule, les champs extraits par ces "
        "règles puis la première ligne ; sinon ceux de la clé « search » du profil, "
        "sinon la première ligne de l'entrée)",
    )
    g.add_argument(
        "--full",
        action="store_true",
        help="affiche l'entrée entière (pile d'appels...) ; le fichier est relu à la ligne trouvée, "
        "pour les seuls résultats affichés",
    )
    g.add_argument(
        "--limit",
        type=_entier_min(1),
        metavar="N",
        help="n'affiche que les N entrées les plus anciennes (plus rapide : le reste n'est pas trié)",
    )
    g.add_argument("--count", action="store_true", help="affiche seulement le nombre de résultats")
    g.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="n'interroge pas avant d'afficher un très grand nombre de résultats dans le terminal",
    )
    g.add_argument("--format", choices=("texte", "csv"), default="texte", help="texte (défaut) ou csv pour un tableur")
    search.set_defaults(fonction=commande_search)

    stats = _sous_commande(sous, "stats", [_parent(), _critere()])
    _options_stats(stats)
    stats.add_argument_group("résultat").add_argument(
        "--format", choices=("texte", "csv"), default="texte", help="texte (défaut) ou csv pour un tableur"
    )
    stats.set_defaults(fonction=commande_stats)

    anomalies = _sous_commande(sous, "anomalies", [_parent()])
    g = anomalies.add_argument_group("anomalies")
    g.add_argument(
        "--rule",
        action="append",
        metavar="NOM",
        help="règle de fenêtre ou de séquence du profil à appliquer ; répétable (défaut : toutes)",
    )
    g.add_argument(
        "--details", action="store_true", help="toutes les lignes d'une rafale (défaut : la première et la dernière)"
    )
    g.add_argument(
        "--no-incomplete",
        dest="sans_incomplets",
        action="store_true",
        help="n'affiche pas les « incomplets » (délai encore ouvert à la fin des fichiers)",
    )
    g.add_argument("--count", action="store_true", help="affiche seulement le nombre de détections par règle")
    g.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="n'interroge pas après un grand nombre de détections affichées dans le terminal",
    )
    g.add_argument(
        "--fail-on-detection",
        action="store_true",
        help="code de sortie 1 s'il y a au moins une détection (rafale, suivi ou manque ; "
        "les incomplets ne comptent pas)",
    )
    g.add_argument("--format", choices=("texte", "csv"), default="texte", help="texte (défaut) ou csv pour un tableur")
    anomalies.set_defaults(fonction=commande_anomalies)

    preanalyse = _sous_commande(sous, "pre-analyse", [_parent()])
    g = preanalyse.add_argument_group("pré-analyse")
    g.add_argument(
        "--only",
        action="append",
        metavar="NOM",
        help="contrôle du profil à appliquer (clé « preanalyse.checks ») ; répétable (défaut : tous)",
    )
    g.add_argument(
        "--details",
        type=_entier_min(1),
        metavar="N",
        help="cas listés au plus par contrôle non OK (défaut : « max_details » du profil, 10)",
    )
    g.add_argument(
        "--fail-on-ko",
        action="store_true",
        help="code de sortie 1 si au moins un contrôle est KO (INCERTAIN ne compte pas)",
    )
    g.add_argument(
        "--format",
        choices=("texte", "csv", "html"),
        default="texte",
        help="texte (défaut), csv pour un tableur ou html (une page autonome, sans script ni ressource "
        "externe) ; csv et html portent la provenance (profil, empreinte, commande, fichiers)",
    )
    g.add_argument(
        "-o",
        "--output",
        metavar="FICHIER",
        help="écrit le résultat dans ce fichier au lieu de la sortie standard (remplacé d'un bloc : "
        "jamais à moitié écrit)",
    )
    preanalyse.set_defaults(fonction=commande_preanalyse)

    report = _sous_commande(sous, "report", [_parent()])
    g = report.add_argument_group("rapport")
    g.add_argument(
        "--format",
        choices=("texte", "csv", "html"),
        default="texte",
        help="texte (défaut), csv ou html (une page autonome, sans script ni ressource externe)",
    )
    g.add_argument(
        "-o",
        "--output",
        metavar="FICHIER",
        help="écrit le rapport dans ce fichier au lieu de la sortie standard (remplacé d'un bloc : "
        "jamais à moitié écrit)",
    )
    g.add_argument(
        "--rule",
        action="append",
        metavar="NOM",
        help="règle d'anomalies (fenêtre ou séquence) à inclure ; répétable (défaut : toutes)",
    )
    g.add_argument(
        "--no-incomplete",
        dest="sans_incomplets",
        action="store_true",
        help="ne liste pas les « incomplets » de fin de fichiers",
    )
    g.add_argument(
        "--details",
        action="store_true",
        help="les lignes d'une rafale (%d au plus : les premières puis la dernière ; le rapport est tenu en mémoire)"
        % GARDER_DETAILS_RAPPORT,
    )
    g.add_argument(
        "--max-detections",
        type=_entier_min(1),
        default=1000,
        metavar="N",
        help="détections listées par règle ; le total reste exact (défaut 1000)",
    )
    _options_stats(report)
    report.set_defaults(fonction=commande_report)

    trajectoires = _sous_commande(sous, "trajectoires", [_parent()])
    g = trajectoires.add_argument_group("résultat")
    g.add_argument(
        "--format",
        choices=("texte", "csv", "json"),
        default="texte",
        help="texte (défaut), csv (une ligne par entité) ou json (la scène complète : points gardés et cônes)",
    )
    g.add_argument(
        "-o",
        "--output",
        metavar="FICHIER",
        help="écrit le résultat dans ce fichier au lieu de la sortie standard (remplacé d'un bloc)",
    )
    trajectoires.set_defaults(fonction=commande_trajectoires)

    interface = _sous_commande(sous, "interface", [])
    g = interface.add_argument_group("interface")
    g.add_argument(
        "--port",
        type=_port,
        default=None,
        metavar="N",
        help="port d'écoute sur 127.0.0.1 (défaut : %d, toujours le même pour que Chrome retrouve les "
        "champs déjà remplis ; un port libre s'il est pris ; 0 = un port libre)" % PORT_INTERFACE,
    )
    g.add_argument(
        "--no-browser",
        dest="sans_navigateur",
        action="store_true",
        help="n'ouvre pas Chrome : affiche seulement l'adresse à ouvrir",
    )
    g.add_argument(
        "--browser",
        dest="navigateur",
        metavar="CHROME",
        help="nom ou chemin de Chrome (défaut : google-chrome, google-chrome-stable, chromium...)",
    )
    _options_performance(interface.add_argument_group("performance (toutes les analyses lancées depuis la page)"))
    g_affichage = interface.add_argument_group("affichage")
    _option_debug(g_affichage)
    _option_log(g_affichage)
    interface.set_defaults(fonction=commande_interface)
    for sous_parseur in (check, run, search, stats, anomalies, preanalyse, report, trajectoires, interface):
        _ordonner_groupes(sous_parseur)
    return parseur


def _port(texte: str) -> int:
    try:
        valeur = int(texte)
    except ValueError:
        raise argparse.ArgumentTypeError("« %s » n'est pas un numéro de port" % texte)
    if not 0 <= valeur <= 65535:
        raise argparse.ArgumentTypeError("port hors de 0..65535 : %d" % valeur)
    return valeur


def commande_interface(args: argparse.Namespace) -> int:
    """Serveur de l'interface sur 127.0.0.1 jusqu'à « Quitter », Ctrl+C ou un signal d'arrêt."""
    from analyseur_logs import navigateur
    from analyseur_logs.api import Api
    from analyseur_logs.serveur import ServeurLocal, StatiqueManquant  # import différé : seul module réseau

    port = PORT_INTERFACE if args.port is None else args.port
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    if args.tmp_dir is not None and not os.path.isdir(args.tmp_dir):  # au lancement, pas à la première analyse
        _ecrire_erreur("--tmp-dir : dossier temporaire introuvable : %s" % args.tmp_dir)
        return CODE_ECRITURE
    try:
        try:
            serveur = ServeurLocal(port, api=Api(os.environ, reglages))
        except OSError:
            if args.port is not None:
                raise
            # Port habituel pris (autre utilisateur de la VM, interface déjà ouverte) : un port libre. Chrome
            # range ce qu'il retient par port : les champs remplis la dernière fois ne seront pas proposés.
            _avertir(
                "port %d déjà pris : port libre choisi (les champs retenus par Chrome ne seront pas "
                "proposés cette fois)" % PORT_INTERFACE
            )
            port = 0
            serveur = ServeurLocal(0, api=Api(os.environ, reglages))
    except StatiqueManquant as erreur:  # avant OSError : rien à voir avec le port
        journal.error("interface : %s", erreur)
        _ecrire_erreur(str(erreur))
        return CODE_INTERNE
    except OSError as erreur:
        journal.error("interface : port %d indisponible : %s", port, erreur)
        _ecrire_erreur(
            "impossible d'écouter sur 127.0.0.1:%d : %s%s"
            % (port, erreur.strerror or erreur, " (port déjà pris ? essayez sans --port)" if port else "")
        )
        return CODE_ECRITURE
    ouverture = navigateur.Ouverture()
    try:
        url_ouverture = serveur.gardien.url_ouverture
        journal.info("interface : écoute sur %s", serveur.gardien.url)
        for message in serveur.api.avertissements():  # mêmes textes que le bandeau de la page
            journal.warning("interface : %s", message)
            _avertir(message)
        if not args.sans_navigateur:
            ouverture = navigateur.ouvrir(url_ouverture, args.navigateur, os.environ)
            if ouverture.raison is not None:
                _avertir(ouverture.raison)
            else:
                journal.info("interface : Chrome lancé")
        if args.sans_navigateur or ouverture.raison is not None:
            _ecrire_erreur("ouvrez cette adresse dans Chrome, sur cette machine (valable une fois) :")
            print(url_ouverture, flush=True)
        _ecrire_erreur("interface sur %s ; arrêt : bouton « Quitter » de la page, ou Ctrl+C ici" % serveur.gardien.url)
        try:
            serveur.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            journal.info("interface : arrêtée par Ctrl+C")
            _ecrire_erreur("interface arrêtée")
            return CODE_INTERROMPU
        except ArretSignal as arret:  # message propre à l'interface (pas de « fichiers temporaires »)
            journal.info("interface : arrêtée par %s", arret.nom)
            _ecrire_erreur("interface arrêtée (%s)" % arret.nom)
            return arret.code
        journal.info("interface : arrêtée par la page")
        _ecrire_erreur("interface arrêtée")
        return CODE_OK
    finally:
        serveur.server_close()
        if not serveur.api.fermer(ATTENTE_FIN_TRAVAIL):  # analyse en cours : annulée, fichiers temporaires nettoyés
            _avertir(
                "l'analyse en cours ne s'est pas arrêtée en %d s ; ses fichiers temporaires seront purgés au "
                "prochain lancement" % ATTENTE_FIN_TRAVAIL
            )
        navigateur.fermer_chrome(ouverture.processus)
        if ouverture.session is not None:  # dossier privé (0700) de la page d'ouverture
            shutil.rmtree(ouverture.session, ignore_errors=True)


def commande_trajectoires(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _trajectoires(args))


def _trajectoires(args: argparse.Namespace) -> int:
    from analyseur_logs import trajectoires

    texte = lire_texte_profil(args.profil)
    profil = charger_profil_texte(texte, args.profil)
    trajectoires.parametres(profil)  # profil sans section : erreur avant toute lecture
    depuis, jusqua = bornes_periode(args.depuis, args.jusqua, NOMS_CLI, SOURCE_TRAJECTOIRES)
    fichiers = _fichiers(args)
    _refuser_sortie_sur_entree(fichiers, args.profil, args.output, SOURCE_TRAJECTOIRES)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    _sortie_tolerante()
    scene, bilan = trajectoires.analyser(
        fichiers, texte, args.profil, reglages, depuis, jusqua, progression=_progression(args.quiet), avertir=_avertir
    )
    _effacer_progression(args.quiet)
    avec_ms = date_a_millisecondes(profil)
    with _flux_sortie(args.output) as sortie:
        if args.format == "json":
            json.dump(vue_scene(scene), sortie, ensure_ascii=False)
            sortie.write("\n")
        elif args.format == "csv":
            ecrire_csv_trajectoires(scene, sortie, avec_ms)
        else:
            for ligne in lignes_trajectoires(scene, avec_ms):
                print(nettoyer(ligne), file=sortie)
    if not args.quiet:
        for ligne in lignes_bilan_trajectoires(scene, bilan):
            print(ligne, file=sys.stderr)
    return CODE_OK


def commande_profils(args: argparse.Namespace) -> int:
    _sortie_tolerante()
    ancienne = avertissement_ancienne_variable(os.environ)
    if ancienne:
        _avertir(ancienne)
    dossiers = dossiers_profils(os.environ)
    if not dossiers:
        print(
            "aucun dossier de profils : %s n'est pas définie.\nExemple : export %s=/dossier/des/profils (à mettre "
            "dans ~/.bashrc)" % (VARIABLE_PROFILS, VARIABLE_PROFILS)
        )
        return 0
    print("dossiers cherchés (dans l'ordre) :")
    for dossier in dossiers:
        print("  %s%s" % (dossier, "" if os.path.isdir(dossier) else "  (introuvable)"))
    trouves = lister_profils(os.environ)
    if not trouves:
        print("aucun profil (*.json) dans ces dossiers")
        return 0
    print("profils :")
    for nom, chemin, masque in trouves:
        print("  %s  %s%s" % (nom, chemin, "  (masqué par %s)" % masque if masque else ""))
    return 0


def commande_check(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _check(args))


def _check(args: argparse.Namespace) -> int:
    _sortie_tolerante()
    lu = lire_profil(args.profil)
    profil = charger_profil_texte(lu.texte, args.profil)
    print("%s : profil valide (« %s », %d règle(s))" % (args.profil, nettoyer(profil.name), len(profil.rules)))
    if profil.preanalyse is not None:
        print("  %d contrôle(s) de pré-analyse" % len(profil.preanalyse.controles))
    print("  empreinte SHA-256 : %s" % lu.sha256)  # comparable à `sha256sum` sur la machine qui a produit un rapport
    for avertissement in profil.avertissements:  # le profil reste valide : code 0
        print("%s: %s : avertissement : %s" % (args.profil, avertissement.chemin, avertissement.message))
    return CODE_OK


def _sortie_tolerante() -> None:
    """Un caractère inencodable (« — », « ≈ » sur un terminal étroit) ne doit pas arrêter la sortie ni donner de trace."""
    reconfigurer = getattr(sys.stdout, "reconfigure", None)
    if reconfigurer is not None:
        reconfigurer(errors="replace")


def _effacer_progression(quiet: bool) -> None:
    """Efface la ligne de progression (terminal seulement) avant d'écrire les résultats."""
    if sys.stderr.isatty() and not quiet:
        sys.stderr.write("\r\x1b[K")


def _progression(quiet: bool) -> Optional[Callable[[Progression], None]]:
    """Progression sur la sortie d'erreur, seulement si c'est un terminal."""
    if quiet or not sys.stderr.isatty():
        return None

    depart = time.monotonic()
    dernier = [0.0]  # heure de la dernière écriture : au plus 4 par seconde

    def afficher(p: Progression) -> None:
        if p.phase != "lecture":  # la fusion se déroule pendant l'affichage des résultats : pas de mélange
            return
        maintenant = time.monotonic()
        if maintenant - dernier[0] < 0.25 and p.fichiers_finis < p.fichiers_total:
            return
        dernier[0] = maintenant
        sys.stderr.write("\r\x1b[K" + texte_progression(p, maintenant - depart))
        sys.stderr.flush()

    return afficher


def _limiter(flux: Iterator[Trouvaille], limite: Optional[int], etat: List[bool]) -> Iterator[Trouvaille]:
    """Au plus `limite` résultats ; `etat[0]` devient vrai s'il en restait d'autres."""
    if limite is None:
        yield from flux
        return
    for n, t in enumerate(flux):
        if n >= limite:
            etat[0] = True
            return
        yield t


def commande_search(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _search(args))


def _search(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    if args.full and args.count:
        raise _erreur_option("--full", "incompatible avec --count (rien n'est affiché)")
    demande = construire_demande(args)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    try:
        analyse = Analyse(
            _fichiers(args),
            texte,
            args.profil,
            reglages,
            progression=_progression(args.quiet),
            avertir=_avertir,
            recherche=demande,
        )
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source == SOURCE_RECHERCHE else erreur
    _sortie_tolerante()
    with analyse as a:
        bilan = a.lire()
        recherche = a.recherche
        if recherche is None:
            raise RuntimeError("analyse créée sans recherche")
        _effacer_progression(args.quiet)
        limite_atteinte = [False]
        if not args.count and not args.yes and interaction.est_interactif():
            seuil = interaction.SEUIL_ENTREES_COMPLETES if args.full else interaction.SEUIL_RESULTATS
            a_afficher = bilan.evenements if args.limit is None else min(bilan.evenements, args.limit)
            if a_afficher > seuil:
                choix = interaction.demander_affichage(a_afficher)
                if choix == interaction.ANNULER:
                    print(
                        "affichage annulé : %s résultats trouvés (--limit N pour n'en voir que N, --count pour les "
                        "compter, > fichier pour les enregistrer)" % interaction.espaces(a_afficher),
                        file=sys.stderr,
                    )
                    return CODE_OK
                if choix == interaction.PREMIERS_SEULS:
                    args.limit = interaction.PREMIERS
        if args.count:
            trouvees = bilan.evenements if args.limit is None else min(bilan.evenements, args.limit)
            limite_atteinte[0] = args.limit is not None and bilan.evenements > args.limit
            print(trouvees)
        else:
            noms = noms_fichiers_courts(a.fichiers)
            avec_ms = date_a_millisecondes(a.profil)
            flux = _limiter(a.trouvailles(), args.limit, limite_atteinte)
            relecteur = Relecteur(a.profil) if args.full else None
            if args.format == "csv":
                entree = None  # type: Optional[Callable[[Trouvaille], str]]
                if relecteur is not None:
                    entree = lambda t: "\n".join(relecteur.entree(a.fichiers[t.fichier], t.lineno)[0])  # noqa: E731
                trouvees = ecrire_csv(flux, sys.stdout, noms, recherche.champs, recherche.types, avec_ms, entree=entree)
            else:
                couleur = couleur_active(args.color, sys.stdout, os.environ)
                trouvees = 0
                for t in flux:
                    if relecteur is None:
                        print(ligne_condensee(t, recherche.champs, recherche.types, noms[t.fichier], avec_ms, couleur))
                    else:
                        lignes, tronquee = relecteur.entree(a.fichiers[t.fichier], t.lineno)
                        for ligne in lignes_entree_complete(
                            t,
                            recherche.champs,
                            recherche.types,
                            noms[t.fichier],
                            lignes,
                            tronquee,
                            avec_ms,
                            couleur,
                            a.profil.max_entry_lines,
                        ):
                            print(ligne)
                    trouvees += 1
        sys.stdout.flush()
    if not args.quiet:
        for ligne in lignes_bilan(bilan, trouvees, limite_atteinte[0]):
            print(ligne, file=sys.stderr)
    return CODE_OK


def _fichiers(args: argparse.Namespace) -> List[str]:
    """Fichiers à analyser : les dossiers donnés sont remplacés par leurs fichiers de log."""
    return elargir_dossiers(args.fichiers, args.include, args.recursive)


def _liste(texte: str) -> List[str]:
    return [c.strip() for c in texte.split(",") if c.strip()]


def _parametres_stats(args: argparse.Namespace) -> Dict[str, Any]:
    """Seulement les paramètres donnés sur la ligne de commande (le reste vient du profil, puis des défauts)."""
    parametres = {}  # type: Dict[str, Any]
    if args.count_by is not None:
        parametres["count_by"] = _liste(args.count_by)
    if args.summary is not None:
        parametres["summary"] = _liste(args.summary)
    if args.by is not None:
        parametres["by"] = None if args.by.strip().lower() == "none" else args.by
    for cle in ("top", "max_keys", "max_buckets"):
        if getattr(args, cle) is not None:
            parametres[cle] = getattr(args, cle)
    return parametres


def commande_stats(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _stats(args))


def _stats(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    critere = construire_demande(args)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    try:
        analyse = Analyse(
            _fichiers(args),
            texte,
            args.profil,
            reglages,
            progression=_progression(args.quiet),
            avertir=_avertir,
            stats=DemandeStats(critere, _parametres_stats(args)),
        )
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source in (SOURCE_RECHERCHE, SOURCE_STATS) else erreur
    _sortie_tolerante()
    with analyse as a:
        bilan = a.lire()
        calcul, agregat = a.calcul_stats, bilan.agregat
        if calcul is None or agregat is None:
            raise RuntimeError("analyse créée sans statistiques")
        _effacer_progression(args.quiet)
        if args.format == "csv":
            ecrire_csv_stats(agregat, calcul.params, calcul.types, sys.stdout)
        else:
            for ligne in lignes_stats(agregat, calcul.params, calcul.types):
                print(ligne)
        sys.stdout.flush()
    if not args.quiet:
        for ligne in lignes_bilan_stats(bilan, agregat, critere.depuis is not None or critere.jusqua is not None):
            print(ligne, file=sys.stderr)
    return CODE_OK


def _regles_anomalies(
    profil: Profil, noms: Optional[List[str]], exiger: bool = True, source: str = SOURCE_ANOMALIES
) -> List[str]:
    """Règles à appliquer : celles demandées par `--rule` (fenêtres et séquences seulement), sinon toutes.
    Sans aucune règle de ce genre dans le profil : erreur, ou liste vide si `exiger` est faux (`report`)."""
    return regles_anomalies(profil, noms, source, "--rule", exiger)


@contextlib.contextmanager
def _flux_sortie(chemin: Optional[str]) -> Iterator[TextIO]:
    """Sortie standard, ou un fichier remplacé d'un bloc : écrit dans un temporaire du même dossier puis
    `os.replace` (un rapport n'est jamais à moitié écrit ; le temporaire est supprimé en cas d'erreur)."""
    if chemin is None:
        yield sys.stdout
        return
    dossier = os.path.dirname(os.path.abspath(chemin))
    if not os.path.isdir(dossier):
        raise OSError(errno.ENOENT, "dossier de sortie introuvable", dossier)
    try:
        descripteur, temporaire = tempfile.mkstemp(prefix=".rapport-", suffix=".tmp", dir=dossier)
    except OSError as erreur:  # le message doit citer la cible, pas le nom du temporaire
        raise OSError(erreur.errno, erreur.strerror or "écriture impossible", chemin)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8", errors="replace", newline="\n") as f:
            yield f
        masque = os.umask(0)
        os.umask(masque)
        try:
            os.chmod(temporaire, 0o666 & ~masque)  # mkstemp crée en 0600 : droits d'un fichier ordinaire
        except OSError:
            pass  # certains partages refusent chmod : le rapport reste valable
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except OSError:
            pass
        raise


def commande_report(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _report(args))


def _genere_le() -> str:
    return date_generation()  # SOURCE_DATE_EPOCH la fixe ; les tests remplacent cette fonction


def _report(args: argparse.Namespace) -> int:
    lu = lire_profil(args.profil)
    texte = lu.texte
    profil = charger_profil_texte(texte, args.profil)
    regles = _regles_anomalies(profil, args.rule, exiger=False, source=SOURCE_REPORT)
    depuis, jusqua = bornes_periode(args.depuis, args.jusqua, NOMS_CLI, SOURCE_REPORT)
    filtre = filtre_anomalies(profil, regles, depuis, jusqua)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    fichiers = _fichiers(args)
    _refuser_sortie_sur_entree(fichiers, args.profil, args.output, SOURCE_REPORT)
    _sortie_tolerante()
    try:
        analyse = Analyse(
            fichiers,
            texte,
            args.profil,
            reglages,
            progression=_progression(args.quiet),
            avertir=_avertir,
            filtre=filtre,
            stats=DemandeStats(DemandeRecherche(depuis=depuis, jusqua=jusqua), _parametres_stats(args)),
        )
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source == SOURCE_STATS else erreur
    with analyse as a:
        bilan = a.lire()
        calcul = a.calcul_stats
        if calcul is None:
            raise RuntimeError("analyse créée sans statistiques")
        _effacer_progression(args.quiet)
        noms = noms_fichiers_courts(a.fichiers)
        synthese = construire_synthese(
            a,
            bilan,
            a.profil,
            calcul.params,
            calcul.types,
            Detecteur(a.profil, regles, GARDER_DETAILS_RAPPORT if args.details else GARDER_EXTREMITES)
            if regles
            else None,
            regles,
            jusqua,
            args.sans_incomplets,
            args.max_detections,
            noms,
            date_a_millisecondes(a.profil),
            depuis is not None or jusqua is not None,
            cles_des_regles(a.profil),
        )
        synthese.provenance = construire_provenance(
            getattr(args, "ligne_commande", []),
            os.getcwd(),
            args.profil,
            lu.sha256,
            a.profil.version,
            [(chemin, s.octets_total, s.modifie_ns) for chemin, s in zip(a.fichiers, bilan.par_fichier)],
            _genere_le(),
        )
    with _flux_sortie(args.output) as sortie:
        if args.format == "csv":
            ecrire_csv_synthese(synthese, sortie)
        elif args.format == "html":
            sortie.write(page_html(synthese))
        else:
            couleur = args.output is None and couleur_active(args.color, sys.stdout, os.environ)
            for ligne in lignes_rapport(synthese, couleur, args.details):
                sortie.write(ligne + "\n")
        sortie.flush()
    if not args.quiet:
        for ligne in lignes_rapport_resume(synthese, args.output):
            print(ligne, file=sys.stderr)
    return CODE_OK


def lignes_rapport_resume(synthese: Any, sortie: Optional[str]) -> List[str]:
    """Ce qui s'affiche sur la sortie d'erreur une fois le rapport écrit."""
    lignes = []  # type: List[str]
    if sortie is not None:
        lignes.append("rapport écrit dans %s" % sortie)
    lignes.append(
        "%d détection(s), %d entrée(s) comptée(s), %d fichier(s)"
        % (synthese.total_detections(), synthese.agregat.entrees, len(synthese.bilan.fichiers))
    )
    return lignes


def commande_anomalies(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _anomalies(args))


def _surveiller(flux: Iterator[Detection], arrete: List[bool]) -> Iterator[Detection]:
    """Dans un terminal, demande une fois s'il faut continuer après `SEUIL_RESULTATS` détections affichées
    (leur nombre total n'est pas connu d'avance). `arrete[0]` devient vrai si l'utilisateur arrête."""
    if not interaction.est_interactif():
        yield from flux
        return
    for n, d in enumerate(flux, 1):
        if n == interaction.SEUIL_RESULTATS + 1 and not interaction.continuer_apres(interaction.SEUIL_RESULTATS):
            arrete[0] = True
            return
        yield d


def _anomalies(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    profil = charger_profil_texte(texte, args.profil)
    choisies = _regles_anomalies(profil, args.rule)
    depuis, jusqua = bornes_periode(args.depuis, args.jusqua, NOMS_CLI, SOURCE_ANOMALIES)
    filtre = filtre_anomalies(profil, choisies, depuis, jusqua)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    _sortie_tolerante()
    with Analyse(
        _fichiers(args),
        texte,
        args.profil,
        reglages,
        progression=_progression(args.quiet),
        avertir=_avertir,
        filtre=filtre,
    ) as a:
        bilan = a.lire()
        _effacer_progression(args.quiet)
        detecteur = Detecteur(a.profil, choisies, GARDER_TOUT if args.details else GARDER_EXTREMITES)
        cles = cles_des_regles(a.profil)
        noms = noms_fichiers_courts(a.fichiers)
        avec_ms = date_a_millisecondes(a.profil)
        arrete = [False]
        flux = detecteur.flux(a, jusqua, args.sans_incomplets)  # type: Iterator[Detection]
        if not args.count and not args.yes:
            flux = _surveiller(flux, arrete)
        if args.count:
            for _ in flux:
                pass
            for nom, n in detecteur.detections.items():
                print("%s : %d" % (nom, n))
        elif args.format == "csv":
            ecrire_csv_detections(flux, sys.stdout, cles, noms, avec_ms, args.details)
        else:
            couleur = couleur_active(args.color, sys.stdout, os.environ)
            separe = False
            for d in flux:
                if d.genre == INCOMPLET and not separe:
                    print("--- incomplets : délai encore ouvert à la fin des fichiers ---")
                    separe = True
                print(ligne_detection(d, cles, noms, avec_ms, couleur, args.details))
        sys.stdout.flush()
        total = sum(detecteur.detections.values())
        complet = a.complet and not arrete[0]
    if arrete[0]:
        print(
            "affichage arrêté à votre demande après %s détections ; le bilan ci-dessous est partiel (--yes pour tout "
            "afficher sans question, > fichier pour les enregistrer)"
            % interaction.espaces(interaction.SEUIL_RESULTATS),
            file=sys.stderr,
        )
    if not args.quiet:
        for ligne in lignes_bilan_anomalies(
            bilan,
            detecteur.detections,
            detecteur.incomplets,
            detecteur.evictions,
            detecteur.debordements,
            detecteur.then_seuls,
            not args.sans_incomplets,
        ):
            print(ligne, file=sys.stderr)
    return CODE_DETECTION if args.fail_on_detection and total and complet else CODE_OK


def commande_run(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _run(args))


def _run(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    profil = charger_profil_texte(texte, args.profil)
    if args.full and args.count:
        raise _erreur_option("--full", "incompatible avec --count (rien n'est affiché)", SOURCE_RUN)
    regles = regles_voulues(profil, args.rule, SOURCE_RUN)
    depuis, jusqua = bornes_periode(args.depuis, args.jusqua, NOMS_CLI, SOURCE_RUN)
    champs = tuple(c.strip() for c in args.fields.split(",") if c.strip()) if args.fields else ()
    demande = DemandeExecution(regles, champs, depuis, jusqua, args.count, args.limit)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    _sortie_tolerante()
    with Analyse(
        _fichiers(args),
        texte,
        args.profil,
        reglages,
        progression=_progression(args.quiet),
        avertir=_avertir,
        execution=demande,
    ) as a:
        bilan = a.lire()
        calcul = a.calcul_execution
        if calcul is None or a.retenues is None:
            raise RuntimeError("analyse créée sans exécution de règles")
        _effacer_progression(args.quiet)
        if not args.count and not args.yes and interaction.est_interactif():
            seuil = interaction.SEUIL_ENTREES_COMPLETES if args.full else interaction.SEUIL_RESULTATS
            a_afficher = sum(min(n, args.limit) if args.limit is not None else n for n in a.retenues.par_regle.values())
            if a_afficher > seuil:
                choix = interaction.demander_affichage(a_afficher)
                if choix == interaction.ANNULER:
                    print(
                        "affichage annulé : %s résultats trouvés (--limit N pour n'en voir que N par règle, --count "
                        "pour les compter, > fichier pour les enregistrer)" % interaction.espaces(a_afficher),
                        file=sys.stderr,
                    )
                    return CODE_OK
                if choix == interaction.PREMIERS_SEULS:
                    args.limit = interaction.PREMIERS
        noms = noms_fichiers_courts(a.fichiers)
        avec_ms = date_a_millisecondes(a.profil)
        cles = cles_des_regles(a.profil)
        resumes = []  # type: List[Any]
        arrete = [False]
        if args.count:
            for section in compter(a, calcul, jusqua, args.sans_incomplets):
                print("%s : %d" % (section.regle, section.total))
                resumes.append(section)
        else:
            _afficher_run(args, a, calcul, noms, avec_ms, cles, jusqua, resumes, arrete)
        sys.stdout.flush()
    if arrete[0]:
        print(
            "affichage arrêté à votre demande après %s résultats ; le bilan ci-dessous est partiel (--yes pour tout "
            "afficher sans question, > fichier pour les enregistrer)"
            % interaction.espaces(interaction.SEUIL_RESULTATS),
            file=sys.stderr,
        )
    if not args.quiet:
        for ligne in lignes_bilan_run(bilan, resumes):
            print(ligne, file=sys.stderr)
    return CODE_OK


def _afficher_run(
    args: argparse.Namespace,
    a: Analyse,
    calcul: Any,
    noms: List[str],
    avec_ms: bool,
    cles: Any,
    jusqua: Optional[int],
    resumes: List[Any],
    arrete: List[bool],
) -> None:
    """Écrit les sections de `run` (texte ou CSV) au fil de leur lecture ; `resumes` reçoit chaque section."""
    csv_ecrivain = None
    relecteur = Relecteur(a.profil) if args.full else None
    couleur = couleur_active(args.color, sys.stdout, os.environ)
    champs, types = calcul.champs, calcul.types
    if args.format == "csv":
        csv_ecrivain = csv.writer(sys.stdout, lineterminator="\n")
        csv_ecrivain.writerow(colonnes_csv_execution(champs, relecteur is not None))
    affiches = 0
    interactif = not args.yes and interaction.est_interactif()
    garder = GARDER_TOUT if args.details else GARDER_EXTREMITES
    for section in sections(a, calcul, jusqua, args.limit, garder, args.sans_incomplets):
        resumes.append(section)
        if csv_ecrivain is None:
            print(ligne_entete_section(section))
        rendus = 0
        incomplets_separes = False
        elements = section.elements  # type: Iterator[Any]  # Trouvaille ou Detection, selon section.genre
        for element in elements:
            if (
                section.genre != "entry"
                and interactif
                and affiches == interaction.SEUIL_RESULTATS
                and not interaction.continuer_apres(interaction.SEUIL_RESULTATS)
            ):
                arrete[0] = True
                break
            rendus += 1
            affiches += 1
            if csv_ecrivain is not None:
                texte_entree = None
                if relecteur is not None and section.genre == "entry":
                    texte_entree = "\n".join(relecteur.entree(a.fichiers[element.fichier], element.lineno)[0])
                csv_ecrivain.writerow(
                    ligne_csv_execution(
                        section, element, cles, noms, champs, types, avec_ms, args.details, texte_entree
                    )
                )
            elif section.genre == "entry":
                if relecteur is None:
                    print(ligne_condensee(element, champs, types, noms[element.fichier], avec_ms, couleur))
                else:
                    lignes, tronquee = relecteur.entree(a.fichiers[element.fichier], element.lineno)
                    for ligne in lignes_entree_complete(
                        element,
                        champs,
                        types,
                        noms[element.fichier],
                        lignes,
                        tronquee,
                        avec_ms,
                        couleur,
                        a.profil.max_entry_lines,
                    ):
                        print(ligne)
            else:
                if element.genre == INCOMPLET and not incomplets_separes:
                    print("--- incomplets : délai encore ouvert à la fin des fichiers ---")
                    incomplets_separes = True
                print(ligne_detection(element, cles, noms, avec_ms, couleur, args.details))
        if arrete[0]:
            break
        if csv_ecrivain is None:
            print(ligne_pied_section(section, rendus))
            print()


def commande_preanalyse(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _preanalyse(args))


def _controles_voulus(profil: Profil, noms: Optional[List[str]], source: str) -> Optional[Tuple[str, ...]]:
    """Contrôles demandés par `--only` ; erreur si le profil n'en définit aucun ou si un nom est inconnu."""
    return controles_voulus(profil, noms, source, "--only")


def _preanalyse(args: argparse.Namespace) -> int:
    lu = lire_profil(args.profil)
    texte = lu.texte
    profil = charger_profil_texte(texte, args.profil)
    retenus = _controles_voulus(profil, args.only, SOURCE_PREANALYSE)
    depuis, jusqua = bornes_periode(args.depuis, args.jusqua, NOMS_CLI, SOURCE_PREANALYSE)
    demande = DemandePreanalyse(retenus, depuis, jusqua, args.details)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    fichiers = _fichiers(args)
    _refuser_sortie_sur_entree(fichiers, args.profil, args.output, SOURCE_PREANALYSE)
    _sortie_tolerante()
    with Analyse(
        fichiers,
        texte,
        args.profil,
        reglages,
        progression=_progression(args.quiet),
        avertir=_avertir,
        preanalyse=demande,
    ) as a:
        bilan = a.lire()
        _effacer_progression(args.quiet)
        if not a.complet:  # annulée : des verdicts partiels seraient trompeurs
            print("pré-analyse non conclue : l'analyse a été interrompue", file=sys.stderr)
            return CODE_INTERROMPU
        # le texte reste sans en-tête, comme anomalies : sa traçabilité passe par --log
        commande = getattr(args, "ligne_commande", []) if args.format != "texte" else None
        synthese = synthese_preanalyse(a, bilan, demande, args.profil, lu.sha256, commande, _genere_le())
    with _flux_sortie(args.output) as sortie:
        if args.format == "csv":
            ecrire_csv_preanalyse(synthese, sortie)
        elif args.format == "html":
            sortie.write(page_html_preanalyse(synthese))
        else:
            couleur = args.output is None and couleur_active(args.color, sys.stdout, os.environ)
            for ligne in lignes_preanalyse(
                synthese.profil,
                synthese.verdicts,
                synthese.fichiers_courts,
                synthese.cles,
                synthese.avec_ms,
                couleur,
                synthese.periode,
                synthese.entrees,
            ):
                sortie.write(ligne + "\n")
        sortie.flush()
    if not args.quiet:
        for ligne in lignes_diagnostic(bilan):
            print(ligne, file=sys.stderr)
    return CODE_DETECTION if args.fail_on_ko and any(v.statut == KO for v in synthese.verdicts) else CODE_OK


def executer_analyse(travail: Callable[[], int]) -> int:
    """Exécute une analyse et traduit ses erreurs en message français + code de sortie (jamais de trace).

    Partagé par `check` et les commandes qui lisent des logs (`run`, `search`, `stats`, `anomalies`, `pre-analyse`,
    `report`, `trajectoires`) ; la traduction (`erreurs.classer_erreur`) est aussi celle des travaux de l'interface. Le dossier temporaire est nettoyé par le `with Analyse(...)` de `travail`.
    """
    try:
        return travail()
    except BrokenPipeError:  # sortie fermée (`| head`) : fin normale, sans trace à la fermeture
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return CODE_OK
    except (Exception, KeyboardInterrupt) as erreur:
        classement = classer_erreur(erreur, conseils_cli=True)
        if classement is None:
            raise  # inattendue : le filet de `_executer` (code 70, --debug)
        for ligne in classement.journal:
            journal.error("%s", ligne)
        for ligne in classement.lignes:
            print(ligne, file=sys.stderr)
        return classement.code


def main(argv: Optional[List[str]] = None) -> int:
    parseur = construire_parseur()
    premier = (sys.argv[1:] if argv is None else argv)[:1]
    if premier and premier[0].startswith("-") and premier[0] not in ("-h", "--help", "--version"):
        # « -search » : un tiret de trop, que argparse prendrait pour une option inconnue
        nom = premier[0].lstrip("-")
        commandes = parseur.commandes()  # type: ignore[attr-defined]
        if nom in commandes or suggestion(nom, commandes):
            parseur.error(
                "« %s » n'est pas une option : les commandes s'écrivent sans tiret.%s"
                % (
                    premier[0],
                    " Vouliez-vous écrire « %s » ?" % nom if nom in commandes else suggestion(nom, commandes),
                )
            )
    args, inconnus = parseur.parse_known_args(argv)
    args.ligne_commande = list(sys.argv[1:] if argv is None else argv)  # la provenance du rapport s'en sert
    if inconnus:  # on signale depuis la sous-commande, pour suggérer l'option voulue (--limite -> --limit)
        sous = parseur.sous_parseur(args.commande)  # type: ignore[attr-defined]
        options = sous.options()
        sous.error(
            "arguments non reconnus : "
            + " ".join(
                [
                    a
                    + (" (%s)" % suggestion(a, options).strip() if a.startswith("-") and suggestion(a, options) else "")
                    for a in inconnus
                ]
            )
        )
    if getattr(args, "profil", None) is not None:  # un nom devient le chemin du fichier trouvé
        ancienne = None if est_un_chemin(args.profil) else avertissement_ancienne_variable(os.environ)
        if ancienne:
            _avertir(ancienne)
        try:
            args.profil = resoudre_profil(args.profil, os.environ)
        except ErreurConfig as erreur:
            for ligne in erreur.lignes():
                _ecrire_erreur(ligne)
            return CODE_CONFIG_INVALIDE
    debug = bool(getattr(args, "debug", False))
    conflit = _log_confondu(args)
    if conflit is not None:
        _ecrire_erreur(conflit)
        return CODE_CONFIG_INVALIDE
    try:
        gestionnaire = configurer_journal(getattr(args, "log", None), debug)
    except OSError as erreur:
        _ecrire_erreur("journal impossible à ouvrir (%s) : %s" % (args.log, erreur.strerror or erreur))
        return CODE_ECRITURE
    try:
        return _executer(args, debug)
    finally:
        fermer_journal(gestionnaire)


def _log_confondu(args: argparse.Namespace) -> Optional[str]:
    """Message d'erreur si `--log` désigne un log analysé ou le fichier de sortie du rapport (on écrirait dedans)."""
    journal_cible = getattr(args, "log", None)
    if journal_cible is None:
        return None
    try:  # un dossier donné est remplacé par ses logs : le journal peut être l'un d'eux
        analyses = elargir_dossiers(
            list(getattr(args, "fichiers", []) or []),
            getattr(args, "include", None),
            bool(getattr(args, "recursive", False)),
        )
    except ErreurLecture:
        analyses = list(getattr(args, "fichiers", []) or [])  # l'erreur sera dite par la commande elle-même
    candidats = [("un log à analyser", c) for c in analyses]  # type: List[Tuple[str, Optional[str]]]
    candidats.append(("le fichier de sortie du rapport (-o)", getattr(args, "output", None)))
    candidats.append(("le profil", getattr(args, "profil", None)))
    for nature, chemin in candidats:
        if chemin and _meme_fichier(chemin, journal_cible):
            return "--log désigne %s (%s) : choisissez un autre fichier de journal" % (nature, chemin)
    return None


def _refuser_sortie_sur_entree(fichiers: List[str], profil: str, sortie: Optional[str], source: str) -> None:
    """`-o` ne doit jamais écraser le profil ni un des logs lus : `ErreurConfig` sur `--output` sinon."""
    if sortie is None:
        return
    if _meme_fichier(profil, sortie):
        raise _erreur_option("--output", "désigne le profil %s : choisissez un autre fichier" % profil, source)
    for chemin in fichiers:
        if _meme_fichier(chemin, sortie):
            raise _erreur_option(
                "--output", "désigne le log d'entrée %s : choisissez un autre fichier" % chemin, source
            )


def _meme_fichier(a: str, b: str) -> bool:
    """Même fichier, existant (`samefile`) ou pas encore créé (même chemin absolu normalisé)."""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _executer(args: argparse.Namespace, debug: bool) -> int:
    debut = time.monotonic()
    journal.info(
        "début : %s %s, Python %s, pid %d, dossier %s",
        PROG,
        __version__,
        ".".join(str(n) for n in sys.version_info[:3]),
        os.getpid(),
        os.getcwd(),
    )
    journal.info("commande : %s", ligne_commande(getattr(args, "ligne_commande", [])))
    profil = getattr(args, "profil", None)
    if profil is not None and journal.isEnabledFor(logging.INFO):
        try:
            journal.info("profil : %s, sha256 %s, grammaire %d", profil, lire_profil(profil).sha256, VERSION_GRAMMAIRE)
        except ErreurConfig:
            pass  # le message d'erreur du profil viendra de la commande elle-même
    try:
        with arret_sur_signal():
            code = args.fonction(args)
    except ArretSignal as arret:  # les `with` et `finally` ont déjà supprimé les fichiers temporaires
        _ecrire_erreur("analyse interrompue (%s) ; fichiers temporaires nettoyés" % arret.nom)
        journal.error("interrompu par %s", arret.nom)
        code = arret.code
    except Exception as erreur:  # filet : jamais de trace brute pour l'utilisateur (sauf --debug)
        journal.error("erreur interne : %s : %s", type(erreur).__name__, erreur, exc_info=debug)
        code = _erreur_interne(erreur, debug)
    journal.info("fin : code %d, %s", code, secondes(debut, time.monotonic()))
    return code


def _ecrire_erreur(texte: str) -> None:
    """Écrit sur la sortie d'erreur ; ne lève rien (terminal fermé, tube cassé)."""
    try:
        print(texte, file=sys.stderr)
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _avertir(message: str) -> None:
    _ecrire_erreur("attention : " + message)


def _erreur_interne(erreur: BaseException, debug: bool) -> int:
    if isinstance(erreur, MemoryError):
        _ecrire_erreur("mémoire insuffisante : essayez --memory plus petit ou --processes 1")
    else:
        _ecrire_erreur(
            "erreur interne inattendue (%s : %s) ; relancez avec --debug pour le détail et signalez-la"
            % (type(erreur).__name__, erreur)
        )
    if debug:
        _ecrire_erreur("".join(traceback.format_exception(type(erreur), erreur, erreur.__traceback__)).rstrip())
    return CODE_INTERNE

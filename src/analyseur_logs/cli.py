"""Ligne de commande : analyse des arguments et appel des modules (aucune logique ici).

Sous-commandes : `check` (valide un profil), `search` (recherche condensée sur plusieurs fichiers),
`anomalies` (rafales et séquences), `stats` (comptages, résumés, série) et `report` (bilan, statistiques
et anomalies en texte, CSV ou HTML autonome).
"""
import argparse
import contextlib
import datetime
import errno
import itertools
import json
import os
import re
import sys
import tempfile
from typing import Any, Callable, Dict, Iterator, List, Optional, TextIO

from analyseur_logs.anomalies import Detecteur, regles_multi
from analyseur_logs.config import (ErreurConfig, ErreurValidation, Profil, charger_profil, charger_profil_texte,
                                   lire_texte_profil)
from analyseur_logs.detection import INCOMPLET
from analyseur_logs.moteur import FiltreMulti, microsecondes
from analyseur_logs.ordre import Analyse, Progression, Reglages
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.recherche import DemandeRecherche, Trouvaille
from analyseur_logs.report import (cles_des_regles, couleur_active, date_a_millisecondes, ecrire_csv,
                                   ecrire_csv_detections, ecrire_csv_stats, ecrire_csv_synthese, ligne_condensee,
                                   ligne_detection, lignes_bilan, lignes_bilan_anomalies, lignes_bilan_stats,
                                   lignes_rapport, lignes_stats, noms_fichiers_courts)
from analyseur_logs.rendu_html import page_html
from analyseur_logs.stats import DemandeStats
from analyseur_logs.synthese import construire_synthese
from analyseur_logs.suites import ErreurTri

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2  # profil refusé ; argparse utilise aussi 2 pour un mauvais usage
CODE_ARRET_STRICT = 3     # mode `strict` : premier élément non reconnu
CODE_LECTURE = 4          # fichier illisible, ou fichier temporaire / disque (tri externe)
CODE_DETECTION = 1        # anomalies --fail-on-detection : au moins une détection
CODE_INTERROMPU = 130     # Ctrl+C
SOURCE_RECHERCHE = "recherche"
SOURCE_ANOMALIES = "anomalies"
SOURCE_STATS = "stats"
SOURCE_REPORT = "report"
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?)?")
_TAILLE = re.compile(r"([0-9]+)([KMG]?)", re.IGNORECASE)
_MULTIPLES = {"": 1, "K": 2 ** 10, "M": 2 ** 20, "G": 2 ** 30}


def _erreur_option(option: str, message: str, source: str = SOURCE_RECHERCHE) -> ErreurConfig:
    return ErreurConfig(source, [ErreurValidation(option, message)])


def lire_date(texte: str, option: str, source: str = SOURCE_RECHERCHE) -> int:
    """`AAAA-MM-JJ[ HH:MM[:SS]]` -> microsecondes depuis 1970 (même forme sur tous les Python 3.x)."""
    if _DATE.fullmatch(texte):
        entier, point, fraction = texte.partition(".")
        try:   # Python 3.9 n'accepte que 3 ou 6 chiffres de fraction : on complète à 6
            return microsecondes(datetime.datetime.fromisoformat(entier + point + fraction.ljust(6, "0") if point else texte))
        except ValueError:
            pass   # jour ou heure impossible : même message que pour une forme incorrecte
    raise _erreur_option(option, "date invalide « %s » (attendu AAAA-MM-JJ[ HH:MM[:SS]])" % texte, source)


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
    noeuds = []  # type: List[Dict[str, Any]]
    if args.regex is not None:
        noeud = {"regex": args.regex}   # type: Dict[str, Any]
        if args.dans is not None:
            noeud["field"] = args.dans
        if args.ignorer_casse:
            noeud["ignore_case"] = True
        noeuds.append(noeud)
    elif args.dans is not None or args.ignorer_casse:
        raise _erreur_option("--in" if args.dans is not None else "-i", "exige --regex")
    if args.match is not None:
        try:
            noeud_json = json.loads(args.match)
        except json.JSONDecodeError as erreur:
            raise _erreur_option("--match", "JSON mal formé (ligne %d, colonne %d)" % (erreur.lineno, erreur.colno))
        if not isinstance(noeud_json, dict):
            raise _erreur_option("--match", "objet JSON attendu (nœud de matcher)")
        noeuds.append(noeud_json)
    depuis = lire_date(args.depuis, "--from") if args.depuis is not None else None
    jusqua = lire_date(args.jusqua, "--to") if args.jusqua is not None else None
    if depuis is not None and jusqua is not None and depuis >= jusqua:
        raise _erreur_option("--from", "doit être antérieure à --to")
    fields, limit = getattr(args, "fields", None), getattr(args, "limit", None)   # absents de `stats`
    champs = tuple([c.strip() for c in fields.split(",") if c.strip()]) if fields else ()
    return DemandeRecherche(
        match=noeuds[0] if len(noeuds) == 1 else {"all": noeuds} if noeuds else None,
        regles=tuple(args.rule or ()), champs=champs, depuis=depuis, jusqua=jusqua,
        # un résultat de plus que demandé par fichier : savoir s'il en restait (« limite atteinte »)
        limite=limit + 1 if limit is not None else None)


def _traduire_chemins(erreur: ErreurConfig, args: argparse.Namespace) -> ErreurConfig:
    """Chemins de `valider_selection` (`match.regex`, `rules[0]`) -> options de la ligne de commande."""
    def option(chemin: str) -> str:
        for cle in ("count_by", "summary", "by", "top", "max_keys", "max_buckets"):   # paramètres de `stats`
            if chemin.startswith(cle):
                return "--" + cle.replace("_", "-") + chemin[len(cle):]
        if chemin.startswith("rules"):
            return "--rule" + chemin[len("rules"):]
        if chemin.startswith("fields"):
            return "--fields" + chemin[len("fields"):]
        if args.match is not None and args.regex is not None:   # critère = {"all": [regex, match]}
            if chemin.startswith("match.all[1]"):
                return "--match" + chemin[len("match.all[1]"):]
            chemin = "match"   # all[0] : le nœud construit à partir de --regex
        elif args.match is not None:
            return "--match" + chemin[len("match"):]
        return "--in" if chemin.endswith(".field") else "-i" if chemin.endswith(".ignore_case") else "--regex"
    return ErreurConfig(erreur.source, [ErreurValidation(option(e.chemin), e.message) for e in erreur.erreurs],
                        erreur.tronque)


def _critere() -> argparse.ArgumentParser:
    """Options de critère communes à `search` et `stats`."""
    critere = argparse.ArgumentParser(add_help=False)
    critere.add_argument("--regex", metavar="MOTIF", help="regex cherchée dans toute l'entrée (ou dans --in)")
    critere.add_argument("-i", dest="ignorer_casse", action="store_true", help="--regex sans tenir compte de la casse")
    critere.add_argument("--in", dest="dans", metavar="CHAMP", help="champ visé par --regex (défaut : toute l'entrée)")
    critere.add_argument("--rule", action="append", metavar="NOM",
                         help="règle d'entrée du profil (répétable : l'une OU l'autre)")
    critere.add_argument("--match", metavar="JSON", help="nœud de matcher complet, même grammaire que rules[].match")
    return critere


def _parent() -> argparse.ArgumentParser:
    """Options communes aux sous-commandes qui analysent des fichiers."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("profil", help="chemin du profil JSON")
    parent.add_argument("fichiers", nargs="+", metavar="fichier", help="fichiers de log (plusieurs : tri global par date)")
    parent.add_argument("--from", dest="depuis", metavar="DATE", help="début de période, inclus (AAAA-MM-JJ[ HH:MM[:SS]])")
    parent.add_argument("--to", dest="jusqua", metavar="DATE", help="fin de période, exclue")
    parent.add_argument("--processes", type=_entier_min(0), default=0, metavar="N",
                        help="processus de lecture (0 = automatique, 1 = séquentiel)")
    parent.add_argument("--memory", type=lire_taille, default=Reglages().memoire, metavar="TAILLE",
                        help="mémoire du tri avant écriture sur disque (défaut 512M)")
    parent.add_argument("--tmp-dir", metavar="DOSSIER", help="dossier des fichiers temporaires du tri")
    parent.add_argument("--quiet", action="store_true", help="ni progression ni bilan sur la sortie d'erreur")
    parent.add_argument("--color", dest="color", action="store_const", const=True, default=None,
                        help="forcer les couleurs")
    parent.add_argument("--no-color", dest="color", action="store_const", const=False, help="sans couleurs")
    return parent


def construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(
        prog="analyseur_logs",
        description="Analyse de gros fichiers .log à partir d'un profil JSON.")
    sous = parseur.add_subparsers(dest="commande", metavar="commande")
    sous.required = True
    check = sous.add_parser("check", help="valide un profil JSON (sortie 0 si valide, 2 sinon)")
    check.add_argument("profil", help="chemin du profil JSON")
    check.set_defaults(fonction=commande_check)
    search = sous.add_parser(
        "search", parents=[_parent(), _critere()], help="cherche des entrées sur plusieurs fichiers, triées par date",
        description="Affiche, par date croissante sur l'ensemble des fichiers, les entrées qui correspondent "
                    "(critères combinés en ET). Résultats sur la sortie standard, bilan sur la sortie d'erreur.")
    search.add_argument("--fields", metavar="A,B,C", help="champs affichés (défaut : préréglage du profil, sinon première ligne)")
    search.add_argument("--limit", type=_entier_min(1), metavar="N", help="n'afficher que les N premiers résultats (plus anciens), sans trier tout le reste sur disque")
    search.add_argument("--format", choices=("texte", "csv"), default="texte", help="format de sortie")
    search.add_argument("--count", action="store_true", help="afficher seulement le nombre de résultats")
    search.set_defaults(fonction=commande_search)
    stats = sous.add_parser(
        "stats", parents=[_parent(), _critere()], help="comptages par champ, résumés numériques, série par heure",
        description="Compte les valeurs de champs (top N), résume des champs numériques (min, max, moyenne, "
                    "percentiles à 1 % près) et donne une série par pas de temps, sur l'ensemble des fichiers, en "
                    "mémoire bornée (au-delà de --max-keys valeurs distinctes, les comptes sont approchés et "
                    "signalés). Sans tri ni fichier temporaire. Les options l'emportent sur la clé « stats » du profil.")
    stats.add_argument("--count-by", metavar="A,B", help="champs (str ou int) dont on compte les valeurs")
    stats.add_argument("--summary", metavar="A,B", help="champs (int, float ou duration) à résumer")
    stats.add_argument("--by", metavar="PAS", help="pas de la série (ex. 15min, 1h, 1d ; défaut 1h) ou « none »")
    stats.add_argument("--top", type=_entier_min(1), metavar="N", help="valeurs affichées par champ (défaut 10)")
    stats.add_argument("--max-keys", type=_entier_min(1), metavar="N",
                       help="valeurs distinctes gardées par champ avant approximation (défaut 10000)")
    stats.add_argument("--max-buckets", type=_entier_min(1), metavar="N", help="cases de la série (défaut 100000)")
    stats.add_argument("--format", choices=("texte", "csv"), default="texte", help="format de sortie")
    stats.set_defaults(fonction=commande_stats)
    report = sous.add_parser(
        "report", parents=[_parent()], help="rapport : bilan, statistiques et anomalies en une seule lecture",
        description="Regroupe le bilan, les statistiques (comme `stats`) et les anomalies (comme `anomalies`) "
                    "en une seule lecture des fichiers, en texte, en CSV ou en page HTML autonome. Les options "
                    "de `stats` (--count-by, --summary, --by, --top...) règlent les statistiques ; --rule choisit "
                    "les règles d'anomalies (fenêtres et séquences). Pas de critère de recherche.")
    report.add_argument("--format", choices=("texte", "csv", "html"), default="texte",
                        help="format du rapport (html : une page autonome, sans script ni ressource externe)")
    report.add_argument("-o", "--output", metavar="FICHIER",
                        help="écrire le rapport dans ce fichier (remplacé d'un bloc, jamais à moitié écrit) "
                             "au lieu de la sortie standard")
    report.add_argument("--rule", action="append", metavar="NOM",
                        help="règle d'anomalies (fenêtre ou séquence ; répétable ; défaut : toutes)")
    report.add_argument("--no-incomplete", dest="sans_incomplets", action="store_true",
                        help="ne pas lister les « incomplets » de fin de fichiers")
    report.add_argument("--details", action="store_true", help="toutes les lignes d'une rafale")
    report.add_argument("--max-detections", type=_entier_min(1), default=1000, metavar="N",
                        help="détections listées par règle (le total reste exact ; défaut 1000)")
    report.add_argument("--count-by", metavar="A,B", help="champs (str ou int) dont on compte les valeurs")
    report.add_argument("--summary", metavar="A,B", help="champs (int, float ou duration) à résumer")
    report.add_argument("--by", metavar="PAS", help="pas de la série (ex. 15min, 1h, 1d ; défaut 1h) ou « none »")
    report.add_argument("--top", type=_entier_min(1), metavar="N", help="valeurs affichées par champ (défaut 10)")
    report.add_argument("--max-keys", type=_entier_min(1), metavar="N",
                        help="valeurs distinctes gardées par champ avant approximation (défaut 10000)")
    report.add_argument("--max-buckets", type=_entier_min(1), metavar="N", help="cases de la série (défaut 100000)")
    report.set_defaults(fonction=commande_report)
    anomalies = sous.add_parser(
        "anomalies", parents=[_parent()], help="repère les rafales et les séquences (A sans B, A suivi de B)",
        description="Applique les règles de fenêtre (kind « window ») et de séquence (kind « sequence ») du "
                    "profil sur l'ensemble des fichiers, triés par date. Détections sur la sortie standard, dans "
                    "l'ordre où elles sont constatées ; bilan sur la sortie d'erreur. Un `| head` qui ferme la "
                    "sortie arrête proprement (code 0, sans bilan).")
    anomalies.add_argument("--rule", action="append", metavar="NOM",
                           help="règle de fenêtre ou de séquence à appliquer (répétable ; défaut : toutes)")
    anomalies.add_argument("--format", choices=("texte", "csv"), default="texte", help="format de sortie")
    anomalies.add_argument("--count", action="store_true", help="afficher seulement le nombre de détections par règle")
    anomalies.add_argument("--details", action="store_true", help="toutes les lignes d'une rafale (défaut : première et dernière)")
    anomalies.add_argument("--no-incomplete", dest="sans_incomplets", action="store_true",
                           help="ne pas afficher les « incomplets » (délai encore ouvert à la fin des fichiers)")
    anomalies.add_argument("--fail-on-detection", action="store_true",
                           help="code de sortie 1 s'il y a au moins une détection (rafale, suivi ou manque ; "
                                "les incomplets ne comptent pas)")
    anomalies.set_defaults(fonction=commande_anomalies)
    return parseur


def commande_check(args: argparse.Namespace) -> int:
    try:
        profil = charger_profil(args.profil)
    except ErreurConfig as erreur:
        for ligne in erreur.lignes():
            print(ligne, file=sys.stderr)
        return CODE_CONFIG_INVALIDE
    print("%s : profil valide (« %s », %d règle(s))" % (args.profil, profil.name, len(profil.rules)))
    return CODE_OK


def _progression(quiet: bool) -> Optional[Callable[[Progression], None]]:
    """Progression sur la sortie d'erreur, seulement si c'est un terminal."""
    if quiet or not sys.stderr.isatty():
        return None

    def afficher(p: Progression) -> None:
        if p.phase != "lecture":   # la fusion se déroule pendant l'affichage des résultats : pas de mélange
            return
        sys.stderr.write("\r\x1b[K" + "lecture : %d/%d fichier(s), %d Mo"
                         % (p.fichiers_finis, p.fichiers_total, p.octets_lus >> 20))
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
    demande = construire_demande(args)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    try:
        analyse = Analyse(args.fichiers, texte, args.profil, reglages, progression=_progression(args.quiet),
                          recherche=demande)
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source == SOURCE_RECHERCHE else erreur
    reconfigurer = getattr(sys.stdout, "reconfigure", None)
    if reconfigurer is not None:
        reconfigurer(errors="replace")   # un caractère inencodable ne doit pas arrêter la sortie
    with analyse as a:
        bilan = a.lire()
        recherche = a.recherche
        if recherche is None:
            raise RuntimeError("analyse créée sans recherche")
        if sys.stderr.isatty() and not args.quiet:
            sys.stderr.write("\r\x1b[K")
        limite_atteinte = [False]
        if args.count:
            trouvees = bilan.evenements if args.limit is None else min(bilan.evenements, args.limit)
            limite_atteinte[0] = args.limit is not None and bilan.evenements > args.limit
            print(trouvees)
        else:
            noms = noms_fichiers_courts(a.fichiers)
            avec_ms = date_a_millisecondes(a.profil)
            flux = _limiter(a.trouvailles(), args.limit, limite_atteinte)
            if args.format == "csv":
                trouvees = ecrire_csv(flux, sys.stdout, noms, recherche.champs, recherche.types, avec_ms)
            else:
                couleur = couleur_active(args.color, sys.stdout, os.environ)
                trouvees = 0
                for t in flux:
                    print(ligne_condensee(t, recherche.champs, recherche.types, noms[t.fichier], avec_ms, couleur))
                    trouvees += 1
        sys.stdout.flush()
    if not args.quiet:
        for ligne in lignes_bilan(bilan, trouvees, limite_atteinte[0]):
            print(ligne, file=sys.stderr)
    return CODE_OK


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
        analyse = Analyse(args.fichiers, texte, args.profil, reglages, progression=_progression(args.quiet),
                          stats=DemandeStats(critere, _parametres_stats(args)))
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source in (SOURCE_RECHERCHE, SOURCE_STATS) else erreur
    reconfigurer = getattr(sys.stdout, "reconfigure", None)
    if reconfigurer is not None:
        reconfigurer(errors="replace")
    with analyse as a:
        bilan = a.lire()
        calcul, agregat = a.calcul_stats, bilan.agregat
        if calcul is None or agregat is None:
            raise RuntimeError("analyse créée sans statistiques")
        if sys.stderr.isatty() and not args.quiet:
            sys.stderr.write("\r\x1b[K")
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


def _regles_anomalies(profil: Profil, noms: Optional[List[str]], exiger: bool = True,
                      source: str = SOURCE_ANOMALIES) -> List[str]:
    """Règles à appliquer : celles demandées par `--rule` (fenêtres et séquences seulement), sinon toutes.
    Sans aucune règle de ce genre dans le profil : erreur, ou liste vide si `exiger` est faux (`report`)."""
    multi = regles_multi(profil)
    if not multi and (exiger or noms):
        raise _erreur_option("(profil)", "aucune règle de fenêtre ni de séquence dans ce profil", source)
    if not multi:
        return []
    if not noms:
        return list(multi)
    par_nom = {r.name: r for r in profil.rules}
    erreurs = []  # type: List[ErreurValidation]
    for j, nom in enumerate(noms):
        if nom not in par_nom:
            erreurs.append(ErreurValidation("--rule[%d]" % j, "règle inconnue « %s »" % nom))
        elif nom not in multi:
            erreurs.append(ErreurValidation("--rule[%d]" % j, "« %s » est une règle d'entrée : seules les règles "
                                            "de fenêtre et de séquence détectent des anomalies" % nom))
    if erreurs:
        raise ErreurConfig(source, erreurs)
    return list(dict.fromkeys(noms))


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
    except OSError as erreur:   # le message doit citer la cible, pas le nom du temporaire
        raise OSError(erreur.errno, erreur.strerror or "écriture impossible", chemin)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8", newline="\n") as f:
            yield f
        masque = os.umask(0)
        os.umask(masque)
        try:
            os.chmod(temporaire, 0o666 & ~masque)   # mkstemp crée en 0600 : droits d'un fichier ordinaire
        except OSError:
            pass   # certains partages refusent chmod : le rapport reste valable
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except OSError:
            pass
        raise


def commande_report(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _report(args))


def _report(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    profil = charger_profil_texte(texte, args.profil)
    regles = _regles_anomalies(profil, args.rule, exiger=False, source=SOURCE_REPORT)
    depuis = lire_date(args.depuis, "--from", SOURCE_REPORT) if args.depuis is not None else None
    jusqua = lire_date(args.jusqua, "--to", SOURCE_REPORT) if args.jusqua is not None else None
    if depuis is not None and jusqua is not None and depuis >= jusqua:
        raise _erreur_option("--from", "doit être antérieure à --to", SOURCE_REPORT)
    filtre = FiltreMulti(frozenset(r.index for r in profil.rules if r.name in regles), depuis, jusqua)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    reconfigurer = getattr(sys.stdout, "reconfigure", None)
    if reconfigurer is not None:
        reconfigurer(errors="replace")   # « — », « ≈ » : un encodage étroit ne doit pas donner de trace
    try:
        analyse = Analyse(args.fichiers, texte, args.profil, reglages, progression=_progression(args.quiet),
                          filtre=filtre, stats=DemandeStats(DemandeRecherche(depuis=depuis, jusqua=jusqua),
                                                            _parametres_stats(args)))
    except ErreurConfig as erreur:
        raise _traduire_chemins(erreur, args) if erreur.source == SOURCE_STATS else erreur
    with analyse as a:
        bilan = a.lire()
        calcul = a.calcul_stats
        if calcul is None:
            raise RuntimeError("analyse créée sans statistiques")
        if sys.stderr.isatty() and not args.quiet:
            sys.stderr.write("\r\x1b[K")
        noms = noms_fichiers_courts(a.fichiers)
        synthese = construire_synthese(
            a, bilan, a.profil, calcul.params, calcul.types, Detecteur(a.profil, regles) if regles else None, regles,
            jusqua, args.sans_incomplets, args.max_detections, noms, date_a_millisecondes(a.profil),
            depuis is not None or jusqua is not None, cles_des_regles(a.profil))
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
    lignes.append("%d détection(s), %d entrée(s) comptée(s), %d fichier(s)"
                  % (synthese.total_detections(), synthese.agregat.entrees, len(synthese.bilan.fichiers)))
    return lignes


def commande_anomalies(args: argparse.Namespace) -> int:
    return executer_analyse(lambda: _anomalies(args))


def _anomalies(args: argparse.Namespace) -> int:
    texte = lire_texte_profil(args.profil)
    profil = charger_profil_texte(texte, args.profil)
    choisies = _regles_anomalies(profil, args.rule)
    depuis = lire_date(args.depuis, "--from", SOURCE_ANOMALIES) if args.depuis is not None else None
    jusqua = lire_date(args.jusqua, "--to", SOURCE_ANOMALIES) if args.jusqua is not None else None
    if depuis is not None and jusqua is not None and depuis >= jusqua:
        raise _erreur_option("--from", "doit être antérieure à --to", SOURCE_ANOMALIES)
    filtre = FiltreMulti(frozenset(r.index for r in profil.rules if r.name in choisies), depuis, jusqua)
    reglages = Reglages(args.processes, args.memory, args.tmp_dir)
    reconfigurer = getattr(sys.stdout, "reconfigure", None)
    if reconfigurer is not None:
        reconfigurer(errors="replace")
    with Analyse(args.fichiers, texte, args.profil, reglages, progression=_progression(args.quiet),
                 filtre=filtre) as a:
        bilan = a.lire()
        if sys.stderr.isatty() and not args.quiet:
            sys.stderr.write("\r\x1b[K")
        detecteur = Detecteur(a.profil, choisies)
        cles = cles_des_regles(a.profil)
        noms = noms_fichiers_courts(a.fichiers)
        avec_ms = date_a_millisecondes(a.profil)
        flux = detecteur.flux(a, jusqua, args.sans_incomplets)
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
        complet = a.complet
    if not args.quiet:
        for ligne in lignes_bilan_anomalies(bilan, detecteur.detections, detecteur.incomplets,
                                            detecteur.evictions, detecteur.debordements, detecteur.then_seuls,
                                            not args.sans_incomplets):
            print(ligne, file=sys.stderr)
    return CODE_DETECTION if args.fail_on_detection and total and complet else CODE_OK


def executer_analyse(travail: Callable[[], int]) -> int:
    """Exécute une analyse et traduit ses erreurs en message français + code de sortie (jamais de trace).

    Partagé par `search`, `stats`, `anomalies` et `report`. Le dossier temporaire est nettoyé par
    le `with Analyse(...)` de `travail`.
    """
    try:
        return travail()
    except ErreurConfig as erreur:
        for ligne in erreur.lignes():
            print(ligne, file=sys.stderr)
        return CODE_CONFIG_INVALIDE
    except ArretStrict as erreur:
        print("arrêt (mode strict) : %s" % erreur, file=sys.stderr)
        return CODE_ARRET_STRICT
    except ErreurLecture as erreur:
        print("lecture impossible : %s" % erreur, file=sys.stderr)
        return CODE_LECTURE
    except ErreurTri as erreur:
        print("erreur de fichier temporaire : %s (essayez --tmp-dir sur un disque avec plus de place)"
              % erreur, file=sys.stderr)
        return CODE_LECTURE
    except KeyboardInterrupt:
        print("analyse annulée", file=sys.stderr)
        return CODE_INTERROMPU
    except BrokenPipeError:   # sortie fermée (`| head`) : fin normale, sans trace à la fermeture
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return CODE_OK
    except OSError as erreur:   # écriture du rapport impossible (dossier, droits, disque plein)
        print("erreur de fichier : %s" % erreur, file=sys.stderr)
        return CODE_LECTURE


def main(argv: Optional[List[str]] = None) -> int:
    args = construire_parseur().parse_args(argv)
    return args.fonction(args)

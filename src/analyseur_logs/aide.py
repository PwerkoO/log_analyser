"""Textes de l'aide en ligne (`-h`) et parseur d'arguments en français.

Aucun comportement ici : des textes (description, exemples, notes de chaque commande) et un parseur
`argparse` dont les en-têtes (« utilisation », « arguments obligatoires »...) et les messages d'erreur
courants sont en français. Les exemples utilisent `analyseur-logs` : `./analyseur-logs` ou
`python3 -m analyseur_logs` selon la façon de lancer l'outil.
"""
import argparse
import difflib
import re
import sys
from typing import Any, Dict, List, Optional, Sequence

PROG = "analyseur-logs"

DESCRIPTION_GENERALE = """\
Analyse de gros fichiers .log (plusieurs Go, plusieurs fichiers à la fois) à partir d'un profil JSON.

Principe
  Le PROFIL est un fichier .json qui décrit le format de vos logs : comment reconnaître le début d'une
  entrée, quels champs en extraire, quelles règles appliquer. L'outil ne connaît aucun format en dur :
  pour un autre logiciel, on change de profil (exemple commenté : profiles/exemple.json).
  Une COMMANDE dit ce qu'on veut faire : chercher, compter, repérer des anomalies, faire un rapport.
  Les FICHIERS sont lus en flux, avec une mémoire bornée ; plusieurs fichiers sont fusionnés et triés par date.

Toutes les commandes s'écrivent :   analyseur-logs COMMANDE PROFIL FICHIER [FICHIER ...] [options]"""

EPILOGUE_GENERAL = """\
Premiers pas
  1. Vérifier le profil :              analyseur-logs check profil.json
  2. Chercher des erreurs :            analyseur-logs search profil.json app-*.log --regex ERROR --limit 20
  3. Voir la répartition :             analyseur-logs stats profil.json app-*.log --count-by level,host
  4. Repérer rafales et manques :      analyseur-logs anomalies profil.json app-*.log
  5. Valider d'un coup (OK / KO) :     analyseur-logs pre-analyse profil.json app-*.log
  6. Tout dans une page :              analyseur-logs report profil.json app-*.log --format html -o rapport.html

Le détail d'une commande, ses options et d'autres exemples :   analyseur-logs COMMANDE --help

À savoir
  - Les résultats vont sur la sortie standard (redirigez avec > fichier, ou | less) ; le bilan et la
    progression vont sur la sortie d'erreur (--quiet pour les masquer).
  - Dates : AAAA-MM-JJ ou « AAAA-MM-JJ HH:MM[:SS] », heure du log, sans fuseau horaire.
  - Codes de sortie : 0 succès ; 1 détections (anomalies --fail-on-detection) ou contrôle KO (pre-analyse --fail-on-ko) ; 2 profil ou option invalide ;
    3 arrêt en mode strict (ligne non reconnue) ; 4 log illisible ;
    5 écriture impossible (rapport -o, disque ou dossier temporaire, processus de lecture) ;
    70 erreur interne (relancer avec --debug) ;
    130 Ctrl+C ; 129 et 143 arrêt par un signal (fermeture du terminal, kill) : le nettoyage est fait.
  - Rien à installer : ./analyseur-logs depuis le dossier du projet, ou PYTHONPATH=src python3 -m analyseur_logs."""

AIDE_COMMANDES = {
    "check": "vérifie qu'un profil JSON est valide, avant de s'en servir",
    "profils": "liste les profils retrouvables par leur nom (dossiers de ANALYSEUR_LOGS_PROFILS)",
    "search": "cherche des entrées (regex, règle du profil...) et les affiche, triées par date",
    "run": "exécute des règles du profil (toutes, ou --rule) : un résultat par règle, quel que soit son type",
    "stats": "compte les valeurs d'un champ, résume des durées ou des nombres, série par heure",
    "anomalies": "repère les rafales d'erreurs et les requêtes sans réponse (règles du profil)",
    "pre-analyse": "applique les contrôles « interdit » / « attendu » du profil et donne un verdict OK ou KO par contrôle",
    "report": "rapport complet (bilan, statistiques, anomalies) en texte, CSV ou page HTML",
    "trajectoires": "positions des entités (x, y, z) et cônes : résumé par entité, ou la scène en JSON (section trajectories)",
    "interface": "ouvre l'interface graphique dans Chrome (serveur local, sur cette machine seulement)",
}

# ------------------------------------------------------------------------ profils

DESCRIPTION_PROFILS = """\
Liste les profils JSON que les commandes retrouvent par leur nom, pour écrire
« analyseur-logs search java-logback app.log » depuis n'importe quel dossier."""

EPILOGUE_PROFILS = """\
Les dossiers cherchés sont ceux de la variable d'environnement ANALYSEUR_LOGS_PROFILS, séparés par « : »
(à mettre une fois dans ~/.bashrc) :
  export ANALYSEUR_LOGS_PROFILS=/chemin/vers/profils
À nom égal, le premier dossier de la variable l'emporte. Un chemin (profiles/exemple.json, ./mon.json)
marche toujours, avec ou sans cette variable."""

# ---------------------------------------------------------------- trajectoires

DESCRIPTION_TRAJECTOIRES = """\
Lit les positions des entités (x, y, z) et les cônes joués, décrits par la section « trajectories » du profil,
sur l'ensemble des fichiers triés par date. Affiche un résumé par entité (période, nombre de positions,
morceaux de trajectoire, portée) et les cônes par type. La vue 3D de l'interface (« interface ») montre les
mêmes données ; --format json donne la scène complète, déjà réduite pour l'affichage."""

EPILOGUE_TRAJECTOIRES = """\
Exemples
  analyseur-logs trajectoires profil.json radar-*.log
  analyseur-logs trajectoires profil.json radar-*.log --from "2026-10-28 08:00" --to "2026-10-28 09:00"
  analyseur-logs trajectoires profil.json radar-*.log --format csv -o entites.csv
  analyseur-logs trajectoires profil.json radar-*.log --format json -o scene.json

À savoir
  - Une position dont l'identifiant ou une coordonnée est absent ou invalide est ignorée et comptée dans le bilan.
  - Chaque entité garde au plus max_points points réels pour l'affichage (premier, dernier et extrêmes de chaque
    tranche de temps) : « gardée(s) » dans le résumé. Les comptes de positions restent exacts.
  - Grammaire de la section : docs/grammaire.md §13."""

# ------------------------------------------------------------------ interface

DESCRIPTION_INTERFACE = """\
Démarre l'interface graphique : un petit serveur web qui n'écoute que sur cette machine (127.0.0.1),
puis ouvre Chrome dessus, dans sa propre fenêtre. Le terminal reste occupé tant que l'interface tourne :
on l'arrête par le bouton « Quitter » de la page, ou par Ctrl+C dans le terminal."""

EPILOGUE_INTERFACE = """\
Exemples
  analyseur-logs interface                       port habituel (47615), Chrome ouvert sur les champs déjà remplis
  analyseur-logs interface --port 8765           port fixe
  analyseur-logs interface --no-browser          affiche l'adresse à ouvrir soi-même

Sécurité
  Le serveur refuse toute connexion qui ne vient pas de cette machine. L'adresse affichée porte une clé
  à usage unique : elle n'ouvre l'interface qu'une fois ; ne la partagez pas. Aucune connexion sortante.

Sans affichage (DISPLAY vide : X11 de MobaXterm désactivé) ou sans Chrome, l'adresse est affichée."""

# ------------------------------------------------------------------------ run

DESCRIPTION_RUN = """\
Exécute des règles du profil sans qu'il faille savoir de quel type elles sont : une règle d'entrée liste les
entrées qu'elle retient (comme « search --rule »), une règle de fenêtre ou de séquence liste ses détections
(comme « anomalies »). Le résultat est groupé par règle, avec son total en pied de section. Les fichiers
sont lus une seule fois. Sans --rule, toutes les règles du profil sont exécutées."""

EPILOGUE_RUN = """\
Exemples
  Toutes les règles du profil :
    analyseur-logs run profil.json app-*.log
  Une règle (ou plusieurs : --rule est répétable), les 20 premiers résultats de chacune :
    analyseur-logs run profil.json app.log --rule ping-sans-pong --rule erreur --limit 20
  Nombre de résultats par règle :
    analyseur-logs run profil.json app.log --count
  Pour un tableur :
    analyseur-logs run profil.json app.log --format csv > resultat.csv

À savoir
  - --limit, --fields et --full portent sur les règles d'entrée ; --details et --no-incomplete sur les autres.
  - Avec plusieurs règles, le disque temporaire reçoit environ deux fois les événements (une suite par règle).
    --count n'écrit rien pour les règles d'entrée ; une seule règle ne répartit rien.
  - Une règle d'entrée est « retenue » comme le moteur l'évalue ; pour une réévaluation à la fin, voir « search »."""

# ------------------------------------------------------------------------ check

DESCRIPTION_CHECK = """\
Lit et valide un profil JSON sans toucher à aucun log. Toutes les erreurs sont listées avec leur
chemin dans le fichier (par exemple rules[2].match.all[0].regex), pour les corriger d'un coup."""

EPILOGUE_CHECK = """\
Exemple
  analyseur-logs check profil.json

Code de sortie : 0 si le profil est valide, 2 sinon (les erreurs sont écrites sur la sortie d'erreur)."""

# ----------------------------------------------------------------------- search

DESCRIPTION_SEARCH = """\
Cherche des entrées dans un ou plusieurs fichiers et les affiche, une par ligne, triées par date sur
l'ensemble des fichiers. Une entrée est une ligne qui commence par une date, plus ses lignes de suite
(pile d'appels...).

Ce qu'on cherche : un critère, facultatif ; --regex, --rule et --match se combinent en ET. Sans critère,
toutes les entrées sont affichées.
Ce qu'on voit : la date, fichier:ligne, puis les champs de --fields ; sans --fields, avec --rule, les
champs extraits par ces règles et la première ligne de l'entrée ; sinon les champs de la clé « search »
du profil, ou la première ligne de l'entrée. --full affiche l'entrée entière."""

EPILOGUE_SEARCH = """\
Exemples
  Les erreurs du 28 octobre, sur tous les fichiers, dans l'ordre du temps :
    analyseur-logs search profil.json app-*.log --regex ERROR --from 2026-10-28 --to 2026-10-29
  Les entrées retenues par une règle du profil, avec quelques champs seulement :
    analyseur-logs search profil.json app-*.log --rule erreur-lente --fields host,duree
  La pile d'appels complète des 5 premières exceptions :
    analyseur-logs search profil.json app-*.log --regex Exception --limit 5 --full
  « timeout » (majuscules ou non) dans le champ message, pour un tableur :
    analyseur-logs search profil.json app-*.log --regex timeout -i --in message --format csv > resultats.csv
  Seulement le nombre de résultats :
    analyseur-logs search profil.json app-*.log --regex ERROR --count
  Tous les *.log d'un dossier (puis de ses sous-dossiers) :
    analyseur-logs search profil.json logs/ --regex ERROR
    analyseur-logs search profil.json logs/ --recursive --include "*.log*" --regex ERROR

À savoir
  - Un DOSSIER à la place des fichiers donne ses fichiers *.log (pas les cachés, pas les sous-dossiers sauf
    --recursive) ; --include change le motif, par exemple "*.log*" pour les logs tournants (app.log.1...).
  - Plusieurs --rule : l'une OU l'autre. Le tout combiné avec --regex et --match : ET.
  - --limit N s'arrête aux N plus anciens et évite de trier tout le reste sur disque ; avec --full, mettez-en un.
  - Une entrée dont la date est illisible ne peut pas être placée dans le temps : elle n'est pas affichée,
    mais le bilan (sortie d'erreur) en donne le nombre.
  - Dans un terminal, si plus de 1000 résultats (100 avec --full) vont être affichés, l'outil demande avant :
    tout afficher, seulement les 100 premiers, ou annuler (défaut). --yes évite la question ; elle n'est jamais
    posée si la sortie est redirigée (> fichier, | less).
  - Rien trouvé n'est pas une erreur : code de sortie 0."""

# ------------------------------------------------------------------------ stats

DESCRIPTION_STATS = """\
Compte et résume, sur l'ensemble des fichiers, en une seule lecture (sans tri, sans fichier temporaire) :
  --count-by   combien de fois chaque valeur d'un champ (les N plus fréquentes) : niveaux, hôtes, codes...
  --summary    min, max, moyenne et percentiles p50, p90, p95, p99 d'un champ numérique ou d'une durée
  --by         nombre d'entrées par tranche de temps (1 heure par défaut)
Les champs sont ceux du profil : groupes du début de ligne et champs extraits par ses règles. Sans option
de champ, seuls le total et la série sont affichés ; le profil peut fixer des valeurs par défaut (clé « stats »)."""

EPILOGUE_STATS = """\
Exemples
  Répartition par niveau et par hôte :
    analyseur-logs stats profil.json app-*.log --count-by level,host
  Durées des requêtes (champ extrait « duree »), une série par quart d'heure :
    analyseur-logs stats profil.json app-*.log --summary duree --by 15min
  Seulement les erreurs de la matinée, 3 hôtes les plus touchés, sans série :
    analyseur-logs stats profil.json app-*.log --regex ERROR --from 2026-10-28 --to "2026-10-28 12:00" \\
        --count-by host --top 3 --by none
  Pour un tableur :
    analyseur-logs stats profil.json app-*.log --count-by level --summary duree --format csv > stats.csv

À savoir
  - --count-by accepte les champs texte et entiers ; --summary les entiers, flottants et durées.
  - Percentiles : exacts à 1 % près, affichés avec « ≈ ». Min, max et moyenne sont exacts.
  - Un champ qui a plus de --max-keys valeurs différentes (identifiants...) passe en comptage approché,
    signalé « ≈ n (± e) » : les valeurs vraiment fréquentes restent présentes.
  - « sans valeur » : entrées où le champ est absent ou invalide ; elles ne faussent pas les résumés.
  - Les options de la ligne de commande l'emportent sur la clé « stats » du profil."""

# -------------------------------------------------------------------- anomalies

DESCRIPTION_ANOMALIES = """\
Applique les règles de détection du profil (celles de type « window » et « sequence ») sur l'ensemble des
fichiers, triés par date :
  rafale     N entrées du même groupe en un temps donné (exemple : 5 erreurs du même hôte en 1 minute)
  manque     un événement A sans l'événement B attendu dans le délai (exemple : requête sans réponse en 30 s)
  suivi      A suivi de B dans le délai (exemple : une erreur suivie d'un redémarrage)
Les détections sont écrites dans l'ordre où elles sont constatées."""

EPILOGUE_ANOMALIES = """\
Exemples
  Toutes les règles du profil :
    analyseur-logs anomalies profil.json app-*.log
  Une seule règle, toutes les lignes de chaque rafale :
    analyseur-logs anomalies profil.json app-*.log --rule rafale-erreurs --details
  Nombre de détections par règle :
    analyseur-logs anomalies profil.json app-*.log --count
  Dans un script (échoue s'il y a au moins une détection) :
    analyseur-logs anomalies profil.json app-*.log --fail-on-detection --quiet || echo "anomalies !"

À savoir
  - « incomplet » : un A dont le délai est encore ouvert à la fin des fichiers (on ne sait pas si B viendrait).
    Affiché à part ; ne compte pas pour --fail-on-detection.
  - Avec --to, un délai qui dépasse la période est « incomplet », pas un manque.
  - Dans un terminal, après 1000 détections affichées, l'outil demande une fois s'il faut continuer (défaut :
    arrêter) ; --yes évite la question, et elle n'est jamais posée si la sortie est redirigée.
  - Les règles se définissent dans le profil (clé « rules », kind « window » ou « sequence »)."""

# ------------------------------------------------------------------ pre-analyse

DESCRIPTION_PREANALYSE = """\
Applique, en une seule lecture, les contrôles de la clé « preanalyse » du profil et donne un verdict par
contrôle :
  interdit   (forbidden)  ce qui ne doit pas arriver : une exception, une rafale d'erreurs, une requête sans réponse
  attendu    (required)   ce qui doit arriver : au moins N occurrences, ou pas de silence de plus de D
Un contrôle est [OK] ou [KO] ; [INCERTAIN] si une limite de mémoire (max_groups, max_pending) a pu faire
manquer des cas. Le détail n'est affiché que pour les contrôles qui ne sont pas OK."""

EPILOGUE_PREANALYSE = """\
Exemples
  Tous les contrôles du profil :
    analyseur-logs pre-analyse profil.json app-*.log
  Un seul contrôle, avec plus de cas listés :
    analyseur-logs pre-analyse profil.json app-*.log --only aucune-exception --details 50
  Seulement la journée du 28 octobre :
    analyseur-logs pre-analyse profil.json app-*.log --from 2026-10-28 --to 2026-10-29
  Dans un script (échoue si un contrôle est KO) :
    analyseur-logs pre-analyse profil.json app-*.log --fail-on-ko --quiet || echo "contrôle KO !"
  Une page à envoyer, ou un CSV pour un tableur :
    analyseur-logs pre-analyse profil.json app-*.log --format html -o preanalyse.html
    analyseur-logs pre-analyse profil.json app-*.log --format csv -o preanalyse.csv

À savoir
  - Les contrôles se définissent dans le profil (clé « preanalyse », liste « checks ») ; voir docs/grammaire.md §12.
  - Un contrôle « attendu » avec « max_gap » compte aussi le silence avant le premier événement et après le
    dernier : le début de la période est --from (sinon la première date lue), la fin est --to (sinon la dernière
    date lue).
  - Les entrées sans date valide sont comptées, mais jamais listées, et exclues dès que --from ou --to est donné.
  - « incomplet » : une requête dont le délai est encore ouvert à la fin des fichiers ; elle ne compte pas.
  - --format csv et html ajoutent la provenance (profil et son empreinte, commande, fichiers lus) ; la page HTML est
    un seul fichier, sans script ni ressource externe. Avec -o, le fichier est remplacé d'un bloc (jamais à moitié
    écrit) et un log d'entrée n'est jamais écrasé.
  - INCERTAIN ne fait pas échouer --fail-on-ko : augmentez max_groups ou max_pending dans la règle concernée."""

# ----------------------------------------------------------------------- report

DESCRIPTION_REPORT = """\
Produit un rapport complet en une seule lecture des fichiers : le bilan de lecture, les statistiques (comme
« stats ») et les anomalies (comme « anomalies »). Trois formats :
  texte   pour le terminal (défaut)
  csv     pour un tableur (statistiques, plus une ligne par détection)
  html    une page unique, autonome (sans script ni ressource externe), à ouvrir dans un navigateur"""

EPILOGUE_REPORT = """\
Exemples
  Page HTML complète :
    analyseur-logs report profil.json app-*.log --format html -o rapport.html
  Avec des statistiques choisies, sur une période :
    analyseur-logs report profil.json app-*.log --count-by level,host --summary duree \\
        --from 2026-10-28 --to 2026-10-29 --format html -o rapport-28.html
  Seulement certaines règles d'anomalies, texte dans le terminal :
    analyseur-logs report profil.json app-*.log --rule rafale-erreurs --rule requete-sans-reponse

À savoir
  - -o écrit le fichier d'un bloc : jamais de rapport à moitié écrit, et l'ancien reste intact en cas d'erreur.
  - Les options de « stats » (--count-by, --summary, --by, --top...) règlent les statistiques ; --rule choisit
    les règles d'anomalies. Pas de critère de recherche (--regex) : pour cela, utilisez « search » ou « stats ».
  - Au plus --max-detections détections sont listées par règle ; le total reste exact. La liste complète :
    analyseur-logs anomalies profil.json app-*.log --rule NOM --format csv
  - Traçabilité : le rapport (texte, CSV, HTML) porte la version de l'outil, l'empreinte SHA-256 du profil
    (celle de « sha256sum profil.json »), la date, le dossier, la commande et les fichiers lus (taille, date de
    modification). SOURCE_DATE_EPOCH fixe la date (rapports reproductibles). --log FICHIER garde en plus un
    journal des durées et des avertissements."""

# ---------------------------------------------------------------------- erreurs

_TRADUCTIONS = (
    (re.compile(r"the following arguments are required: (.*)"), r"arguments obligatoires manquants : \1"),
    (re.compile(r"unrecognized arguments: (.*)"), r"arguments non reconnus : \1"),
    (re.compile(r"invalid choice: (.*?) \(choose from (.*)\)"), r"choix invalide : \1 (choix possibles : \2)"),
    (re.compile(r"expected one argument"), r"une valeur est attendue"),
    (re.compile(r"invalid (.*?) value: (.*)"), r"valeur invalide : \2"),
    (re.compile(r"not allowed with argument (.*)"), r"incompatible avec \1"),
    (re.compile(r"ambiguous option: (.*?) could match (.*)"), r"option ambiguë : \1 pourrait être \2"),
)
_ARGUMENT = re.compile(r"argument (.*?): (.*)", re.DOTALL)


_CHOIX = re.compile(r"invalid choice: '(.*?)' \(choose from (.*)\)")


def suggestion(mot: str, candidats: Sequence[str]) -> str:
    """« Vouliez-vous dire « x » ? » pour un mot proche d'un candidat, sinon rien."""
    sans_tiret = {c.lstrip("-"): c for c in candidats}   # « -search » ou « --limite » : on compare sans les tirets
    proches = difflib.get_close_matches(mot.lstrip("-"), list(sans_tiret), n=1, cutoff=0.6)
    return " Vouliez-vous dire « %s » ?" % sans_tiret[proches[0]] if proches else ""


def traduire_erreur(message: str) -> str:
    """Messages courants d'`argparse` en français ; les autres (déjà écrits en français) sont inchangés.
    Une faute de frappe dans un choix (nom de commande) reçoit une suggestion."""
    prefixe, reste = "", message
    trouve = _ARGUMENT.fullmatch(message)
    if trouve is not None:
        prefixe, reste = "argument %s : " % trouve.group(1), trouve.group(2)
    for motif, remplacement in _TRADUCTIONS:
        if motif.fullmatch(reste):
            traduit = prefixe + motif.sub(remplacement, reste)
            choix = _CHOIX.fullmatch(reste)
            if choix is not None:
                candidats = [c.strip().strip("'") for c in choix.group(2).split(",")]
                traduit += suggestion(choix.group(1), candidats)
            return traduit
    return message


class FormateurAide(argparse.RawDescriptionHelpFormatter):
    """Conserve les retours à la ligne des descriptions et exemples ; « utilisation » au lieu de « usage »."""

    def add_usage(self, usage: Optional[str], actions: Sequence[Any], groups: Any, prefix: Optional[str] = None) -> None:
        super().add_usage(usage, actions, groups, "utilisation : " if prefix is None else prefix)


class ParseurFr(argparse.ArgumentParser):
    """`ArgumentParser` dont l'aide et les erreurs courantes sont en français."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        kw["add_help"] = False
        kw.setdefault("formatter_class", FormateurAide)
        super().__init__(*args, **kw)
        self._positionals.title = "arguments obligatoires"
        self._optionals.title = "aide"
        self.add_argument("-h", "--help", action="help", default=argparse.SUPPRESS,
                          help="affiche cette aide et quitte")

    def options(self) -> List[str]:
        """Options de ce parseur (`--limit`, `-h`...), pour suggérer l'option voulue après une faute de frappe."""
        return list(self._option_string_actions)

    def trier_groupes(self, cle: Any) -> None:
        """Réordonne les groupes d'options de l'aide (tri stable) ; encapsule les détails internes d'argparse."""
        self._action_groups.sort(key=cle)

    def commandes(self) -> List[str]:
        """Noms des sous-commandes de ce parseur (vide pour une sous-commande)."""
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                return list(action.choices)
        return []

    def sous_parseur(self, nom: str) -> "ParseurFr":
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                return action.choices[nom]  # type: ignore[no-any-return]
        raise KeyError(nom)

    def error(self, message: str) -> Any:   # type: ignore[override]
        self.print_usage(sys.stderr)
        texte = "%s : erreur : %s\n" % (self.prog, traduire_erreur(message))
        commandes = self.commandes()
        if commandes and "COMMANDE" in message and "invalid choice" not in message:
            texte += "Commandes disponibles : %s\n" % ", ".join(commandes)
        self.exit(2, texte + "Aide : %s -h\n" % self.prog)


DESCRIPTIONS = {
    "check": (DESCRIPTION_CHECK, EPILOGUE_CHECK),
    "profils": (DESCRIPTION_PROFILS, EPILOGUE_PROFILS),
    "run": (DESCRIPTION_RUN, EPILOGUE_RUN),
    "search": (DESCRIPTION_SEARCH, EPILOGUE_SEARCH),
    "stats": (DESCRIPTION_STATS, EPILOGUE_STATS),
    "anomalies": (DESCRIPTION_ANOMALIES, EPILOGUE_ANOMALIES),
    "pre-analyse": (DESCRIPTION_PREANALYSE, EPILOGUE_PREANALYSE),
    "report": (DESCRIPTION_REPORT, EPILOGUE_REPORT),
    "trajectoires": (DESCRIPTION_TRAJECTOIRES, EPILOGUE_TRAJECTOIRES),
    "interface": (DESCRIPTION_INTERFACE, EPILOGUE_INTERFACE),
}  # type: Dict[str, Any]

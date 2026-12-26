"""Essai de l'interface dans un vrai Chrome sans fenêtre : scénarios par onglet, constats, captures.

Outil de développement, hors de la suite `unittest` (il lui faut Chrome). Tout se passe dans un dossier
temporaire : profils copiés (`SENTINELLE_PROFILS` pointé dessus), `HOME`, scénario de trajectoires généré,
exports, profil Chrome jetable. `profiles/` du dépôt n'est jamais écrit (empreintes comparées à la fin).
L'interface est lancée en sous-processus (`--no-browser`, port libre) ; Chrome est piloté par tubes
(`scripts/cdp.py`), sans port de débogage ; l'adresse à jeton ne passe jamais dans une ligne de commande.

    python3 scripts/essai_navigateur.py                    # tous les scénarios
    python3 scripts/essai_navigateur.py --seulement recherche,exports
    python3 scripts/essai_navigateur.py --captures-doc docs/captures

Sorties dans `out/essai-navigateur/<date>/` : captures `NN-scenario-etape.png`, `constats.txt`, `console.txt`,
`interface.log`. Code de sortie : 0 tout est OK, 1 au moins un constat KO, 2 environnement indisponible
(Python autre que 3.12, Chrome introuvable, interface qui ne démarre pas).
"""

import argparse
import datetime
import fcntl
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(RACINE, "src")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)

from cdp import ClientCdp, ErreurCdp  # noqa: E402

CIBLE = (3, 12)
CODE_OK, CODE_KO, CODE_ENVIRONNEMENT = 0, 1, 2
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
LOGS_FICTIFS = ("simple.log", "sequence.log", "rafale.log")  # copiés : aucun chemin du poste dans les captures
LARGEUR, HAUTEUR = 1400, 900
DELAI_ANALYSE = 60.0
DELAI_DEMARRAGE = 30.0  # l'interface doit écrire son adresse d'ouverture dans ce délai

# Captures du guide de l'interface (`--captures-doc`) : nom stable -> capture de l'essai.
CAPTURES_DOC = {
    "recherche.png": "recherche-resultats",
    "export.png": "exports-panneau",
    "anomalies.png": "anomalies-detections",
    "pre-analyse.png": "preanalyse-verdicts",
    "regles.png": "regles-modifiable",
    "trajectoires.png": "trajectoires-vue",
    "accueil.png": "accueil",
}


class Constat(NamedTuple):
    scenario: str
    libelle: str
    ok: bool
    detail: str


class Contexte:
    """Dossiers de l'essai, client Chrome et constats ; `js` et `attendre` raccourcissent les scénarios."""

    def __init__(self, sortie: str, tmp: str, client: ClientCdp, url: str) -> None:
        self.sortie, self.tmp, self.client, self.url = sortie, tmp, client, url
        self.profils = os.path.join(tmp, "profils")
        self.exports = os.path.join(tmp, "exports")
        self.scenario_traj = os.path.join(tmp, "scenario")
        self.logs = os.path.join(tmp, "logs")
        self.constats = []  # type: List[Constat]
        self.captures = {}  # type: Dict[str, str]   # étape -> chemin du PNG
        self.scenario = ""
        self._rang = 0

    def js(self, expression: str) -> object:
        return self.client.evaluer(expression)

    def attendre(self, expression: str, delai: float = 15.0) -> object:
        return self.client.attendre(expression, delai)

    def verifier(self, ok: object, libelle: str, detail: object = "") -> bool:
        self.constats.append(Constat(self.scenario, libelle, bool(ok), str(detail)))
        return bool(ok)

    def capture(self, etape: str) -> None:
        self._rang += 1
        chemin = os.path.join(self.sortie, "%02d-%s.png" % (self._rang, etape))
        self.client.capture(chemin)
        self.captures[etape] = chemin

    def formulaire(self, profil: str, fichiers: Sequence[str]) -> None:
        """Formulaire commun rempli puis profil vérifié (comme une saisie suivie de « changement »)."""
        self.js(
            "$('fichiers').value = %s; $('profil').value = %s; "
            "$('profil').dispatchEvent(new Event('change')); 1" % (json.dumps("\n".join(fichiers)), json.dumps(profil))
        )
        self.attendre(
            "$('etat-profil').textContent.indexOf('✓') === 0 || $('etat-profil').textContent.indexOf('✗') === 0"
        )

    def onglet(self, nom: str) -> None:
        self.js("document.querySelector('[data-onglet=\"%s\"]').click(); 1" % nom)


# ------------------------------------------------------------------ scénarios
# Chaque scénario utilise les ids de la page listés dans IDS_UTILISES (un test vérifie qu'ils existent encore).

IDS_UTILISES = {
    "demarrage": ["version", "connexion", "avertissements"],
    "recherche": [
        "profil",
        "fichiers",
        "etat-profil",
        "regex",
        "lancer",
        "resultats",
        "bilan",
        "entetes",
        "lignes",
        "detail",
    ],
    "noms": ["dossier-chemin", "dossier-elements", "dossier-message"],
    "exports": ["exporter", "export", "export-dossier", "export-ok", "export-nom", "export-erreur", "exporter-retour"],
    "anomalies": ["ano-regles", "ano-lancer", "ano-resultats", "ano-bilan", "ano-lignes"],
    "preanalyse": ["pa-controles", "pa-lancer", "pa-verdict", "pa-lignes", "pa-rapport", "pa-exporter-retour"],
    "regles": ["rg-etat", "rg-modifie", "rg-appliquer", "rg-enregistrer", "rg-messages", "rg-liste"],
    "trajectoires": ["traj-lancer", "traj-messages", "v3-mesures", "v3-temps"],
    "accueil": ["jeu", "jeu-resume", "resume-modifier", "ac-bilan", "ac-fichiers", "ac-problemes", "ac-resultats"],
}


def scenario_demarrage(ctx: Contexte) -> None:
    version = ctx.attendre("$('version').textContent")
    ctx.verifier("Python 3.12" in str(version), "version et Python affichés", version)
    ctx.verifier(ctx.js("$('connexion').textContent") == "", "connexion établie")
    ctx.verifier(
        ctx.js("$('avertissements').hidden"),
        "aucun avertissement (Python 3.12, profils trouvés)",
        ctx.js("$('avertissements').textContent"),
    )


def scenario_recherche(ctx: Contexte) -> None:
    ctx.onglet("recherche")
    ctx.formulaire("exemple", [os.path.join(ctx.logs, "simple.log")])
    ctx.js("$('regex').value = 'ERROR'; $('lancer').click(); 1")
    ctx.attendre("!$('resultats').hidden && $('lignes').children.length > 0", DELAI_ANALYSE)
    ctx.verifier(
        "4 résultat(s)" in str(ctx.js("$('bilan').textContent")),
        "4 résultats ERROR dans simple.log",
        ctx.js("$('bilan').textContent"),
    )
    entetes = ctx.js("Array.from($('entetes').children).map(function (t) { return t.textContent; })")
    ctx.verifier(isinstance(entetes, list) and entetes[:2] == ["date", "fichier:ligne"], "en-têtes du tableau", entetes)
    ctx.js("$('lignes').children[0].click(); 1")
    detail = ctx.attendre(
        "!$('detail').hidden && $('detail').textContent.indexOf('[ERROR]') >= 0 && $('detail').textContent"
    )  # après « relecture de l'entrée… »
    ctx.verifier("ERROR" in str(detail), "un clic relit l'entrée complète", str(detail)[:80])
    ctx.capture("recherche-resultats")


def scenario_noms(ctx: Contexte) -> None:
    """Dossier et log dont le nom n'est pas de l'UTF-8 : parcourus, ajoutés et analysés depuis la page."""
    dossier = os.path.join(ctx.tmp, "noms", os.fsdecode(b"d\xe9pot"))
    os.makedirs(dossier)
    shutil.copy(os.path.join(ctx.logs, "simple.log"), os.path.join(dossier, os.fsdecode(b"caf\xe9.log")))
    ctx.formulaire("exemple", [])
    ctx.js("ouvrirDossier(%s).then(function () { return 1; })" % json.dumps(os.path.dirname(dossier)))
    ctx.attendre("$('dossier-chemin').value === %s" % json.dumps(os.path.dirname(dossier)))
    ctx.js("$('dossier-elements').querySelector('tr.dossier').children[1].click(); 1")
    ouvert = ctx.attendre("($('dossier-elements').querySelector('input') && 'oui') || $('dossier-message').textContent")
    if not ctx.verifier(ouvert == "oui", "dossier au nom non UTF-8 ouvert", ouvert):
        return
    ctx.js("$('fichiers').value = $('dossier-elements').querySelector('input').dataset.chemin; 1")
    ctx.onglet("recherche")
    ctx.js("$('resultats').hidden = true; $('regex').value = 'ERROR'; $('lancer').click(); 1")
    ctx.attendre("!$('resultats').hidden && $('lignes').children.length > 0", DELAI_ANALYSE)
    bilan = ctx.js("$('bilan').textContent")
    ctx.verifier("4 résultat(s)" in str(bilan), "log au nom non UTF-8 analysé", bilan)


def scenario_exports(ctx: Contexte) -> None:
    if ctx.js("$('resultats').hidden"):
        scenario_recherche(ctx)
        ctx.scenario = "exports"
    noms = []  # type: List[str]
    for essai in (1, 2):
        ctx.js("$('exporter').click(); 1")
        ctx.attendre("$('export').open")
        ctx.js("ouvrirDossierExport(%s).then(function () { return 1; })" % json.dumps(ctx.exports))
        ctx.attendre("$('export-dossier').value === %s" % json.dumps(ctx.exports))
        if essai == 1:
            ctx.capture("exports-panneau")
        ctx.js("$('export-ok').click(); 1")
        retour = ctx.attendre(
            "$('exporter-retour').textContent.indexOf('✓') === 0 && !$('export').open "
            "&& $('exporter-retour').textContent"
        )
        noms.append(os.path.basename(str(retour).rsplit(" ", 1)[-1]))
        ctx.js("$('exporter-retour').textContent = ''; 1")
    fichiers = sorted(os.listdir(ctx.exports))
    ctx.verifier(
        len(fichiers) == 2 and noms[1].endswith("-2.csv"), "second export suffixé « -2 », rien d'écrasé", fichiers
    )
    with open(os.path.join(ctx.exports, noms[0]), encoding="utf-8-sig") as f:
        entete = f.readline().strip()
    ctx.verifier(entete.startswith("date,fichier,ligne"), "en-tête du CSV", entete)
    ctx.js("$('exporter').click(); 1")
    ctx.attendre("$('export').open")
    ctx.js("$('export-nom').value = '../evasion'; $('export-ok').click(); 1")
    erreur = ctx.attendre("$('export-erreur').textContent")
    ctx.verifier("sans dossier" in str(erreur), "nom avec dossier refusé", erreur)
    ctx.js("$('export').close(); 1")


def scenario_anomalies(ctx: Contexte) -> None:
    ctx.formulaire("controle-exemple", [os.path.join(ctx.logs, "sequence.log"), os.path.join(ctx.logs, "rafale.log")])
    ctx.onglet("anomalies")
    ctx.attendre("document.querySelectorAll('#ano-regles input').length > 0")
    ctx.js("$('ano-lancer').click(); 1")
    ctx.attendre("!$('ano-resultats').hidden && $('ano-lignes').children.length > 0", DELAI_ANALYSE)
    bilan = ctx.js("$('ano-bilan').textContent")
    ctx.verifier("9 détection(s)" in str(bilan), "9 détections (rafales, manques, suivis)", str(bilan)[:120])
    ctx.capture("anomalies-detections")


def scenario_preanalyse(ctx: Contexte) -> None:
    ctx.formulaire("controle-exemple", [os.path.join(ctx.logs, "sequence.log"), os.path.join(ctx.logs, "rafale.log")])
    ctx.onglet("preanalyse")
    ctx.attendre("document.querySelectorAll('#pa-controles input').length > 0")
    ctx.js("$('pa-lancer').click(); 1")
    verdict = ctx.attendre("$('pa-verdict').textContent", DELAI_ANALYSE)
    ctx.verifier(verdict == "Verdict : 3 KO, 2 OK sur 5 contrôle(s)", "verdict de controle-exemple", verdict)
    ordre = ctx.js(
        "Array.prototype.map.call(document.querySelectorAll('#pa-lignes .pa-statut'),"
        " function (x) { return x.textContent; }).join(',')"
    )
    ctx.verifier(ordre == "KO,KO,KO,OK,OK", "KO listés d'abord", ordre)
    ouvert = ctx.js(
        "var li = document.querySelector('#pa-lignes li.ouvert');"
        " li ? li.querySelector('.pa-titre').textContent + ' | ' + li.querySelector('.pa-raison').textContent : ''"
    )
    ctx.verifier(
        str(ouvert).startswith("aucune ligne ERROR | ") and "aucune n'est permise" in str(ouvert),
        "premier KO déplié avec sa raison",
        ouvert,
    )
    ctx.js("document.querySelector('#pa-lignes li.ouvert .pa-cas tr[tabindex]').click(); 1")
    entree = ctx.attendre(
        "var p = document.querySelector('#pa-lignes li.ouvert .pa-entree');"
        " p && !p.hidden && p.textContent.indexOf('ERROR') >= 0 && p.textContent"
    )
    ctx.verifier(
        "rafale.log:" in str(entree) or "sequence.log:" in str(entree), "entrée relue au clic", str(entree)[:80]
    )
    ctx.capture("preanalyse-verdicts")
    ctx.js("$('pa-rapport').click(); 1")
    ctx.attendre("$('export').open")
    ctx.js("ouvrirDossierExport(%s).then(function () { $('export-ok').click(); return 1; })" % json.dumps(ctx.exports))
    retour = ctx.attendre(
        "$('pa-exporter-retour').textContent.indexOf('✓') === 0 && $('pa-exporter-retour').textContent"
    )
    ctx.verifier(str(retour).endswith(".html"), "rapport HTML écrit", retour)


def scenario_regles(ctx: Contexte) -> None:
    copie = os.path.join(ctx.profils, "controle-exemple.json")
    avant = empreintes(ctx.profils).get("controle-exemple.json")
    ctx.formulaire("controle-exemple", [os.path.join(ctx.logs, "rafale.log")])
    ctx.onglet("regles")
    ctx.attendre("$('rg-etat').textContent.indexOf('règle(s)') >= 0")
    ctx.verifier(
        "lecture seule" not in str(ctx.js("$('rg-modifie').textContent")),
        "profil des dossiers modifiable",
        ctx.js("$('rg-modifie').textContent"),
    )
    ctx.js("document.querySelector('.rg-ajouter[data-kind=\"window\"]').click(); 1")
    ctx.attendre("$('rg-appliquer').offsetParent !== null")  # éditeur ouvert sur la nouvelle règle
    ctx.js("$('rg-appliquer').click(); 1")
    ctx.attendre("!$('rg-enregistrer').disabled")
    ctx.capture("regles-modifiable")
    ctx.js("$('rg-enregistrer').click(); 1")
    message = ctx.attendre(
        "$('rg-messages').textContent.indexOf('✓ enregistré dans') >= 0 && $('rg-messages').textContent"
    )
    ctx.verifier("✓ enregistré dans" in str(message), "enregistré", str(message)[:100])
    ctx.verifier(empreintes(ctx.profils).get("controle-exemple.json") != avant, "la copie du profil a changé")
    ctx.verifier(glob.glob(copie + ".*.bak"), "copie .bak datée de l'ancienne version")
    pastilles = ctx.js("document.querySelectorAll('#rg-liste .rg-pastille').length")
    ctx.verifier(bool(pastilles), "champs extraits en pastilles", pastilles)
    if pastilles:
        ctx.js("document.querySelector('#rg-liste .rg-pastille').click(); 1")
        ctx.attendre("document.activeElement && document.activeElement.classList.contains('rg-x-regex')")
        ctx.verifier(True, "clic sur une pastille : éditeur ouvert sur sa regex")
    ailleurs = os.path.join(ctx.tmp, "ailleurs", "hors-dossier.json")
    os.makedirs(os.path.dirname(ailleurs), exist_ok=True)
    shutil.copy(os.path.join(RACINE, "profiles", "exemple.json"), ailleurs)
    ctx.formulaire(ailleurs, [os.path.join(ctx.logs, "rafale.log")])
    ctx.attendre("$('rg-etat').textContent.indexOf('hors-dossier') >= 0")
    raison = ctx.js("$('rg-modifie').textContent")
    ctx.verifier(
        "lecture seule" in str(raison) and ctx.js("$('rg-enregistrer').disabled"),
        "profil hors des dossiers : lecture seule, raison affichée",
        raison,
    )


def scenario_trajectoires(ctx: Contexte) -> None:
    fichiers = sorted(glob.glob(os.path.join(ctx.scenario_traj, "*.log")))
    ctx.formulaire("trajectoires-enu", fichiers)
    ctx.onglet("trajectoires")
    ctx.js("$('traj-lancer').click(); 1")
    rendu = ctx.attendre(
        "$('v3-mesures') && $('v3-mesures').textContent.indexOf('rendu') >= 0 && $('v3-mesures').textContent",
        DELAI_ANALYSE,
    )
    ligne = [l for l in str(rendu).splitlines() if l.startswith("rendu")]
    ctx.verifier(
        bool(ligne) and ("WebGL" in ligne[0] or "Canvas 2D" in ligne[0]),
        "scène chargée, rendu noté",
        ligne[0] if ligne else rendu,
    )
    # Aux deux tiers du scénario : des traînées et des cônes à voir sur la capture.
    ctx.js("$('v3-temps').value = 6600; $('v3-temps').dispatchEvent(new Event('input')); 1")
    time.sleep(1.0)  # quelques images dessinées avant la capture
    ctx.capture("trajectoires-vue")


def scenario_accueil(ctx: Contexte) -> None:
    # Dernier scénario : les onglets précédents ont laissé leur résultat dans « Derniers résultats ».
    absent = os.path.join(ctx.logs, "absent.log")
    ctx.formulaire("exemple", [os.path.join(ctx.logs, "simple.log"), os.path.join(ctx.logs, "rafale.log"), absent])
    ctx.onglet("recherche")
    ctx.verifier(ctx.js("$('jeu').hidden && !$('jeu-resume').hidden"), "hors de l'accueil : formulaire replié")
    ctx.js("$('resume-modifier').click(); 1")
    ctx.verifier(ctx.js("!$('onglet-accueil').hidden && !$('jeu').hidden"), "« Modifier » ramène à l'accueil")
    bilan = ctx.attendre("$('ac-bilan').textContent.indexOf('2 fichiers') === 0 && $('ac-bilan').textContent")
    ctx.verifier(str(bilan).startswith("2 fichiers · "), "inventaire : nombre et taille", bilan)
    ctx.verifier(ctx.js("$('ac-fichiers').children.length") == 2, "deux fichiers listés")
    probleme = ctx.js("$('ac-problemes').textContent")
    ctx.verifier("absent.log : introuvable" in str(probleme), "ligne introuvable signalée", probleme)
    resultats = ctx.js(
        "Array.from(document.querySelectorAll('#ac-resultats .ac-resultat:not(.vide)'))"
        ".map(function (b) { return b.dataset.aller; })"
    )
    ctx.verifier(
        isinstance(resultats, list) and {"recherche", "anomalies", "preanalyse"} <= set(resultats),
        "derniers résultats des onglets lancés",
        resultats,
    )
    ctx.capture("accueil")


SCENARIOS = {
    "demarrage": scenario_demarrage,
    "recherche": scenario_recherche,
    "noms": scenario_noms,
    "exports": scenario_exports,
    "anomalies": scenario_anomalies,
    "preanalyse": scenario_preanalyse,
    "regles": scenario_regles,
    "trajectoires": scenario_trajectoires,
    "accueil": scenario_accueil,
}  # type: Dict[str, Callable[[Contexte], None]]


# ------------------------------------------------------------------ lancement


def empreintes(dossier: str) -> Dict[str, str]:
    resultat = {}
    for chemin in sorted(glob.glob(os.path.join(dossier, "*"))):
        if os.path.isfile(chemin):
            with open(chemin, "rb") as f:
                resultat[os.path.basename(chemin)] = hashlib.sha256(f.read()).hexdigest()
    return resultat


def preparer(tmp: str) -> Dict[str, str]:
    """Dossiers de l'essai et environnement minimal de l'interface (aucune variable du poste n'y passe)."""
    import generer_scenario  # scripts/ : même dossier

    for nom in ("profils", "home", "exports", "chrome", "logs"):
        os.makedirs(os.path.join(tmp, nom))
    for nom in LOGS_FICTIFS:
        shutil.copy(os.path.join(FIXTURES, nom), os.path.join(tmp, "logs"))
    for profil in glob.glob(os.path.join(RACINE, "profiles", "*.json")):
        shutil.copy(profil, os.path.join(tmp, "profils"))
    generer_scenario.ecrire(os.path.join(tmp, "scenario"), 1800.0, 3, 7, "enu")
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.path.join(tmp, "home"),
        "SENTINELLE_PROFILS": os.path.join(tmp, "profils"),
        "PYTHONPATH": SRC,
        "LANG": "C.UTF-8",
    }


def lire_adresse(processus: subprocess.Popen, delai: float) -> str:
    """Première ligne de la sortie standard (l'adresse à jeton), attendue au plus `delai` secondes ; un fil
    continue ensuite de vider le tube, pour que l'interface ne bloque jamais en écrivant."""
    lignes = []  # type: List[str]
    lue = threading.Event()
    sortie = processus.stdout
    assert sortie is not None

    def vider() -> None:
        try:
            for ligne in sortie:
                if not lue.is_set():
                    lignes.append(ligne.strip())
                    lue.set()
        finally:
            lue.set()  # fin du processus avant toute ligne
            sortie.close()

    fil = threading.Thread(target=vider, daemon=True)
    fil.start()
    processus.vidage = fil  # type: ignore[attr-defined]   # attendu par `arreter`
    lue.wait(delai)
    return lignes[0] if lignes else ""


def lancer_interface(
    env: Dict[str, str],
    journal: str,
    pyz: Optional[str],
    delai: float = DELAI_DEMARRAGE,
    commande: Optional[List[str]] = None,
) -> "tuple":
    """(processus, adresse d'ouverture à jeton) ; l'adresse est lue sur la sortie standard de l'interface."""
    if commande is None:
        commande = ([sys.executable, pyz] if pyz else [sys.executable, "-m", "analyseur_logs"]) + [
            "interface",
            "--no-browser",
            "--port",
            "0",
        ]
    with open(journal, "w", encoding="utf-8") as erreurs:
        processus = subprocess.Popen(
            commande, env=env, stdout=subprocess.PIPE, stderr=erreurs, text=True, cwd=env["HOME"]
        )
    ligne = lire_adresse(processus, delai)
    if "/ouvrir?jeton=" not in ligne:
        arreter(processus)
        raise RuntimeError("l'interface n'a pas donné son adresse en %.0f s (voir %s)" % (delai, journal))
    return processus, ligne


def lancer_chrome(chrome: str, profil: str) -> "tuple":
    """(processus, client) : Chrome sans fenêtre, piloté par ses descripteurs 3 (commandes) et 4 (réponses)."""
    commandes_l, commandes_e = os.pipe()
    reponses_l, reponses_e = os.pipe()
    # Dans l'enfant, les tubes deviennent les descripteurs 3 et 4 attendus par Chrome. Copiés d'abord au-delà
    # de 4 (F_DUPFD), pour qu'un tube qui serait déjà le 3 ou le 4 ne soit jamais écrasé par l'autre dup2.
    # preexec_fn est sûr ici : seul le fil qui vide la sortie de l'interface tourne, et il n'y prend aucun verrou
    # partagé avec l'enfant (fork puis exec aussitôt).

    def dans_l_enfant() -> None:
        lecture = fcntl.fcntl(commandes_l, fcntl.F_DUPFD, 5)
        ecriture = fcntl.fcntl(reponses_e, fcntl.F_DUPFD, 5)
        os.dup2(lecture, 3)
        os.dup2(ecriture, 4)

    try:
        processus = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--remote-debugging-pipe",
                "--user-data-dir=" + profil,
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--window-size=%d,%d" % (LARGEUR, HAUTEUR),
                "about:blank",
            ],
            pass_fds=(3, 4),
            preexec_fn=dans_l_enfant,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except BaseException:
        for fd in (commandes_l, commandes_e, reponses_l, reponses_e):
            os.close(fd)
        raise
    os.close(commandes_l)
    os.close(reponses_e)
    return processus, ClientCdp(commandes_e, reponses_l)


def arreter(processus: Optional[subprocess.Popen]) -> None:
    """Arrêt propre (SIGTERM), forcé après 10 s ; attend aussi le fil qui vide sa sortie, s'il y en a un."""
    if processus is None:
        return
    if processus.poll() is None:
        processus.terminate()
        try:
            processus.wait(10)
        except subprocess.TimeoutExpired:
            processus.kill()
            processus.wait(10)
    fil = getattr(processus, "vidage", None)
    if fil is not None:
        fil.join(5)


def ecrire_rapport(sortie: str, ctx: Contexte) -> None:
    with open(os.path.join(sortie, "constats.txt"), "w", encoding="utf-8") as f:
        for c in ctx.constats:
            f.write(
                "%s  %-12s %s%s\n"
                % ("OK" if c.ok else "KO", c.scenario, c.libelle, " — " + c.detail if c.detail else "")
            )
    with open(os.path.join(sortie, "console.txt"), "w", encoding="utf-8") as f:
        for ligne in ctx.client.exceptions:
            f.write("exception : %s\n" % ligne)
        for ligne in ctx.client.console:
            f.write("console : %s\n" % ligne)


def copier_captures_doc(ctx: Contexte, dossier: str) -> List[str]:
    os.makedirs(dossier, exist_ok=True)
    copiees = []
    for nom, etape in CAPTURES_DOC.items():
        if etape in ctx.captures:
            shutil.copy(ctx.captures[etape], os.path.join(dossier, nom))
            copiees.append(nom)
    return copiees


def analyser_arguments(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parseur = argparse.ArgumentParser(description="Essai de l'interface dans Chrome sans fenêtre (développement).")
    parseur.add_argument("--seulement", metavar="A,B", help="scénarios à jouer : " + ", ".join(SCENARIOS))
    parseur.add_argument("--sortie", help="dossier des captures et constats (défaut : out/essai-navigateur/<date>)")
    parseur.add_argument("--garder", action="store_true", help="garder le dossier temporaire (profils, exports)")
    parseur.add_argument("--pyz", help="lancer l'interface depuis cette archive .pyz au lieu de src/")
    parseur.add_argument("--chrome", help="Chrome à utiliser (défaut : google-chrome ou chromium du PATH)")
    parseur.add_argument("--captures-doc", metavar="DOSSIER", help="copier les captures du guide dans ce dossier")
    args = parseur.parse_args(argv)
    noms = [n.strip() for n in (args.seulement or ",".join(SCENARIOS)).split(",") if n.strip()]
    inconnus = [n for n in noms if n not in SCENARIOS]
    if inconnus:
        parseur.error("scénario inconnu : %s (connus : %s)" % (", ".join(inconnus), ", ".join(SCENARIOS)))
    args.scenarios = ["demarrage"] + [n for n in noms if n != "demarrage"]
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = analyser_arguments(argv)
    if sys.version_info[:2] != CIBLE:
        print("essai_navigateur : Python %d.%d attendu (ici %s)" % (CIBLE + (sys.version.split()[0],)), file=sys.stderr)
        return CODE_ENVIRONNEMENT
    from analyseur_logs.navigateur import trouver_chrome

    chrome = trouver_chrome(args.chrome)
    if chrome is None:
        print("essai_navigateur : Chrome introuvable (google-chrome, chromium) : précisez --chrome", file=sys.stderr)
        return CODE_ENVIRONNEMENT
    sortie = args.sortie or os.path.join(
        RACINE, "out", "essai-navigateur", datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    )
    os.makedirs(sortie, exist_ok=True)
    avant = empreintes(os.path.join(RACINE, "profiles"))
    tmp = tempfile.mkdtemp(prefix="essai-navigateur-")
    interface = navigateur = client = None
    try:
        env = preparer(tmp)
        try:
            interface, adresse = lancer_interface(
                env, os.path.join(sortie, "interface.log"), args.pyz and os.path.abspath(args.pyz)
            )
            navigateur, client = lancer_chrome(chrome, os.path.join(tmp, "chrome"))
            client.ouvrir_page(LARGEUR, HAUTEUR)
            client.naviguer(adresse)
            client.attendre("typeof window.$ === 'function' && !!document.getElementById('version')")  # après /ouvrir
        except (RuntimeError, OSError, ErreurCdp) as erreur:
            print("essai_navigateur : %s" % erreur, file=sys.stderr)
            return CODE_ENVIRONNEMENT
        ctx = Contexte(sortie, tmp, client, adresse)
        for nom in args.scenarios:
            ctx.scenario = nom
            debut = time.monotonic()
            try:
                SCENARIOS[nom](ctx)
            except ErreurCdp as erreur:
                ctx.verifier(False, "scénario interrompu", erreur)
                try:
                    ctx.capture(nom + "-echec")
                except ErreurCdp:
                    pass
            print(
                "%-12s %s (%.1f s)"
                % (
                    nom,
                    "OK" if all(c.ok for c in ctx.constats if c.scenario == nom) else "KO",
                    time.monotonic() - debut,
                )
            )
        ctx.scenario = "fin"
        ctx.verifier(not client.exceptions, "aucune exception JS", "; ".join(client.exceptions[:3]))
        ctx.verifier(empreintes(os.path.join(RACINE, "profiles")) == avant, "profiles/ du dépôt inchangé")
        ecrire_rapport(sortie, ctx)
        if args.captures_doc:
            print("captures du guide : %s" % ", ".join(copier_captures_doc(ctx, args.captures_doc)))
        ko = [c for c in ctx.constats if not c.ok]
        for c in ko:
            print("KO  %s : %s%s" % (c.scenario, c.libelle, " — " + c.detail if c.detail else ""))
        print("%d constat(s), %d KO ; détail : %s" % (len(ctx.constats), len(ko), sortie))
        return CODE_KO if ko else CODE_OK
    finally:
        if client is not None:
            client.fermer()  # Chrome voit la fin de son tube de commandes et s'arrête
        arreter(navigateur)
        arreter(interface)
        if args.garder:
            print("dossier de l'essai gardé : %s" % tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

"""Ouverture de l'interface dans Chrome, sur la VM (affichage X11 par MobaXterm).

Chrome est lancé par `subprocess` (jamais le module `webbrowser`, qui choisit seul un navigateur), avec un
dossier de profil dédié : ni les onglets, ni les extensions, ni l'historique de l'utilisateur, et une
fenêtre d'application (`--app`, sans barre d'adresse). Sans Chrome ou sans `DISPLAY`, la CLI affiche l'URL.

Le jeton d'ouverture ne passe **jamais** dans les arguments de Chrome : ils sont lisibles par tous les
utilisateurs de la VM (`ps`, `/proc/<pid>/cmdline`). Chrome reçoit le chemin d'une page locale (droits 0600,
dans un dossier 0700 propre à la session) qui le redirige vers l'adresse à jeton.

Chromium installé en **snap** (Ubuntu) ne lit ni `/tmp` ni les dossiers cachés du dossier personnel : son
profil et la page d'ouverture vont alors dans `~/snap/<nom>/common/analyseur-logs`, qu'il a le droit de lire.
"""

import html
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List, Mapping, Optional

CANDIDATS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
NOM_PAGE_OUVERTURE = "ouvrir.html"

_PAGE_OUVERTURE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta http-equiv="refresh" content="0;url=%s">
<title>Sentinelle</title></head>
<body>Ouverture de l'interface…</body></html>
"""


class ErreurProfil(OSError):
    """Dossier de profil Chrome inutilisable (appartient à un autre utilisateur, ouvert aux autres)."""


def trouver_chrome(explicite: Optional[str] = None, chemin_recherche: Optional[str] = None) -> Optional[str]:
    """Chemin de Chrome : `explicite` s'il est exécutable (nom ou chemin), sinon le premier candidat du `PATH`."""
    noms = (explicite,) if explicite else CANDIDATS
    for nom in noms:
        trouve = shutil.which(nom, path=chemin_recherche)
        if trouve:
            return trouve
    return None


def nom_snap(chrome: str) -> Optional[str]:
    """Nom du snap qui fournit `chrome` (`chromium`), ou None si ce n'est pas un snap : chemin sous `/snap/`,
    lien vers `/usr/bin/snap`, ou petit script qui lance `/snap/bin/<nom>` (`chromium-browser` d'Ubuntu)."""
    if chrome.startswith("/snap/bin/"):
        return os.path.basename(chrome)
    reel = os.path.realpath(chrome)
    if reel.startswith("/snap/"):
        morceaux = reel.split("/")
        return morceaux[2] if len(morceaux) > 2 and morceaux[2] != "bin" else os.path.basename(chrome)
    if os.path.basename(reel) == "snap":
        return os.path.basename(chrome)
    try:
        with open(reel, "rb") as f:
            debut = f.read(4096)
    except OSError:
        return None
    if debut.startswith(b"#!"):
        for mot in debut.split():
            if mot.startswith(b"/snap/bin/"):
                return os.path.basename(mot.decode("utf-8", "replace"))
    return None


def dossier_snap(chrome: Optional[str], env: Mapping[str, str]) -> Optional[str]:
    """Dossier lisible par un Chrome en snap (`~/snap/<nom>/common/analyseur-logs`), None sinon."""
    nom = nom_snap(chrome) if chrome else None
    if nom is None:
        return None
    return os.path.join(env.get("HOME") or os.path.expanduser("~"), "snap", nom, "common", "analyseur-logs")


def dossier_profil(env: Mapping[str, str], chrome: Optional[str] = None) -> str:
    """Dossier de profil Chrome propre à l'outil : `$XDG_CACHE_HOME/analyseur-logs/chrome` (défaut `~/.cache`),
    ou dans le dossier du snap si Chrome en est un."""
    snap = dossier_snap(chrome, env)
    if snap is not None:
        return os.path.join(snap, "chrome")
    cache = env.get("XDG_CACHE_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".cache")
    return os.path.join(cache, "analyseur-logs", "chrome")


def preparer_profil(chemin: str) -> None:
    """Crée le dossier de profil (0700) ; refuse un dossier existant d'un autre utilisateur ou ouvert aux autres
    (il contient le cookie de l'interface)."""
    os.makedirs(chemin, mode=0o700, exist_ok=True)
    etat = os.stat(chemin)
    if hasattr(os, "getuid") and etat.st_uid != os.getuid():
        raise ErreurProfil("le dossier de profil %s appartient à un autre utilisateur" % chemin)
    if stat.S_IMODE(etat.st_mode) & 0o077:
        raise ErreurProfil(
            "le dossier de profil %s est ouvert aux autres utilisateurs (chmod 700 %s)" % (chemin, chemin)
        )


def ecrire_page_ouverture(dossier: str, url: str) -> str:
    """Écrit dans `dossier` (privé, 0700) une page 0600 qui redirige vers `url` ; rend son chemin."""
    chemin = os.path.join(dossier, NOM_PAGE_OUVERTURE)
    descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
        fichier.write(_PAGE_OUVERTURE % html.escape(url, quote=True))
    return chemin


def url_fichier(chemin: str) -> str:
    return "file://" + os.path.abspath(chemin)


def commande_chrome(chrome: str, url: str, profil: str) -> List[str]:
    return [
        chrome,
        "--user-data-dir=" + profil,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--app=" + url,
    ]


def raison_sans_affichage(env: Mapping[str, str]) -> Optional[str]:
    """Pourquoi Chrome ne pourra pas s'afficher (pas de `DISPLAY` ni de `WAYLAND_DISPLAY`), sinon None."""
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return None
    return "aucun affichage (DISPLAY vide : activez le X11 de MobaXterm)"


def lancer_chrome(chrome: str, page: str, env: Mapping[str, str]) -> "subprocess.Popen[bytes]":
    """Lance Chrome sur la page locale `page` (jamais une URL à jeton), détaché du terminal (Ctrl+C ne lui
    parvient pas) ; OSError si impossible."""
    profil = dossier_profil(env, chrome)
    preparer_profil(profil)
    return subprocess.Popen(
        commande_chrome(chrome, url_fichier(page), profil),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=dict(env),
    )


@dataclass
class Ouverture:
    """Résultat de `ouvrir` : Chrome lancé (ou None), dossier de la page d'ouverture à supprimer à l'arrêt (ou
    None), et la raison pour laquelle Chrome n'a pas été ouvert (None s'il l'a été)."""

    processus: "Optional[subprocess.Popen[bytes]]" = None
    session: Optional[str] = None
    raison: Optional[str] = None


def ouvrir(url_ouverture: str, explicite: Optional[str], env: Mapping[str, str]) -> Ouverture:
    """Ouvre l'adresse à jeton dans Chrome, par une page locale ; ne lève pas d'OSError : un échec devient une
    raison, à montrer avec l'adresse à copier. `explicite` : le Chrome de `--browser`, sinon les `CANDIDATS`."""
    raison = raison_sans_affichage(env)
    chrome = trouver_chrome(explicite)
    if raison is None and chrome is None:
        raison = (
            "Chrome introuvable (%s)" % explicite
            if explicite
            else "Chrome introuvable (google-chrome, chromium) : précisez --browser"
        )
    if raison is not None or chrome is None:
        return Ouverture(raison=raison)
    ouverture = Ouverture()
    try:
        snap = dossier_snap(chrome, env)  # Chromium en snap : pas de /tmp
        if snap is not None:
            preparer_profil(snap)
        ouverture.session = tempfile.mkdtemp(prefix="analyseur-logs-interface-", dir=snap)
        page = ecrire_page_ouverture(ouverture.session, url_ouverture)
        ouverture.processus = lancer_chrome(chrome, page, env)
    except OSError as erreur:
        ouverture.raison = "Chrome n'a pas pu être lancé (%s)" % (
            erreur if isinstance(erreur, ErreurProfil) else erreur.strerror or erreur
        )
    return ouverture


def fermer_chrome(processus: "Optional[subprocess.Popen[bytes]]", attente: float = 3.0) -> None:
    """Ferme la fenêtre lancée (le serveur est arrêté : elle ne servirait plus) ; ne lève rien.

    Si Chrome tournait déjà avec ce profil, le processus lancé a passé la main et s'est terminé : la fenêtre
    reste ouverte, sans conséquence."""
    if processus is None or processus.poll() is not None:
        return
    try:
        processus.terminate()
        processus.wait(attente)
    except subprocess.TimeoutExpired:
        try:
            processus.kill()
        except OSError:
            pass
    except OSError:
        pass

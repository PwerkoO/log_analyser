"""Ouverture de l'interface dans Chrome, sur la VM (affichage X11 par MobaXterm).

Chrome est lancé par `subprocess` (jamais le module `webbrowser`, qui choisit seul un navigateur), avec un
dossier de profil dédié : ni les onglets, ni les extensions, ni l'historique de l'utilisateur, et une
fenêtre d'application (`--app`, sans barre d'adresse). Sans Chrome ou sans `DISPLAY`, la CLI affiche l'URL.

Le jeton d'ouverture ne passe **jamais** dans les arguments de Chrome : ils sont lisibles par tous les
utilisateurs de la VM (`ps`, `/proc/<pid>/cmdline`). Chrome reçoit le chemin d'une page locale (droits 0600,
dans un dossier 0700 propre à la session) qui le redirige vers l'adresse à jeton.
"""
import html
import os
import shutil
import stat
import subprocess
from typing import List, Mapping, Optional

CANDIDATS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
NOM_PAGE_OUVERTURE = "ouvrir.html"

_PAGE_OUVERTURE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta http-equiv="refresh" content="0;url=%s">
<title>analyseur-logs</title></head>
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


def dossier_profil(env: Mapping[str, str]) -> str:
    """Dossier de profil Chrome propre à l'outil : `$XDG_CACHE_HOME/analyseur-logs/chrome` (défaut `~/.cache`)."""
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
        raise ErreurProfil("le dossier de profil %s est ouvert aux autres utilisateurs (chmod 700 %s)"
                           % (chemin, chemin))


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
    return [chrome, "--user-data-dir=" + profil, "--no-first-run", "--no-default-browser-check",
            "--disable-sync", "--app=" + url]


def raison_sans_affichage(env: Mapping[str, str]) -> Optional[str]:
    """Pourquoi Chrome ne pourra pas s'afficher (pas de `DISPLAY` ni de `WAYLAND_DISPLAY`), sinon None."""
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return None
    return "aucun affichage (DISPLAY vide : activez le X11 de MobaXterm)"


def lancer_chrome(chrome: str, page: str, env: Mapping[str, str]) -> "subprocess.Popen[bytes]":
    """Lance Chrome sur la page locale `page` (jamais une URL à jeton), détaché du terminal (Ctrl+C ne lui
    parvient pas) ; OSError si impossible."""
    profil = dossier_profil(env)
    preparer_profil(profil)
    return subprocess.Popen(commande_chrome(chrome, url_fichier(page), profil), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env=dict(env))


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

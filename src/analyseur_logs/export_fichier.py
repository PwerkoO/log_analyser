"""Écriture d'un export (CSV, HTML) dans un dossier choisi depuis l'interface, sans jamais écraser un fichier.

Logique pure, sans réseau : `api` donne le dossier et le nom reçus de la page et les morceaux à écrire. Le
fichier est créé en exclusif (`O_EXCL`) : un nom déjà pris donne `nom-2.csv`, `nom-3.csv`… ; une écriture
interrompue efface le fichier commencé. Le nom ne peut pas désigner un autre dossier (pas de `/`, pas de `..`).
"""
import datetime
import os
from typing import Iterable, Tuple

ESSAIS_NOM_MAX = 1000   # nom-2 … nom-1000 : au-delà, le dossier est jugé anormal


class ErreurExport(Exception):
    """Dossier ou nom refusé, ou écriture impossible : message pour la page."""


def nom_horodate(prefixe: str, extension: str, maintenant: datetime.datetime) -> str:
    """`recherche-2026-12-21-2327.csv` : un nom par minute, triable, sans caractère gênant."""
    sur = "".join(c if (c.isascii() and c.isalnum()) or c in "-_" else "_" for c in prefixe) or "export"
    return "%s-%s.%s" % (sur, maintenant.strftime("%Y-%m-%d-%H%M"), extension)


def valider_nom(nom: str, extension: str) -> str:
    """Nom de fichier seul ; l'extension est ajoutée si elle manque. Lève `ErreurExport`."""
    nom = nom.strip()
    if not nom:
        raise ErreurExport("nom de fichier vide")
    if "/" in nom or "\\" in nom or "\0" in nom or nom in (".", ".."):
        raise ErreurExport("« %s » : un nom de fichier seul est attendu, sans dossier" % nom)
    if nom.startswith("."):
        raise ErreurExport("« %s » : un nom commençant par un point serait caché" % nom)
    if not nom.lower().endswith("." + extension):
        nom += "." + extension
    return nom


def valider_dossier(dossier: str) -> str:
    """Chemin absolu d'un dossier existant où l'on peut écrire. Lève `ErreurExport`."""
    if not dossier.strip():
        raise ErreurExport("dossier d'export vide")
    chemin = os.path.abspath(os.path.expanduser(dossier.strip()))
    if not os.path.exists(chemin):
        raise ErreurExport("dossier introuvable : %s" % chemin)
    if not os.path.isdir(chemin):
        raise ErreurExport("ce n'est pas un dossier : %s" % chemin)
    if not os.access(chemin, os.W_OK | os.X_OK):
        raise ErreurExport("pas le droit d'écrire dans %s" % chemin)
    return chemin


def _ouvrir_nouveau(dossier: str, nom: str) -> Tuple[str, int]:
    """(chemin, descripteur) du premier nom libre : `nom`, puis `base-2.ext`, `base-3.ext`…"""
    base, ext = os.path.splitext(nom)
    for n in range(1, ESSAIS_NOM_MAX + 1):
        chemin = os.path.join(dossier, nom if n == 1 else "%s-%d%s" % (base, n, ext))
        try:
            drapeaux = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            return chemin, os.open(chemin, drapeaux, 0o644)
        except FileExistsError:
            continue
        except OSError as erreur:
            raise ErreurExport("écriture impossible dans %s : %s" % (dossier, erreur.strerror or erreur))
    raise ErreurExport("trop de fichiers « %s-N%s » dans %s : choisissez un autre nom" % (base, ext, dossier))


def ecrire_sans_ecraser(dossier: str, nom: str, extension: str, morceaux: Iterable[bytes]) -> Tuple[str, int]:
    """Écrit `morceaux` dans un nouveau fichier de `dossier` ; rend (chemin écrit, octets).

    Lève `ErreurExport` (dossier, nom, disque plein…) ; toute autre exception (lecture des résultats
    interrompue) remonte telle quelle. Dans les deux cas, le fichier commencé est effacé."""
    dossier = valider_dossier(dossier)
    nom = valider_nom(nom, extension)
    chemin, fd = _ouvrir_nouveau(dossier, nom)
    octets = 0
    try:
        with os.fdopen(fd, "wb") as f:
            for morceau in morceaux:
                f.write(morceau)
                octets += len(morceau)
    except BaseException as erreur:
        try:
            os.remove(chemin)
        except OSError:
            pass
        if isinstance(erreur, OSError):
            raise ErreurExport("écriture interrompue dans %s : %s" % (chemin, erreur.strerror or erreur))
        raise
    return chemin, octets

"""Inventaire des fichiers du formulaire commun, pour la page d'accueil de l'interface.

Chaque ligne saisie (fichier, dossier ou motif) est dépliée comme pour une analyse (`ordre.elargir_dossiers`,
motif `*.log` des dossiers, sous-dossiers selon `recursif`) ; chaque fichier trouvé est donné avec sa taille et
sa date de modification. Une ligne fautive (introuvable, dossier vide, motif sans fichier) est signalée sans
empêcher les autres. Un même fichier cité deux fois (lien, dossier et fichier) n'est compté qu'une fois, comme
dans `ordre.preparer_fichiers`. Lecture seule : rien n'est ouvert, seulement `os.stat` et le parcours des dossiers.
"""

import os
import stat
import time
from typing import Any, Dict, List, Sequence, Set, Tuple

from analyseur_logs.ordre import elargir_dossiers
from analyseur_logs.parser import ErreurLecture

FICHIERS_LISTES_MAX = 500  # au-delà, les fichiers sont comptés (nombre, octets) mais pas listés un par un
FICHIERS_COMPTES_MAX = 100_000  # au-delà, le compte s'arrête (`partiel`) : un arbre immense du partage ne bloque pas

JOKERS = "*?["


def _probleme(ligne: str, message: str) -> Dict[str, str]:
    return {"ligne": ligne, "message": message}


def inventorier(
    lignes: Sequence[str], recursif: bool, maximum: int = FICHIERS_LISTES_MAX, plafond: int = FICHIERS_COMPTES_MAX
) -> Dict[str, Any]:
    """{fichiers: [{chemin, taille, modifie}], nombre, octets, tronque, partiel, problemes: [{ligne, message}]}.

    `fichiers` garde l'ordre des lignes (puis l'ordre alphabétique d'un dossier) et au plus `maximum` éléments ;
    `nombre` et `octets` comptent les fichiers retenus, listés ou non, jusqu'à `plafond` : au-delà, `partiel` est
    vrai et les lignes suivantes ne sont plus examinées (le parcours d'un dossier déjà commencé va à son terme,
    `elargir_dossiers` n'ayant pas d'arrêt en route).
    """
    fichiers = []  # type: List[Dict[str, Any]]
    problemes = []  # type: List[Dict[str, str]]
    vus = set()  # type: Set[Tuple[int, int]]
    nombre = octets = 0
    partiel = False
    for brute in lignes:
        ligne = brute.strip()
        if not ligne:
            continue
        if partiel:
            break
        try:
            chemins = elargir_dossiers([ligne], None, recursif)
        except ErreurLecture as erreur:
            problemes.append(_probleme(ligne, erreur.message))
            continue
        for chemin in chemins:
            if nombre >= plafond:
                partiel = True
                break
            try:
                etat = os.stat(chemin)
            except FileNotFoundError:
                motif = chemin == ligne and any(c in ligne for c in JOKERS)
                problemes.append(_probleme(ligne, "aucun fichier ne correspond à ce motif" if motif else "introuvable"))
                continue
            except OSError as erreur:
                problemes.append(_probleme(ligne, "illisible : %s (%s)" % (chemin, erreur.strerror or erreur)))
                continue
            if not stat.S_ISREG(etat.st_mode):
                problemes.append(_probleme(ligne, "ce n'est pas un fichier : %s" % chemin))
                continue
            cle = (etat.st_dev, etat.st_ino)
            if cle in vus:
                continue
            vus.add(cle)
            nombre += 1
            octets += etat.st_size
            if len(fichiers) < maximum:
                fichiers.append(
                    {
                        "chemin": chemin,
                        "taille": etat.st_size,
                        "modifie": time.strftime("%Y-%m-%d %H:%M", time.localtime(etat.st_mtime)),
                    }
                )
    return {
        "fichiers": fichiers,
        "nombre": nombre,
        "octets": octets,
        "tronque": nombre > len(fichiers),
        "partiel": partiel,
        "problemes": problemes,
    }

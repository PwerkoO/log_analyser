"""Retrouver un profil par son nom : `sentinelle search java-logback app.log`.

L'argument « profil » d'une commande est soit un chemin (comme avant : il contient un séparateur de
dossier, finit par `.json` ou désigne un fichier qui existe), soit un nom cherché, dans l'ordre, dans
les dossiers de la variable d'environnement `SENTINELLE_PROFILS` (séparés par `:` sous Linux, `;`
sous Windows ; l'ancien nom `ANALYSEUR_LOGS_PROFILS` est encore lu si elle n'est pas définie). Dans
un dossier, `NOM.json` est essayé avant `NOM`. Aucun dossier n'est supposé par défaut : tout est réglage
de l'utilisateur.
"""

import os
from typing import List, Mapping, Optional, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation

VARIABLE = "SENTINELLE_PROFILS"
ANCIENNE_VARIABLE = "ANALYSEUR_LOGS_PROFILS"  # nom d'avant le renommage en Sentinelle, encore lu
SUFFIXE = ".json"


def _valeur(environnement: Mapping[str, str]) -> str:
    """`SENTINELLE_PROFILS`, ou l'ancien nom si elle n'est pas définie (même vide, la nouvelle l'emporte)."""
    if VARIABLE in environnement:
        return environnement[VARIABLE]
    return environnement.get(ANCIENNE_VARIABLE, "")


def dossiers_profils(environnement: Mapping[str, str]) -> List[str]:
    """Dossiers de la variable `SENTINELLE_PROFILS` (ou de l'ancien nom), dans l'ordre, sans éléments vides."""
    return [d for d in _valeur(environnement).split(os.pathsep) if d.strip()]


def avertissement_ancienne_variable(environnement: Mapping[str, str]) -> Optional[str]:
    """Message si seul l'ancien nom de la variable est défini ; None sinon."""
    if VARIABLE in environnement or ANCIENNE_VARIABLE not in environnement:
        return None
    return "%s est l'ancien nom de la variable, encore lu : renommez-la %s (dans ~/.bashrc)" % (
        ANCIENNE_VARIABLE,
        VARIABLE,
    )


def est_un_chemin(argument: str) -> bool:
    return (
        os.sep in argument
        or "/" in argument
        or (os.altsep is not None and os.altsep in argument)
        or argument.lower().endswith(SUFFIXE)
        or os.path.exists(argument)
    )


def _profils_du_dossier(dossier: str) -> List[Tuple[str, str]]:
    """(nom, chemin) des fichiers `*.json`, quelle que soit la casse du suffixe, dans l'ordre des noms ; à nom
    égal, `.json` en minuscules d'abord. Dossier absent ou illisible : liste vide."""
    try:
        fichiers = [f for f in os.listdir(dossier) if f.lower().endswith(SUFFIXE)]
    except OSError:
        return []
    fichiers.sort(key=lambda f: (f[: -len(SUFFIXE)] + SUFFIXE, not f.endswith(SUFFIXE), f))
    couples = [(f[: -len(SUFFIXE)], os.path.join(dossier, f)) for f in fichiers]
    return [(nom, chemin) for nom, chemin in couples if os.path.isfile(chemin)]


def _candidats(dossier: str, nom: str) -> List[str]:
    """Le nom exact d'abord (il marche même si le dossier ne se liste pas), puis `NOM.JSON`, puis sans suffixe."""
    listes = [chemin for n, chemin in _profils_du_dossier(dossier) if n == nom]
    return [os.path.join(dossier, nom + SUFFIXE)] + listes + [os.path.join(dossier, nom)]


def resoudre_profil(argument: str, environnement: Mapping[str, str]) -> str:
    """Chemin du profil désigné par `argument` ; l'argument tel quel si c'est déjà un chemin.

    Lève `ErreurConfig` si c'est un nom que aucun dossier ne contient.
    """
    if est_un_chemin(argument):
        return argument
    dossiers = dossiers_profils(environnement)
    for dossier in dossiers:
        for chemin in _candidats(dossier, argument):
            if os.path.isfile(chemin):
                return chemin
    base = (
        "profil JSON introuvable : le premier argument de la commande doit être le fichier de profil "
        "(exemple : profiles/exemple.json) ou le nom d'un profil, suivi des fichiers de log"
    )
    if dossiers:
        message = "%s ; « %s » n'est dans aucun de ces dossiers : %s (liste : sentinelle profils)" % (
            base,
            argument,
            ", ".join(dossiers),
        )
    else:
        message = "%s ; pour retrouver un profil par son nom, exporter %s=/dossier/des/profils" % (base, VARIABLE)
    raise ErreurConfig(argument, [ErreurValidation("(fichier)", message)])


def raison_sans_profil(environnement: Mapping[str, str]) -> Optional[str]:
    """Pourquoi aucun profil ne se retrouve par son nom (variable absente, dossiers introuvables, aucun
    `*.json`), avec la conséquence pour l'interface ; None s'il y a au moins un profil."""
    suite = (
        "les profils s'ouvrent par leur chemin, en lecture seule dans l'onglet Règles "
        "(export %s=/dossier/des/profils, dans ~/.bashrc)" % VARIABLE
    )
    dossiers = dossiers_profils(environnement)
    if not dossiers:
        return "%s n'est pas définie : %s" % (VARIABLE, suite)
    if not any(os.path.isdir(d) for d in dossiers):
        return "%s : dossier introuvable (%s) : %s" % (VARIABLE, ", ".join(dossiers), suite)
    if not lister_profils(environnement):
        return "%s : aucun profil (*.json) dans %s : %s" % (VARIABLE, ", ".join(dossiers), suite)
    return None


def lister_profils(environnement: Mapping[str, str]) -> List[Tuple[str, str, Optional[str]]]:
    """Profils des dossiers configurés : (nom, chemin, chemin du profil de même nom qui le masque ou None).

    Un profil est un fichier `*.json` ; son nom est celui du fichier sans `.json`. À nom égal, le premier
    dossier de la variable gagne : les suivants sont listés avec le chemin qui les masque.
    """
    vus = {}  # type: dict
    resultat = []  # type: List[Tuple[str, str, Optional[str]]]
    for dossier in dossiers_profils(environnement):
        for nom, chemin in _profils_du_dossier(dossier):  # dossier absent : la commande `profils` le signale
            resultat.append((nom, chemin, vus.get(nom)))
            vus.setdefault(nom, chemin)
    return resultat

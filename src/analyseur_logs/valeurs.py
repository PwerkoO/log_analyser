"""Valeurs partagées par `config` et les actions : durées et formats de date.

Logique pure, sans état. L'action `extract` doit convertir ses durées avec
`en_secondes`, comme `config` convertit les littéraux (`"500ms"`) avec
`lire_duree` : même calcul, donc pas d'écart d'arrondi à la comparaison.
"""

import datetime
import math
import re
import warnings
from typing import Any, Callable, Dict, List, Optional

UNITES_DUREE = {"ms": 0.001, "s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}  # type: Dict[str, float]
UNITES_CHAMP = ("ms", "s", "min", "h")  # unités d'un champ `duration` extrait

# [0-9] et non \d (chiffres Unicode) ; fullmatch et non `$` (qui accepte "10s\n").
_NOMBRE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_DUREE = re.compile(r"([0-9]+(?:\.[0-9]+)?)(ms|s|min|h|d)")

# Directives de format `strptime` admises. Pas de fuseau (%z, %Z : hors v1) ni de
# directive dépendant de la locale pour un format entier (%c, %x, %X).
_DIRECTIVES = "aAbBdfHIjmMpSUwWyYGuV%"
_FUSEAUX = "zZ"


def en_secondes(nombre: str, unite: str) -> Optional[float]:
    """`nombre` (texte) exprimé dans `unite`, converti en secondes ; None si invalide."""
    nombre = nombre.strip()
    if unite not in UNITES_DUREE or not _NOMBRE.fullmatch(nombre):
        return None
    secondes = float(nombre) * UNITES_DUREE[unite]
    return secondes if math.isfinite(secondes) else None


def lire_duree(texte: str) -> Optional[float]:
    """Durée écrite `<nombre><unité>` (ex. `500ms`, `1.5min`) en secondes ; None si mal formée.

    L'unité est obligatoire : un nombre seul est refusé.
    """
    trouve = _DUREE.fullmatch(texte)
    if trouve is None:
        return None
    return en_secondes(trouve.group(1), trouve.group(2))


def valider_format_date(format_date: str) -> Optional[str]:
    """None si `format_date` est un format `strptime` utilisable, sinon le message d'erreur."""
    if not format_date:
        return "format vide"
    i = 0
    while i < len(format_date):
        if format_date[i] != "%":
            i += 1
            continue
        if i + 1 >= len(format_date):
            return "« % » final sans directive"
        directive = format_date[i + 1]
        if directive in _FUSEAUX:
            return "directive %" + directive + " refusée (fuseaux horaires hors v1)"
        if directive not in _DIRECTIVES:
            return "directive %" + directive + " non prise en charge"
        i += 2
    # Aller-retour : attrape les combinaisons incohérentes (ex. %G sans %V).
    reference = datetime.datetime(2026, 10, 28, 10, 0, 0)
    with warnings.catch_warnings():
        # Python 3.14 signale les formats sans année (ambigus un 29 février) : ce n'est pas
        # une raison de refuser le format ici.
        warnings.simplefilter("ignore", DeprecationWarning)
        try:
            datetime.datetime.strptime(reference.strftime(format_date), format_date)
        except ValueError as erreur:
            return "format de date inutilisable : " + str(erreur)
    return None


_ENTIER = re.compile(r"[+-]?[0-9]+")
LONGUEUR_MAX_NOMBRE = 64  # au-delà, int et float sont invalides : même résultat sur tous les Python


def convertisseur(
    type_: str,
    format_date: Optional[str] = None,
    unite: Optional[str] = None,
    decimal: str = ".",
    exposant: bool = False,
) -> Optional[Callable[[str], Optional[Any]]]:
    """Fonction texte -> valeur typée (None si invalide) pour un type de champ ; None pour `str`.

    Stricte : chiffres ASCII seulement, 64 caractères au plus, ni `_`, ni espaces, ni exposant (sauf `exposant`
    pour un float : `1.0E-4`), ni `nan` / `inf` (un nombre trop grand pour un flottant est invalide).
    Partagée par le parser (groupes de `start_line`) et l'action `extract`, pour que
    les deux convertissent exactement de la même façon.
    """
    if type_ == "int":

        def en_entier(texte: str) -> Optional[int]:
            if len(texte) > LONGUEUR_MAX_NOMBRE or _ENTIER.fullmatch(texte) is None:
                return None
            return int(texte)

        return en_entier
    if type_ == "float":
        modele = re.compile(
            r"[+-]?[0-9]+(?:" + re.escape(decimal) + r"[0-9]+)?" + (r"(?:[eE][+-]?[0-9]+)?" if exposant else "")
        )

        def en_flottant(texte: str) -> Optional[float]:
            if len(texte) > LONGUEUR_MAX_NOMBRE or modele.fullmatch(texte) is None:
                return None
            nombre = float(texte.replace(decimal, ".")) if decimal != "." else float(texte)
            return nombre if math.isfinite(nombre) else None

        return en_flottant
    if type_ == "duration":
        unite_effective = unite or "s"
        return lambda texte: en_secondes(texte, unite_effective)
    if type_ == "date":
        if format_date is None:
            raise ValueError("un champ date exige un format")
        derniere = [None, None]  # type: List[Any]  # [texte, résultat] : strptime est l'appel le plus coûteux

        def en_date(texte: str) -> Optional[datetime.datetime]:
            if texte == derniere[0]:
                return derniere[1]
            try:
                resultat = datetime.datetime.strptime(texte, format_date)  # type: Optional[datetime.datetime]
            except ValueError:
                resultat = None
            derniere[0], derniere[1] = texte, resultat
            return resultat

        return en_date
    return None

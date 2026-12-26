"""Confirmation avant d'écrire un très grand nombre de lignes dans un terminal.

Seul cas visé : la sortie est un terminal **et** on peut répondre (entrée standard interactive). Une sortie
redirigée (`> fichier`, `| less`) ou un script n'est jamais interrompu. La question est écrite sur la
sortie d'erreur (la sortie standard reste réservée aux résultats). Annuler est le choix par défaut : une
touche Entrée ou une fin de fichier ne déclenchent jamais l'affichage ; Ctrl+C interrompt (code 130).
"""

import sys
from typing import Any, Optional, TextIO

SEUIL_RESULTATS = 1000  # au-delà, on demande avant d'afficher ces résultats-là
SEUIL_ENTREES_COMPLETES = 100  # idem avec `search --full` (chaque résultat occupe plusieurs lignes)
PREMIERS = 100  # « seulement les premiers » = ce nombre-ci

TOUT, PREMIERS_SEULS, ANNULER = "tout", "premiers", "annuler"
_REPONSES = {
    "t": TOUT,
    "tout": TOUT,
    "o": TOUT,
    "oui": TOUT,
    "y": TOUT,
    "yes": TOUT,
    "p": PREMIERS_SEULS,
    "premiers": PREMIERS_SEULS,
    "a": ANNULER,
    "annuler": ANNULER,
    "n": ANNULER,
    "non": ANNULER,
    "": ANNULER,
}


def est_interactif(entree: Optional[TextIO] = None, sortie: Optional[TextIO] = None) -> bool:
    """Peut-on poser la question ? Il faut un terminal en entrée et en sortie."""
    entree = entree if entree is not None else sys.stdin
    sortie = sortie if sortie is not None else sys.stdout
    try:
        return bool(entree.isatty() and sortie.isatty())
    except (AttributeError, ValueError):
        return False


def espaces(nombre: int) -> str:
    """12345678 -> « 12 345 678 »."""
    return "{:,}".format(nombre).replace(",", " ")


def lire_reponse(entree: Any, erreur: TextIO) -> str:
    """Une réponse parmi TOUT, PREMIERS_SEULS, ANNULER ; toute réponse inconnue est redemandée une fois, puis annule."""
    for _ in range(2):
        try:
            erreur.write("Votre choix [a] : ")
            erreur.flush()
            ligne = entree.readline()
        except (EOFError, OSError):  # Ctrl+C remonte : l'interruption vaut 130 comme partout
            erreur.write("\n")
            return ANNULER
        if ligne == "":  # fin de fichier
            erreur.write("\n")
            return ANNULER
        reponse = _REPONSES.get(ligne.strip().lower())
        if reponse is not None:
            return reponse
        erreur.write("Réponse non comprise : t, p ou a.\n")
    return ANNULER


def demander_affichage(
    nombre: int, entree: Any = None, erreur: Optional[TextIO] = None, unite: str = "résultats"
) -> str:
    """Demande quoi faire avant d'afficher `nombre` résultats ; rend TOUT, PREMIERS_SEULS ou ANNULER."""
    entree = entree if entree is not None else sys.stdin
    erreur = erreur if erreur is not None else sys.stderr
    erreur.write("%s %s vont être affichés dans le terminal.\n" % (espaces(nombre), unite))
    erreur.write("  t = tout afficher    p = seulement les %d premiers (les plus anciens)    a = annuler\n" % PREMIERS)
    erreur.write(
        "  (pour éviter la question : --limit N, --count, --yes, ou rediriger la sortie : > fichier, | less)\n"
    )
    return lire_reponse(entree, erreur)


def continuer_apres(
    nombre: int, entree: Any = None, erreur: Optional[TextIO] = None, unite: str = "détections"
) -> bool:
    """Après `nombre` lignes déjà écrites, d'une sortie dont la taille est inconnue : continuer ? (défaut : non)."""
    entree = entree if entree is not None else sys.stdin
    erreur = erreur if erreur is not None else sys.stderr
    erreur.write("\n%s %s déjà affichées ; il peut y en avoir beaucoup plus.\n" % (espaces(nombre), unite))
    erreur.write("  t = tout afficher    a = arrêter ici\n")
    return lire_reponse(entree, erreur) == TOUT

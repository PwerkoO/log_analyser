"""Erreurs attendues d'une analyse : codes de sortie et message français, communs à la CLI et à l'interface.

`classer_erreur` traduit une exception en `Classement` (code, lignes à montrer, lignes pour le journal), ou
None pour une erreur inattendue (bug) : l'appelant la journalise avec sa trace.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from analyseur_logs.config import ErreurConfig
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurProcessus, ErreurTri

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2  # profil refusé ; argparse utilise aussi 2 pour un mauvais usage
CODE_ARRET_STRICT = 3  # mode `strict` : premier élément non reconnu
CODE_LECTURE = 4  # log illisible (introuvable, droits, erreur d'entrée-sortie)
CODE_ECRITURE = 5  # écriture et ressources : tri temporaire, `report -o`, processus de lecture
CODE_INTERROMPU = 130  # Ctrl+C
CODE_INTERNE = 70  # erreur interne inattendue (EX_SOFTWARE) : bug ou mémoire épuisée


@dataclass(frozen=True)
class Classement:
    """Une erreur d'analyse traduite : code de sortie, lignes à montrer, lignes pour le journal."""

    code: int
    lignes: Tuple[str, ...]
    journal: Tuple[str, ...]


def classer_erreur(erreur: BaseException, conseils_cli: bool = False) -> Optional[Classement]:
    """Erreur attendue d'une analyse -> message français et code ; None si elle est inattendue (bug) ou si
    c'est un tube fermé (`| head`, que la CLI traite à part). `conseils_cli` : ajoute l'option de la ligne de
    commande qui aide (`--processes 1`, `--tmp-dir`) ; dans l'interface, ces options se donnent au lancement et non
    dans la page : ses messages restent neutres."""
    if isinstance(erreur, ErreurConfig):
        lignes = tuple(erreur.lignes())
        return Classement(CODE_CONFIG_INVALIDE, lignes, lignes)
    if isinstance(erreur, ArretStrict):
        texte = "arrêt (mode strict) : %s" % erreur
        return Classement(CODE_ARRET_STRICT, (texte,), (texte,))
    if isinstance(erreur, ErreurLecture):
        texte = "lecture impossible : %s" % erreur
        return Classement(CODE_LECTURE, (texte,), (texte,))
    if isinstance(erreur, ErreurProcessus):
        conseil = " (essayez --processes 1)" if conseils_cli else ""
        return Classement(
            CODE_ECRITURE,
            ("erreur de processus de lecture : %s%s" % (erreur, conseil),),
            ("processus de lecture : %s" % erreur,),
        )
    if isinstance(erreur, ErreurTri):
        conseil = (
            " (essayez --tmp-dir sur un disque avec plus de place)"
            if conseils_cli
            else " (place insuffisante sur le disque des fichiers temporaires ?)"
        )
        return Classement(
            CODE_ECRITURE,
            ("erreur de fichier temporaire : %s%s" % (erreur, conseil),),
            ("fichier temporaire : %s" % erreur,),
        )
    if isinstance(erreur, KeyboardInterrupt):
        return Classement(CODE_INTERROMPU, ("analyse annulée",), ("interrompu (Ctrl+C)",))
    if isinstance(erreur, BrokenPipeError):
        return None
    if isinstance(erreur, OSError):  # écriture impossible (dossier, droits, disque plein)
        return Classement(CODE_ECRITURE, ("erreur de fichier : %s" % erreur,), ("fichier : %s" % erreur,))
    return None

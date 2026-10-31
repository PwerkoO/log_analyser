"""Ligne de commande : analyse des arguments et appel des modules (aucune logique ici).

Sous-commandes disponibles : `check` (valide un profil). Les autres (`search`,
`stats`, `anomalies`, `report`) viendront avec leurs modules.
"""
import argparse
import sys
from typing import List, Optional

from analyseur_logs.config import ErreurConfig, charger_profil

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2  # profil refusé ; argparse utilise aussi 2 pour un mauvais usage


def construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(
        prog="analyseur_logs",
        description="Analyse de gros fichiers .log à partir d'un profil JSON.")
    sous = parseur.add_subparsers(dest="commande", metavar="commande")
    sous.required = True
    check = sous.add_parser("check", help="valide un profil JSON (sortie 0 si valide, 2 sinon)")
    check.add_argument("profil", help="chemin du profil JSON")
    check.set_defaults(fonction=commande_check)
    return parseur


def commande_check(args: argparse.Namespace) -> int:
    try:
        profil = charger_profil(args.profil)
    except ErreurConfig as erreur:
        for ligne in erreur.lignes():
            print(ligne, file=sys.stderr)
        return CODE_CONFIG_INVALIDE
    print("%s : profil valide (« %s », %d règle(s))" % (args.profil, profil.name, len(profil.rules)))
    return CODE_OK


def main(argv: Optional[List[str]] = None) -> int:
    args = construire_parseur().parse_args(argv)
    return args.fonction(args)

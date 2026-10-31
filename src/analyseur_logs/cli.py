"""Ligne de commande : analyse des arguments et appel des modules (aucune logique ici).

Sous-commandes disponibles : `check` (valide un profil). Les autres (`search`,
`stats`, `anomalies`, `report`) viendront avec leurs modules.
"""
import argparse
import os
import sys
from typing import Callable, List, Optional

from analyseur_logs.config import ErreurConfig, charger_profil
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurTri

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2  # profil refusé ; argparse utilise aussi 2 pour un mauvais usage
CODE_ARRET_STRICT = 3     # mode `strict` : premier élément non reconnu
CODE_LECTURE = 4          # fichier illisible, ou fichier temporaire / disque (tri externe)
CODE_INTERROMPU = 130     # Ctrl+C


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


def executer_analyse(travail: Callable[[], int]) -> int:
    """Exécute une analyse et traduit ses erreurs en message français + code de sortie (jamais de trace).

    Partagé par `search`, `stats`, `anomalies` et `report`. Le dossier temporaire est nettoyé par
    le `with Analyse(...)` de `travail`.
    """
    try:
        return travail()
    except ErreurConfig as erreur:
        for ligne in erreur.lignes():
            print(ligne, file=sys.stderr)
        return CODE_CONFIG_INVALIDE
    except ArretStrict as erreur:
        print("arrêt (mode strict) : %s" % erreur, file=sys.stderr)
        return CODE_ARRET_STRICT
    except ErreurLecture as erreur:
        print("lecture impossible : %s" % erreur, file=sys.stderr)
        return CODE_LECTURE
    except ErreurTri as erreur:
        print("erreur de fichier temporaire : %s (essayez --tmp-dir sur un disque avec plus de place)"
              % erreur, file=sys.stderr)
        return CODE_LECTURE
    except KeyboardInterrupt:
        print("analyse annulée", file=sys.stderr)
        return CODE_INTERROMPU
    except BrokenPipeError:   # sortie fermée (`| head`) : fin normale, sans trace à la fermeture
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return CODE_OK


def main(argv: Optional[List[str]] = None) -> int:
    args = construire_parseur().parse_args(argv)
    return args.fonction(args)

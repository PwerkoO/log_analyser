#!/usr/bin/env python3
"""Vérifications du projet, en une commande : syntaxe Python 3.12, compilation, ruff, mypy, tests unittest.

    python3 scripts/check.py        # ruff et mypy absents : signalés, les tests tournent quand même (VM sans réseau)
    python3 scripts/check.py --ci   # ruff et mypy obligatoires

ruff et mypy sont des outils de développement (`requirements-dev.txt`), cherchés dans `~/opt/sentinelle-outils/bin`
puis dans le `PATH`. Pour corriger la mise en forme : `ruff format .`

La cible est Python 3.12.7 (VM), et le poste de développement utilise le même interpréteur (build autonome,
voir CLAUDE.md) : la suite tourne sous l'interpréteur qui lance ce script, qui doit donc être un 3.12. Un autre
interpréteur est refusé : un 3.13 ou 3.14 accepterait des API absentes de la cible sans rien dire."""

import argparse
import ast
import compileall
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterator, List, Optional

RACINE = Path(__file__).resolve().parent.parent
DOSSIERS = ["src", "tests", "scripts"]
CIBLE = (3, 12)
OUTILS = Path.home() / "opt" / "sentinelle-outils" / "bin"
CONTROLES = (["ruff", "check", "."], ["ruff", "format", "--check", "."], ["mypy"])


def fichiers_python() -> Iterator[Path]:
    for d in DOSSIERS:
        yield from sorted((RACINE / d).rglob("*.py"))


def trouver_outil(nom: str, dossier: Path = OUTILS) -> Optional[str]:
    """Chemin de l'outil dans `dossier`, sinon dans le `PATH`, sinon None."""
    return shutil.which(nom, path=str(dossier)) or shutil.which(nom)


def controles_statiques(obligatoires: bool) -> bool:
    """Lance ruff et mypy ; False si l'un échoue, ou s'il manque alors qu'il est obligatoire."""
    reussi = True
    for commande in CONTROLES:
        outil = trouver_outil(commande[0])
        if outil is None:
            print("NON VÉRIFIÉ : %s est absent (installation : requirements-dev.txt)" % " ".join(commande), flush=True)
            reussi = reussi and not obligatoires
            continue
        print(" ".join(commande), flush=True)
        reussi = subprocess.call([outil] + commande[1:], cwd=RACINE) == 0 and reussi
    return reussi


def main(argv: Optional[List[str]] = None) -> int:
    parseur = argparse.ArgumentParser(description="Vérifications du projet.")
    parseur.add_argument("--ci", action="store_true", help="échoue si ruff ou mypy est absent")
    args = parseur.parse_args(argv)
    if sys.version_info[:2] != CIBLE:
        print(
            "check.py doit tourner sous Python %d.%d (la cible), pas %s : `python3` devrait désigner "
            "~/opt/cpython-3.12.7/python/bin/python3 (voir CLAUDE.md)."
            % (CIBLE + (".".join(str(n) for n in sys.version_info[:3]),))
        )
        return 1
    erreurs = 0
    for f in fichiers_python():
        try:
            ast.parse(f.read_text(encoding="utf-8"), filename=str(f), feature_version=CIBLE)
        except SyntaxError as e:
            print(f"Syntaxe non compatible Python 3.12 : {f.relative_to(RACINE)}:{e.lineno} {e.msg}")
            erreurs += 1
    if erreurs:
        return 1
    for d in DOSSIERS:
        if (RACINE / d).is_dir() and not compileall.compile_dir(str(RACINE / d), quiet=1):
            return 1
    if not controles_statiques(args.ci):
        return 1
    tests = RACINE / "tests"
    if not any(tests.glob("test_*.py")):
        print("Aucun test pour l'instant.")
        return 0
    print(f"Suite de tests sous Python {sys.version.split()[0]} ({sys.executable})")
    return subprocess.call(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=RACINE,
        env={**os.environ, "PYTHONPATH": str(RACINE / "src")},
    )


if __name__ == "__main__":
    sys.exit(main())

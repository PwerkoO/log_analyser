#!/usr/bin/env python3
"""Vérifications du projet : syntaxe Python 3.12, compilation, tests unittest.

La cible est Python 3.12.7 (VM), et le poste de développement utilise le même interpréteur (build autonome,
voir CLAUDE.md) : la suite tourne sous l'interpréteur qui lance ce script, qui doit donc être un 3.12. Un autre
interpréteur est refusé : un 3.13 ou 3.14 accepterait des API absentes de la cible sans rien dire."""

import ast
import compileall
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterator

RACINE = Path(__file__).resolve().parent.parent
DOSSIERS = ["src", "tests", "scripts"]
CIBLE = (3, 12)


def fichiers_python() -> Iterator[Path]:
    for d in DOSSIERS:
        yield from sorted((RACINE / d).rglob("*.py"))


def main() -> int:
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

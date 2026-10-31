#!/usr/bin/env python3
"""Vérifications du projet : syntaxe compatible Python 3.9, compilation, tests unittest.

Si la variable d'environnement PYTHON39 désigne un interpréteur Python 3.9 (voir CLAUDE.md pour le build
autonome), la suite de tests est aussi lancée avec lui : l'analyse de syntaxe ne voit pas une API
postérieure à 3.9 (`itertools.pairwise`, `int.bit_count`, `dataclass(slots=True)`...). Sans lui, un
avertissement le rappelle."""
import ast
import compileall
import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DOSSIERS = ["src", "tests", "scripts"]


def fichiers_python():
    for d in DOSSIERS:
        yield from sorted((RACINE / d).rglob("*.py"))


def main() -> int:
    erreurs = 0
    for f in fichiers_python():
        try:
            ast.parse(f.read_text(encoding="utf-8"), filename=str(f), feature_version=(3, 9))
        except SyntaxError as e:
            print(f"Syntaxe non compatible Python 3.9 : {f.relative_to(RACINE)}:{e.lineno} {e.msg}")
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
    code = lancer_tests(sys.executable)
    if code:
        return code
    python39 = os.environ.get("PYTHON39")
    if not python39:
        print("Attention : PYTHON39 n'est pas défini, la suite n'a pas tourné sous Python 3.9 "
              "(voir CLAUDE.md, build autonome).")
        return 0
    if not Path(python39).is_file():
        print(f"PYTHON39 ne désigne pas un fichier : {python39}")
        return 1
    print(f"Suite de tests sous {python39}")
    return lancer_tests(python39)


def lancer_tests(python: str) -> int:
    return subprocess.call(
        [python, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=RACINE,
        env={**os.environ, "PYTHONPATH": str(RACINE / "src")},
    )


if __name__ == "__main__":
    sys.exit(main())

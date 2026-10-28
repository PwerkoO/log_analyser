#!/usr/bin/env python3
"""Vérifications du projet : syntaxe compatible Python 3.9, compilation, tests unittest."""
import ast
import compileall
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
    if any(tests.glob("test_*.py")):
        env_src = str(RACINE / "src")
        return subprocess.call(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
            cwd=RACINE,
            env={**__import__("os").environ, "PYTHONPATH": env_src},
        )
    print("Aucun test pour l'instant.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

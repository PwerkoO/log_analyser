"""Aucun import inutilisé dans `src/` ni `scripts/` (analyse AST, sans exécuter le code)."""

import ast
import os
import re
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def imports_inutiles(source: str) -> list:
    """Noms importés en tête de module qui n'apparaissent nulle part ailleurs dans le texte (les commentaires
    de type `# type: Dict[...]` comptent comme un usage)."""
    arbre = ast.parse(source)
    inutiles = []
    for noeud in arbre.body:
        if not isinstance(noeud, (ast.Import, ast.ImportFrom)):
            continue
        lignes_import = set(range(noeud.lineno, (noeud.end_lineno or noeud.lineno) + 1))
        reste = "\n".join(l for i, l in enumerate(source.splitlines(), 1) if i not in lignes_import)
        for alias in noeud.names:
            nom = (alias.asname or alias.name).split(".")[0]
            if nom == "*" or nom == "__future__":
                continue
            if not re.search(r"\b%s\b" % re.escape(nom), reste):
                inutiles.append("%d:%s" % (noeud.lineno, nom))
    return inutiles


class TestImportsInutiles(unittest.TestCase):
    def test_detecte_un_import_mort(self) -> None:
        self.assertEqual(imports_inutiles("import os\nimport re\nre.compile('x')\n"), ["1:os"])
        self.assertEqual(imports_inutiles("from typing import Dict\nx = {}  # type: Dict[str, int]\n"), [])

    def test_aucun_import_mort(self) -> None:
        trouves = []
        for dossier in ("src/analyseur_logs", "scripts"):
            for nom in sorted(os.listdir(os.path.join(RACINE, dossier))):
                if nom.endswith(".py"):
                    chemin = os.path.join(RACINE, dossier, nom)
                    with open(chemin, encoding="utf-8") as f:
                        trouves += ["%s/%s:%s" % (dossier, nom, x) for x in imports_inutiles(f.read())]
        self.assertEqual(trouves, [])


if __name__ == "__main__":
    unittest.main()

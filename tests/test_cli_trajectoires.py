"""Tests de la commande `trajectoires` (analyseur_logs.cli)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from typing import List, Tuple

from analyseur_logs.cli import main

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFIL = os.path.join(RACINE, "profiles", "trajectoires-exemple.json")
A = os.path.join(RACINE, "tests", "fixtures", "trajectoires", "a.log")
B = os.path.join(RACINE, "tests", "fixtures", "trajectoires", "b.log")


def lancer(*args: str) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(["trajectoires", PROFIL, A, B, "--processes", "1"] + list(args))
    return code, sortie.getvalue(), erreur.getvalue()


class TestCommande(unittest.TestCase):
    def test_texte(self) -> None:
        code, sortie, erreur = lancer()
        self.assertEqual(code, 0, erreur)
        lignes = sortie.splitlines()
        self.assertTrue(lignes[0].startswith("OBJ-1  2026-10-28 08:00:00.000 → 2026-10-28 08:00:21.000  7 position(s)"))
        self.assertIn("2 morceau(x)", lignes[0])
        self.assertEqual(lignes[-1], "3 cône(s) (portée 300 km) — Suivi : 1, Recherche : 1, balayage : 1")
        self.assertIn("3 entité(s), 3 cône(s) dans 2 fichier(s)", erreur)
        self.assertIn("2 position(s) incomplète(s)", erreur)
        self.assertIn("1 cône(s) incomplet(s)", erreur)

    def test_csv(self) -> None:
        code, sortie, _ = lancer("--format", "csv", "--quiet")
        self.assertEqual(code, 0)
        self.assertEqual(sortie.splitlines()[0], "entite,debut,fin,positions,gardees,morceaux,portee_km")
        self.assertEqual(len(sortie.splitlines()), 4)

    def test_json_dans_un_fichier(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            cible = os.path.join(dossier, "scene.json")
            code, sortie, _ = lancer("--format", "json", "-o", cible, "--quiet")
            self.assertEqual((code, sortie), (0, ""))
            with open(cible, encoding="utf-8") as f:
                scene = json.load(f)
        self.assertEqual([e["nom"] for e in scene["entites"]], ["OBJ-1", "OBJ-2", "OBJ-3"])
        self.assertEqual(scene["entites"][0]["segment"], [1, 1, 1, 1, 1, 2, 2])
        self.assertEqual(scene["cones"]["type"], ["suivi", "recherche", "balayage"])
        self.assertEqual(scene["types_cones"][0], {"cle": "suivi", "libelle": "Suivi", "couleur": "#ffb547"})
        self.assertEqual(scene["compteurs"]["positions_incompletes"], 2)
        self.assertEqual(scene["duree_ms"], 21000)

    def test_periode(self) -> None:
        code, sortie, _ = lancer("--from", "2026-10-28 08:00:03", "--quiet")
        self.assertEqual(code, 0)
        self.assertNotIn("OBJ-2", sortie)   # OBJ-2 n'a plus de position valide après 08:00:03

    def test_erreurs(self) -> None:
        sortie, erreur = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
            code = main(["trajectoires", os.path.join(RACINE, "profiles", "exemple.json"), A])
        self.assertEqual(code, 2)
        self.assertIn("trajectories", erreur.getvalue())
        code, _, erreur_txt = lancer("--from", "hier")
        self.assertEqual(code, 2)
        self.assertIn("--from", erreur_txt)
        code, _, erreur_txt = lancer("-o", A)
        self.assertEqual(code, 2)
        self.assertIn("--output", erreur_txt)

    def test_aide(self) -> None:
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie), self.assertRaises(SystemExit):
            main(["trajectoires", "-h"])
        self.assertIn("section « trajectories »", sortie.getvalue())


if __name__ == "__main__":
    unittest.main()

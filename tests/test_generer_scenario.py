"""Tests de scripts/generer_scenario.py : le scénario fictif se lit avec le profil d'exemple des trajectoires."""
import os
import sys
import tempfile
import unittest

from analyseur_logs.ordre import Reglages
from analyseur_logs.trajectoires import analyser

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "scripts"))

import generer_scenario  # noqa: E402


class TestScenario(unittest.TestCase):
    def test_lu_par_le_profil_d_exemple(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            chemins = generer_scenario.ecrire(dossier, 60.0, 3, 7)
            with open(os.path.join(RACINE, "profiles", "trajectoires-exemple.json"), encoding="utf-8") as f:
                scene, bilan = analyser(chemins, f.read(), "p.json", Reglages(processus=1))
        self.assertEqual(len(scene.entites), 3)
        self.assertGreater(len(scene.cones), 5)
        self.assertEqual((scene.positions_incompletes, scene.cones_incomplets), (0, 0))
        self.assertTrue({c.type for c in scene.cones} <= {"suivi", "recherche", "balayage"})

    def test_deterministe(self) -> None:
        self.assertEqual(generer_scenario.generer(30.0, 2, 1), generer_scenario.generer(30.0, 2, 1))

    def test_durees(self) -> None:
        self.assertEqual([generer_scenario.lire_duree(d) for d in ("600", "90s", "10min", "8h")], [600, 90, 600, 28800])


if __name__ == "__main__":
    unittest.main()

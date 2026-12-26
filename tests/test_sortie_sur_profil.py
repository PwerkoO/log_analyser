"""`-o` ne doit jamais écraser le profil lu (report, pre-analyse, trajectoires)."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from typing import List, Tuple
from unittest import mock

from analyseur_logs.cli import CODE_CONFIG_INVALIDE, main

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILS = os.path.join(RACINE, "profiles")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
CAS = (
    ("report", "exemple.json", os.path.join(FIXTURES, "simple.log")),
    ("pre-analyse", "exemple.json", os.path.join(FIXTURES, "simple.log")),
    ("trajectoires", "trajectoires-exemple.json", os.path.join(FIXTURES, "trajectoires", "a.log")),
)


def lancer(argv: List[str]) -> Tuple[int, str]:
    erreur = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(erreur):
        code = main(argv + ["--processes", "1", "--quiet"])
    return code, erreur.getvalue()


def octets(chemin: str) -> bytes:
    with open(chemin, "rb") as f:
        return f.read()


class TestSortieSurProfil(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = tmp.name

    def copier(self, nom: str) -> str:
        """Copie du profil, avec un contrôle de pré-analyse (l'exemple n'en a pas)."""
        with open(os.path.join(PROFILS, nom), encoding="utf-8") as f:
            donnees = json.load(f)
        donnees.setdefault(
            "preanalyse",
            {"checks": [{"name": "c", "kind": "forbidden", "match": {"contains": "jamais"}}]},
        )
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f)
        return chemin

    def verifier(self, commande: str, profil: str, argument: str, log: str, sortie: str) -> None:
        avant = octets(profil)
        code, erreur = lancer([commande, argument, log, "-o", sortie])
        self.assertEqual(code, CODE_CONFIG_INVALIDE, erreur)
        self.assertIn("--output : désigne le profil", erreur)
        self.assertEqual(octets(profil), avant)

    def test_profil_intact(self) -> None:
        for commande, nom, log in CAS:
            with self.subTest(commande=commande):
                profil = self.copier(nom)
                self.verifier(commande, profil, profil, log, profil)

    def test_profil_designe_par_son_nom(self) -> None:
        with mock.patch.dict(os.environ, {"SENTINELLE_PROFILS": self.dossier}):
            for commande, nom, log in CAS:
                with self.subTest(commande=commande):
                    profil = self.copier(nom)
                    self.verifier(commande, profil, nom[: -len(".json")], log, profil)

    def test_lien_symbolique_vers_le_profil(self) -> None:
        profil = self.copier("exemple.json")
        lien = os.path.join(self.dossier, "rapport.txt")
        os.symlink(profil, lien)
        self.verifier("report", profil, profil, CAS[0][2], lien)


if __name__ == "__main__":
    unittest.main()

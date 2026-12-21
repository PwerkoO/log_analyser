"""Profil retrouvé par son nom : variable ANALYSEUR_LOGS_PROFILS, chemin inchangé, commande `profils`."""
import contextlib
import io
import os
import shutil
import tempfile
import unittest
from typing import Dict, Tuple
from unittest import mock

from analyseur_logs.cli import main
from analyseur_logs.config import ErreurConfig
from analyseur_logs.profils import VARIABLE, dossiers_profils, lister_profils, resoudre_profil

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


def lancer(argv: list, environnement: Dict[str, str]) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, environnement, clear=False):
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
            code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class TestProfils(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.a = os.path.join(self.tmp, "a")
        self.b = os.path.join(self.tmp, "b")
        os.mkdir(self.a)
        os.mkdir(self.b)
        shutil.copy(EXEMPLE, os.path.join(self.a, "mon-app.json"))
        shutil.copy(EXEMPLE, os.path.join(self.b, "mon-app.json"))
        shutil.copy(EXEMPLE, os.path.join(self.b, "autre.json"))
        self.env = {VARIABLE: os.pathsep.join([self.a, self.b])}

    def test_dossiers(self) -> None:
        self.assertEqual(dossiers_profils({}), [])
        self.assertEqual(dossiers_profils({VARIABLE: ""}), [])
        self.assertEqual(dossiers_profils({VARIABLE: os.pathsep.join(["/x", "", " ", "/y"])}), ["/x", "/y"])

    def test_nom_trouve_dans_le_premier_dossier(self) -> None:
        self.assertEqual(resoudre_profil("mon-app", self.env), os.path.join(self.a, "mon-app.json"))
        self.assertEqual(resoudre_profil("autre", self.env), os.path.join(self.b, "autre.json"))

    def test_chemin_inchange(self) -> None:
        self.assertEqual(resoudre_profil(EXEMPLE, {}), EXEMPLE)
        self.assertEqual(resoudre_profil("inconnu.json", self.env), "inconnu.json")   # .json : un chemin
        self.assertEqual(resoudre_profil("sous/dossier", self.env), "sous/dossier")

    def test_nom_introuvable(self) -> None:
        with self.assertRaises(ErreurConfig) as c:
            resoudre_profil("absent", self.env)
        self.assertIn("introuvable", str(c.exception))
        self.assertIn(self.a, str(c.exception))
        with self.assertRaises(ErreurConfig) as c:
            resoudre_profil("absent", {})
        self.assertIn(VARIABLE, str(c.exception))

    def test_liste_et_masquage(self) -> None:
        profils = lister_profils(self.env)
        self.assertEqual([p[0] for p in profils], ["mon-app", "autre", "mon-app"])
        self.assertIsNone(profils[0][2])
        self.assertEqual(profils[2][2], os.path.join(self.a, "mon-app.json"))
        self.assertEqual(lister_profils({VARIABLE: os.path.join(self.tmp, "absent")}), [])

    def test_cli_check_par_nom(self) -> None:
        code, out, err = lancer(["check", "autre"], self.env)
        self.assertEqual(code, 0, err)
        self.assertIn("profil valide", out)

    def test_cli_nom_inconnu(self) -> None:
        code, out, err = lancer(["check", "absent"], self.env)
        self.assertEqual(code, 2)
        self.assertIn("introuvable", err)

    def test_cli_commande_profils(self) -> None:
        code, out, err = lancer(["profils"], self.env)
        self.assertEqual(code, 0, err)
        self.assertIn("autre", out)
        self.assertIn("masqué par", out)
        code, out, err = lancer(["profils"], {VARIABLE: ""})
        self.assertEqual(code, 0)
        self.assertIn("aucun dossier de profils", out)



class TestRaisonSansProfil(unittest.TestCase):
    def test_trois_cas_et_aucun(self) -> None:
        from analyseur_logs.profils import raison_sans_profil
        with tempfile.TemporaryDirectory() as tmp:
            for env, attendu in (({}, "n'est pas définie"), ({"ANALYSEUR_LOGS_PROFILS": ""}, "n'est pas définie"),
                                 ({"ANALYSEUR_LOGS_PROFILS": os.path.join(tmp, "absent")}, "dossier introuvable"),
                                 ({"ANALYSEUR_LOGS_PROFILS": tmp}, "aucun profil (*.json)")):
                message = raison_sans_profil(env) or ""
                self.assertIn(attendu, message, env)
                self.assertIn("lecture seule dans l'onglet Règles", message)
            with open(os.path.join(tmp, "p.json"), "w") as f:
                f.write("{}")
            self.assertIsNone(raison_sans_profil({"ANALYSEUR_LOGS_PROFILS": tmp}))


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.cli et du lancement `python -m analyseur_logs`."""
import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from typing import List, Tuple
from unittest import mock

from analyseur_logs.cli import CODE_CONFIG_INVALIDE, CODE_OK, executer_analyse, main
from analyseur_logs.config import ErreurConfig, ErreurValidation
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurTri

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
INVALIDE = os.path.join(RACINE, "tests", "fixtures", "profils", "version_2.json")
PLAFOND = os.path.join(RACINE, "tests", "fixtures", "profils", "erreurs_plafond.json")


def lancer(argv: List[str]) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class TestMain(unittest.TestCase):
    def test_profil_valide(self) -> None:
        code, out, err = lancer(["check", EXEMPLE])
        self.assertEqual(code, CODE_OK)
        self.assertIn("profil valide", out)
        self.assertIn("exemple-fictif", out)
        self.assertIn("6 règle(s)", out)
        self.assertEqual(err, "")

    def test_profil_invalide(self) -> None:
        code, out, err = lancer(["check", INVALIDE])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertEqual(out, "")
        self.assertIn("version", err)
        self.assertNotIn("Traceback", err)
        self.assertTrue(err.endswith("\n"))

    def test_chemin_inexistant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            absent = os.path.join(tmp, "absent.json")
            code, out, err = lancer(["check", absent])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("introuvable", err)
        self.assertIn(absent, err)

    def test_repertoire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["check", tmp])
        self.assertEqual(code, 2)
        self.assertIn("dossier", err)

    def test_dossier_sans_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["check", tmp])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("dossier", err)
        self.assertNotIn("Traceback", err)

    def test_plafond_affiche_avis_d_arret(self) -> None:
        code, out, err = lancer(["check", PLAFOND])
        self.assertEqual(code, 2)
        lignes = err.splitlines()
        self.assertEqual(len(lignes), 51)
        self.assertIn("arrêt après 50 erreurs", lignes[-1])

    def test_profil_vide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "vide.json")
            open(chemin, "wb").close()
            code, out, err = lancer(["check", chemin])
        self.assertEqual(code, 2)
        self.assertIn("vide", err)

    def test_sans_sous_commande(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as ctx:
                main([])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("commande", err.getvalue())

    def test_sans_chemin(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main(["check"])
        self.assertEqual(ctx.exception.code, 2)

    def test_sous_commande_inconnue(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main(["zzz"])
        self.assertEqual(ctx.exception.code, 2)

    def test_aide_sort_en_0(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("check", out.getvalue())


def lever(erreur: BaseException):  # type: ignore[no-untyped-def]
    def travail() -> int:
        raise erreur
    return travail


class TestExecuterAnalyse(unittest.TestCase):
    def executer(self, travail) -> Tuple[int, str]:  # type: ignore[no-untyped-def]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = executer_analyse(travail)
        return code, err.getvalue()

    def test_retour_normal(self) -> None:
        self.assertEqual(self.executer(lambda: 0), (0, ""))

    def test_config(self) -> None:
        code, err = self.executer(lever(ErreurConfig("p.json", [ErreurValidation("levels", "absent")])))
        self.assertEqual(code, 2)
        self.assertIn("p.json: levels : absent", err)

    def test_strict(self) -> None:
        code, err = self.executer(lever(ArretStrict("a.log", 3, "ligne", "ligne non reconnue", "x")))
        self.assertEqual(code, 3)
        self.assertIn("a.log:3", err)

    def test_lecture(self) -> None:
        code, err = self.executer(lever(ErreurLecture("a.log", "introuvable")))
        self.assertEqual(code, 4)
        self.assertIn("a.log: introuvable", err)

    def test_tri_disque_plein(self) -> None:
        code, err = self.executer(lever(ErreurTri("disque plein")))
        self.assertEqual(code, 4)
        self.assertIn("disque plein", err)
        self.assertIn("--tmp-dir", err)
        self.assertNotIn("Traceback", err)

    def test_interruption(self) -> None:
        code, err = self.executer(lever(KeyboardInterrupt()))
        self.assertEqual(code, 130)
        self.assertIn("annulée", err)

    def test_tube_ferme(self) -> None:
        with mock.patch("os.dup2"), mock.patch("os.open", return_value=3):
            code, err = self.executer(lever(BrokenPipeError()))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")


class TestModuleExecutable(unittest.TestCase):
    def executer(self, *args: str) -> "subprocess.CompletedProcess[str]":
        env = dict(os.environ)
        env["PYTHONPATH"] = os.path.join(RACINE, "src")
        return subprocess.run(
            [sys.executable, "-m", "analyseur_logs"] + list(args), cwd=RACINE, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def test_valide_code_0(self) -> None:
        r = self.executer("check", EXEMPLE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("profil valide", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_invalide_code_2(self) -> None:
        r = self.executer("check", INVALIDE)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("version", r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_introuvable_code_2(self) -> None:
        r = self.executer("check", os.path.join(RACINE, "n_existe_pas.json"))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_sans_argument_code_2(self) -> None:
        r = self.executer()
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)


class TestGardeMain(unittest.TestCase):
    def test_import_ne_lance_pas_la_cli(self) -> None:
        sys.modules.pop("analyseur_logs.__main__", None)
        try:
            with mock.patch.object(sys, "argv", ["x"]):
                module = importlib.import_module("analyseur_logs.__main__")
        finally:
            sys.modules.pop("analyseur_logs.__main__", None)
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()

"""Tests de scripts/construire_pyz.py : livraison .pyz reproductible, vérifiable, sans module tiers."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "scripts"))

import construire_pyz  # noqa: E402

import analyseur_logs  # noqa: E402


class TestEssaiVm(unittest.TestCase):
    def test_dossier_complet_et_verifiable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pyz = Path(tmp) / "sentinelle-0.0.0.pyz"
            pyz.write_bytes(b"archive")
            dossier = Path(tmp) / "essai-vm"
            (dossier / "ancien").mkdir(parents=True)  # un dossier précédent est remplacé
            fichiers = construire_pyz.preparer_essai_vm(dossier, pyz)
            noms = sorted(f.relative_to(dossier).as_posix() for f in fichiers)
            self.assertEqual(
                noms,
                sorted(
                    [
                        "SHA256SUMS",
                        "sentinelle-0.0.0.pyz",
                        "essai-vm.md",
                        "generer_scenario.py",
                        "logs/rafale.log",
                        "logs/sequence.log",
                        "profils/essai.json",
                        "profils/trajectoires-enu.json",
                        "profils/trajectoires-exemple.json",
                        "guide-interface.md",
                    ]
                    + [
                        "captures/%s.png" % n
                        for n in (
                            "recherche",
                            "export",
                            "anomalies",
                            "pre-analyse",
                            "regles",
                            "trajectoires",
                            "accueil",
                        )
                    ]
                ),
            )
            self.assertFalse((dossier / "ancien").exists())
            self.assertEqual(construire_pyz.verifier(dossier), [])  # format de `sha256sum -c`, chemins relatifs
            (dossier / "logs" / "rafale.log").write_text("modifié")
            self.assertEqual(construire_pyz.verifier(dossier), ["logs/rafale.log : empreinte différente"])


class TestLivraison(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dossier = Path(cls.tmp.name) / "dist"
        cls.fichiers = construire_pyz.ecrire_livraison(cls.dossier)
        cls.pyz = cls.fichiers[0]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_noms_et_version(self) -> None:
        self.assertEqual(self.pyz.name, "sentinelle-%s.pyz" % analyseur_logs.__version__)
        self.assertEqual(construire_pyz.version(), analyseur_logs.__version__)
        self.assertEqual(
            sorted(f.name for f in self.fichiers), sorted(["MODULES-STDLIB.txt", "SHA256SUMS", self.pyz.name])
        )

    def test_contenu_de_l_archive(self) -> None:
        with zipfile.ZipFile(str(self.pyz)) as z:  # le shebang en tête n'empêche pas de lire le zip
            noms = z.namelist()
        self.assertEqual(noms[0], "__main__.py")
        self.assertEqual(noms[1:], sorted(noms[1:]))
        self.assertTrue(all(n == "__main__.py" or n.startswith("analyseur_logs/") for n in noms), noms)
        self.assertIn("analyseur_logs/cli.py", noms)
        for fichier in ("index.html", "style.css", "app.js"):  # interface : lue par pkgutil.get_data dans le .pyz
            self.assertIn("analyseur_logs/statique/" + fichier, noms)
        self.assertFalse([n for n in noms if "__pycache__" in n or n.endswith(".pyc")])

    def test_reproductible(self) -> None:
        with tempfile.TemporaryDirectory() as autre:
            construire_pyz.ecrire_livraison(Path(autre))
            self.assertEqual((Path(autre) / "SHA256SUMS").read_text(), (self.dossier / "SHA256SUMS").read_text())
            self.assertEqual((Path(autre) / self.pyz.name).read_bytes(), self.pyz.read_bytes())

    def test_verification_des_empreintes(self) -> None:
        self.assertEqual(construire_pyz.verifier(self.dossier), [])
        with tempfile.TemporaryDirectory() as copie:
            d = Path(copie)
            for f in self.fichiers:
                (d / f.name).write_bytes(f.read_bytes())
            (d / self.pyz.name).write_bytes(self.pyz.read_bytes() + b"x")
            self.assertEqual(construire_pyz.verifier(d), ["%s : empreinte différente" % self.pyz.name])
            (d / "MODULES-STDLIB.txt").unlink()
            self.assertIn("MODULES-STDLIB.txt : fichier manquant", construire_pyz.verifier(d))
            (d / "SHA256SUMS").unlink()
            self.assertEqual(len(construire_pyz.verifier(d)), 1)

    def test_format_compatible_sha256sum(self) -> None:
        import hashlib

        for ligne in (self.dossier / "SHA256SUMS").read_text().splitlines():
            somme, nom = ligne.split("  ")
            self.assertEqual(somme, hashlib.sha256((self.dossier / nom).read_bytes()).hexdigest())
            self.assertRegex(somme, r"^[0-9a-f]{64}$")

    def test_l_archive_s_execute_en_parallele(self) -> None:
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)  # le code doit venir de l'archive, pas du dépôt
        version = subprocess.run(
            [sys.executable, "-I", str(self.pyz), "--version"],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.tmp.name,
        )
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("sentinelle " + analyseur_logs.__version__, version.stdout)
        profil = os.path.join(RACINE, "profiles", "exemple.json")
        fixtures = os.path.join(RACINE, "tests", "fixtures")
        res = subprocess.run(
            [
                sys.executable,
                "-I",
                str(self.pyz),
                "search",
                profil,
                os.path.join(fixtures, "rafale.log"),
                os.path.join(fixtures, "sequence.log"),
                "--regex",
                "ERROR",
                "--count",
                "--processes",
                "2",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.tmp.name,
        )
        self.assertEqual(res.returncode, 0, res.stderr)  # spawn relance l'archive : le __main__ doit être gardé
        self.assertEqual(res.stdout.strip(), "25")


class TestModules(unittest.TestCase):
    def test_aucun_module_tiers(self) -> None:
        modules = construire_pyz.modules_stdlib()
        self.assertNotIn("analyseur_logs", modules)
        self.assertEqual([m for m in modules if m not in sys.stdlib_module_names], [])

    def test_modules_interdits_absents(self) -> None:
        modules = set(construire_pyz.modules_stdlib())
        # `http` (http.server) et `urllib` (urllib.parse) sont permis : le détail par module est vérifié dans
        # test_interface_web (TestImportsReseau)
        self.assertEqual(
            modules & {"socket", "ssl", "sqlite3", "curses", "readline", "tkinter", "webbrowser", "ftplib", "smtplib"},
            set(),
        )

    def test_main_construit_et_verifie(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                self.assertEqual(construire_pyz.main(["--dossier", tmp]), 0)
                self.assertEqual(construire_pyz.main(["--dossier", tmp, "--verifier"]), 0)
                self.assertEqual(construire_pyz.main(["--dossier", os.path.join(tmp, "absent"), "--verifier"]), 1)
            self.assertIn("livraison conforme", sortie.getvalue())
            self.assertIn("livraison NON conforme", sortie.getvalue())


if __name__ == "__main__":
    unittest.main()

"""Version minimale de Python (3.12, la cible) : vérifiée à l'import du paquet, avec un message clair."""
import os
import subprocess
import sys
import unittest

import analyseur_logs

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


def importer_sous(version: str) -> "subprocess.CompletedProcess[str]":
    """Importe le paquet dans un processus neuf où `sys.version_info` est remplacé par `version`."""
    code = "import sys; sys.version_info = %s; import analyseur_logs; print('importé')" % version
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                          env=dict(os.environ, PYTHONPATH=SRC))


class TestVersionPython(unittest.TestCase):
    def test_minimum_annonce(self) -> None:
        self.assertEqual(analyseur_logs.PYTHON_MINIMUM, (3, 12))

    def test_python_trop_ancien_refuse_avec_message(self) -> None:
        res = importer_sous("(3, 9, 24)")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stdout, "")
        self.assertIn("analyseur-logs demande Python 3.12 ou plus récent (ici 3.9.24).", res.stderr)
        self.assertNotIn("Traceback", res.stderr)

    def test_version_cible_et_plus_recente_acceptees(self) -> None:
        for version in ("(3, 12, 7)", "(3, 14, 0)"):
            with self.subTest(version=version):
                res = importer_sous(version)
                self.assertEqual((res.returncode, res.stdout.strip()), (0, "importé"), res.stderr)

    def test_avertissement_hors_de_la_cible(self) -> None:
        self.assertEqual(analyseur_logs.PYTHON_CIBLE, (3, 12))
        for version in ((3, 12, 0), (3, 12, 7)):
            self.assertIsNone(analyseur_logs.avertissement_python(version))
        for version, texte in (((3, 13, 1), "Python 3.13.1"), ((3, 14, 0), "Python 3.14.0")):
            message = analyseur_logs.avertissement_python(version)
            self.assertIn(texte, message or "")
            self.assertIn("python3.12", message or "")


if __name__ == "__main__":
    unittest.main()

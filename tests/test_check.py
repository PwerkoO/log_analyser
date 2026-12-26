"""`scripts/check.py` : recherche et lancement de ruff et mypy (sans les lancer vraiment)."""

import contextlib
import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_du_projet", RACINE / "scripts" / "check.py")
assert _spec is not None and _spec.loader is not None
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class TestControlesStatiques(unittest.TestCase):
    def lancer(self, obligatoires: bool, outil: object, codes: object = None) -> tuple:
        sortie = io.StringIO()
        with (
            mock.patch.object(check, "trouver_outil", return_value=outil),
            mock.patch.object(check.subprocess, "call", side_effect=codes) as appel,
            contextlib.redirect_stdout(sortie),
        ):
            return check.controles_statiques(obligatoires), appel.call_count, sortie.getvalue()

    def test_outil_absent(self) -> None:
        reussi, appels, texte = self.lancer(False, None)
        self.assertEqual((reussi, appels), (True, 0))
        self.assertEqual(texte.count("NON VÉRIFIÉ"), len(check.CONTROLES))
        self.assertFalse(self.lancer(True, None)[0])

    def test_un_echec_suffit_et_tout_est_lance(self) -> None:
        self.assertEqual(self.lancer(False, "/outil", [0, 0, 0])[:2], (True, 3))
        self.assertEqual(self.lancer(False, "/outil", [1, 0, 0])[:2], (False, 3))
        self.assertEqual(self.lancer(True, "/outil", [0, 0, 1])[:2], (False, 3))

    def test_dossier_des_outils_avant_le_path(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            outil = os.path.join(d, "outil-fictif")
            self.assertIsNone(check.trouver_outil("outil-fictif", Path(d)))
            Path(outil).write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(outil, 0o755)
            self.assertEqual(check.trouver_outil("outil-fictif", Path(d)), outil)


if __name__ == "__main__":
    unittest.main()

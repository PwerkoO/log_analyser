"""Fichiers dont le nom n'est pas de l'UTF-8 (partage Windows, vieux transferts) : visibles, ouvrables, exportables.

Le parcours par la page est dans `test_api.TestHttp` et dans `scripts/essai_navigateur.py` (scénario « noms »)."""

import contextlib
import io
import logging
import os
import shutil
import tempfile
import unittest
from typing import Tuple

from analyseur_logs.cli import CODE_OK, main
from analyseur_logs.journal import configurer_journal, fermer_journal, journal

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFIL = os.path.join(RACINE, "profiles", "exemple.json")
SIMPLE = os.path.join(RACINE, "tests", "fixtures", "simple.log")


def dossier_mal_nomme(cas: unittest.TestCase) -> Tuple[str, str]:
    """(dossier, log) dont les noms contiennent l'octet E9 seul ; test sauté si le système le refuse."""
    tmp = tempfile.TemporaryDirectory()
    cas.addCleanup(tmp.cleanup)
    dossier = os.path.join(tmp.name, os.fsdecode(b"d\xe9pot"))
    log = os.path.join(dossier, os.fsdecode(b"caf\xe9.log"))
    try:
        os.mkdir(dossier)
        shutil.copy(SIMPLE, log)
    except OSError:
        cas.skipTest("ce système refuse les noms non UTF-8")
    return dossier, log


class TestCli(unittest.TestCase):
    def test_rapports_dans_un_fichier(self) -> None:
        dossier, log = dossier_mal_nomme(self)
        for format_ in ("texte", "csv", "html"):
            with self.subTest(format=format_):
                sortie = os.path.join(os.path.dirname(dossier), "r." + format_)
                erreur = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(erreur):
                    code = main(["report", PROFIL, log, "--processes", "1", "--format", format_, "-o", sortie])
                self.assertEqual(code, CODE_OK, erreur.getvalue())
                with open(sortie, encoding="utf-8") as f:
                    self.assertRegex(f.read(), r"caf[ ?]\.log")  # espace dans un texte affiché, `?` en CSV

    def test_journal_reste_ecrit(self) -> None:
        dossier, log = dossier_mal_nomme(self)
        chemin = os.path.join(os.path.dirname(dossier), "journal.txt")
        gestionnaire = configurer_journal(chemin, False)
        try:
            journal().log(logging.INFO, "fichier : %s", log)
            journal().info("ligne suivante")
        finally:
            fermer_journal(gestionnaire)
        with open(chemin, encoding="utf-8") as f:
            texte = f.read()
        self.assertIn("caf\\udce9.log", texte)
        self.assertIn("ligne suivante", texte)


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.export_fichier (export écrit dans un dossier choisi, sans écraser)."""
import datetime
import os
import tempfile
import unittest
from typing import Iterator

from analyseur_logs.export_fichier import (ErreurExport, ecrire_sans_ecraser, nom_horodate, valider_dossier,
                                           valider_nom)

QUAND = datetime.datetime(2026, 12, 21, 23, 27, 59)


class TestNoms(unittest.TestCase):
    def test_nom_horodate(self) -> None:
        self.assertEqual(nom_horodate("recherche", "csv", QUAND), "recherche-2026-12-21-2327.csv")
        self.assertEqual(nom_horodate("anomalies-règle à/b", "csv", QUAND), "anomalies-r_gle___b-2026-12-21-2327.csv")
        self.assertEqual(nom_horodate("", "html", QUAND), "export-2026-12-21-2327.html")

    def test_valider_nom(self) -> None:
        self.assertEqual(valider_nom(" mes-erreurs ", "csv"), "mes-erreurs.csv")
        self.assertEqual(valider_nom("bilan.CSV", "csv"), "bilan.CSV")
        self.assertEqual(valider_nom("bilan.txt", "csv"), "bilan.txt.csv")
        for refuse in ("", "  ", "../x.csv", "a/b.csv", "a\\b.csv", "..", ".cache.csv", "a\0.csv"):
            with self.assertRaises(ErreurExport, msg=refuse):
                valider_nom(refuse, "csv")


class TestEcrire(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dossier = self.tmp.name

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def lire(self, chemin: str) -> bytes:
        with open(chemin, "rb") as f:
            return f.read()

    def test_ecrit_par_morceaux(self) -> None:
        chemin, octets = ecrire_sans_ecraser(self.dossier, "r", "csv", iter([b"a,b\n", b"1,2\n"]))
        self.assertEqual(chemin, os.path.join(self.dossier, "r.csv"))
        self.assertEqual((octets, self.lire(chemin)), (8, b"a,b\n1,2\n"))

    def test_jamais_par_dessus_un_fichier(self) -> None:
        with open(os.path.join(self.dossier, "r.csv"), "wb") as f:
            f.write(b"ancien")
        deuxieme, _ = ecrire_sans_ecraser(self.dossier, "r.csv", "csv", iter([b"2"]))
        troisieme, _ = ecrire_sans_ecraser(self.dossier, "r.csv", "csv", iter([b"3"]))
        self.assertEqual(os.path.basename(deuxieme), "r-2.csv")
        self.assertEqual(os.path.basename(troisieme), "r-3.csv")
        self.assertEqual(self.lire(os.path.join(self.dossier, "r.csv")), b"ancien")

    def test_export_vide(self) -> None:
        chemin, octets = ecrire_sans_ecraser(self.dossier, "vide", "csv", iter([]))
        self.assertEqual((octets, self.lire(chemin)), (0, b""))

    def test_lecture_interrompue_efface_le_fichier(self) -> None:
        def morceaux() -> Iterator[bytes]:
            yield b"debut"
            raise RuntimeError("résultat remplacé")
        with self.assertRaises(RuntimeError):
            ecrire_sans_ecraser(self.dossier, "r", "csv", morceaux())
        self.assertEqual(os.listdir(self.dossier), [])

    def test_erreur_d_ecriture_traduite_et_fichier_efface(self) -> None:
        def morceaux() -> Iterator[bytes]:
            yield b"debut"
            raise OSError(28, "No space left on device")
        with self.assertRaises(ErreurExport) as e:
            ecrire_sans_ecraser(self.dossier, "r", "csv", morceaux())
        self.assertIn("écriture interrompue", str(e.exception))
        self.assertEqual(os.listdir(self.dossier), [])

    def test_dossiers_refuses(self) -> None:
        fichier = os.path.join(self.dossier, "f.txt")
        open(fichier, "w").close()
        for dossier, message in (("", "vide"), (os.path.join(self.dossier, "absent"), "introuvable"),
                                 (fichier, "pas un dossier")):
            with self.assertRaises(ErreurExport) as e:
                valider_dossier(dossier)
            self.assertIn(message, str(e.exception))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root écrit partout")
    def test_dossier_sans_droit_d_ecriture(self) -> None:
        protege = os.path.join(self.dossier, "protege")
        os.mkdir(protege, 0o555)
        try:
            if os.access(protege, os.W_OK):
                self.skipTest("système de fichiers sans droits (drvfs)")
            with self.assertRaises(ErreurExport) as e:
                ecrire_sans_ecraser(protege, "r", "csv", iter([b"x"]))
            self.assertIn("pas le droit", str(e.exception))
        finally:
            os.chmod(protege, 0o755)

    def test_dossier_relatif_et_tilde(self) -> None:
        self.assertEqual(valider_dossier(self.dossier + "/."), self.dossier)


if __name__ == "__main__":
    unittest.main()

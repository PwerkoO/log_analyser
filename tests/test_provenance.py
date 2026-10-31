"""Tests de analyseur_logs.provenance : de quoi refaire la même exécution (logique pure)."""
import datetime
import shlex
import unittest

import analyseur_logs
from analyseur_logs.provenance import (Provenance, construire_provenance, date_generation, date_modification,
                                       ligne_commande)


class TestDateGeneration(unittest.TestCase):
    def test_date_injectee_avec_decalage(self) -> None:
        d = datetime.datetime(2026, 10, 31, 14, 5, 12, tzinfo=datetime.timezone(datetime.timedelta(hours=1)))
        self.assertEqual(date_generation(d, {}), "2026-10-31T14:05:12+01:00")

    def test_date_naive_recoit_un_decalage(self) -> None:
        texte = date_generation(datetime.datetime(2026, 10, 31, 14, 5, 12), {})
        self.assertRegex(texte, r"^2026-10-31T14:05:12[+-]\d{2}:\d{2}$")

    def test_source_date_epoch_l_emporte_en_utc(self) -> None:
        self.assertEqual(date_generation(datetime.datetime(2030, 1, 1), {"SOURCE_DATE_EPOCH": "0"}),
                         "1970-01-01T00:00:00+00:00")
        self.assertEqual(date_generation(None, {"SOURCE_DATE_EPOCH": "86400"}), "1970-01-02T00:00:00+00:00")

    def test_source_date_epoch_invalide_ignoree(self) -> None:
        for brut in ("abc", "-99999999999999999999", "", "1e9"):
            with self.subTest(brut=brut):
                d = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
                self.assertEqual(date_generation(d, {"SOURCE_DATE_EPOCH": brut}), "2026-01-02T03:04:05+00:00")

    def test_sans_rien_une_date_iso(self) -> None:
        self.assertRegex(date_generation(None, {}), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")


class TestLigneCommande(unittest.TestCase):
    def test_arguments_proteges_et_rejouables(self) -> None:
        argv = ["report", "mon profil.json", "logs/", "--match", '{"a": 1}', "--regex", "it's", "x\ny"]
        ligne = ligne_commande(argv)
        self.assertTrue(ligne.startswith("analyseur-logs report "))
        self.assertEqual(shlex.split(ligne)[1:], argv)   # le shell retrouve exactement les arguments

    def test_sans_argument(self) -> None:
        self.assertEqual(ligne_commande([]), "analyseur-logs")


class TestConstruire(unittest.TestCase):
    def provenance(self, fichiers: list) -> Provenance:
        return construire_provenance(["report", "p.json"], "/home/u", "p.json", "ab" * 32, 1, fichiers,
                                     "2026-10-31T14:05:12+01:00")

    def test_champs_et_total(self) -> None:
        p = self.provenance([("/a/x.log", 10, 1_700_000_000_000_000_000), ("/a/y.log", 5, None)])
        self.assertEqual(p.outil, "analyseur-logs " + analyseur_logs.__version__)
        self.assertEqual((p.profil, p.profil_sha256, p.grammaire, p.dossier), ("p.json", "ab" * 32, 1, "/home/u"))
        self.assertEqual(p.commande, "analyseur-logs report p.json")
        self.assertEqual([f.chemin for f in p.fichiers], ["/a/x.log", "/a/y.log"])
        self.assertEqual(p.octets_total, 15)
        self.assertRegex(p.fichiers[0].modifie or "", r"^2023-11-1[45]T\d\d:\d\d:\d\d$")
        self.assertIsNone(p.fichiers[1].modifie)

    def test_aucun_fichier(self) -> None:
        p = self.provenance([])
        self.assertEqual((p.fichiers, p.octets_total), ((), 0))

    def test_nom_de_fichier_hostile_garde_tel_quel(self) -> None:
        nom = '/a/<script>"x".log'
        self.assertEqual(self.provenance([(nom, 1, 0)]).fichiers[0].chemin, nom)   # l'échappement est affaire du rendu

    def test_date_de_modification_invalide(self) -> None:
        self.assertIsNone(date_modification(None))
        self.assertIsNone(date_modification(10 ** 30))


if __name__ == "__main__":
    unittest.main()

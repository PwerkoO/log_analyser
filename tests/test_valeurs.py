"""Tests de analyseur_logs.valeurs : durées et formats de date."""
import unittest
import warnings
from typing import Optional

from analyseur_logs.valeurs import en_secondes, lire_duree, valider_format_date


class TestLireDuree(unittest.TestCase):
    def test_durees_valides(self) -> None:
        attendus = {"1.5ms": 0.0015, "1min": 60.0, "2d": 172800.0, "500ms": 0.5,
                    "0s": 0.0, "3h": 10800.0, "10s": 10.0}
        for texte, attendu in attendus.items():
            with self.subTest(texte=texte):
                self.assertAlmostEqual(lire_duree(texte) or 0.0, attendu)
                self.assertIsNotNone(lire_duree(texte))

    def test_500ms_egal_demi_seconde_exactement(self) -> None:
        self.assertEqual(lire_duree("500ms"), 0.5)
        self.assertEqual(lire_duree("0s"), 0)

    def test_durees_refusees(self) -> None:
        for texte in ["10", "10 s", "1e3s", "٣s", "10s\n", "", "-5s", "5S", "s", ".5s",
                      "5.s", " 10s", "10sec", "1,5s"]:
            with self.subTest(texte=texte):
                self.assertIsNone(lire_duree(texte))


class TestEnSecondes(unittest.TestCase):
    def test_equivalent_a_lire_duree(self) -> None:
        self.assertEqual(en_secondes("500", "ms"), lire_duree("500ms"))

    def test_nombre_invalide(self) -> None:
        for nombre in ["abc", "1_0", "", "-1", "1e3", "٣"]:
            with self.subTest(nombre=nombre):
                self.assertIsNone(en_secondes(nombre, "s"))

    def test_unite_inconnue(self) -> None:
        self.assertIsNone(en_secondes("1", "x"))
        self.assertIsNone(en_secondes("1", "S"))
        self.assertIsNone(en_secondes("1", ""))

    def test_espaces_autour_acceptes(self) -> None:
        self.assertEqual(en_secondes(" 12 ", "s"), 12.0)


class TestValiderFormatDate(unittest.TestCase):
    def test_formats_valides(self) -> None:
        for fmt in ["%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S,%f", "%b %d %H:%M:%S", "100%%",
                    "texte sans directive"]:
            with self.subTest(fmt=fmt):
                self.assertIsNone(valider_format_date(fmt))

    def test_formats_refuses_avec_message(self) -> None:
        for fmt in ["%Q", "%z", "%Z", "%Y-%m-%d %", "%G", "%c", "%x", "%X"]:
            with self.subTest(fmt=fmt):
                message = valider_format_date(fmt)  # type: Optional[str]
                self.assertIsInstance(message, str)
                self.assertTrue(message)

    def test_message_fuseau_explicite(self) -> None:
        self.assertIn("fuseau", valider_format_date("%z") or "")

    def test_format_vide(self) -> None:
        self.assertIn("vide", valider_format_date("") or "")

    def test_format_sans_annee_sans_avertissement(self) -> None:
        with warnings.catch_warnings(record=True) as vus:
            warnings.simplefilter("always")
            self.assertIsNone(valider_format_date("%b %d %H:%M:%S"))
        self.assertEqual([str(w.message) for w in vus], [])


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.valeurs : durées et formats de date."""
import datetime
import unittest
import warnings
from typing import Optional

from analyseur_logs.valeurs import convertisseur, en_secondes, lire_duree, valider_format_date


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


def _conv(*args, **kwargs):  # type: ignore
    fonction = convertisseur(*args, **kwargs)
    assert fonction is not None
    return fonction


class TestConvertisseurEntier(unittest.TestCase):
    def test_entiers_valides(self) -> None:
        f = _conv("int")
        self.assertEqual(f("12"), 12)
        self.assertEqual(f("-1"), -1)
        self.assertEqual(f("+5"), 5)
        self.assertEqual(f("99999999999999999999"), 99999999999999999999)

    def test_entiers_refuses(self) -> None:
        f = _conv("int")
        for texte in ["1_000", "\u0661\u0662", " 5", "5 ", "", "1.5", "0x10", "1e3", "-", "+",
                      "5\n", "nan"]:
            with self.subTest(texte=texte):
                self.assertIsNone(f(texte))


class TestConvertisseurFlottant(unittest.TestCase):
    def test_flottants_point(self) -> None:
        f = _conv("float")
        self.assertEqual(f("1.5"), 1.5)
        self.assertEqual(f("2"), 2.0)
        self.assertEqual(f("-0.5"), -0.5)

    def test_flottants_point_refuses(self) -> None:
        f = _conv("float")
        for texte in ["1e3", "nan", "inf", ".5", "1,5", "", " 1.5", "1.", "1_0.5", "\u0661.5"]:
            with self.subTest(texte=texte):
                self.assertIsNone(f(texte))

    def test_flottants_virgule(self) -> None:
        f = _conv("float", decimal=",")
        self.assertEqual(f("0,5"), 0.5)
        self.assertEqual(f("3"), 3.0)
        self.assertIsNone(f("1.5"))
        self.assertIsNone(f("1,5,2"))


    def test_flottants_avec_exposant(self) -> None:
        # Notation de Java (`Double.toString`) pour les très petits ou très grands nombres : option `exponent`.
        f = _conv("float", exposant=True)
        self.assertEqual(f("1.0E-4"), 0.0001)
        self.assertEqual(f("-2.5e3"), -2500.0)
        self.assertEqual(f("1.5E+7"), 15000000.0)
        self.assertEqual(f("12.5"), 12.5)
        for texte in ["1e999", "E5", "1.5E", "1.5e-", "nan", "1.5E3.2", " 1E2"]:
            with self.subTest(texte=texte):
                self.assertIsNone(f(texte))
        self.assertEqual(_conv("float", decimal=",", exposant=True)("1,5E2"), 150.0)


class TestNombresDemesures(unittest.TestCase):
    def test_float_400_chiffres_invalide(self) -> None:
        self.assertIsNone(_conv("float")("9" * 400))

    def test_float_400_chiffres_virgule_invalide(self) -> None:
        self.assertIsNone(_conv("float", decimal=",")("9" * 400))

    def test_71_caracteres_invalide_int_et_float(self) -> None:
        texte = "1" + "0" * 70
        self.assertEqual(len(texte), 71)
        self.assertIsNone(_conv("int")(texte))
        self.assertIsNone(_conv("float")(texte))

    def test_64_chiffres_valide_pour_int(self) -> None:
        texte = "1" + "0" * 63
        self.assertEqual(len(texte), 64)
        self.assertEqual(_conv("int")(texte), 10 ** 63)

    def test_65_chiffres_invalide_pour_int(self) -> None:
        self.assertIsNone(_conv("int")("1" + "0" * 64))

    def test_64_chiffres_valide_pour_float(self) -> None:
        self.assertEqual(_conv("float")("1" + "0" * 63), 1e63)

    def test_int_5000_chiffres_invalide(self) -> None:
        self.assertIsNone(_conv("int")("9" * 5000))
        self.assertIsNone(_conv("int")("-" + "9" * 5000))

    def test_en_secondes_400_chiffres_invalide(self) -> None:
        self.assertIsNone(en_secondes("9" * 400, "d"))

    def test_lire_duree_exposant_enorme_invalide(self) -> None:
        self.assertIsNone(lire_duree("1e999s"))
        self.assertIsNone(lire_duree("9" * 400 + "d"))


class TestConvertisseurDureeDateTexte(unittest.TestCase):
    def test_duree_en_ms(self) -> None:
        f = _conv("duration", unite="ms")
        self.assertEqual(f("500"), 0.5)
        self.assertIsNone(f("abc"))

    def test_duree_unite_par_defaut_secondes(self) -> None:
        self.assertEqual(_conv("duration")("2"), 2.0)

    def test_date_valide_et_invalide(self) -> None:
        f = _conv("date", format_date="%Y-%m-%d %H:%M:%S")
        self.assertEqual(f("2026-02-28 10:00:00"), datetime.datetime(2026, 2, 28, 10, 0, 0))
        self.assertIsNone(f("2026-02-29 10:00:00"))
        self.assertIsNone(f("pas une date"))

    def test_date_cache_sans_effet_sur_le_resultat(self) -> None:
        f = _conv("date", format_date="%Y-%m-%d %H:%M:%S")
        bon, mauvais = "2026-02-28 10:00:00", "2026-02-29 10:00:00"
        attendu = [datetime.datetime(2026, 2, 28, 10, 0, 0), None]
        for _ in range(3):
            self.assertEqual([f(bon), f(bon), f(mauvais), f(mauvais)],
                             [attendu[0], attendu[0], None, None])

    def test_date_caches_independants_entre_fonctions(self) -> None:
        a = _conv("date", format_date="%Y-%m-%d")
        b = _conv("date", format_date="%d/%m/%Y")
        self.assertIsNotNone(a("2026-01-02"))
        self.assertIsNone(b("2026-01-02"))
        self.assertIsNotNone(b("02/01/2026"))

    def test_date_sans_format_leve_valueerror(self) -> None:
        with self.assertRaises(ValueError):
            convertisseur("date")

    def test_str_sans_conversion(self) -> None:
        self.assertIsNone(convertisseur("str"))


if __name__ == "__main__":
    unittest.main()

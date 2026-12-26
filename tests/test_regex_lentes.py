"""Tests de analyseur_logs.regex_lentes : heuristique ReDoS (avertissement, jamais un refus)."""

import unittest
from unittest import mock

from analyseur_logs import regex_lentes
from analyseur_logs.regex_lentes import IMBRIQUES, risque_redos


class TestRisqueRedos(unittest.TestCase):
    def test_quantificateurs_imbriques_signales(self) -> None:
        for motif in (
            r"(a+)+",
            r"(\w+\s?)+$",
            r"(?:x*)*",
            r"(.*,)+",
            r"((ab)+)+",
            r"x(y(z+)*)+",
            r"(a+){2,}",
            r"(?:a*?)+",
        ):
            with self.subTest(motif=motif):
                self.assertEqual(risque_redos(motif), IMBRIQUES)

    def test_motifs_courants_sans_alerte(self) -> None:
        for motif in (
            r"\d{1,3}(\.\d{1,3}){3}",
            r".*ERROR.*",
            r"(?P<date>\d{4}-\d{2}-\d{2})",
            r"^(\d+)\s+(\w+)$",
            r"(a|b)*",
            r"(a{1,5})+",
            r"(?:ab){3}",
            r"\bduree=(?P<v>[0-9.]+)ms",
            r"",
            r"a+b+c+",
        ):
            with self.subTest(motif=motif):
                self.assertIsNone(risque_redos(motif))

    def test_repetition_bornee_dans_une_non_bornee_sans_alerte(self) -> None:
        self.assertIsNone(risque_redos(r"(\w{1,8}\s)+"))

    def test_assertion_et_groupe_conditionnel_parcourus(self) -> None:
        self.assertEqual(risque_redos(r"(?=(a+)+)b"), IMBRIQUES)
        self.assertEqual(risque_redos(r"(a)?(?(1)(b+)+|c)"), IMBRIQUES)

    def test_sans_l_arbre_de_re_pas_de_risque_connu(self) -> None:
        with mock.patch.object(regex_lentes, "_arbre", None):  # `re._parser` absent d'un autre Python
            self.assertIsNone(risque_redos(r"(a+)+$"))

    def test_motif_invalide_ou_profond_jamais_d_erreur(self) -> None:
        self.assertIsNone(risque_redos("("))
        self.assertIsNone(risque_redos("[z-a]"))
        profond = "(" * 400 + "a+" + ")+" * 400
        risque_redos(profond)  # ne lève rien, quel que soit le résultat

    def test_drapeaux_acceptes(self) -> None:
        import re

        self.assertEqual(risque_redos(r"(a+)+", re.IGNORECASE), IMBRIQUES)

    def test_toute_exception_interne_est_avalee(self) -> None:
        with mock.patch.object(regex_lentes, "_chercher", side_effect=RuntimeError("version inattendue")):
            self.assertIsNone(risque_redos(r"(a+)+"))


if __name__ == "__main__":
    unittest.main()

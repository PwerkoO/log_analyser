"""Tests du profil d'exemple Java / Logback (profiles/java-logback.json)."""

import datetime
import os
import unittest

from analyseur_logs.config import charger_profil

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestProfilLogback(unittest.TestCase):
    """`profiles/java-logback.json` : pattern « %d{YYYY-MM-dd HH:mm:ss:SSS, UTC} %-5level %msg%n »."""

    def setUp(self) -> None:
        self.profil = charger_profil(os.path.join(RACINE, "profiles", "java-logback.json"))

    def test_chargement_et_controles(self) -> None:
        self.assertEqual(self.profil.name, "java-logback")
        self.assertEqual(
            [c.name for c in self.profil.preanalyse.controles],
            ["aucune-erreur", "aucune-exception", "pas-de-rafale-erreurs"],
        )

    def test_debut_d_entree_et_date_avec_millisecondes(self) -> None:
        m = self.profil.start_line.match("2026-11-02 10:00:01:005 WARN  Latence elevee")
        self.assertEqual((m.group("level"), m.group("message")), ("WARN", "Latence elevee"))
        self.assertEqual(
            datetime.datetime.strptime(m.group("date"), "%Y-%m-%d %H:%M:%S:%f"),
            datetime.datetime(2026, 11, 2, 10, 0, 1, 5000),
        )

    def test_suite_de_pile_d_appels_n_est_pas_un_debut(self) -> None:
        for ligne in (
            "java.lang.IllegalStateException: boom",
            "\tat com.exemple.Service.run(Service.java:42)",
            "Caused by: java.io.IOException: disque",
            "\t... 3 more",
        ):
            self.assertIsNone(self.profil.start_line.match(ligne), ligne)


if __name__ == "__main__":
    unittest.main()

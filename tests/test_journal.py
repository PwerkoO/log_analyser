"""Tests de analyseur_logs.journal : journal facultatif d'une exécution (logging de la stdlib)."""
import io
import logging
import os
import tempfile
import unittest

from analyseur_logs.journal import configurer_journal, debit, fermer_journal, journal, secondes


class TestConfigurer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.avant = list(journal().handlers)
        self.addCleanup(lambda: self.assertEqual(journal().handlers, self.avant))   # jamais de gestionnaire oublié

    def test_rien_sans_log_ni_debug(self) -> None:
        self.assertIsNone(configurer_journal(None, False))
        fermer_journal(None)

    def test_fichier_utf8_en_ajout_niveau_info(self) -> None:
        chemin = os.path.join(self.tmp.name, "j.log")
        for message in ("premier é", "second"):
            g = configurer_journal(chemin, False)
            journal().info(message)
            journal().debug("détail")
            fermer_journal(g)
        with open(chemin, encoding="utf-8") as f:
            lignes = f.read().splitlines()
        self.assertEqual(len(lignes), 2)
        self.assertRegex(lignes[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO premier é$")
        self.assertNotIn("détail", "".join(lignes))

    def test_debug_sans_fichier_ecrit_sur_le_flux_d_erreur(self) -> None:
        flux = io.StringIO()
        g = configurer_journal(None, True, flux)
        journal().debug("détail")
        fermer_journal(g)
        self.assertIn("DEBUG détail", flux.getvalue())

    def test_etat_remis_a_zero(self) -> None:
        g = configurer_journal(os.path.join(self.tmp.name, "j.log"), True)
        fermer_journal(g)
        self.assertEqual(journal().level, logging.NOTSET)
        self.assertTrue(journal().propagate)

    def test_erreur_d_ecriture_un_seul_message_sans_trace(self) -> None:
        import contextlib
        g = configurer_journal(os.path.join(self.tmp.name, "j.log"), False)
        erreur = io.StringIO()
        try:
            with contextlib.redirect_stderr(erreur):
                g.format = lambda enregistrement: 1 / 0  # type: ignore[method-assign,assignment]  # l'écriture échoue
                journal().info("un")
                journal().info("deux")
        finally:
            fermer_journal(g)
        self.assertEqual(erreur.getvalue().count("le journal n'est plus écrit"), 1)
        self.assertNotIn("Traceback", erreur.getvalue())
        self.assertNotIn("Logging error", erreur.getvalue())

    def test_flux_d_erreur_sans_les_erreurs_deja_affichees(self) -> None:
        flux = io.StringIO()
        g = configurer_journal(None, True, flux)
        journal().info("information")
        journal().error("déjà dite à l'utilisateur")
        fermer_journal(g)
        self.assertIn("information", flux.getvalue())
        self.assertNotIn("déjà dite", flux.getvalue())

    def test_dossier_introuvable_leve_oserror(self) -> None:
        with self.assertRaises(OSError):
            configurer_journal(os.path.join(self.tmp.name, "absent", "j.log"), False)


class TestMesures(unittest.TestCase):
    def test_secondes(self) -> None:
        self.assertEqual(secondes(10.0, 22.34), "12.3 s")
        self.assertEqual(secondes(5.0, 5.0), "0.0 s")
        self.assertEqual(secondes(5.0, 4.0), "0.0 s")   # horloge qui recule : jamais négatif

    def test_debit(self) -> None:
        self.assertEqual(debit(40_600_000, 1.0), "40.6 Mo/s")
        self.assertEqual(debit(0, 2.0), "0.0 Mo/s")
        self.assertEqual(debit(100, 0.0), "—")


if __name__ == "__main__":
    unittest.main()

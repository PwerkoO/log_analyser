"""Tests de analyseur_logs.interaction : confirmation avant un très grand affichage dans un terminal."""

import io
import unittest
from typing import Optional

from analyseur_logs import interaction
from analyseur_logs.interaction import (
    ANNULER,
    PREMIERS_SEULS,
    TOUT,
    continuer_apres,
    demander_affichage,
    espaces,
    est_interactif,
    lire_reponse,
)


class Flux(io.StringIO):
    def __init__(self, contenu: str = "", terminal: bool = True) -> None:
        io.StringIO.__init__(self, contenu)
        self.terminal = terminal

    def isatty(self) -> bool:
        return self.terminal


class Casse:
    def isatty(self) -> bool:
        raise ValueError("flux fermé")


class TestInteractif(unittest.TestCase):
    def test_terminal_en_entree_et_en_sortie(self) -> None:
        self.assertTrue(est_interactif(Flux(), Flux()))

    def test_sortie_redirigee_ou_entree_non_interactive(self) -> None:
        self.assertFalse(est_interactif(Flux(), Flux(terminal=False)))
        self.assertFalse(est_interactif(Flux(terminal=False), Flux()))

    def test_flux_sans_isatty_ou_ferme(self) -> None:
        self.assertFalse(est_interactif(object(), Flux()))  # type: ignore[arg-type]
        self.assertFalse(est_interactif(Casse(), Flux()))  # type: ignore[arg-type]


class TestReponses(unittest.TestCase):
    def reponse(self, saisie: str) -> str:
        return lire_reponse(io.StringIO(saisie), io.StringIO())

    def test_reponses_connues(self) -> None:
        for saisie, attendu in (
            ("t\n", TOUT),
            ("TOUT\n", TOUT),
            (" oui \n", TOUT),
            ("o\n", TOUT),
            ("p\n", PREMIERS_SEULS),
            ("Premiers\n", PREMIERS_SEULS),
            ("a\n", ANNULER),
            ("n\n", ANNULER),
            ("non\n", ANNULER),
        ):
            self.assertEqual(self.reponse(saisie), attendu, saisie)

    def test_defaut_annuler(self) -> None:
        self.assertEqual(self.reponse("\n"), ANNULER)  # Entrée seule
        self.assertEqual(self.reponse(""), ANNULER)  # fin de fichier (Ctrl+D)

    def test_reponse_inconnue_redemandee_une_fois_puis_annule(self) -> None:
        erreur = io.StringIO()
        self.assertEqual(lire_reponse(io.StringIO("zzz\nt\n"), erreur), TOUT)
        self.assertIn("Réponse non comprise : t, p ou a.", erreur.getvalue())
        self.assertEqual(lire_reponse(io.StringIO("zzz\nyyy\nt\n"), io.StringIO()), ANNULER)

    def test_erreur_de_lecture_annule_mais_ctrl_c_remonte(self) -> None:
        class Interrompu:
            def readline(self) -> str:
                raise KeyboardInterrupt()

        class Casse:
            def readline(self) -> str:
                raise OSError("tube cassé")

        self.assertEqual(lire_reponse(Casse(), io.StringIO()), ANNULER)
        with self.assertRaises(KeyboardInterrupt):
            lire_reponse(Interrompu(), io.StringIO())


class TestQuestions(unittest.TestCase):
    def test_question_avant_affichage(self) -> None:
        erreur = io.StringIO()
        self.assertEqual(demander_affichage(12345678, io.StringIO("p\n"), erreur), PREMIERS_SEULS)
        texte = erreur.getvalue()
        self.assertIn("12 345 678 résultats vont être affichés dans le terminal.", texte)
        self.assertIn("p = seulement les %d premiers" % interaction.PREMIERS, texte)
        for conseil in ("--limit N", "--count", "--yes", "> fichier"):
            self.assertIn(conseil, texte)

    def test_question_en_cours_d_affichage(self) -> None:
        erreur = io.StringIO()
        self.assertTrue(continuer_apres(1000, io.StringIO("t\n"), erreur))
        self.assertIn("1 000 détections déjà affichées", erreur.getvalue())
        self.assertFalse(continuer_apres(1000, io.StringIO("\n"), io.StringIO()))  # défaut : arrêter
        self.assertFalse(continuer_apres(1000, io.StringIO("p\n"), io.StringIO()))  # « p » n'existe pas ici

    def test_espaces(self) -> None:
        self.assertEqual(espaces(7), "7")
        self.assertEqual(espaces(1000), "1 000")
        self.assertEqual(espaces(1234567), "1 234 567")


if __name__ == "__main__":
    unittest.main()

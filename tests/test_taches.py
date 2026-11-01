"""Tests de `taches` : bornes de période, écriture atomique, classement des erreurs."""
import os
import tempfile
import unittest
from typing import List

from analyseur_logs.config import ErreurConfig, ErreurValidation, charger_profil_texte
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurProcessus, ErreurTri
from analyseur_logs.taches import (CODE_ARRET_STRICT, CODE_CONFIG_INVALIDE, CODE_ECRITURE, CODE_INTERROMPU, CODE_LECTURE,
                                   SOURCE_ANOMALIES, bornes_periode, classer_erreur, ecrire_atomique, erreur_option,
                                   lire_date, meme_fichier, regles_anomalies)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


class TestDates(unittest.TestCase):
    def test_formes_valides(self) -> None:
        self.assertEqual(lire_date("1970-01-02", "--from"), 86400 * 10 ** 6)
        self.assertEqual(lire_date("1970-01-01 00:00:01.5", "--from"), 1500000)

    def test_forme_ou_jour_invalide(self) -> None:
        for texte in ("hier", "2026-13-01", "2026-02-30", "2026-10-28 25:00", ""):
            with self.assertRaises(ErreurConfig) as c:
                lire_date(texte, "--from")
            self.assertEqual(c.exception.erreurs[0].chemin, "--from")

    def test_bornes_absentes_ou_ordonnees(self) -> None:
        self.assertEqual(bornes_periode(None, None), (None, None))
        d, j = bornes_periode("2026-10-28 08:00", "2026-10-28 18:00")
        self.assertLess(d, j)  # type: ignore[operator]
        self.assertEqual(bornes_periode("2026-10-28", None)[1], None)

    def test_bornes_inversees_ou_egales(self) -> None:
        for a, b in (("2026-10-28 18:00", "2026-10-28 08:00"), ("2026-10-28", "2026-10-28")):
            with self.assertRaises(ErreurConfig) as c:
                bornes_periode(a, b, SOURCE_ANOMALIES)
            self.assertEqual(c.exception.source, SOURCE_ANOMALIES)


class TestMemeFichier(unittest.TestCase):
    def test_existant_inexistant_et_lien(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            open(a, "w").close()
            self.assertTrue(meme_fichier(a, os.path.join(d, ".", "a")))
            self.assertFalse(meme_fichier(a, b))
            self.assertTrue(meme_fichier(b, os.path.join(d, "x", "..", "b")))   # pas encore créé


class TestReglesAnomalies(unittest.TestCase):
    def test_regle_inconnue(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            profil = charger_profil_texte(f.read(), EXEMPLE)
        with self.assertRaises(ErreurConfig) as c:
            regles_anomalies(profil, ["n-existe-pas"], exiger=False)
        self.assertEqual(c.exception.erreurs[0].chemin, "--rule[0]")


class TestEcritureAtomique(unittest.TestCase):
    def test_ecrit_et_remplace(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            cible = os.path.join(d, "r.txt")
            with open(cible, "w") as f:
                f.write("ancien")
            with ecrire_atomique(cible) as f:
                f.write("nouveau\n")
            with open(cible, encoding="utf-8") as f:
                self.assertEqual(f.read(), "nouveau\n")
            self.assertEqual(os.listdir(d), ["r.txt"])   # aucun temporaire

    def test_erreur_en_cours_garde_l_ancien_et_supprime_le_temporaire(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            cible = os.path.join(d, "r.txt")
            with open(cible, "w") as f:
                f.write("ancien")
            with self.assertRaises(RuntimeError):
                with ecrire_atomique(cible) as f:
                    f.write("moitié")
                    raise RuntimeError("boum")
            with open(cible) as f:
                self.assertEqual(f.read(), "ancien")
            self.assertEqual(os.listdir(d), ["r.txt"])

    def test_dossier_introuvable(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(OSError):
                with ecrire_atomique(os.path.join(d, "absent", "r.txt")):
                    pass


class TestClassement(unittest.TestCase):
    def test_codes_et_messages(self) -> None:
        config = ErreurConfig("recherche", [ErreurValidation("--regex", "invalide")])
        cas = [(config, CODE_CONFIG_INVALIDE), (ArretStrict("f.log", 3, "format", "ligne inconnue", "abc"), CODE_ARRET_STRICT),
               (ErreurLecture("f.log", "droits"), CODE_LECTURE), (ErreurTri("disque"), CODE_ECRITURE),
               (ErreurProcessus("mort"), CODE_ECRITURE), (OSError("plein"), CODE_ECRITURE),
               (KeyboardInterrupt(), CODE_INTERROMPU)]
        for erreur, code in cas:
            classement = classer_erreur(erreur)
            self.assertIsNotNone(classement, repr(erreur))
            assert classement is not None
            self.assertEqual(classement.code, code, repr(erreur))
            self.assertTrue(classement.lignes and classement.journal)

    def test_conseils_dans_les_messages(self) -> None:
        self.assertIn("--processes 1", classer_erreur(ErreurProcessus("x")).lignes[0])   # type: ignore[union-attr]
        self.assertIn("--tmp-dir", classer_erreur(ErreurTri("x")).lignes[0])   # type: ignore[union-attr]

    def test_erreurs_inattendues_ou_tube_ferme_non_classees(self) -> None:
        for erreur in (ValueError("x"), BrokenPipeError(), MemoryError()):
            self.assertIsNone(classer_erreur(erreur), repr(erreur))

    def test_erreur_option(self) -> None:
        e = erreur_option("--in", "exige --regex")
        self.assertEqual((e.source, e.erreurs[0].chemin), ("recherche", "--in"))


if __name__ == "__main__":
    unittest.main()

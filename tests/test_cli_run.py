"""Sous-commande `run` : toutes les règles du profil, un résultat par règle, texte, CSV et comptes."""

import contextlib
import csv
import io
import os
import unittest
from typing import List, Tuple
from unittest import mock

from analyseur_logs import interaction
from analyseur_logs.cli import main

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
TOUS = [os.path.join(FIXTURES, n) for n in ("rafale.log", "sequence.log", "simple.log")]
SIMPLE = os.path.join(FIXTURES, "simple.log")


def run(*options: str, fichiers: List[str] = TOUS) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    argv = ["run", EXEMPLE] + fichiers + ["--processes", "1"] + list(options)
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class TestRunTexte(unittest.TestCase):
    def test_toutes_les_regles_une_section_chacune(self) -> None:
        code, out, err = run("--limit", "1")
        self.assertEqual(code, 0, err)
        titres = [l for l in out.splitlines() if l.startswith("== ")]
        self.assertEqual(
            titres,
            [
                "== extraire-requete (règle d'entrée) ==",
                "== extraire-mesures (règle d'entrée) ==",
                "== erreur-lente (règle d'entrée) ==",
                "== rafale-erreurs (fenêtre) ==",
                "== requete-sans-reponse (séquence) ==",
                "== requete-repondue (séquence) ==",
            ],
        )
        self.assertIn("→ 2 entrée(s) retenue(s)", out)
        self.assertIn("→ 3 détection(s) ; limite atteinte : 1 affichée(s)", out)
        self.assertIn("1 incomplet(s)", out)
        self.assertIn("6 règle(s) exécutée(s) dans 3 fichier(s) — 50 entrée(s) lue(s)", err)

    def test_rule_choisit_et_ordonne(self) -> None:
        code, out, _ = run("--rule", "rafale-erreurs", "--rule", "erreur-lente", "--quiet")
        self.assertEqual(code, 0)
        titres = [l for l in out.splitlines() if l.startswith("== ")]
        self.assertEqual(titres, ["== rafale-erreurs (fenêtre) ==", "== erreur-lente (règle d'entrée) =="])

    def test_entrees_comme_search(self) -> None:
        _, out, _ = run("--rule", "erreur-lente", "--quiet", fichiers=[SIMPLE])
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            main(["search", EXEMPLE, SIMPLE, "--rule", "erreur-lente", "--quiet", "--processes", "1"])
        lignes_run = [l for l in out.splitlines() if l and not l.startswith(("==", "→"))]
        self.assertEqual(lignes_run, sortie.getvalue().splitlines())

    def test_detections_comme_anomalies(self) -> None:
        _, out, _ = run("--rule", "rafale-erreurs", "--quiet")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            main(["anomalies", EXEMPLE] + TOUS + ["--rule", "rafale-erreurs", "--quiet", "--processes", "1"])
        lignes_run = [l for l in out.splitlines() if l and not l.startswith(("==", "→"))]
        self.assertEqual(lignes_run, sortie.getvalue().splitlines())

    def test_full_et_fields(self) -> None:
        _, out, _ = run("--rule", "erreur-lente", "--full", "--fields", "level", "--quiet", fichiers=[SIMPLE])
        self.assertIn("level=ERROR", out)
        self.assertIn("  2026-10-28 10:00:03 [ERROR] web-01 requête échouée", out)

    def test_count(self) -> None:
        code, out, err = run("--count")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            out.splitlines(),
            [
                "extraire-requete : 13",
                "extraire-mesures : 5",
                "erreur-lente : 2",
                "rafale-erreurs : 3",
                "requete-sans-reponse : 3",
                "requete-repondue : 3",
            ],
        )

    def test_une_seule_regle_ne_repartit_rien(self) -> None:
        with mock.patch("analyseur_logs.sections.Repartition", side_effect=AssertionError("répartition inutile")):
            code, out, err = run("--rule", "rafale-erreurs", "--quiet")
        self.assertEqual(code, 0, err)
        self.assertIn("→ 3 détection(s)", out)

    def test_periode(self) -> None:
        _, out, _ = run("--rule", "erreur-lente", "--from", "2026-10-28 10:00:04", "--quiet", fichiers=[SIMPLE])
        self.assertIn("→ 1 entrée(s) retenue(s)", out)


class TestRunCsv(unittest.TestCase):
    def test_colonnes_et_lignes_melangees(self) -> None:
        code, out, err = run(
            "--rule", "erreur-lente", "--rule", "rafale-erreurs", "--format", "csv", "--fields", "level,host", "--quiet"
        )
        self.assertEqual(code, 0, err)
        lignes = list(csv.reader(io.StringIO(out)))
        self.assertEqual(
            lignes[0],
            [
                "regle",
                "type",
                "debut",
                "fin",
                "duree_s",
                "cle",
                "nb_entrees",
                "fichier_debut",
                "ligne_debut",
                "fichier_fin",
                "ligne_fin",
                "entrees",
                "level",
                "host",
            ],
        )
        genres = {(l[0], l[1]) for l in lignes[1:]}
        self.assertEqual(genres, {("erreur-lente", "entree"), ("rafale-erreurs", "rafale")})
        entree = next(l for l in lignes[1:] if l[1] == "entree")
        self.assertEqual((entree[6], entree[12], entree[13]), ("1", "ERROR", "web-01"))
        rafale = next(l for l in lignes[1:] if l[1] == "rafale")
        self.assertEqual((rafale[12], rafale[13]), ("", ""))
        self.assertTrue(all(len(l) == len(lignes[0]) for l in lignes))


class TestRunErreurs(unittest.TestCase):
    def test_regle_inconnue_avec_suggestion(self) -> None:
        code, out, err = run("--rule", "erreur-lent")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--rule[0]", err)
        self.assertIn("vouliez-vous dire « erreur-lente »", err)

    def test_full_avec_count(self) -> None:
        code, _, err = run("--full", "--count")
        self.assertEqual(code, 2)
        self.assertIn("--full", err)

    def test_from_apres_to(self) -> None:
        code, _, err = run("--from", "2026-10-29", "--to", "2026-10-28")
        self.assertEqual(code, 2)
        self.assertIn("--from", err)

    def test_profil_sans_regle(self) -> None:
        vide = os.path.join(FIXTURES, "profils", "valide_sans_regle.json")
        if not os.path.exists(vide):
            self.skipTest("fixture absente")
        sortie, erreur = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
            code = main(["run", vide, SIMPLE, "--processes", "1"])
        self.assertEqual(code, 2)
        self.assertIn("aucune règle", erreur.getvalue())

    def test_fichier_vide(self) -> None:
        code, out, err = run("--rule", "erreur-lente", fichiers=[os.path.join(FIXTURES, "vide.log")])
        self.assertEqual(code, 0, err)
        self.assertIn("→ 0 entrée(s) retenue(s)", out)


class TestRunInteraction(unittest.TestCase):
    def test_arret_demande_apres_le_seuil(self) -> None:
        with (
            mock.patch.object(interaction, "est_interactif", return_value=True),
            mock.patch.object(interaction, "SEUIL_RESULTATS", 2),
            mock.patch.object(interaction, "continuer_apres", return_value=False) as demande,
        ):
            code, out, err = run("--rule", "rafale-erreurs", "--rule", "requete-sans-reponse")
        self.assertEqual(code, 0)
        self.assertEqual(demande.call_count, 1)
        self.assertIn("affichage arrêté à votre demande", err)
        self.assertNotIn("== requete-sans-reponse", out.split("== rafale-erreurs")[-1].split("→")[-1])

    def test_yes_ne_pose_pas_la_question(self) -> None:
        with (
            mock.patch.object(interaction, "est_interactif", return_value=True),
            mock.patch.object(interaction, "SEUIL_RESULTATS", 1),
            mock.patch.object(interaction, "continuer_apres") as demande,
        ):
            code, _, _ = run("--rule", "rafale-erreurs", "--yes", "--quiet")
        self.assertEqual(code, 0)
        demande.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Phrase de raison d'un verdict (`report.raison_verdict`), commune à la CLI, au CSV, au HTML et à la page."""

import unittest

from analyseur_logs.preanalyse import INCERTAIN, OK
from analyseur_logs.report import formater_duree_arrondie, raison_verdict, titre_controle
from tests.test_preanalyse import attendu, interdit, ligne, verifier


def raison(controle: dict, lignes: list) -> str:
    return raison_verdict(verifier([controle], lignes)[0])


ERREURS = [ligne(0, niveau="ERROR"), ligne(0, 10, niveau="ERROR")]


class TestInterdit(unittest.TestCase):
    def test_aucun_cas(self) -> None:
        self.assertEqual(raison(interdit(rule="erreurs"), [ligne(0)]), "aucune entrée trouvée")

    def test_cas_interdits(self) -> None:
        self.assertEqual(raison(interdit(rule="erreurs"), ERREURS), "2 entrées trouvées, aucune n'est permise")
        self.assertEqual(raison(interdit(rule="erreurs"), ERREURS[:1]), "1 entrée trouvée, aucune n'est permise")

    def test_seuil_tolere(self) -> None:
        self.assertEqual(
            raison(interdit(rule="erreurs", max=3), ERREURS), "2 entrées trouvées, 3 au plus sont permises"
        )
        self.assertEqual(raison(interdit(rule="erreurs", max=1), ERREURS), "2 entrées trouvées, 1 au plus est permise")

    def test_seuil_tolere_sans_cas(self) -> None:
        self.assertEqual(
            raison(interdit(rule="erreurs", max=2), [ligne(0)]), "aucune entrée trouvée, 2 au plus sont permises"
        )

    def test_detections_nommees_selon_la_regle(self) -> None:
        rafale = [ligne(0, s, niveau="ERROR") for s in (0, 1, 2)]
        self.assertEqual(raison(interdit(rule="rafale"), rafale), "1 rafale trouvée, aucune n'est permise")
        sequence = [ligne(0, message="REQ"), ligne(5)]
        self.assertEqual(raison(interdit(rule="sans-reponse"), sequence), "1 manque trouvé, aucun n'est permis")
        self.assertEqual(
            raison(interdit(rule="repondu", max=2), [ligne(0)]), "aucun suivi trouvé, 2 au plus sont permis"
        )


class TestAttendu(unittest.TestCase):
    def test_minimum(self) -> None:
        self.assertEqual(raison(attendu(rule="erreurs"), ERREURS), "2 entrées trouvées, au moins 1 attendue")
        self.assertEqual(raison(attendu(rule="erreurs", min=3), ERREURS), "2 entrées trouvées, au moins 3 attendues")
        self.assertEqual(raison(attendu(rule="erreurs"), []), "aucune entrée trouvée, au moins 1 attendue")

    def test_silences_et_le_plus_long(self) -> None:
        lignes = [ligne(0), ligne(5), ligne(40, niveau="ERROR")]
        texte = raison(attendu(match={"field": "level", "equals": "INFO"}, max_gap="10min"), lignes)
        self.assertEqual(
            texte, "2 entrées trouvées, au moins 1 attendue, mais 1 silence de plus de 10min (le plus long : 35min)"
        )


class TestComplements(unittest.TestCase):
    def test_incomplets(self) -> None:
        un = [ligne(0, message="REQ")]
        self.assertEqual(
            raison(interdit(rule="sans-reponse"), un),
            "aucun manque trouvé ; 1 incomplet non compté (délai encore ouvert à la fin des fichiers)",
        )
        deux = [ligne(0, message="REQ"), ligne(0, 10, message="REQ")]
        self.assertTrue(
            raison(interdit(rule="sans-reponse"), deux).endswith(
                " ; 2 incomplets non comptés (délai encore ouvert à la fin des fichiers)"
            )
        )

    def test_sans_date_et_silences_ensemble(self) -> None:
        (v,) = verifier(
            [attendu(match={"field": "level", "equals": "INFO"}, max_gap="10min")],
            [ligne(0), ligne(5), ligne(40, niveau="ERROR")],
        )
        v.sans_date = 1  # le moteur ne date pas toujours : seule la phrase est testée ici
        self.assertEqual(
            raison_verdict(v),
            "2 entrées trouvées, au moins 1 attendue, mais 1 silence de plus de 10min"
            " (le plus long : 35min) ; dont 1 sans date valide",
        )


class TestDureeArrondie(unittest.TestCase):
    def test_une_decimale_au_plus(self) -> None:
        self.assertEqual(
            [formater_duree_arrondie(x) for x in (0.0125, 12.5, 3538.98, 60.0, 7560.0, 0.0)],
            ["12.5ms", "12.5s", "59min", "1min", "2.1h", "0ms"],
        )

    def test_frontieres_d_unite_apres_arrondi(self) -> None:
        self.assertEqual(
            [formater_duree_arrondie(x) for x in (3598.8, 59.96, 0.99996, 3599.0)], ["1h", "1min", "1s", "1h"]
        )


class TestTitreEtStatut(unittest.TestCase):
    def test_titre(self) -> None:
        avec, sans = verifier(
            [interdit("a", rule="erreurs", description="pas d'erreur"), interdit("b", rule="erreurs")], []
        )
        self.assertEqual((titre_controle(avec), titre_controle(sans)), ("pas d'erreur", "b"))

    def test_incertain_le_dit(self) -> None:
        # max_groups 1 : alterner deux hôtes évince le groupe en cours, une rafale pourrait être perdue
        lignes = [ligne(0, k, niveau="ERROR", host="h%d" % (k % 2)) for k in range(6)]
        (v,) = verifier([interdit(rule="rafale")], lignes)
        self.assertEqual(v.statut, INCERTAIN)
        self.assertTrue(
            raison_verdict(v).startswith("aucune rafale trouvée ; résultat incertain : "), raison_verdict(v)
        )
        (ok,) = verifier([interdit(rule="erreurs")], [ligne(0)])
        self.assertEqual(ok.statut, OK)
        self.assertNotIn("incertain", raison_verdict(ok))


if __name__ == "__main__":
    unittest.main()

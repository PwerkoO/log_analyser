"""Tests de analyseur_logs.demandes : critère de recherche partagé par la CLI et le formulaire de l'interface."""

import unittest

from analyseur_logs.config import ErreurConfig, ErreurValidation
from analyseur_logs.demandes import (
    NOMS_CLI,
    NOMS_FORMULAIRE,
    SOURCE_FORMULAIRE,
    bornes_periode,
    critere,
    formulaire_fichiers,
    demande_recherche,
    formulaire_recherche,
    lire_date,
    traduire_chemins,
)


def chemins(erreur: ErreurConfig) -> list:
    return [e.chemin for e in erreur.erreurs]


class TestCritere(unittest.TestCase):
    def test_aucun(self) -> None:
        self.assertIsNone(critere(None, False, None))

    def test_regex_seule_et_options(self) -> None:
        self.assertEqual(critere("ERR", True, None), {"regex": "ERR", "ignore_case": True})
        self.assertEqual(critere("ERR", False, None), {"regex": "ERR"})  # toujours tout le texte de l'entrée

    def test_regex_et_match_en_et(self) -> None:
        self.assertEqual(
            critere("x", False, '{"field": "code", "gte": 500}'),
            {"all": [{"regex": "x"}, {"field": "code", "gte": 500}]},
        )

    def test_casse_sans_regex(self) -> None:
        with self.assertRaises(ErreurConfig) as e:
            critere(None, True, None, NOMS_FORMULAIRE)
        self.assertEqual(chemins(e.exception), ["ignore_case"])
        with self.assertRaises(ErreurConfig) as e:
            critere(None, True, None)
        self.assertEqual(chemins(e.exception), ["-i"])
        self.assertIn("--regex", e.exception.erreurs[0].message)

    def test_match_abime(self) -> None:
        for texte, message in (('{"field": ', "JSON mal formé"), ("[1]", "objet JSON attendu"), ("", "JSON mal formé")):
            with self.assertRaises(ErreurConfig) as e:
                critere(None, False, texte, NOMS_FORMULAIRE)
            self.assertEqual(chemins(e.exception), ["match"], texte)
            self.assertIn(message, e.exception.erreurs[0].message)


class TestDates(unittest.TestCase):
    def test_formes(self) -> None:
        self.assertEqual(lire_date("2026-10-28", "x"), lire_date("2026-10-28 00:00:00", "x"))
        self.assertEqual(lire_date("2026-10-28T00:00:00.5", "x") % 10**6, 500000)

    def test_invalides(self) -> None:
        for texte in ("", "2026-13-01", "2026-02-30", "28/10/2026", "2026-10-28 24:00"):
            with self.assertRaises(ErreurConfig, msg=texte):
                lire_date(texte, "from")

    def test_bornes(self) -> None:
        self.assertEqual(bornes_periode(None, None), (None, None))
        with self.assertRaises(ErreurConfig) as e:
            bornes_periode("2026-10-29", "2026-10-28", NOMS_FORMULAIRE)
        self.assertEqual(chemins(e.exception), ["from"])
        self.assertIn("to", e.exception.erreurs[0].message)
        with self.assertRaises(ErreurConfig) as e:
            bornes_periode("2026-10-28", "2026-10-28")
        self.assertEqual(chemins(e.exception), ["--from"])


class TestDemande(unittest.TestCase):
    def test_limite_plus_un_et_comptage(self) -> None:
        d = demande_recherche(regex="x", limite=5, compter=True)
        self.assertEqual(d.limite, 6)
        self.assertTrue(d.compter)
        self.assertIsNone(demande_recherche().limite)


class TestTraduireChemins(unittest.TestCase):
    def traduire(self, chemin: str, match: bool, regex: bool, noms: object = NOMS_FORMULAIRE) -> str:
        erreur = ErreurConfig("recherche", [ErreurValidation(chemin, "m")])
        return traduire_chemins(erreur, noms, match, regex).erreurs[0].chemin  # type: ignore[arg-type]

    def test_cas(self) -> None:
        self.assertEqual(self.traduire("rules[1]", False, False), "rules[1]")
        self.assertEqual(self.traduire("fields[0]", False, False, NOMS_CLI), "--fields[0]")
        self.assertEqual(self.traduire("match.regex", False, True), "regex")
        self.assertEqual(self.traduire("match.ignore_case", False, True), "ignore_case")
        self.assertEqual(self.traduire("match.field", True, False), "match.field")
        self.assertEqual(self.traduire("match.all[1].gte", True, True, NOMS_CLI), "--match.gte")
        self.assertEqual(self.traduire("match.all[0].regex", True, True, NOMS_CLI), "--regex")


class TestFormulaire(unittest.TestCase):
    BASE = {"profile": "p.json", "files": ["/logs/a.log", " ", "/logs/*.log"]}

    def test_minimal(self) -> None:
        f = formulaire_recherche(dict(self.BASE))
        self.assertEqual(f.profil, "p.json")
        self.assertEqual(f.fichiers, ("/logs/a.log", "/logs/*.log"))
        self.assertFalse(f.recursif)
        self.assertIsNone(f.demande.match)
        self.assertIsNone(f.limite)

    def test_complet(self) -> None:
        f = formulaire_recherche(
            dict(
                self.BASE,
                regex="ERR",
                ignore_case=True,
                match='{"field": "code", "gte": 500}',
                rules="a, b",
                fields=["level", ""],
                to="2026-10-28 12:00",
                limit=10,
                count=True,
                recursive=True,
            )
        )
        self.assertEqual(f.demande.regles, ("a", "b"))
        self.assertEqual(f.demande.champs, ("level",))
        self.assertEqual(f.demande.limite, 11)
        self.assertEqual(f.limite, 10)
        self.assertTrue(f.demande.compter and f.recursif and f.regex_donne and f.match_donne)
        self.assertEqual(f.demande.match["all"][0], {"regex": "ERR", "ignore_case": True})

    def test_vides_ignores(self) -> None:
        f = formulaire_recherche(dict(self.BASE, regex="", match="  ", **{"from": ""}))
        self.assertIsNone(f.demande.match)
        self.assertIsNone(f.demande.depuis)

    def test_erreurs_nommees(self) -> None:
        with self.assertRaises(ErreurConfig) as e:
            formulaire_recherche({"files": [], "limit": 0, "count": "oui", "rules": 3})
        self.assertEqual(e.exception.source, SOURCE_FORMULAIRE)
        self.assertEqual(sorted(chemins(e.exception)), ["count", "files", "limit", "profile", "rules"])

    def test_limite_booleenne_refusee(self) -> None:
        with self.assertRaises(ErreurConfig) as e:
            formulaire_recherche(dict(self.BASE, limit=True))
        self.assertEqual(chemins(e.exception), ["limit"])

    def test_erreur_du_critere(self) -> None:
        with self.assertRaises(ErreurConfig) as e:
            formulaire_recherche(dict(self.BASE, match="{", to="hier"))
        self.assertEqual(chemins(e.exception), ["match"])  # le critère s'arrête à la première erreur

    def test_pas_un_objet(self) -> None:
        for donnees in (None, [], "x"):
            with self.assertRaises(ErreurConfig):
                formulaire_recherche(donnees)


class TestFormulaireFichiers(unittest.TestCase):
    def test_valide(self) -> None:
        f = formulaire_fichiers({"profile": " p.json ", "files": "a.log, b.log", "from": "2026-10-28", "regex": "x"})
        self.assertEqual((f.profil, f.fichiers, f.recursif), ("p.json", ("a.log", "b.log"), False))
        self.assertEqual(f.depuis, lire_date("2026-10-28", "from"))
        self.assertIsNone(f.jusqua)

    def test_erreurs(self) -> None:
        with self.assertRaises(ErreurConfig) as e:
            formulaire_fichiers({"files": [], "recursive": "oui"})
        self.assertEqual(sorted(chemins(e.exception)), ["files", "profile", "recursive"])
        with self.assertRaises(ErreurConfig):
            formulaire_fichiers([])


if __name__ == "__main__":
    unittest.main()

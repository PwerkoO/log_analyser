"""Tests de analyseur_logs.en_clair (règles racontées en français)."""
import json
import os
import unittest

from analyseur_logs.config import OPERATEURS_FEUILLE
from analyseur_logs.en_clair import (LIBELLES_OPERATEURS, feuille_en_clair, noeud_en_clair, regle_en_clair)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def aplatir(p):
    return [p["texte"]] + [t for e in p["enfants"] for t in aplatir(e)]


class TestFeuilles(unittest.TestCase):
    def test_chaque_operateur(self) -> None:
        self.assertEqual(set(LIBELLES_OPERATEURS), set(OPERATEURS_FEUILLE))
        cas = {
            "regex": ({"field": "message", "regex": "time.?out"}, "« message » correspond à la regex « time.?out »"),
            "contains": ({"contains": "ERROR"}, "le texte contient « ERROR »"),
            "starts_with": ({"field": "_line", "starts_with": "REQ "}, "la première ligne commence par « REQ  »"),
            "ends_with": ({"field": "host", "ends_with": ".fr"}, "« host » finit par « .fr »"),
            "equals": ({"field": "code", "equals": 500}, "« code » vaut 500"),
            "in": ({"field": "level", "in": ["WARN", "ERROR"]}, "« level » vaut l'une de « WARN », « ERROR »"),
            "exists": ({"field": "req_id", "exists": True}, "« req_id » est présent"),
            "gt": ({"field": "cpu", "gt": 0.5}, "« cpu » > 0.5"),
            "gte": ({"field": "duree", "gte": "500ms"}, "« duree » ≥ « 500ms »"),
            "lt": ({"field": "_lineno", "lt": 10}, "le numéro de ligne < 10"),
            "lte": ({"field": "code", "lte": 399}, "« code » ≤ 399"),
        }
        self.assertEqual(set(cas), set(OPERATEURS_FEUILLE))
        for op, (noeud, attendu) in cas.items():
            self.assertEqual(feuille_en_clair(noeud), attendu, op)

    def test_absent_et_casse(self) -> None:
        self.assertEqual(feuille_en_clair({"field": "x", "exists": False}), "« x » est absent")
        self.assertEqual(feuille_en_clair({"field": "m", "contains": "Timeout", "ignore_case": True}),
                         "« m » contient « Timeout » (sans tenir compte de la casse)")

    def test_forme_inattendue_rendue_en_json(self) -> None:
        self.assertEqual(feuille_en_clair({"field": "x"}), '{"field": "x"}')
        self.assertEqual(feuille_en_clair({"gt": 1, "lt": 2}), '{"gt": 1, "lt": 2}')
        self.assertEqual(noeud_en_clair(None)["texte"], "null")
        self.assertEqual(noeud_en_clair({"all": "x"})["texte"], '{"all": "x"}')

    def test_unicode(self) -> None:
        self.assertEqual(feuille_en_clair({"contains": "échec ✗"}), "le texte contient « échec ✗ »")


class TestNoeuds(unittest.TestCase):
    def test_imbrication(self) -> None:
        p = noeud_en_clair({"all": [{"field": "level", "equals": "ERROR"},
                                    {"any": [{"contains": "a"}, {"contains": "b"}]},
                                    {"not": {"field": "m", "regex": "timeout", "ignore_case": True}},
                                    {"not": {"any": [{"contains": "c"}]}}]})
        self.assertEqual(p["texte"], "TOUTES ces conditions :")
        self.assertEqual([e["texte"] for e in p["enfants"]], [
            "« level » vaut « ERROR »", "AU MOINS UNE de ces conditions :",
            "PAS : « m » correspond à la regex « timeout » (sans tenir compte de la casse)", "PAS :"])
        self.assertEqual(aplatir(p["enfants"][3]), ["PAS :", "AU MOINS UNE de ces conditions :", "le texte contient « c »"])


class TestRegles(unittest.TestCase):
    def setUp(self) -> None:
        with open(os.path.join(RACINE, "profiles", "exemple.json"), encoding="utf-8") as f:
            self.regles = {r["name"]: r for r in json.load(f)["rules"]}

    def test_regle_d_entree_avec_extraction(self) -> None:
        p = regle_en_clair(self.regles["extraire-mesures"])
        textes = aplatir(p)
        self.assertEqual(textes[0], "Règle « extraire-mesures »")
        self.assertIn("et extrait :", textes)
        self.assertIn("« duree » (durée, en ms) lu dans « message » avec la regex « duree=(?P<v>\\S+?)ms\\b »", textes)
        self.assertIn("« cpu » (décimal, virgule décimale) lu dans « message » avec la regex « cpu=(?P<v>\\S+) »", textes)

    def test_regle_sans_action(self) -> None:
        textes = aplatir(regle_en_clair(self.regles["erreur-lente"]))
        self.assertEqual(textes[:3], ["Règle « erreur-lente »", "retient les entrées où :", "TOUTES ces conditions :"])
        self.assertNotIn("et extrait :", textes)

    def test_fenetre(self) -> None:
        p = regle_en_clair(self.regles["rafale-erreurs"])
        self.assertEqual(p["texte"], "Fenêtre « rafale-erreurs » : au moins 5 entrées en 1min par host")
        self.assertEqual(aplatir(p)[1:], ["entrées comptées :", "« level » vaut « ERROR »"])

    def test_sequences(self) -> None:
        self.assertEqual(regle_en_clair(self.regles["requete-sans-reponse"])["texte"],
                         "Séquence « requete-sans-reponse » : A sans B dans 30s, corrélés par req_id")
        p = regle_en_clair(self.regles["requete-repondue"])
        self.assertEqual(p["texte"], "Séquence « requete-repondue » : A suivi de B dans 30s, corrélés par req_id")
        self.assertEqual([e["texte"] for e in p["enfants"]], ["A :", "B :"])

    def test_regles_abimees(self) -> None:
        self.assertEqual(regle_en_clair([1])["texte"], "[1]")
        self.assertEqual(regle_en_clair({"kind": "bizarre"})["texte"], 'Règle sans nom de type inconnu "bizarre"')
        self.assertEqual(aplatir(regle_en_clair({"name": "x", "match": 3, "action": "tuer"}))[1:],
                         ["retient les entrées où :", "3", 'action "tuer"'])
        self.assertEqual(regle_en_clair({"name": "f", "kind": "window"})["texte"],
                         "Fenêtre « f » : au moins ? entrées en ?")


if __name__ == "__main__":
    unittest.main()

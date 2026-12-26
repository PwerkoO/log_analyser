"""Tests de la section `preanalyse` du profil (analyseur_logs.config)."""

import datetime
import json
import unittest
from typing import Any, Dict, List

from analyseur_logs.config import ErreurConfig, RegleEntree, RegleFenetre, RegleSequence, charger_profil_texte

START = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] "
    r"(?P<host>\S+) (?P<message>.*)$"
)


def base() -> Dict[str, Any]:
    return {
        "version": 1,
        "name": "test",
        "start_line": START,
        "fields": {"date": {"type": "date"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "levels": ["INFO", "ERROR"],
        "rules": [
            {"name": "erreurs", "match": {"field": "level", "equals": "ERROR"}},
            {
                "name": "rafale",
                "kind": "window",
                "match": {"field": "level", "equals": "ERROR"},
                "count": 3,
                "within": "1min",
                "group_by": ["host"],
            },
            {
                "name": "sans-reponse",
                "kind": "sequence",
                "mode": "missing",
                "first": {"field": "message", "starts_with": "REQ"},
                "then": {"field": "message", "starts_with": "RESP"},
                "correlate": [],
                "within": "30s",
            },
        ],
    }


def charger(pre: Any, profil: Any = None) -> Any:
    d = profil if profil is not None else base()
    if pre is not None:
        d["preanalyse"] = pre
    return charger_profil_texte(json.dumps(d), "p.json")


def erreurs(pre: Any, profil: Any = None) -> List[str]:
    try:
        charger(pre, profil)
    except ErreurConfig as e:
        return [(x.chemin + " : " + x.message) for x in e.erreurs]
    raise AssertionError("le profil aurait dû être refusé")


def controle(**kw: Any) -> Dict[str, Any]:
    c = {"name": "c", "kind": "forbidden", "rule": "erreurs"}
    c.update(kw)
    return c


class TestPreanalyseValide(unittest.TestCase):
    def test_absente(self) -> None:
        self.assertIsNone(charger(None).preanalyse)

    def test_controles_et_defauts(self) -> None:
        p = charger(
            {
                "checks": [
                    {"name": "a", "kind": "forbidden", "match": {"regex": "Exception"}, "description": "texte"},
                    {"name": "b", "kind": "forbidden", "rule": "rafale", "max": 2},
                    {"name": "c", "kind": "required", "rule": "sans-reponse", "min": 3},
                    {"name": "d", "kind": "required", "rule": "erreurs"},
                    {
                        "name": "e",
                        "kind": "required",
                        "match": {"field": "level", "equals": "INFO"},
                        "max_gap": "10min",
                    },
                ]
            }
        ).preanalyse
        self.assertEqual(p.max_details, 10)
        a, b, c, d, e = p.controles
        self.assertEqual((a.seuil, a.description, a.regle), (0, "texte", None))
        self.assertIsNotNone(a.match)
        self.assertIsInstance(b.regle, RegleFenetre)
        self.assertEqual(b.seuil, 2)
        self.assertIsInstance(c.regle, RegleSequence)
        self.assertEqual(c.seuil, 3)
        self.assertIsInstance(d.regle, RegleEntree)
        self.assertEqual(d.seuil, 1)
        self.assertEqual(e.max_gap, datetime.timedelta(minutes=10))
        self.assertEqual([x.index for x in p.controles], [0, 1, 2, 3, 4])

    def test_max_details(self) -> None:
        self.assertEqual(charger({"max_details": 3, "checks": [controle()]}).preanalyse.max_details, 3)

    def test_champ_extrait_visible(self) -> None:
        d = base()
        d["rules"].append(
            {
                "name": "x",
                "match": {"field": "message", "contains": "id="},
                "action": "extract",
                "fields": {"code": {"source": "message", "regex": "code=(?P<v>\\d+)", "type": "int"}},
            }
        )
        p = charger({"checks": [{"name": "c", "kind": "forbidden", "match": {"field": "code", "gte": 500}}]}, d)
        self.assertEqual(p.preanalyse.controles[0].match.champ, "code")


class TestPreanalyseErreurs(unittest.TestCase):
    def test_pas_un_objet(self) -> None:
        self.assertEqual(erreurs([]), ["preanalyse : objet attendu"])

    def test_cle_inconnue_avec_suggestion(self) -> None:
        (e, *_) = erreurs({"chek": [], "checks": [controle()]})
        self.assertIn("preanalyse.chek : clé inconnue", e)
        self.assertIn("checks", e)

    def test_checks_absent_ou_vide(self) -> None:
        self.assertIn("preanalyse.checks : obligatoire", erreurs({"max_details": 2})[0])
        self.assertEqual(erreurs({"checks": []}), ["preanalyse.checks : liste non vide attendue"])
        self.assertEqual(erreurs({"checks": {}}), ["preanalyse.checks : liste non vide attendue"])

    def test_max_details_invalide(self) -> None:
        for v in (0, "3", True, 1.5):
            self.assertTrue(
                any(
                    x.startswith("preanalyse.max_details") for x in erreurs({"max_details": v, "checks": [controle()]})
                ),
                v,
            )

    def test_controle_pas_un_objet(self) -> None:
        self.assertEqual(erreurs({"checks": [3]}), ["preanalyse.checks[0] : objet attendu"])

    def test_controle_vide(self) -> None:
        e = erreurs({"checks": [{}]})
        self.assertTrue(any(x.startswith("preanalyse.checks[0].name : obligatoire") for x in e))
        self.assertTrue(any(x.startswith("preanalyse.checks[0].kind : obligatoire") for x in e))
        self.assertTrue(any("indiquer « rule »" in x for x in e))

    def test_nom_vide_ou_double(self) -> None:
        self.assertIn("preanalyse.checks[0].name : texte non vide attendu", erreurs({"checks": [controle(name=" ")]}))
        e = erreurs({"checks": [controle(), controle()]})
        self.assertIn("preanalyse.checks[1].name : nom déjà pris par preanalyse.checks[0]", e)

    def test_kind_inconnu_avec_suggestion(self) -> None:
        e = erreurs({"checks": [controle(kind="forbiden")]})[0]
        self.assertIn("preanalyse.checks[0].kind : kind inconnu", e)
        self.assertIn("forbidden", e)

    def test_rule_et_match(self) -> None:
        e = erreurs({"checks": [controle(match={"regex": "a"})]})
        self.assertIn("preanalyse.checks[0] : « rule » et « match » s'excluent", e)

    def test_rule_inconnue_avec_suggestion(self) -> None:
        e = erreurs({"checks": [controle(rule="rafal")]})[0]
        self.assertIn("preanalyse.checks[0].rule : règle inconnue", e)
        self.assertIn("rafale", e)

    def test_chemin_du_matcher(self) -> None:
        e = erreurs({"checks": [{"name": "c", "kind": "forbidden", "match": {"all": [{"regex": "("}]}}]})
        self.assertTrue(e[0].startswith("preanalyse.checks[0].match.all[0].regex : regex invalide"), e)

    def test_champ_inconnu_dans_match(self) -> None:
        e = erreurs({"checks": [{"name": "c", "kind": "forbidden", "match": {"field": "nope", "equals": "x"}}]})
        self.assertIn("preanalyse.checks[0].match.field : champ inconnu « nope »", e[0])

    def test_min_max_selon_le_kind(self) -> None:
        self.assertIn(
            "preanalyse.checks[0].min : réservé aux contrôles « required »", erreurs({"checks": [controle(min=1)]})
        )
        self.assertIn(
            "preanalyse.checks[0].max : réservé aux contrôles « forbidden »",
            erreurs({"checks": [controle(kind="required", max=1)]}),
        )

    def test_bornes_des_seuils(self) -> None:
        self.assertEqual(charger({"checks": [controle(max=0)]}).preanalyse.controles[0].seuil, 0)
        self.assertTrue(erreurs({"checks": [controle(max=-1)]})[0].startswith("preanalyse.checks[0].max"))
        self.assertTrue(
            erreurs({"checks": [controle(kind="required", min=0)]})[0].startswith("preanalyse.checks[0].min")
        )
        self.assertTrue(erreurs({"checks": [controle(max=True)]})[0].startswith("preanalyse.checks[0].max"))

    def test_max_gap(self) -> None:
        self.assertIn(
            "preanalyse.checks[0].max_gap : réservé aux contrôles « required »",
            erreurs({"checks": [controle(max_gap="1min")]}),
        )
        e = erreurs({"checks": [controle(kind="required", rule="rafale", max_gap="1min")]})[0]
        self.assertTrue(e.startswith("preanalyse.checks[0].max_gap : ne s'applique pas"), e)
        e = erreurs({"checks": [controle(kind="required", max_gap="0s")]})[0]
        self.assertIn("strictement positive", e)
        e = erreurs({"checks": [controle(kind="required", max_gap="bientôt")]})[0]
        self.assertIn("durée mal formée", e)

    def test_max_gap_sans_horodatage(self) -> None:
        d = base()
        d["fields"] = {}
        d["date_format"] = None
        del d["date_format"]
        e = erreurs({"checks": [controle(kind="required", max_gap="1min")]}, d)
        self.assertTrue(any("exige un timestamp_field" in x for x in e), e)

    def test_json_abime(self) -> None:
        with self.assertRaises(ErreurConfig):
            charger_profil_texte('{"version": 1, "preanalyse": ', "p.json")


if __name__ == "__main__":
    unittest.main()

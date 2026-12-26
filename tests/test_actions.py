"""Tests de analyseur_logs.actions : exécution de `extract`, absence, invalides, bout en bout."""

import dataclasses
import datetime
import os
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

from analyseur_logs import actions, config
from analyseur_logs.actions import EXECUTEURS, compiler_action
from analyseur_logs.config import Profil, RegleEntree, charger_profil, valider_profil
from analyseur_logs.matchers import compiler_profil
from analyseur_logs.parser import Entree, Statistiques, lire_entrees, lire_fichier

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")

ABSENT = object()
START = r"^(?P<message>.*)$"


def profil_de(regles: List[Dict[str, Any]], start: str = START) -> Profil:
    """Profil dont les règles sont des règles `extract` (`regles` = leurs `fields`)."""
    return valider_profil(
        {
            "version": 1,
            "name": "t",
            "start_line": start,
            "rules": [
                {"name": "r%d" % i, "match": {"field": "_raw", "exists": True}, "action": "extract", "fields": f}
                for i, f in enumerate(regles)
            ],
        },
        "t",
    )


def executeur(champs: Dict[str, Any], invalides: Optional[Dict[str, int]] = None) -> Any:
    """Exécuteur de la première règle d'un profil à une règle."""
    p = profil_de([champs])
    return compiler_action(p.regles_entree[0], {} if invalides is None else invalides)


def entree(
    champs: Optional[Dict[str, Any]] = None,
    lignes: Optional[List[str]] = None,
    tronquee: bool = False,
    nb_lignes: Optional[int] = None,
) -> Entree:
    lignes = ["ligne"] if lignes is None else lignes
    return Entree(
        "t",
        1,
        lignes,
        len(lignes) if nb_lignes is None else nb_lignes,
        tronquee,
        dict(champs or {}),
        None,
        False,
        False,
    )


def extrait(champs: Dict[str, Any], e: Entree) -> Dict[str, int]:
    """Exécute la règle sur `e` ; rend les invalides."""
    inv = {}  # type: Dict[str, int]
    executeur(champs, inv)(e)
    return inv


def champ(source: str, regex: str, type_: str = "str", **extra: Any) -> Dict[str, Any]:
    d = {"source": source, "regex": regex, "type": type_}
    d.update(extra)
    return d


class TestRegistre(unittest.TestCase):
    def test_parite_executeurs_et_actions(self) -> None:
        self.assertEqual(set(EXECUTEURS), set(config.ACTIONS))

    def test_pas_d_action_donne_none(self) -> None:
        p = valider_profil(
            {
                "version": 1,
                "name": "t",
                "start_line": START,
                "rules": [{"name": "r", "match": {"field": "_raw", "exists": True}}],
            },
            "t",
        )
        self.assertIsNone(p.regles_entree[0].action)
        self.assertIsNone(compiler_action(p.regles_entree[0], {}))

    def test_action_sans_executeur(self) -> None:
        regle = dataclasses.replace(profil_de([{"a": champ("message", "(.+)")}]).regles_entree[0], action="inconnue")
        with self.assertRaises(ValueError) as ctx:
            compiler_action(regle, {})
        self.assertIn("inconnue", str(ctx.exception))

    def test_action_retiree_du_registre(self) -> None:
        regle = profil_de([{"a": champ("message", "(.+)")}]).regles_entree[0]
        with mock.patch.dict(EXECUTEURS, clear=True):
            with self.assertRaises(ValueError):
                compiler_action(regle, {})

    def test_extract_rend_un_executeur(self) -> None:
        self.assertTrue(callable(executeur({"a": champ("message", "(.+)")})))


class TestGroupes(unittest.TestCase):
    def test_groupe_nomme_v(self) -> None:
        e = entree({"message": "x=12 y=3"})
        extrait({"a": champ("message", r"x=(?P<v>\d+)")}, e)
        self.assertEqual(e.champs["a"], "12")

    def test_groupe_unique(self) -> None:
        e = entree({"message": "x=12"})
        extrait({"a": champ("message", r"x=(\d+)")}, e)
        self.assertEqual(e.champs["a"], "12")

    def test_search_et_non_match(self) -> None:
        e = entree({"message": "zzz x=7 zzz"})
        extrait({"a": champ("message", r"x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "7")

    def test_premiere_occurrence(self) -> None:
        e = entree({"message": "x=1 x=2"})
        extrait({"a": champ("message", r"x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "1")

    def test_groupe_v_prioritaire_sur_autres_groupes(self) -> None:
        e = entree({"message": "k=5"})
        extrait({"a": champ("message", r"(?P<cle>k)=(?P<v>\d)")}, e)
        self.assertEqual(e.champs["a"], "5")


class TestTypes(unittest.TestCase):
    def valeur(self, definition: Dict[str, Any], texte: str) -> Any:
        e = entree({"message": "v=" + texte})
        inv = extrait({"a": definition}, e)
        return e.champs.get("a", ABSENT), inv

    def test_str_garde_le_texte_tel_quel(self) -> None:
        d = champ("message", r"v=(.*)")
        self.assertEqual(self.valeur(d, " a b ")[0], " a b ")
        self.assertEqual(self.valeur(d, ""), ("", {}))

    def test_int(self) -> None:
        d = champ("message", r"v=(\S*)", "int")
        self.assertEqual(self.valeur(d, "42"), (42, {}))
        self.assertEqual(self.valeur(d, "-1"), (-1, {}))
        self.assertEqual(self.valeur(d, "99999999999999999999"), (99999999999999999999, {}))

    def test_int_invalide(self) -> None:
        d = champ("message", r"v=(\S*)", "int")
        self.assertEqual(self.valeur(d, "abc"), (None, {"a": 1}))
        self.assertEqual(self.valeur(d, "1.5"), (None, {"a": 1}))
        self.assertEqual(self.valeur(d, ""), (None, {"a": 1}))

    def test_float_point(self) -> None:
        d = champ("message", r"v=(\S+)", "float")
        self.assertEqual(self.valeur(d, "1.5"), (1.5, {}))
        self.assertEqual(self.valeur(d, "0,5"), (None, {"a": 1}))

    def test_float_virgule(self) -> None:
        d = champ("message", r"v=(\S+)", "float", decimal=",")
        self.assertEqual(self.valeur(d, "0,5"), (0.5, {}))
        self.assertEqual(self.valeur(d, "1.5"), (None, {"a": 1}))
        self.assertEqual(self.valeur(d, "abc"), (None, {"a": 1}))

    def test_duree_ms(self) -> None:
        d = champ("message", r"v=(\S+)", "duration", unit="ms")
        valeur, inv = self.valeur(d, "1.5")
        self.assertAlmostEqual(valeur, 0.0015)
        self.assertEqual(inv, {})
        self.assertEqual(self.valeur(d, "12x4"), (None, {"a": 1}))

    def test_date_avec_format(self) -> None:
        d = champ("message", r"v=(\S+)", "date", format="%Y-%m-%d")
        self.assertEqual(self.valeur(d, "2026-10-28"), (datetime.datetime(2026, 10, 28), {}))
        self.assertEqual(self.valeur(d, "2026-13-45"), (None, {"a": 1}))
        self.assertEqual(self.valeur(d, "hier"), (None, {"a": 1}))


class TestAbsence(unittest.TestCase):
    def test_pas_de_correspondance_champ_absent(self) -> None:
        e = entree({"message": "rien"})
        inv = extrait({"a": champ("message", r"x=(\d+)", "int")}, e)
        self.assertNotIn("a", e.champs)
        self.assertEqual(inv, {})

    def test_groupe_optionnel_non_capture(self) -> None:
        e = entree({"message": "x="})
        inv = extrait({"a": champ("message", r"x=(?P<v>\d+)?", "int")}, e)
        self.assertNotIn("a", e.champs)
        self.assertEqual(inv, {})

    def test_groupe_optionnel_non_capture_garde_ancienne_valeur(self) -> None:
        e = entree({"message": "x=", "a": 5})
        extrait({"a": champ("message", r"x=(?P<v>\d+)?", "int")}, e)
        self.assertEqual(e.champs["a"], 5)

    def test_source_absente(self) -> None:
        p = valider_profil(
            {
                "version": 1,
                "name": "t",
                "start_line": r"^(?P<message>.*?)(?P<autre>)$",
                "rules": [
                    {
                        "name": "r",
                        "match": {"field": "_raw", "exists": True},
                        "action": "extract",
                        "fields": {"a": champ("autre", r"(.*)")},
                    }
                ],
            },
            "t",
        )
        e = entree({"message": "x=1"})  # pas de clé « autre »
        compiler_action(p.regles_entree[0], {})(e)
        self.assertNotIn("a", e.champs)

    def test_source_none(self) -> None:
        p = valider_profil(
            {
                "version": 1,
                "name": "t",
                "start_line": r"^(?P<message>.*?)(?P<autre>)$",
                "rules": [
                    {
                        "name": "r",
                        "match": {"field": "_raw", "exists": True},
                        "action": "extract",
                        "fields": {"a": champ("autre", r"(.*)")},
                    }
                ],
            },
            "t",
        )
        e = entree({"autre": None})
        inv = {}  # type: Dict[str, int]
        compiler_action(p.regles_entree[0], inv)(e)
        self.assertNotIn("a", e.champs)
        self.assertEqual(inv, {})

    def test_entree_jamais_rejetee(self) -> None:
        e = entree({"message": "x=zz"})
        extrait({"a": champ("message", r"x=(.*)", "int")}, e)
        self.assertEqual(e.champs, {"message": "x=zz", "a": None})


class TestSources(unittest.TestCase):
    def test_raw_une_ligne_ne_construit_pas_raw(self) -> None:
        e = entree(lignes=["a x=1"])
        extrait({"a": champ("_raw", r"x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "1")
        self.assertNotIn("raw", e.__dict__)

    def test_raw_multilignes_texte_joint(self) -> None:
        e = entree(lignes=["debut", "suite x=9"])
        extrait({"a": champ("_raw", r"debut\nsuite x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "9")

    def test_raw_tronquee_lignes_gardees_seulement(self) -> None:
        e = entree(lignes=["debut", "x=1"], tronquee=True, nb_lignes=50)
        extrait({"a": champ("_raw", r"x=(\d)"), "b": champ("_raw", r"y=(\d)")}, e)
        self.assertEqual(e.champs["a"], "1")
        self.assertNotIn("b", e.champs)

    def test_line_premiere_ligne(self) -> None:
        e = entree(lignes=["a x=1", "b x=2"])
        extrait({"a": champ("_line", r"x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "1")
        self.assertNotIn("raw", e.__dict__)

    def test_champ_ordinaire(self) -> None:
        e = entree({"message": "x=3"}, lignes=["x=0"])
        extrait({"a": champ("message", r"x=(\d)")}, e)
        self.assertEqual(e.champs["a"], "3")

    def test_champ_ordinaire_ne_lit_pas_raw(self) -> None:
        e = entree({"message": "rien"}, lignes=["debut", "x=0"])
        extrait({"a": champ("message", r"x=(\d)")}, e)
        self.assertNotIn("a", e.champs)


class TestPlusieursChamps(unittest.TestCase):
    def test_un_seul_champ_executeur_direct(self) -> None:
        p = profil_de([{"a": champ("message", r"x=(\d)")}])
        regle = p.regles_entree[0]
        self.assertEqual(len(regle.extraits), 1)
        e = entree({"message": "x=1"})
        compiler_action(regle, {})(e)
        self.assertEqual(e.champs["a"], "1")

    def test_plusieurs_champs(self) -> None:
        e = entree({"message": "x=1 y=2.5 z=abc"})
        inv = extrait(
            {
                "x": champ("message", r"x=(\d)", "int"),
                "y": champ("message", r"y=(\S+)", "float"),
                "z": champ("message", r"z=(\S+)", "int"),
                "w": champ("message", r"w=(\S+)"),
            },
            e,
        )
        self.assertEqual(e.champs, {"message": "x=1 y=2.5 z=abc", "x": 1, "y": 2.5, "z": None})
        self.assertEqual(inv, {"z": 1})

    def test_invalide_compte_chaque_occurrence(self) -> None:
        inv = {}  # type: Dict[str, int]
        f = executeur({"a": champ("message", r"x=(\S+)", "int")}, inv)
        for _ in range(3):
            f(entree({"message": "x=bad"}))
        f(entree({"message": "x=1"}))
        f(entree({"message": "rien"}))
        self.assertEqual(inv, {"a": 3})

    def test_deux_regles_meme_nom(self) -> None:
        p = profil_de([{"a": champ("message", r"x=(\S+)", "int")}, {"a": champ("message", r"y=(\S+)", "int")}])
        inv = {}  # type: Dict[str, int]
        f1, f2 = [compiler_action(r, inv) for r in p.regles_entree]
        # une correspondance écrase
        e = entree({"message": "x=1 y=2"})
        f1(e)
        f2(e)
        self.assertEqual(e.champs["a"], 2)
        # y compris par None
        e = entree({"message": "x=1 y=bad"})
        f1(e)
        f2(e)
        self.assertIsNone(e.champs["a"])
        # absence de correspondance : l'ancienne valeur reste
        e = entree({"message": "x=1"})
        f1(e)
        f2(e)
        self.assertEqual(e.champs["a"], 1)
        self.assertEqual(inv, {"a": 1})

    def test_ordre_regle_suivante_voit_le_champ_extrait(self) -> None:
        p = profil_de([{"brut": champ("message", r"x=(\S+)")}, {"n": champ("brut", r"(\d+)", "int")}])
        f1, f2 = [compiler_action(r, {}) for r in p.regles_entree]
        e = entree({"message": "x=42"})
        f1(e)
        f2(e)
        self.assertEqual(e.champs["n"], 42)
        # dans l'ordre inverse, la source n'existe pas encore
        e = entree({"message": "x=42"})
        f2(e)
        f1(e)
        self.assertNotIn("n", e.champs)


class TestInvalidesPartages(unittest.TestCase):
    def test_meme_dict_que_statistiques(self) -> None:
        p = profil_de([{"n": champ("message", r"n=(\S+)", "int")}], start=r"^(?P<message>.*)$")
        stats = Statistiques("t")
        stats.invalides["debut"] = 4  # compteur d'un groupe de start_line
        f = compiler_action(p.regles_entree[0], stats.invalides)
        for e in lire_entrees(p, ["n=x", "n=1", "n=y"], stats):
            f(e)
        self.assertEqual(stats.invalides, {"debut": 4, "n": 2})

    def test_ne_touche_pas_aux_champs_de_start_line(self) -> None:
        p = profil_de([{"n": champ("message", r"n=(\S+)", "int")}])
        stats = Statistiques("t")
        f = compiler_action(p.regles_entree[0], stats.invalides)
        (e,) = list(lire_entrees(p, ["n=5"], stats))
        avant = dict(e.champs)
        f(e)
        self.assertEqual(e.champs["message"], avant["message"])
        self.assertEqual(set(e.champs) - set(avant), {"n"})


class TestFichiers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profil = charger_profil(EXEMPLE)
        cls.preds = compiler_profil(cls.profil)

    def lire(self, nom: str) -> Any:
        stats = Statistiques(nom)
        execs = [compiler_action(r, stats.invalides) for r in self.profil.regles_entree]
        entrees = []  # type: List[Entree]
        for e in lire_fichier(os.path.join(FIXTURES, nom), self.profil, stats):
            for regle, pred, ex in zip(self.profil.regles_entree, self.preds.entree, execs):
                if ex is not None and pred(e):
                    ex(e)
            entrees.append(e)
        return entrees, stats

    def test_valeurs_invalides_compteurs(self) -> None:
        _, stats = self.lire("valeurs_invalides.log")
        self.assertEqual(stats.invalides, {"code": 1, "duree": 2, "cpu": 2})

    def test_valeurs_invalides_par_ligne(self) -> None:
        entrees, _ = self.lire("valeurs_invalides.log")
        self.assertEqual(len(entrees), 11)
        par_ligne = {e.lineno: e.champs for e in entrees}
        self.assertEqual(par_ligne[1]["code"], 200)
        self.assertAlmostEqual(par_ligne[1]["duree"], 0.12)
        self.assertEqual(par_ligne[1]["cpu"], 0.5)
        self.assertIsNone(par_ligne[2]["code"])  # code=abc
        self.assertEqual(par_ligne[3]["code"], -1)
        self.assertNotIn("code", par_ligne[4])  # code= : pas de correspondance
        self.assertIsNone(par_ligne[5]["duree"])  # 12x4ms
        self.assertNotIn("duree", par_ligne[6])  # duree=750 sans ms
        self.assertIsNone(par_ligne[7]["cpu"])  # cpu=1.5 avec décimale ","
        self.assertIsNone(par_ligne[8]["cpu"])  # cpu=abc
        self.assertIsNone(par_ligne[9]["duree"])  # duree=abcms
        self.assertEqual(par_ligne[10]["code"], 99999999999999999999)
        self.assertAlmostEqual(par_ligne[11]["duree"], 0.0015)

    def test_entree_geante_tronquee_extrait_la_duree(self) -> None:
        entrees, _ = self.lire("entree_geante.log")
        tronquees = [e for e in entrees if e.tronquee]
        self.assertEqual(len(tronquees), 3)  # dont l'entrée dont la ligne dépasse max_line_length
        avec_duree = [e for e in entrees if "duree" in e.champs]
        self.assertEqual(len(avec_duree), 1)
        self.assertTrue(avec_duree[0].tronquee)
        self.assertAlmostEqual(avec_duree[0].champs["duree"], 0.8)

    def test_fichier_vide(self) -> None:
        entrees, stats = self.lire("vide.log")
        self.assertEqual(entrees, [])
        self.assertEqual(stats.invalides, {})

    def test_req_id_absent_quand_pas_d_id(self) -> None:
        entrees, stats = self.lire("sequence.log")
        ids = [e.champs["req_id"] for e in entrees if "req_id" in e.champs]
        self.assertEqual(len(ids), 12)  # 13 sélectionnées, dont « REQ sans identifiant »
        self.assertEqual(stats.invalides, {})


if __name__ == "__main__":
    unittest.main()

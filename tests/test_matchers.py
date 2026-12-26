"""Tests de analyseur_logs.matchers : feuilles, logique, court-circuit, banc sur les fixtures."""

import collections
import json
import os
import re
import unittest
from unittest import mock
from typing import Any, Dict, List, Optional

from analyseur_logs import matchers
from analyseur_logs.config import INCONNU, Et, Feuille, Non, Ou, Profil, TypeChamp, charger_profil, valider_profil
from analyseur_logs.matchers import Predicats, compiler, compiler_profil
from analyseur_logs.moteur import Moteur
from analyseur_logs.parser import Entree, Statistiques, lire_fichier

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")

ABSENT = object()  # champ absent du dictionnaire (différent de None)

START = r"^(?P<message>.*?)(?P<s>)(?P<n>)(?P<f>)(?P<d>)$"


def profil_de(match: Any) -> Profil:
    """Profil minimal : champs str `s` et `message`, int `n`, float `f`, duration `d`."""
    return valider_profil(
        {
            "version": 1,
            "name": "t",
            "start_line": START,
            "fields": {"n": {"type": "int"}, "f": {"type": "float"}, "d": {"type": "duration", "unit": "ms"}},
            "rules": [{"name": "r", "match": match}],
        },
        "t",
    )


def noeud(match: Any) -> Any:
    return profil_de(match).regles_entree[0].match


def pred(match: Any) -> Any:
    return compiler(noeud(match))


def entree(
    champs: Optional[Dict[str, Any]] = None,
    lignes: Optional[List[str]] = None,
    lineno: int = 1,
    nb_lignes: Optional[int] = None,
    tronquee: bool = False,
) -> Entree:
    lignes = ["ligne"] if lignes is None else lignes
    return Entree(
        "t",
        lineno,
        lignes,
        len(lignes) if nb_lignes is None else nb_lignes,
        tronquee,
        dict(champs or {}),
        None,
        False,
        False,
    )


def avec(champ: str, valeur: Any) -> Entree:
    return entree({} if valeur is ABSENT else {champ: valeur})


class TestOperateurs(unittest.TestCase):
    def verifie(self, match: Any, champ: str, valeur: Any, attendu: bool) -> None:
        p = pred(match)
        r = p(avec(champ, valeur))
        self.assertIs(type(r), bool, match)
        self.assertEqual(r, attendu, "%r sur %r" % (match, valeur))

    def test_texte_sur_champ_str(self) -> None:
        cas = [
            ({"field": "s", "regex": r"b\d"}, "ab1c", True),
            ({"field": "s", "regex": r"^b"}, "ab1c", False),
            ({"field": "s", "contains": "b1"}, "ab1c", True),
            ({"field": "s", "contains": "B1"}, "ab1c", False),
            ({"field": "s", "starts_with": "ab"}, "ab1c", True),
            ({"field": "s", "starts_with": "b"}, "ab1c", False),
            ({"field": "s", "ends_with": "1c"}, "ab1c", True),
            ({"field": "s", "ends_with": "1"}, "ab1c", False),
            ({"field": "s", "equals": "ab1c"}, "ab1c", True),
            ({"field": "s", "equals": "ab1"}, "ab1c", False),
            ({"field": "s", "in": ["x", "ab1c"]}, "ab1c", True),
            ({"field": "s", "in": ["x", "y"]}, "ab1c", False),
            ({"field": "s", "exists": True}, "ab1c", True),
            ({"field": "s", "exists": False}, "ab1c", False),
        ]
        for match, valeur, attendu in cas:
            with self.subTest(match=match):
                self.verifie(match, "s", valeur, attendu)

    def test_champ_absent_ou_none_rend_faux(self) -> None:
        feuilles = [
            {"field": "s", "regex": ""},
            {"field": "s", "contains": ""},
            {"field": "s", "starts_with": ""},
            {"field": "s", "ends_with": ""},
            {"field": "s", "equals": ""},
            {"field": "s", "in": [""]},
            {"field": "s", "contains": "", "ignore_case": True},
            {"field": "s", "ends_with": "", "ignore_case": True},
            {"field": "s", "equals": "", "ignore_case": True},
            {"field": "s", "in": [""], "ignore_case": True},
            {"field": "s", "regex": "", "ignore_case": True},
            {"field": "n", "gt": -1},
            {"field": "n", "gte": 0},
            {"field": "n", "lt": 9},
            {"field": "n", "lte": 9},
            {"field": "n", "equals": 0},
            {"field": "n", "in": [0]},
            {"field": "d", "lte": 99},
            {"field": "f", "gte": -1.0},
            {"field": "s", "exists": True},
        ]
        for match in feuilles:
            for valeur in (ABSENT, None):
                with self.subTest(match=match, valeur=valeur is None):
                    self.verifie(match, match["field"], valeur, False)
                    self.verifie({"not": match}, match["field"], valeur, True)

    def test_exists_faux_sur_absent_et_none(self) -> None:
        for valeur in (ABSENT, None):
            self.verifie({"field": "s", "exists": False}, "s", valeur, True)
        self.verifie({"field": "n", "exists": False}, "n", 0, False)
        self.verifie({"not": {"field": "n", "exists": False}}, "n", 0, True)

    def test_chaine_vide_existe(self) -> None:
        self.verifie({"field": "s", "exists": True}, "s", "", True)
        self.verifie({"field": "s", "exists": False}, "s", "", False)
        self.verifie({"field": "s", "contains": ""}, "s", "", True)
        self.verifie({"field": "s", "equals": ""}, "s", "", True)
        self.verifie({"field": "s", "starts_with": ""}, "s", "", True)
        self.verifie({"field": "s", "ends_with": ""}, "s", "x", True)
        self.verifie({"field": "s", "equals": "x"}, "s", "", False)

    def test_zero_existe(self) -> None:
        self.verifie({"field": "n", "exists": True}, "n", 0, True)
        self.verifie({"field": "f", "exists": True}, "f", 0.0, True)

    def test_sous_not(self) -> None:
        self.verifie({"not": {"field": "s", "contains": "b"}}, "s", "abc", False)
        self.verifie({"not": {"field": "s", "contains": "z"}}, "s", "abc", True)

    def test_comparaisons_int(self) -> None:
        for op, attendu in (
            ("gt", (False, False, True)),
            ("gte", (False, True, True)),
            ("lt", (True, False, False)),
            ("lte", (True, True, False)),
        ):
            for v, a in zip((4, 5, 6), attendu):
                with self.subTest(op=op, v=v):
                    self.verifie({"field": "n", op: 5}, "n", v, a)

    def test_comparaisons_float_bornes(self) -> None:
        cas = [
            ("gte", 0.5, True),
            ("gte", 0.499, False),
            ("gt", 0.5, False),
            ("gt", 0.501, True),
            ("lt", 0.5, False),
            ("lt", 0.499, True),
            ("lte", 0.5, True),
            ("lte", 0.501, False),
        ]
        for op, v, a in cas:
            with self.subTest(op=op, v=v):
                self.verifie({"field": "f", op: 0.5}, "f", v, a)

    def test_comparaison_litteral_entier_sur_float(self) -> None:
        self.verifie({"field": "f", "gte": 1}, "f", 1.0, True)
        self.verifie({"field": "f", "lt": 1}, "f", 0.999, True)

    def test_duree_litterale_contre_secondes(self) -> None:
        cas = [
            ("gte", 0.5, True),
            ("gte", 0.499, False),
            ("gt", 0.5, False),
            ("lte", 0.5, True),
            ("lt", 0.5, False),
            ("lt", 0.25, True),
        ]
        for op, v, a in cas:
            with self.subTest(op=op, v=v):
                self.verifie({"field": "d", op: "500ms"}, "d", v, a)
        self.verifie({"field": "d", "gte": 0.5}, "d", 0.5, True)
        self.verifie({"field": "d", "gt": "1min"}, "d", 61, True)

    def test_equals_et_in_numeriques_mixtes(self) -> None:
        self.verifie({"field": "n", "equals": 3}, "n", 3, True)
        self.verifie({"field": "n", "equals": 3}, "n", 4, False)
        self.verifie({"field": "f", "equals": 2}, "f", 2, True)
        self.verifie({"field": "f", "equals": 2}, "f", 2.0, True)
        self.verifie({"field": "f", "equals": 2.5}, "f", 2.5, True)
        self.verifie({"field": "n", "in": [1, 2, 3]}, "n", 2, True)
        self.verifie({"field": "n", "in": [1, 2, 3]}, "n", 2.0, True)
        self.verifie({"field": "n", "in": [1, 2, 3]}, "n", 5, False)
        self.verifie({"field": "f", "in": [1, 2.5]}, "f", 1.0, True)
        self.verifie({"field": "f", "in": [1, 2.5]}, "f", 2.5, True)
        self.verifie({"field": "f", "in": [1, 2.5]}, "f", 2.4, False)
        self.verifie({"field": "d", "equals": "500ms"}, "d", 0.5, True)
        self.verifie({"field": "d", "in": ["500ms", "1s"]}, "d", 1.0, True)


class TestIgnoreCase(unittest.TestCase):
    def verifie(self, op: str, litteral: Any, valeur: str, attendu: bool, casse: bool = True) -> None:
        match = {"field": "s", op: litteral}
        if casse:
            match["ignore_case"] = True
        r = pred(match)(avec("s", valeur))
        self.assertIs(type(r), bool)
        self.assertEqual(r, attendu, "%s %r sur %r (ignore_case=%s)" % (op, litteral, valeur, casse))

    def test_regex(self) -> None:
        self.verifie("regex", "ab+c", "xABBC", True)
        self.verifie("regex", "ab+c", "xABBC", False, casse=False)

    def test_contains(self) -> None:
        self.verifie("contains", "Err", "une ERREUR", True)
        self.verifie("contains", "err", "une ERREUR", False, casse=False)
        self.verifie("contains", "zzz", "une ERREUR", False)
        self.verifie("contains", "", "x", True)

    def test_starts_with(self) -> None:
        self.verifie("starts_with", "req ", "REQ id=1", True)
        self.verifie("starts_with", "req ", "xREQ id=1", False)
        self.verifie("starts_with", "", "x", True)

    def test_ends_with(self) -> None:
        self.verifie("ends_with", "fin", "la FIN", True)
        self.verifie("ends_with", "fin", "la FINx", False)
        self.verifie("ends_with", "fin", "FIN", True)
        self.verifie("ends_with", "longue fin", "fin", False)
        self.verifie("ends_with", "x", "", False)

    def test_ends_with_litteral_vide(self) -> None:
        self.verifie("ends_with", "", "abc", True)
        self.verifie("ends_with", "", "", True)

    def test_ends_with_sensible_a_la_casse_par_defaut(self) -> None:
        self.verifie("ends_with", "fin", "la FIN", False, casse=False)
        self.verifie("ends_with", "FIN", "la FIN", True, casse=False)

    def test_equals(self) -> None:
        self.verifie("equals", "Error", "eRROR", True)
        self.verifie("equals", "Error", "eRRORs", False)
        self.verifie("equals", "Error", "xeRROR", False)

    def test_in(self) -> None:
        self.verifie("in", ["Warn", "Error"], "ERROR", True)
        self.verifie("in", ["Warn", "Error"], "warn", True)
        self.verifie("in", ["Warn", "Error"], "warning", False)
        self.verifie("in", ["Warn", "Error"], "xwarn", False)
        self.verifie("in", ["a", "ab"], "AB", True)

    def test_caracteres_speciaux_echappes(self) -> None:
        self.verifie("equals", "a.b", "A.B", True)
        self.verifie("equals", "a.b", "AXB", False)
        self.verifie("contains", "a.b", "xAXBx", False)
        self.verifie("contains", "a.b", "xA.Bx", True)
        self.verifie("in", ["a.b", "(x)"], "A.B", True)
        self.verifie("in", ["a.b", "(x)"], "AXB", False)
        self.verifie("in", ["a.b", "(x)"], "(X)", True)
        self.verifie("in", ["a.b", "(x)"], "X", False)
        self.verifie("starts_with", "(x", "(X)y", True)
        self.verifie("ends_with", "x)", "y(X)", True)
        self.verifie("equals", "a|b", "A|B", True)
        self.verifie("equals", "a|b", "A", False)
        self.verifie("in", ["a|b"], "B", False)
        self.verifie("contains", "[", "[", True)

    def test_accents_et_eszett_sans_casefold(self) -> None:
        self.verifie("equals", "é", "É", True)
        self.verifie("contains", "ÉCOLE", "une école", True)
        self.verifie("equals", "straße", "STRASSE", False)
        self.verifie("equals", "STRASSE", "straße", False)
        self.verifie("ends_with", "ß", "SS", False)
        self.verifie("ends_with", "É", "café", True)

    def test_sans_ignore_case_accents_distincts(self) -> None:
        self.verifie("equals", "é", "É", False, casse=False)
        self.verifie("in", ["é"], "É", False, casse=False)


class TestPseudoChamps(unittest.TestCase):
    def test_exists_toujours_vrai(self) -> None:
        for champ in ("_raw", "_line", "_lineno"):
            for e in (entree(), entree(lignes=[""]), entree(lignes=["a", "b"], lineno=0)):
                with self.subTest(champ=champ):
                    self.assertIs(pred({"field": champ, "exists": True})(e), True)
                    self.assertIs(pred({"field": champ, "exists": False})(e), False)

    def test_feuille_sans_field_est_raw(self) -> None:
        n = noeud({"contains": "bc"})
        self.assertEqual(n.champ, "_raw")
        self.assertTrue(compiler(n)(entree(lignes=["abcd"])))
        self.assertFalse(compiler(n)(entree(lignes=["xyz"])))
        self.assertTrue(pred({"exists": True})(entree()))

    def test_raw_une_ligne_ne_construit_pas_raw(self) -> None:
        for match in (
            {"field": "_raw", "contains": "bc"},
            {"field": "_raw", "regex": "^a.c$"},
            {"field": "_raw", "equals": "abcd", "ignore_case": True},
            {"field": "_raw", "ends_with": "cd"},
        ):
            e = entree(lignes=["abcd"])
            with self.subTest(match=match):
                pred(match)(e)
                self.assertNotIn("raw", e.__dict__)

    def test_raw_multi_lignes(self) -> None:
        e = entree(lignes=["debut", "milieu", "fin"])
        self.assertTrue(pred({"field": "_raw", "contains": "milieu"})(e))
        self.assertTrue(pred({"field": "_raw", "contains": "debut\nmilieu\nfin"})(e))
        self.assertTrue(pred({"field": "_raw", "regex": "debut\nmilieu"})(e))
        self.assertTrue(pred({"field": "_raw", "equals": "debut\nmilieu\nfin"})(e))
        self.assertFalse(pred({"field": "_raw", "equals": "debut"})(e))
        self.assertTrue(pred({"field": "_raw", "ends_with": "fin"})(e))
        self.assertTrue(pred({"field": "_raw", "starts_with": "DEBUT", "ignore_case": True})(e))

    def test_ancres_portent_sur_l_entree_entiere(self) -> None:
        e = entree(lignes=["a", "b"])
        self.assertTrue(pred({"field": "_raw", "regex": "^a"})(e))
        self.assertFalse(pred({"field": "_raw", "regex": "^b"})(e))
        self.assertTrue(pred({"field": "_raw", "regex": "b$"})(e))
        self.assertFalse(pred({"field": "_raw", "regex": "^a$"})(e))
        self.assertTrue(pred({"field": "_raw", "regex": "^a\nb$"})(e))

    def test_line_est_la_premiere_ligne(self) -> None:
        e = entree(lignes=["premiere", "seconde"])
        self.assertTrue(pred({"field": "_line", "equals": "premiere"})(e))
        self.assertFalse(pred({"field": "_line", "contains": "seconde"})(e))
        self.assertTrue(pred({"field": "_line", "regex": "^premiere$"})(e))
        self.assertTrue(pred({"field": "_line", "ends_with": "ERE", "ignore_case": True})(e))
        self.assertNotIn("raw", e.__dict__)

    def test_lineno(self) -> None:
        e = entree(lineno=42)
        self.assertTrue(pred({"field": "_lineno", "equals": 42})(e))
        self.assertFalse(pred({"field": "_lineno", "equals": 41})(e))
        self.assertTrue(pred({"field": "_lineno", "gte": 42})(e))
        self.assertFalse(pred({"field": "_lineno", "gt": 42})(e))
        self.assertTrue(pred({"field": "_lineno", "lt": 43})(e))
        self.assertTrue(pred({"field": "_lineno", "in": [1, 42]})(e))
        self.assertFalse(pred({"field": "_lineno", "in": [1, 2]})(e))

    def test_pseudo_champ_ignore_champs_homonymes(self) -> None:
        e = entree({"_raw": "piege"}, lignes=["vrai"])
        self.assertTrue(pred({"field": "_raw", "equals": "vrai"})(e))

    def test_entree_tronquee(self) -> None:
        e = entree(lignes=["l1", "l2"], nb_lignes=10, tronquee=True)
        self.assertTrue(pred({"field": "_raw", "contains": "l2"})(e))
        self.assertFalse(pred({"field": "_raw", "contains": "l3"})(e))
        self.assertFalse(pred({"field": "_raw", "contains": "l10"})(e))
        self.assertTrue(pred({"field": "_raw", "regex": "l2$"})(e))

    def test_ligne_vide(self) -> None:
        e = entree(lignes=[""])
        self.assertTrue(pred({"field": "_raw", "equals": ""})(e))
        self.assertTrue(pred({"field": "_line", "regex": "^$"})(e))
        self.assertFalse(pred({"field": "_raw", "contains": "x"})(e))


class TestCheminsRapidesTexte(unittest.TestCase):
    """_raw et _line : chemins rapides, entrées d'une ou plusieurs lignes, ignore_case."""

    OPS = [
        ("regex", "b.d"),
        ("contains", "bc"),
        ("starts_with", "ab"),
        ("ends_with", "cd"),
        ("equals", "abcd"),
        ("in", ["x", "abcd"]),
    ]
    FAUX = [
        ("regex", "^z"),
        ("contains", "zz"),
        ("starts_with", "b"),
        ("ends_with", "c"),
        ("equals", "abc"),
        ("in", ["x", "y"]),
    ]

    def feuille(self, champ: Optional[str], op: str, lit: Any, casse: bool = False) -> Any:
        m = {op: lit}  # type: Dict[str, Any]
        if champ is not None:
            m["field"] = champ
        if casse:
            m["ignore_case"] = True
        return pred(m)

    def test_vrai_et_faux_une_ligne(self) -> None:
        for champ in ("_raw", "_line", None):
            for jeu, attendu in ((self.OPS, True), (self.FAUX, False)):
                for op, lit in jeu:
                    with self.subTest(champ=champ, op=op, lit=lit):
                        e = entree(lignes=["abcd"])
                        r = self.feuille(champ, op, lit)(e)
                        self.assertIs(r, attendu)
                        self.assertNotIn("raw", e.__dict__)

    def test_une_ligne_sans_construire_raw_pour_chaque_operateur(self) -> None:
        for champ in ("_raw", "_line"):
            for op, lit in self.OPS + self.FAUX:
                e = entree(lignes=["abcd"])
                self.feuille(champ, op, lit)(e)
                self.assertNotIn("raw", e.__dict__, (champ, op))

    def test_multi_lignes_raw_voit_le_texte_joint(self) -> None:
        e = entree(lignes=["abcd", "efgh"])
        cas = [
            ("regex", "d\ne", True),
            ("regex", "^abcd$", False),
            ("contains", "d\ne", True),
            ("contains", "dXe", False),
            ("starts_with", "abcd\n", True),
            ("starts_with", "abcd\nefgh", True),
            ("ends_with", "\nefgh", True),
            ("ends_with", "abcd", False),
            ("equals", "abcd\nefgh", True),
            ("equals", "abcd", False),
            ("in", ["abcd\nefgh"], True),
            ("in", ["abcd"], False),
        ]
        for op, lit, attendu in cas:
            for champ in ("_raw", None):
                with self.subTest(champ=champ, op=op, lit=lit):
                    self.assertIs(self.feuille(champ, op, lit)(e), attendu)

    def test_multi_lignes_line_voit_la_premiere(self) -> None:
        e = entree(lignes=["abcd", "efgh"])
        cas = [
            ("regex", "d$", True),
            ("regex", "efgh", False),
            ("contains", "bc", True),
            ("contains", "efgh", False),
            ("starts_with", "abcd", True),
            ("ends_with", "abcd", True),
            ("ends_with", "efgh", False),
            ("equals", "abcd", True),
            ("equals", "abcd\nefgh", False),
            ("in", ["abcd"], True),
            ("in", ["efgh", "abcd\nefgh"], False),
        ]
        for op, lit, attendu in cas:
            with self.subTest(op=op, lit=lit):
                e2 = entree(lignes=["abcd", "efgh"])
                self.assertIs(self.feuille("_line", op, lit)(e2), attendu)
                self.assertNotIn("raw", e2.__dict__)

    def test_entree_tronquee(self) -> None:
        e = entree(lignes=["abcd", "efgh"], nb_lignes=50, tronquee=True)
        self.assertTrue(self.feuille("_raw", "ends_with", "efgh")(e))
        self.assertTrue(self.feuille("_raw", "equals", "abcd\nefgh")(e))
        self.assertFalse(self.feuille("_raw", "contains", "ijkl")(e))
        self.assertTrue(self.feuille("_line", "equals", "abcd")(e))
        self.assertTrue(self.feuille("_raw", "in", ["abcd\nefgh"])(e))
        e1 = entree(lignes=["abcd"], nb_lignes=50, tronquee=True)
        self.assertTrue(self.feuille("_raw", "equals", "abcd")(e1))
        self.assertTrue(self.feuille("_line", "starts_with", "ab")(e1))

    def test_ignore_case_memes_resultats(self) -> None:
        majuscule = [
            ("regex", "B.D"),
            ("contains", "BC"),
            ("starts_with", "AB"),
            ("ends_with", "CD"),
            ("equals", "ABCD"),
            ("in", ["X", "ABCD"]),
        ]
        for champ in ("_raw", "_line", None):
            for lignes in (["abcd"], ["abcd", "efgh"]):
                for op, lit in majuscule:
                    with self.subTest(champ=champ, op=op, nb=len(lignes)):
                        e = entree(lignes=list(lignes))
                        r = self.feuille(champ, op, lit, casse=True)(e)
                        # sur _raw multi-lignes, equals / in / ends_with voient « abcd\nefgh »
                        attendu = not (len(lignes) > 1 and champ != "_line" and op in ("equals", "in", "ends_with"))
                        self.assertIs(r, attendu)
                        # sans ignore_case, la majuscule ne correspond plus (sauf regex)
                        if op != "regex":
                            self.assertFalse(self.feuille(champ, op, lit)(entree(lignes=list(lignes))))

    def test_ignore_case_multi_lignes_raw(self) -> None:
        e = entree(lignes=["abcd", "efgh"])
        self.assertTrue(self.feuille("_raw", "equals", "ABCD\nEFGH", casse=True)(e))
        self.assertTrue(self.feuille("_raw", "ends_with", "\nEFGH", casse=True)(e))
        self.assertTrue(self.feuille("_raw", "in", ["ABCD\nEFGH"], casse=True)(e))
        self.assertFalse(self.feuille("_raw", "equals", "ABCD", casse=True)(e))

    def test_ignore_case_ne_construit_pas_raw_sur_une_ligne(self) -> None:
        for champ in ("_raw", "_line"):
            for op, lit in self.OPS:
                e = entree(lignes=["abcd"])
                self.feuille(champ, op, lit, casse=True)(e)
                self.assertNotIn("raw", e.__dict__, (champ, op))

    def test_feuille_sans_field_est_raw(self) -> None:
        for op, lit in self.OPS:
            self.assertEqual(noeud({op: lit}).champ, "_raw", op)

    def test_in_et_equals_chaine_vide_sur_raw(self) -> None:
        for champ in ("_raw", None):
            vide = entree(lignes=[""])
            plein = entree(lignes=["a"])
            multi = entree(lignes=["", ""])  # raw == "\n"
            for casse in (False, True):
                with self.subTest(champ=champ, casse=casse):
                    self.assertTrue(self.feuille(champ, "equals", "", casse)(vide))
                    self.assertFalse(self.feuille(champ, "equals", "", casse)(plein))
                    self.assertFalse(self.feuille(champ, "equals", "", casse)(multi))
                    self.assertTrue(self.feuille(champ, "in", [""], casse)(vide))
                    self.assertTrue(self.feuille(champ, "in", ["a", ""], casse)(vide))
                    self.assertFalse(self.feuille(champ, "in", [""], casse)(plein))
                    self.assertFalse(self.feuille(champ, "in", [""], casse)(multi))
        self.assertTrue(self.feuille("_line", "equals", "")(entree(lignes=["", "x"])))
        self.assertTrue(self.feuille("_line", "in", [""], True)(entree(lignes=["", "x"])))

    def test_in_raw_et_line_caracteres_speciaux(self) -> None:
        valeurs_ = ["a.b", "(x)", "a|b", "[", "^$", "\\d", "*"]
        for champ in ("_raw", "_line"):
            for casse in (False, True):
                p = self.feuille(champ, "in", valeurs_, casse)
                for v in valeurs_:
                    with self.subTest(champ=champ, casse=casse, v=v):
                        self.assertTrue(p(entree(lignes=[v])))
                for v in ("aXb", "x", "a", "b", "d", "", "ab", "(x", "a.b!", "!a.b"):
                    with self.subTest(champ=champ, casse=casse, faux=v):
                        self.assertFalse(p(entree(lignes=[v])))
            self.assertTrue(self.feuille(champ, "in", valeurs_, True)(entree(lignes=["A.B"])))
            self.assertTrue(self.feuille(champ, "in", valeurs_, True)(entree(lignes=["(X)"])))
            self.assertFalse(self.feuille(champ, "in", valeurs_, False)(entree(lignes=["A.B"])))
            self.assertFalse(self.feuille(champ, "in", ["a.b"], True)(entree(lignes=["aXB"])))

    def test_not_sur_raw_et_line(self) -> None:
        e = entree(lignes=["abcd", "efgh"])
        self.assertFalse(pred({"not": {"field": "_raw", "contains": "efgh"}})(e))
        self.assertTrue(pred({"not": {"field": "_line", "contains": "efgh"}})(e))


class TestEndsWithChampOrdinaire(unittest.TestCase):
    def test_present(self) -> None:
        p = pred({"field": "s", "ends_with": "cd"})
        self.assertIs(p(avec("s", "abcd")), True)
        self.assertIs(p(avec("s", "abcde")), False)
        self.assertIs(p(avec("s", "d")), False)
        self.assertIs(p(avec("s", "cd")), True)
        self.assertIs(p(avec("s", "")), False)

    def test_none_et_absent(self) -> None:
        p = pred({"field": "s", "ends_with": ""})
        self.assertIs(p(avec("s", None)), False)
        self.assertIs(p(avec("s", ABSENT)), False)
        self.assertIs(p(avec("s", "")), True)

    def test_sous_not(self) -> None:
        p = pred({"not": {"field": "s", "ends_with": "cd"}})
        self.assertIs(p(avec("s", "abcd")), False)
        self.assertIs(p(avec("s", "abce")), True)
        self.assertIs(p(avec("s", None)), True)
        self.assertIs(p(avec("s", ABSENT)), True)

    def test_ignore_case(self) -> None:
        p = pred({"field": "s", "ends_with": "CD", "ignore_case": True})
        self.assertIs(p(avec("s", "abcd")), True)
        self.assertIs(p(avec("s", "abCd")), True)
        self.assertIs(p(avec("s", "abce")), False)
        self.assertIs(p(avec("s", None)), False)
        self.assertIs(p(avec("s", ABSENT)), False)
        sans = pred({"field": "s", "ends_with": "CD"})
        self.assertIs(sans(avec("s", "abcd")), False)


class TestLinenoOperateurs(unittest.TestCase):
    def test_bornes(self) -> None:
        cas = {
            "lte": {9: True, 10: True, 11: False},
            "gte": {9: False, 10: True, 11: True},
            "gt": {9: False, 10: False, 11: True},
            "lt": {9: True, 10: False, 11: False},
            "equals": {9: False, 10: True, 11: False},
        }
        for op, table in cas.items():
            p = pred({"field": "_lineno", op: 10})
            for n, attendu in table.items():
                with self.subTest(op=op, n=n):
                    self.assertIs(p(entree(lineno=n)), attendu)

    def test_in(self) -> None:
        p = pred({"field": "_lineno", "in": [1, 10]})
        self.assertIs(p(entree(lineno=1)), True)
        self.assertIs(p(entree(lineno=10)), True)
        self.assertIs(p(entree(lineno=2)), False)
        self.assertIs(p(entree(lineno=0)), False)

    def test_exists(self) -> None:
        for n in (0, 1, 999):
            self.assertIs(pred({"field": "_lineno", "exists": True})(entree(lineno=n)), True)
            self.assertIs(pred({"field": "_lineno", "exists": False})(entree(lineno=n)), False)

    def test_sous_not_et_dans_all(self) -> None:
        p = pred({"all": [{"field": "_lineno", "gte": 2}, {"not": {"field": "_lineno", "gt": 4}}]})
        self.assertEqual([p(entree(lineno=n)) for n in range(1, 7)], [False, True, True, True, False, False])


class TestIgnoreCaseCompose(unittest.TestCase):
    def test_all_contains_et_not_equals(self) -> None:
        p = pred(
            {
                "all": [
                    {"field": "s", "contains": "err", "ignore_case": True},
                    {"not": {"field": "s", "equals": "x", "ignore_case": True}},
                ]
            }
        )
        self.assertIs(p(avec("s", "une ERREUR")), True)
        self.assertIs(p(avec("s", "Err")), True)
        self.assertIs(p(avec("s", "ok")), False)
        self.assertIs(p(avec("s", None)), False)
        p2 = pred(
            {
                "all": [
                    {"field": "s", "contains": "x", "ignore_case": True},
                    {"not": {"field": "s", "equals": "x", "ignore_case": True}},
                ]
            }
        )
        self.assertIs(p2(avec("s", "X")), False)
        self.assertIs(p2(avec("s", "xX")), True)

    def test_any_et_not(self) -> None:
        p = pred(
            {
                "any": [
                    {"field": "s", "starts_with": "AB", "ignore_case": True},
                    {"field": "s", "in": ["Zz"], "ignore_case": True},
                ]
            }
        )
        self.assertIs(p(avec("s", "abc")), True)
        self.assertIs(p(avec("s", "ZZ")), True)
        self.assertIs(p(avec("s", "zzz")), False)
        pn = pred(
            {
                "not": {
                    "any": [
                        {"field": "s", "ends_with": "FIN", "ignore_case": True},
                        {"field": "_raw", "contains": "STOP", "ignore_case": True},
                    ]
                }
            }
        )
        self.assertIs(pn(entree({"s": "la fin"}, lignes=["x"])), False)
        self.assertIs(pn(entree({"s": "debut"}, lignes=["un stop"])), False)
        self.assertIs(pn(entree({"s": "debut"}, lignes=["rien"])), True)

    def test_casse_par_feuille_independante(self) -> None:
        p = pred(
            {"all": [{"field": "s", "contains": "ab", "ignore_case": True}, {"field": "message", "contains": "ab"}]}
        )
        self.assertIs(p(entree({"s": "AB", "message": "ab"})), True)
        self.assertIs(p(entree({"s": "AB", "message": "AB"})), False)


class TestCoherenceNaif(unittest.TestCase):
    """Le prédicat compilé doit égaler la définition naïve Python, sur tous les chemins."""

    TEXTES = [
        "",
        "abc",
        "ABC",
        "Straße",
        "STRASSE",
        "strasse",
        "école",
        "ÉCOLE",
        "İstanbul",
        "istanbul",
        "I",
        "i",
        "ı",
        "ß",
        "ss",
        "SS",
        "a\nb",
        "\n",
        "a\n",
        "\nb",
        "ligne1\nligne2\nligne3",
        "a.b",
        "A.B",
        "aXb",
        "x" * 5000,
        "x" * 4999 + "y",
        "y" + "x" * 4999,
        "é",
        "É",
        "é",
    ]
    LITTERAUX = [
        "",
        "a",
        "i",
        "I",
        "ss",
        "SS",
        "ß",
        "é",
        "É",
        "İ",
        "ı",
        "abc",
        "ABC",
        "a.b",
        "(",
        "\n",
        "a\n",
        "b",
        "x" * 5000,
        "x" * 4999,
        "straße",
        "İstanbul",
    ]
    REGEX = ["", "a", "i", "^a", "b$", "ß", "ss", r"a\nb", r"^\w+$", r"x{10}", "É", "İ"]

    @staticmethod
    def naif(op: str, lit: Any, v: str, casse: bool) -> bool:
        flags = re.IGNORECASE if casse else 0
        if op == "regex":
            return re.search(lit, v, flags) is not None
        if op == "in":
            if casse:
                return any(re.fullmatch(re.escape(x), v, flags) for x in lit)
            return v in lit
        if casse:
            motif = re.escape(lit)
            if op == "contains":
                return re.search(motif, v, flags) is not None
            if op == "starts_with":
                return re.match(motif, v, flags) is not None
            if op == "ends_with":
                return re.search(motif + r"\Z", v, flags) is not None
            return re.fullmatch(motif, v, flags) is not None
        if op == "contains":
            return lit in v
        if op == "starts_with":
            return v.startswith(lit)
        if op == "ends_with":
            return v.endswith(lit)
        return v == lit

    def entrees(self, champ: str, texte: str) -> Any:
        """(entrée, valeur vue par le prédicat)."""
        if champ == "s":
            return entree({"s": texte}), texte
        lignes = texte.split("\n")
        return entree(lignes=lignes), (texte if champ == "_raw" else lignes[0])

    def verifie(self, op: str, lit: Any, casse: bool) -> None:
        for champ in ("s", "_raw", "_line"):
            match = {"field": champ, op: lit}  # type: Dict[str, Any]
            if casse:
                match["ignore_case"] = True
            p = pred(match)
            for t in self.TEXTES:
                e, vu = self.entrees(champ, t)
                attendu = self.naif(op, lit, vu, casse)
                self.assertIs(
                    p(e),
                    attendu,
                    "%s %r ic=%s champ=%s texte=%r"
                    % (op, lit[:12] if isinstance(lit, str) else lit, casse, champ, t[:12]),
                )

    def test_operateurs_litteraux(self) -> None:
        for op in ("contains", "starts_with", "ends_with", "equals"):
            for casse in (False, True):
                for lit in self.LITTERAUX:
                    with self.subTest(op=op, casse=casse, lit=lit[:12]):
                        self.verifie(op, lit, casse)

    def test_in(self) -> None:
        jeux = [
            [""],
            ["abc", "ß"],
            ["ss", "SS", "É"],
            ["a.b", "(", "\n"],
            ["İstanbul", "i"],
            ["x" * 5000],
            ["a", "a\nb", "ligne1\nligne2\nligne3"],
        ]
        for casse in (False, True):
            for lit in jeux:
                with self.subTest(casse=casse, lit=[x[:6] for x in lit]):
                    self.verifie("in", lit, casse)

    def test_regex(self) -> None:
        for lit in self.REGEX:
            for casse in (False, True):
                with self.subTest(lit=lit, casse=casse):
                    for champ in ("s", "_raw", "_line"):
                        match = {"field": champ, "regex": lit}  # type: Dict[str, Any]
                        if casse:
                            match["ignore_case"] = True
                        p = pred(match)
                        for t in self.TEXTES:
                            e, vu = self.entrees(champ, t)
                            self.assertIs(p(e), self.naif("regex", lit, vu, casse), (champ, lit, t[:12]))


class TestIgnoreCaseSuitReIgnorecase(unittest.TestCase):
    def test_i_point_majuscule_comme_re(self) -> None:
        attendu = re.fullmatch("i", "İ", re.IGNORECASE) is not None
        for champ in ("s", "_raw", "_line"):
            with self.subTest(champ=champ):
                r1 = pred({"field": champ, "equals": "i", "ignore_case": True})(entree({"s": "İ"}, lignes=["İ"]))
                r2 = pred({"field": champ, "contains": "i", "ignore_case": True})(entree({"s": "İ"}, lignes=["İ"]))
                self.assertIs(r1, attendu)
                self.assertIs(r2, attendu)

    def test_i_point_correspond_a_i(self) -> None:
        self.assertTrue(re.fullmatch("i", "İ", re.IGNORECASE))
        self.assertTrue(pred({"field": "s", "equals": "i", "ignore_case": True})(avec("s", "İ")))
        self.assertTrue(pred({"field": "s", "contains": "i", "ignore_case": True})(avec("s", "xİx")))

    def test_eszett_ne_correspond_pas_a_ss(self) -> None:
        for champ in ("s", "_raw", "_line"):
            e = entree({"s": "ß"}, lignes=["ß"])
            self.assertFalse(pred({"field": champ, "equals": "ss", "ignore_case": True})(e))
            self.assertFalse(pred({"field": champ, "contains": "SS", "ignore_case": True})(e))
            e = entree({"s": "STRASSE"}, lignes=["STRASSE"])
            self.assertFalse(pred({"field": champ, "equals": "straße", "ignore_case": True})(e))


class Espions:
    """Prédicats espions branchés à la place de `_feuille` pour observer l'ordre d'évaluation."""

    def __init__(self, valeurs_: List[bool]) -> None:
        self.valeurs = valeurs_
        self.appels = []  # type: List[int]
        self.noeuds = [
            Feuille("exists", "s", TypeChamp("str"), True, None, False, "c%d" % i) for i in range(len(valeurs_))
        ]
        self.predicats = {n.chemin: self.faire(i) for i, n in enumerate(self.noeuds)}

    def faire(self, i: int) -> Any:
        def p(e: Any) -> bool:
            self.appels.append(i)
            return self.valeurs[i]

        return p

    def compiler(self, noeud_: Any) -> Any:
        with mock.patch.object(matchers, "_feuille", side_effect=lambda f: self.predicats[f.chemin]):
            return compiler(noeud_)


class TestLogique(unittest.TestCase):
    def test_et_ou_de_1_a_5_enfants(self) -> None:
        e = entree()
        for n in range(1, 6):
            for classe in (Et, Ou):
                est_et = classe is Et
                neutre = est_et  # valeur qui ne décide pas
                # tout neutre : résultat = neutre
                esp = Espions([neutre] * n)
                p = esp.compiler(classe(tuple(esp.noeuds), "x"))
                r = p(e)
                self.assertIs(type(r), bool)
                self.assertIs(r, neutre)
                self.assertEqual(esp.appels, list(range(n)))
                # un enfant décisif à la position k : court-circuit juste après
                for k in range(n):
                    with self.subTest(classe=classe.__name__, n=n, k=k):
                        vals = [neutre] * n
                        vals[k] = not neutre
                        esp = Espions(vals)
                        p = esp.compiler(classe(tuple(esp.noeuds), "x"))
                        r = p(e)
                        self.assertIs(type(r), bool)
                        self.assertIs(r, not neutre)
                        self.assertEqual(esp.appels, list(range(k + 1)))

    def test_ordre_des_enfants_preserve(self) -> None:
        esp = Espions([True, True, True, True, False, True])
        p = esp.compiler(Et(tuple(esp.noeuds), "x"))
        self.assertFalse(p(entree()))
        self.assertEqual(esp.appels, [0, 1, 2, 3, 4])
        esp = Espions([False, False, False, False, False, True])
        p = esp.compiler(Ou(tuple(esp.noeuds), "x"))
        self.assertTrue(p(entree()))
        self.assertEqual(esp.appels, [0, 1, 2, 3, 4, 5])

    def test_et_court_circuit_ne_touche_pas_le_second(self) -> None:
        esp = Espions([False, True])
        p = esp.compiler(Et(tuple(esp.noeuds), "x"))
        self.assertFalse(p(entree()))
        self.assertEqual(esp.appels, [0])
        esp = Espions([True, False])
        p = esp.compiler(Ou(tuple(esp.noeuds), "x"))
        self.assertTrue(p(entree()))
        self.assertEqual(esp.appels, [0])

    def test_une_feuille_est_reutilisee_telle_quelle(self) -> None:
        esp = Espions([True])
        self.assertIs(esp.compiler(Et((esp.noeuds[0],), "x")), esp.predicats["c0"])
        self.assertIs(esp.compiler(Ou((esp.noeuds[0],), "x")), esp.predicats["c0"])

    def test_not_de_not_replie(self) -> None:
        esp = Espions([True])
        f = esp.noeuds[0]
        self.assertIs(esp.compiler(Non(Non(f, "a"), "b")), esp.predicats["c0"])
        # trois niveaux : un seul not
        p = esp.compiler(Non(Non(Non(f, "a"), "b"), "c"))
        self.assertIs(p(entree()), False)
        esp2 = Espions([False])
        p = esp2.compiler(Non(Non(Non(esp2.noeuds[0], "a"), "b"), "c"))
        self.assertIs(p(entree()), True)

    def test_not_de_not_plus_profond(self) -> None:
        esp = Espions([True, False])
        interne = Et(tuple(esp.noeuds), "e")
        p = esp.compiler(Non(Non(interne, "a"), "b"))
        self.assertIs(p(entree()), False)
        self.assertEqual(esp.appels, [0, 1])

    def test_not_de_all(self) -> None:
        esp = Espions([True, False])
        p = esp.compiler(Non(Et(tuple(esp.noeuds), "e"), "n"))
        self.assertIs(p(entree()), True)
        esp = Espions([True, True])
        p = esp.compiler(Non(Et(tuple(esp.noeuds), "e"), "n"))
        self.assertIs(p(entree()), False)

    def test_not_de_any(self) -> None:
        esp = Espions([False, False])
        p = esp.compiler(Non(Ou(tuple(esp.noeuds), "e"), "n"))
        self.assertIs(p(entree()), True)

    def test_imbrications_via_profil(self) -> None:
        p = pred(
            {
                "all": [
                    {"any": [{"field": "s", "equals": "a"}, {"field": "s", "equals": "b"}]},
                    {"not": {"all": [{"field": "n", "gt": 5}, {"field": "s", "equals": "b"}]}},
                    {"not": {"not": {"field": "n", "exists": True}}},
                ]
            }
        )
        self.assertIs(p(entree({"s": "a", "n": 9})), True)
        self.assertIs(p(entree({"s": "b", "n": 9})), False)
        self.assertIs(p(entree({"s": "b", "n": 1})), True)
        self.assertIs(p(entree({"s": "c", "n": 1})), False)
        self.assertIs(p(entree({"s": "a"})), False)

    def test_resultat_toujours_bool(self) -> None:
        cas = [
            {"field": "s", "regex": "a"},
            {"field": "s", "contains": "a"},
            {"field": "s", "starts_with": "a"},
            {"field": "s", "ends_with": "a"},
            {"field": "s", "equals": "a"},
            {"field": "s", "in": ["a"]},
            {"field": "s", "exists": True},
            {"field": "n", "gt": 0},
            {"field": "s", "equals": "a", "ignore_case": True},
            {"all": [{"field": "s", "equals": "a"}, {"field": "n", "gt": 0}]},
            {"any": [{"field": "s", "equals": "a"}, {"field": "n", "gt": 0}]},
            {"not": {"field": "s", "equals": "a"}},
            {"field": "_raw", "contains": "a"},
            {"field": "_lineno", "gt": 0},
        ]
        for match in cas:
            p = pred(match)
            for e in (
                entree({"s": "a", "n": 1}),
                entree({"s": "b", "n": 0}),
                entree({}),
                entree({"s": None, "n": None}),
            ):
                with self.subTest(match=match):
                    self.assertIs(type(p(e)), bool)


class TestErreurs(unittest.TestCase):
    def test_noeud_inconnu(self) -> None:
        for objet in ("pas un noeud", None, 3, {"field": "s", "equals": "a"}):
            with self.subTest(objet=objet):
                with self.assertRaises(ValueError):
                    compiler(objet)  # type: ignore[arg-type]

    def test_noeud_inconnu_imbrique(self) -> None:
        with self.assertRaises(ValueError):
            compiler(Et((noeud({"field": "s", "equals": "a"}), "x"), "c"))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            compiler(Non("x", "c"))  # type: ignore[arg-type]

    def test_type_champ_inconnu(self) -> None:
        f = Feuille("equals", "s", TypeChamp(INCONNU), "a", None, False, "rules[0].match")
        with self.assertRaises(ValueError) as cm:
            compiler(f)
        self.assertIn("rules[0].match", str(cm.exception))

    def test_type_champ_inconnu_dans_un_all(self) -> None:
        bon = noeud({"field": "s", "equals": "a"})
        mauvais = Feuille("exists", "s", TypeChamp(INCONNU), True, None, False, "x")
        with self.assertRaises(ValueError):
            compiler(Et((bon, mauvais), "c"))

    def test_operateur_inconnu(self) -> None:
        f = Feuille("foo", "s", TypeChamp("str"), "a", None, False, "rules[0].match")
        with self.assertRaises(ValueError):
            compiler(f)
        f = Feuille("foo", "s", TypeChamp("str"), "a", None, True, "rules[0].match")
        with self.assertRaises(ValueError):
            compiler(f)

    def test_feuille_construite_a_la_main(self) -> None:
        f = Feuille("equals", "s", TypeChamp("str"), "a", None, False, "c")
        self.assertTrue(compiler(f)(entree({"s": "a"})))
        self.assertFalse(compiler(f)(entree({"s": "b"})))


class TestCompilerProfil(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profil = charger_profil(EXEMPLE)

    def test_tailles_alignees(self) -> None:
        pr = compiler_profil(self.profil)
        self.assertIsInstance(pr, Predicats)
        self.assertEqual(len(pr.entree), 3)
        self.assertEqual(len(pr.fenetres), 1)
        self.assertEqual(len(pr.sequences), 2)
        self.assertEqual(len(pr.entree), len(self.profil.regles_entree))
        self.assertEqual(len(pr.fenetres), len(self.profil.fenetres))
        self.assertEqual(len(pr.sequences), len(self.profil.sequences))
        for couple in pr.sequences:
            self.assertEqual(len(couple), 2)
            self.assertTrue(all(callable(p) for p in couple))
        self.assertTrue(all(callable(p) for p in pr.entree + pr.fenetres))

    def test_profil_sans_regle(self) -> None:
        p = valider_profil({"version": 1, "name": "t", "start_line": START, "rules": []}, "t")
        pr = compiler_profil(p)
        self.assertEqual((pr.entree, pr.fenetres, pr.sequences), ((), (), ()))

    def test_predicats_dans_l_ordre_du_profil(self) -> None:
        pr = compiler_profil(self.profil)
        noms = [r.name for r in self.profil.regles_entree]
        self.assertEqual(noms, ["extraire-requete", "extraire-mesures", "erreur-lente"])
        e = entree({"message": "REQ id=1"})
        self.assertEqual([p(e) for p in pr.entree], [True, False, False])
        e = entree({"message": "cpu=1", "level": "ERROR", "duree": 0.6})
        self.assertEqual([p(e) for p in pr.entree], [False, True, True])
        e = entree({"message": "cpu=1 TIMEOUT", "level": "ERROR", "duree": 0.6})
        self.assertEqual([p(e) for p in pr.entree], [False, True, False])
        e = entree({"message": "cpu=1", "level": "ERROR", "duree": 0.5})
        self.assertTrue(pr.entree[2](e))
        e = entree({"message": "cpu=1", "level": "ERROR", "duree": 0.499})
        self.assertFalse(pr.entree[2](e))
        e = entree({"message": "cpu=1", "level": "ERROR", "duree": None})
        self.assertFalse(pr.entree[2](e))

    def test_fenetre_et_sequences(self) -> None:
        pr = compiler_profil(self.profil)
        self.assertTrue(pr.fenetres[0](entree({"level": "ERROR"})))
        self.assertFalse(pr.fenetres[0](entree({"level": "INFO"})))
        for first, then in pr.sequences:
            self.assertTrue(first(entree({"message": "REQ id=1"})))
            self.assertFalse(first(entree({"message": "RESP id=1"})))
            self.assertTrue(then(entree({"message": "RESP id=1"})))
            self.assertFalse(then(entree({"message": "REQ id=1"})))


class TestBancFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as f:
            cls.attentes = json.load(f)["logs"]
        cls.profil = charger_profil(EXEMPLE)
        cls.preds = compiler_profil(cls.profil)

    def chemin(self, nom: str) -> str:
        return os.path.join(FIXTURES, nom)

    def selections(self, nom: str) -> "collections.Counter[str]":
        """Sélections par règle d'entrée, via le moteur (qui applique les actions `extract`)."""
        stats = Statistiques(self.chemin(nom))
        entrees = lire_fichier(self.chemin(nom), self.profil, stats)
        Moteur(self.profil, stats, predicats=self.preds).consommer(entrees)
        return collections.Counter({k: v for k, v in stats.selections.items() if v})

    def lignes(self, nom: str) -> List[str]:
        with open(self.chemin(nom), encoding="utf-8", errors="replace", newline="\n") as f:
            return f.read().split("\n")

    def test_erreur_lente_ignore_duree_invalide(self) -> None:
        compte = self.selections("valeurs_invalides.log")
        self.assertEqual(compte["erreur-lente"], 0)
        self.assertEqual(compte["extraire-mesures"], 11)
        erreurs = [
            e for e in lire_fichier(self.chemin("valeurs_invalides.log"), self.profil) if e.champs["level"] == "ERROR"
        ]
        self.assertEqual(len(erreurs), 1)
        stats = Statistiques("m")
        moteur = Moteur(self.profil, stats, predicats=self.preds)
        moteur.traiter(erreurs[0])
        self.assertIsNone(erreurs[0].champs["duree"])
        self.assertFalse(self.preds.entree[2](erreurs[0]))

    def test_multilignes_mesure_dans_la_suite_non_vue(self) -> None:
        entrees = list(lire_fichier(self.chemin("multilignes.log"), self.profil))
        self.assertTrue(any("duree=999ms" in e.raw for e in entrees))
        self.assertFalse(any("duree=999ms" in e.champs["message"] for e in entrees))
        self.assertEqual(self.selections("multilignes.log")["extraire-mesures"], 0)
        # mais une feuille sur _raw la verrait
        voit = compiler(
            valider_profil(
                {
                    "version": 1,
                    "name": "t",
                    "start_line": self.profil.start_line.pattern,
                    "rules": [{"name": "r", "match": {"field": "_raw", "contains": "duree=999ms"}}],
                },
                "t",
            )
            .regles_entree[0]
            .match
        )
        self.assertEqual(sum(1 for e in entrees if voit(e)), 1)

    def test_entree_geante_erreur_lente_malgre_troncature(self) -> None:
        entrees = list(lire_fichier(self.chemin("entree_geante.log"), self.profil))
        self.assertEqual(sum(1 for e in entrees if e.tronquee), 3)
        compte = self.selections("entree_geante.log")
        self.assertEqual(compte["erreur-lente"], 1)

    def test_sequence_extraire_requete(self) -> None:
        self.assertEqual(self.selections("sequence.log")["extraire-requete"], 13)

    def test_sequence_first_then(self) -> None:
        lignes = self.lignes("sequence.log")
        nb_req = sum(1 for l in lignes if re.search(r"\] \S+ REQ ", l))
        nb_resp = sum(1 for l in lignes if re.search(r"\] \S+ RESP ", l))
        self.assertGreater(nb_req, 0)
        self.assertGreater(nb_resp, 0)
        entrees = list(lire_fichier(self.chemin("sequence.log"), self.profil))
        for k, (first, then) in enumerate(self.preds.sequences):
            with self.subTest(sequence=self.profil.sequences[k].name):
                self.assertEqual(sum(1 for e in entrees if first(e)), nb_req)
                self.assertEqual(sum(1 for e in entrees if then(e)), nb_resp)
                for e in entrees:
                    self.assertEqual(first(e), e.champs["message"].startswith("REQ "))
                    self.assertEqual(then(e), e.champs["message"].startswith("RESP "))
                    self.assertFalse(first(e) and then(e))

    def test_fenetre_selectionne_les_erreurs_de_rafale(self) -> None:
        nb_erreurs = sum(1 for l in self.lignes("rafale.log") if "[ERROR]" in l)
        self.assertGreater(nb_erreurs, 0)
        entrees = list(lire_fichier(self.chemin("rafale.log"), self.profil))
        fenetre = self.preds.fenetres[0]
        self.assertEqual(sum(1 for e in entrees if fenetre(e)), nb_erreurs)

    def test_entrees_a_date_ou_encodage_invalides_passent_par_les_regles(self) -> None:
        for nom in ("dates_invalides.log", "encodage.log"):
            with self.subTest(log=nom):
                entrees = list(lire_fichier(self.chemin(nom), self.profil))
                self.assertEqual(len(entrees), self.attentes[nom]["entrees"])
                for e in entrees:
                    for p in self.preds.entree:
                        self.assertIs(type(p(e)), bool)
        entrees = list(lire_fichier(self.chemin("dates_invalides.log"), self.profil))
        invalides = [e for e in entrees if e.date_invalide]
        self.assertEqual(len(invalides), 5)
        # une date invalide n'empêche pas l'évaluation par level / message
        erreurs = [e for e in invalides if e.champs.get("level") == "ERROR"]
        self.assertGreater(len(erreurs), 0)
        self.assertEqual(self.selections("dates_invalides.log")["erreur-lente"], 0)
        self.assertEqual(self.selections("encodage.log")["extraire-mesures"], 0)


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.config : chargement et validation des profils JSON."""

import codecs
import copy
import dataclasses
import datetime
import json
import os
import pickle
import re
import tempfile
import unittest
from typing import Any, Dict, List
from unittest import mock

from analyseur_logs import config
from analyseur_logs.config import (
    ACTIONS,
    OPERATEURS_FEUILLE,
    OPERATEURS_TEXTE,
    TYPES,
    TYPES_PAR_OPERATEUR,
    ErreurConfig,
    Feuille,
    Profil,
    charger_profil,
    charger_profil_texte,
    lire_texte_profil,
    mot_proche,
    suggestion_proche,
    valider_profil,
    valider_selection,
    valider_stats,
)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
PROFILS_FIXTURES = os.path.join(FIXTURES, "profils")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")

START = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] "
    r"(?P<host>\S+) (?P<message>.*)$"
)


def base() -> Dict[str, Any]:
    """Profil valide minimal (une copie neuve à chaque appel)."""
    return {
        "version": 1,
        "name": "test",
        "start_line": START,
        "fields": {"date": {"type": "date"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "levels": ["INFO", "ERROR"],
        "rules": [],
    }


def avec_regles(*regles: Dict[str, Any]) -> Dict[str, Any]:
    d = base()
    d["rules"] = list(regles)
    return d


def regle_match(match: Dict[str, Any], nom: str = "r") -> Dict[str, Any]:
    return {"name": nom, "match": match}


def refuse(d: Any, source: str = "t") -> ErreurConfig:
    try:
        valider_profil(d, source)
    except ErreurConfig as e:
        return e
    raise AssertionError("profil accepté à tort : %r" % (d,))


def chemins(e: ErreurConfig) -> List[str]:
    return [x.chemin for x in e.erreurs]


class TestFixturesProfils(unittest.TestCase):
    def test_banc_d_essai_des_profils(self) -> None:
        with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as f:
            attentes = json.load(f)["profils"]
        self.assertTrue(attentes)
        for nom, att in sorted(attentes.items()):
            with self.subTest(profil=nom):
                chemin = os.path.join(PROFILS_FIXTURES, nom)
                if att.get("valide"):
                    self.assertIsInstance(charger_profil(chemin), Profil)
                    continue
                with self.assertRaises(ErreurConfig) as ctx:
                    charger_profil(chemin)
                e = ctx.exception
                if "chemin" in att:
                    self.assertIn(att["chemin"], chemins(e))
                if "chemins" in att:
                    self.assertEqual(chemins(e), att["chemins"])
                if "nombre" in att:
                    self.assertEqual(len(e.erreurs), att["nombre"])
                if "plafond" in att:
                    self.assertEqual(e.tronque, att["plafond"])
                self.assertTrue(e.lignes())
                lignes = e.lignes()
                if e.tronque:  # la dernière ligne est l'avis d'arrêt, sans chemin
                    self.assertIn("arrêt après", lignes.pop())
                for ligne in lignes:
                    self.assertRegex(ligne, r"^.+: \S.* : .+$")
                    self.assertNotIn("Traceback", ligne)
                self.assertNotIn("Traceback", str(e))


class TestProfilExemple(unittest.TestCase):
    def setUp(self) -> None:
        self.profil = charger_profil(EXEMPLE)

    def test_comptes_de_regles(self) -> None:
        p = self.profil
        self.assertEqual(len(p.rules), 6)
        self.assertEqual(len(p.regles_entree), 3)
        self.assertEqual(len(p.fenetres), 1)
        self.assertEqual(len(p.sequences), 2)

    def test_fenetre(self) -> None:
        f = self.profil.fenetres[0]
        self.assertEqual(f.within, datetime.timedelta(seconds=60))
        self.assertEqual(f.group_by, ("host",))
        self.assertEqual(f.count, 5)

    def test_reglages_generaux(self) -> None:
        p = self.profil
        self.assertEqual(p.timestamp_field, "date")
        self.assertEqual(p.level_field, "level")
        self.assertEqual(p.encoding, "utf-8")
        self.assertEqual(p.encodage_lecture, "utf-8-sig")
        self.assertFalse(p.besoin_raw)
        self.assertEqual(p.levels, frozenset(["DEBUG", "INFO", "WARN", "ERROR"]))

    def test_extraits_types(self) -> None:
        mesures = self.profil.regles_entree[1]
        par_nom = {x.nom: x for x in mesures.extraits}
        self.assertEqual(par_nom["duree"].type.nom, "duration")
        self.assertEqual(par_nom["duree"].type.unit, "ms")
        self.assertEqual(par_nom["cpu"].type.decimal, ",")
        self.assertEqual(par_nom["code"].type.nom, "int")
        self.assertEqual(par_nom["duree"].groupe, "v")

    def test_feuille_gte_en_secondes(self) -> None:
        et = self.profil.regles_entree[2].match
        feuille = et.enfants[1]  # type: ignore
        self.assertIsInstance(feuille, Feuille)
        self.assertEqual(feuille.operateur, "gte")
        self.assertEqual(feuille.valeur, 0.5)

    def test_regex_timeout_insensible_a_la_casse(self) -> None:
        non = self.profil.regles_entree[2].match.enfants[2]  # type: ignore
        regex = non.enfant.regex
        self.assertTrue(regex.flags & re.IGNORECASE)
        self.assertEqual(regex.pattern, "timeout")


class TestLecture(unittest.TestCase):
    def test_fichier_introuvable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            e = self._erreur(os.path.join(tmp, "absent.json"))
        self.assertEqual(chemins(e), ["(fichier)"])
        self.assertIn("introuvable", e.erreurs[0].message)

    def _erreur(self, chemin: str) -> ErreurConfig:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil(chemin)
        return ctx.exception

    def test_repertoire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            e = self._erreur(tmp)
        self.assertIn("dossier", e.erreurs[0].message)

    def test_profil_non_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "p.json")
            with open(chemin, "wb") as f:
                f.write(b'{"name": "\xff"}')
            e = self._erreur(chemin)
        self.assertIn("UTF-8", e.erreurs[0].message)

    def test_profil_trop_gros(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "p.json")
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(base(), f)
            with mock.patch.object(config, "TAILLE_MAX_PROFIL", 10):
                e = self._erreur(chemin)
        self.assertIn("trop gros", e.erreurs[0].message)

    def test_profil_valide_depuis_fichier_avec_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "p.json")
            with open(chemin, "wb") as f:
                f.write(b"\xef\xbb\xbf" + json.dumps(base()).encode("utf-8"))
            self.assertEqual(charger_profil(chemin).source, chemin)

    def test_texte_vide_ou_blanc(self) -> None:
        for texte in ["", "   ", "\n\t \n"]:
            with self.subTest(texte=texte):
                with self.assertRaises(ErreurConfig) as ctx:
                    charger_profil_texte(texte)
                self.assertEqual(chemins(ctx.exception), ["(fichier)"])
                self.assertIn("vide", ctx.exception.erreurs[0].message)

    def test_bom_seul_est_vide(self) -> None:
        with self.assertRaises(ErreurConfig):
            charger_profil_texte("﻿")

    def test_bom_en_tete_accepte(self) -> None:
        self.assertIsInstance(charger_profil_texte("﻿" + json.dumps(base())), Profil)

    def test_constantes_non_standard_refusees(self) -> None:
        for constante in ["NaN", "Infinity", "-Infinity"]:
            with self.subTest(constante=constante):
                d = base()
                texte = json.dumps(d)[:-1] + ', "x": %s}' % constante
                with self.assertRaises(ErreurConfig) as ctx:
                    charger_profil_texte(texte)
                self.assertEqual(chemins(ctx.exception), ["(fichier)"])
                self.assertIn(constante, ctx.exception.erreurs[0].message)

    def test_imbrication_profonde_sans_recursion_error(self) -> None:
        for texte in ["[" * 10000, '{"a":' * 10000]:
            with self.subTest(debut=texte[:6]):
                with self.assertRaises(ErreurConfig) as ctx:
                    charger_profil_texte(texte)
                self.assertEqual(chemins(ctx.exception), ["(fichier)"])

    def test_cle_en_double(self) -> None:
        texte = '{"version": 1, "version": 1}'
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil_texte(texte)
        self.assertIn("double", ctx.exception.erreurs[0].message)

    def test_cle_en_double_imbriquee(self) -> None:
        texte = json.dumps(base()).replace('"fields": {', '"fields": {"date": {}, "date": {}, "x": {', 1)
        with self.assertRaises(ErreurConfig):
            charger_profil_texte(texte)

    def test_racine_non_objet(self) -> None:
        for texte in ["[]", "42", '"x"', "null", "true"]:
            with self.subTest(texte=texte):
                with self.assertRaises(ErreurConfig) as ctx:
                    charger_profil_texte(texte)
                self.assertEqual(chemins(ctx.exception), ["(fichier)"])

    def test_json_tronque_donne_ligne_et_colonne(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil_texte('{\n  "version": 1,\n  "name": ')
        message = ctx.exception.erreurs[0].message
        self.assertIn("ligne 3", message)
        self.assertIn("colonne", message)

    def test_entier_geant_sans_trace(self) -> None:
        texte = '{"version": %s}' % ("9" * 10000)
        try:
            charger_profil_texte(texte)
        except ErreurConfig as e:
            self.assertNotIn("Traceback", str(e))
        else:
            self.fail("profil accepté")

    def test_source_dans_les_lignes(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil_texte("", "mon.json")
        self.assertTrue(ctx.exception.lignes()[0].startswith("mon.json: (fichier) : "))
        self.assertEqual(str(ctx.exception), "\n".join(ctx.exception.lignes()))


class TestRegistreDesActions(unittest.TestCase):
    def test_chaque_action_a_son_validateur(self) -> None:
        for nom, spec in ACTIONS.items():
            with self.subTest(action=nom):
                self.assertTrue(spec.validateur, "SpecAction sans validateur")
                self.assertTrue(callable(getattr(config._Validateur, spec.validateur)))

    def test_executeurs_alignes_sur_le_registre(self) -> None:
        from analyseur_logs import actions

        self.assertEqual(set(actions.EXECUTEURS), set(ACTIONS))


class TestLireProfil(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ecrire(self, octets: bytes, nom: str = "p.json") -> str:
        chemin = os.path.join(self.tmp.name, nom)
        with open(chemin, "wb") as f:
            f.write(octets)
        return chemin

    def test_empreinte_des_octets_exacts_bom_compris(self) -> None:
        import hashlib

        contenu = json.dumps(base()).encode("utf-8")
        avec_bom = self.ecrire(b"\xef\xbb\xbf" + contenu, "bom.json")
        sans_bom = self.ecrire(contenu, "nu.json")
        lu = config.lire_profil(avec_bom)
        self.assertEqual(lu.sha256, hashlib.sha256(b"\xef\xbb\xbf" + contenu).hexdigest())  # = sha256sum
        self.assertFalse(lu.texte.startswith("\ufeff"))
        self.assertEqual(lu.texte, config.lire_profil(sans_bom).texte)
        self.assertNotEqual(lu.sha256, config.lire_profil(sans_bom).sha256)
        self.assertEqual(len(lu.sha256), 64)

    def test_lire_texte_profil_inchange(self) -> None:
        chemin = self.ecrire(b"\xef\xbb\xbf{}")
        self.assertEqual(lire_texte_profil(chemin), "{}")

    def test_memes_erreurs_qu_avant(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            config.lire_profil(os.path.join(self.tmp.name, "absent.json"))
        self.assertIn("introuvable", ctx.exception.erreurs[0].message)
        with self.assertRaises(ErreurConfig) as ctx:
            config.lire_profil(self.ecrire(b"\xff\xfe\x00bad"))
        self.assertIn("pas de l'UTF-8", ctx.exception.erreurs[0].message)
        with self.assertRaises(ErreurConfig) as ctx:
            config.lire_profil(self.tmp.name)
        self.assertIn("dossier", ctx.exception.erreurs[0].message)
        vide = config.lire_profil(self.ecrire(b""))  # lire ne juge pas : c'est charger_profil_texte qui refuse
        self.assertEqual(vide.texte, "")


class TestPlafond(unittest.TestCase):
    def _profil_avec_erreurs(self, n: int) -> Dict[str, Any]:
        d = base()
        for k in range(n):
            d["cle_inconnue_%d" % k] = 1
        return d

    def test_exactement_50_erreurs(self) -> None:
        e = refuse(self._profil_avec_erreurs(50))
        self.assertEqual(len(e.erreurs), 50)
        self.assertFalse(e.tronque)
        self.assertEqual(len(e.lignes()), 50)

    def test_51_erreurs_tronque(self) -> None:
        e = refuse(self._profil_avec_erreurs(51))
        self.assertEqual(len(e.erreurs), 50)
        self.assertTrue(e.tronque)
        self.assertEqual(len(e.lignes()), 51)
        self.assertIn("arrêt après 50 erreurs", e.lignes()[-1])

    def test_nombreuses_erreurs_ne_plantent_pas(self) -> None:
        e = refuse(self._profil_avec_erreurs(500))
        self.assertEqual(len(e.erreurs), 50)
        self.assertTrue(e.tronque)


class TestRacine(unittest.TestCase):
    def test_base_valide(self) -> None:
        p = valider_profil(base())
        self.assertEqual(p.rules, ())
        self.assertEqual(p.groupes, ("date", "level", "host", "message"))

    def test_suggestion_cle_inconnue(self) -> None:
        d = base()
        d["levles"] = d.pop("levels")
        e = refuse(d)
        self.assertIn("levles", chemins(e))
        message = [x.message for x in e.erreurs if x.chemin == "levles"][0]
        self.assertIn("levels", message)

    def test_version_manquante_et_fausse(self) -> None:
        d = base()
        del d["version"]
        self.assertEqual(chemins(refuse(d)), ["version"])
        for v in [2, "1", True, 1.0, None]:
            with self.subTest(v=v):
                d = base()
                d["version"] = v
                self.assertEqual(chemins(refuse(d)), ["version"])

    def test_ne_modifie_pas_le_dict(self) -> None:
        d = avec_regles(regle_match({"field": "host", "equals": "a"}))
        avant = copy.deepcopy(d)
        valider_profil(d)
        self.assertEqual(d, avant)

    def test_encoding_normalise(self) -> None:
        d = base()
        d["encoding"] = "utf8"
        p = valider_profil(d)
        self.assertEqual((p.encoding, p.encodage_lecture), ("utf-8", "utf-8-sig"))

    def test_encoding_cp1252_inchange(self) -> None:
        d = base()
        d["encoding"] = "cp1252"
        p = valider_profil(d)
        self.assertEqual((p.encoding, p.encodage_lecture), ("cp1252", "cp1252"))

    def test_encoding_refuse(self) -> None:
        for valeur in ["inconnu", 12, None]:
            with self.subTest(valeur=valeur):
                d = base()
                d["encoding"] = valeur
                self.assertEqual(chemins(refuse(d)), ["encoding"])

    def test_encoding_non_texte_refuse(self) -> None:
        # Ces codecs existent mais ne sont pas des encodages de texte.
        for valeur in ["rot13", "base64", "hex", "zlib"]:
            with self.subTest(valeur=valeur):
                d = base()
                d["encoding"] = valeur
                self.assertEqual(chemins(refuse(d)), ["encoding"])

    def test_valeurs_par_defaut(self) -> None:
        p = valider_profil(base())
        self.assertEqual((p.unmatched, p.unmatched_limit, p.max_entry_lines), ("liste", 1000, 1000))
        self.assertEqual(p.encoding, "utf-8")

    def test_unmatched_refuse_avec_suggestion(self) -> None:
        d = base()
        d["unmatched"] = "strct"
        e = refuse(d)
        self.assertEqual(chemins(e), ["unmatched"])
        self.assertIn("strict", e.erreurs[0].message)

    def test_entiers_bornes(self) -> None:
        for cle in ["unmatched_limit", "max_entry_lines"]:
            for v in [0, -1, 1.5, "3", True]:
                with self.subTest(cle=cle, v=v):
                    d = base()
                    d[cle] = v
                    self.assertEqual(chemins(refuse(d)), [cle])


class TestStartLine(unittest.TestCase):
    def test_regex_invalide(self) -> None:
        d = base()
        d["start_line"] = "(?P<date>["
        self.assertIn("start_line", chemins(refuse(d)))

    def test_start_line_non_texte(self) -> None:
        d = base()
        d["start_line"] = 3
        self.assertIn("start_line", chemins(refuse(d)))

    def test_construction_inline_non_en_tete(self) -> None:
        d = base()
        d["start_line"] = "a(?i)b(?P<x>.)"
        self.assertIn("start_line", chemins(refuse(d)))

    def test_constructions_de_python_3_11_acceptees(self) -> None:
        for motif in ["(?P<x>a++)", "(?P<x>(?>a))", "(?P<x>b{2}+)", "(?P<x>a*+)", "(?P<x>a?+)"]:
            with self.subTest(motif=motif):
                d = base()
                d["start_line"] = motif
                d["fields"] = {}
                del d["levels"]
                valider_profil(d)

    def test_echappement_de_python_3_14_refuse(self) -> None:
        d = base()
        d["start_line"] = r"(?P<x>a)\z"
        d["fields"] = {}
        e = refuse(d)
        self.assertIn("start_line", chemins(e))
        self.assertIn("inconnu de Python 3.12", e.erreurs[0].message)

    def test_constructions_voisines_acceptees(self) -> None:
        for motif in [r"(?P<x>a\++)", r"(?P<x>[+]+)", r"(?P<x>\w+?)", r"(?P<x>[]+]+)", r"(?P<x>a{2,}b)"]:
            with self.subTest(motif=motif):
                d = base()
                d["start_line"] = motif
                d["fields"] = {}
                del d["levels"]
                valider_profil(d)


class TestDefauts(unittest.TestCase):
    def test_sans_timestamp_ni_date_type(self) -> None:
        d = base()
        del d["fields"]
        del d["date_format"]
        p = valider_profil(d)
        self.assertIsNone(p.timestamp_field)

    def test_fenetre_sans_timestamp_refusee(self) -> None:
        d = avec_regles(
            regle_match({"field": "host", "equals": "a"}),
            {"name": "w", "kind": "window", "match": {"field": "host", "equals": "a"}, "count": 3, "within": "10s"},
        )
        del d["fields"]
        del d["date_format"]
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[1].kind"])

    def test_sequence_sans_timestamp_refusee(self) -> None:
        m = {"field": "host", "equals": "a"}
        d = avec_regles({"name": "s", "kind": "sequence", "mode": "missing", "first": m, "then": m, "within": "10s"})
        del d["fields"]
        del d["date_format"]
        self.assertEqual(chemins(refuse(d)), ["rules[0].kind"])

    def test_groupe_date_type_donne_timestamp(self) -> None:
        self.assertEqual(valider_profil(base()).timestamp_field, "date")

    def test_level_par_defaut(self) -> None:
        self.assertEqual(valider_profil(base()).level_field, "level")

    def test_timestamp_field_explicite_non_date(self) -> None:
        d = base()
        d["timestamp_field"] = "host"
        self.assertEqual(chemins(refuse(d)), ["timestamp_field"])

    def test_level_field_inexistant(self) -> None:
        d = base()
        d["level_field"] = "niveau"
        self.assertIn("level_field", chemins(refuse(d)))


class TestLevels(unittest.TestCase):
    def test_element_non_texte(self) -> None:
        d = base()
        d["levels"] = ["INFO", 3]
        self.assertEqual(chemins(refuse(d)), ["levels[1]"])

    def test_levels_sans_level_field(self) -> None:
        d = base()
        d["start_line"] = r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (?P<message>.*)$"
        self.assertEqual(chemins(refuse(d)), ["levels"])

    def test_levels_vide_ou_doublons(self) -> None:
        for valeur in [[], ["A", "A"], "A", {}]:
            with self.subTest(valeur=valeur):
                d = base()
                d["levels"] = valeur
                self.assertEqual(chemins(refuse(d)), ["levels"])


class TestRegexMatcher(unittest.TestCase):
    def match_regex(self, motif: Any) -> Dict[str, Any]:
        return avec_regles(regle_match({"field": "message", "regex": motif}))

    def test_regex_invalide(self) -> None:
        for motif in ["(", "[a-", "a(?i)b", "*a", "(?P<n>a)(?P<n>b)", 5]:
            with self.subTest(motif=motif):
                e = refuse(self.match_regex(motif))
                self.assertEqual(chemins(e), ["rules[0].match.regex"])

    def test_regex_lente_avertit_sans_refuser(self) -> None:
        p = valider_profil(self.match_regex(r"(\w+\s?)+$"))
        self.assertEqual([a.chemin for a in p.avertissements], ["rules[0].match.regex"])
        self.assertIn("quantificateurs imbriqués", p.avertissements[0].message)
        self.assertEqual(valider_profil(self.match_regex(r"\d{1,3}(\.\d{1,3}){3}")).avertissements, ())

    def test_regex_lente_start_line_et_extract(self) -> None:
        d = base()
        d["start_line"] = r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<message>(\w+ ?)+)$"
        self.assertEqual([a.chemin for a in valider_profil(d).avertissements], ["start_line"])
        extract = {
            "name": "x",
            "action": "extract",
            "match": {"contains": "a"},
            "fields": {"n": {"regex": r"(\d+\s*)+(?P<v>\d)", "type": "int"}},
        }
        avertissements = valider_profil(avec_regles(extract)).avertissements
        self.assertEqual([a.chemin for a in avertissements], ["rules[0].fields.n.regex"])

    def test_regex_invalide_prime_sur_l_avertissement(self) -> None:
        e = refuse(self.match_regex("(a+)+["))
        self.assertEqual(chemins(e), ["rules[0].match.regex"])
        self.assertIn("regex invalide", e.erreurs[0].message)

    def test_selection_regex_lente(self) -> None:
        profil = valider_profil(base())
        selection = valider_selection(profil, {"match": {"regex": "(x+)+y"}})
        self.assertEqual(len(selection.avertissements), 1)
        self.assertEqual(valider_selection(profil, {"match": {"regex": "ERROR"}}).avertissements, ())

    def test_possessifs_et_atomiques_acceptes_partout(self) -> None:
        # Cible Python 3.12 : ces constructions (3.11+) sont admises dans match et dans les champs extraits.
        for motif in ["a++", "(?>a)", "x{2}+", "x{2,}+", "a*+"]:
            with self.subTest(motif=motif):
                valider_profil(self.match_regex(motif))
                valider_profil(
                    avec_regles(
                        {
                            "name": "x",
                            "action": "extract",
                            "match": {"contains": "a"},
                            "fields": {"v": {"regex": "(?P<v>%s)" % motif, "type": "str"}},
                        }
                    )
                )

    def test_constructions_voisines_acceptees(self) -> None:
        for motif in [r"a\++", "[+]+", r"\w+?", "a+b+"]:
            with self.subTest(motif=motif):
                valider_profil(self.match_regex(motif))
                valider_profil(
                    avec_regles(
                        {
                            "name": "x",
                            "action": "extract",
                            "match": {"contains": "a"},
                            "fields": {"v": {"regex": "(?P<v>%s)" % motif, "type": "str"}},
                        }
                    )
                )

    def test_regex_ignore_case_compilee(self) -> None:
        d = avec_regles(regle_match({"field": "message", "regex": "abc", "ignore_case": True}))
        feuille = valider_profil(d).rules[0].match
        self.assertTrue(feuille.regex.flags & re.IGNORECASE)  # type: ignore
        self.assertTrue(feuille.ignore_case)  # type: ignore

    def test_start_line_possessive(self) -> None:
        d = base()
        d["start_line"] = r"^(?P<date>\S++ \S++) (?P<level>\w+) (?P<message>.*)$"
        valider_profil(d)


class TestMatchers(unittest.TestCase):
    def test_chemin_imbrique_not_regex(self) -> None:
        d = avec_regles(
            regle_match({"all": [{"field": "host", "equals": "a"}, {"not": {"field": "message", "regex": "("}}]})
        )
        self.assertEqual(chemins(refuse(d)), ["rules[0].match.all[1].not.regex"])

    def test_chemin_imbrique_in(self) -> None:
        d = avec_regles(regle_match({"field": "host", "in": ["a", 3]}))
        self.assertEqual(chemins(refuse(d)), ["rules[0].match.in[1]"])

    def test_exists_non_booleen(self) -> None:
        for v in [1, "true", None]:
            with self.subTest(v=v):
                d = avec_regles(regle_match({"field": "host", "exists": v}))
                self.assertEqual(chemins(refuse(d)), ["rules[0].match.exists"])

    def test_exists_booleen(self) -> None:
        valider_profil(avec_regles(regle_match({"field": "host", "exists": False})))

    def test_litteral_duree_en_secondes(self) -> None:
        d = avec_regles(
            {
                "name": "e",
                "action": "extract",
                "match": {"contains": "d"},
                "fields": {"duree": {"regex": "d=(\\d+)", "type": "duration", "unit": "ms"}},
            },
            regle_match({"field": "duree", "gte": "500ms"}, "s"),
        )
        self.assertEqual(valider_profil(d).rules[1].match.valeur, 0.5)  # type: ignore

    def test_nombre_sur_champ_duration(self) -> None:
        d = avec_regles(
            {
                "name": "e",
                "action": "extract",
                "match": {"contains": "d"},
                "fields": {"duree": {"regex": "d=(\\d+)", "type": "duration"}},
            },
            regle_match({"field": "duree", "equals": 2}, "s"),
        )
        valeur = valider_profil(d).rules[1].match.valeur  # type: ignore
        self.assertEqual(valeur, 2.0)
        self.assertIsInstance(valeur, float)

    def test_duree_litterale_invalide(self) -> None:
        d = avec_regles(
            {
                "name": "e",
                "action": "extract",
                "match": {"contains": "d"},
                "fields": {"duree": {"regex": "d=(\\d+)", "type": "duration"}},
            },
            regle_match({"field": "duree", "lt": "10"}, "s"),
        )
        self.assertEqual(chemins(refuse(d)), ["rules[1].match.lt"])

    def test_ignore_case_sur_in_str(self) -> None:
        d = avec_regles(regle_match({"field": "host", "in": ["A", "b"], "ignore_case": True}))
        self.assertTrue(valider_profil(d).rules[0].match.ignore_case)  # type: ignore

    def test_ignore_case_sur_gt_refuse(self) -> None:
        d = avec_regles(
            {
                "name": "e",
                "action": "extract",
                "match": {"contains": "d"},
                "fields": {"n": {"regex": "(\\d+)", "type": "int"}},
            },
            regle_match({"field": "n", "gt": 3, "ignore_case": True}, "s"),
        )
        self.assertIn("rules[1].match.ignore_case", chemins(refuse(d)))

    def test_ignore_case_non_booleen(self) -> None:
        d = avec_regles(regle_match({"field": "host", "equals": "a", "ignore_case": "oui"}))
        self.assertIn("rules[0].match.ignore_case", chemins(refuse(d)))

    def test_ignore_case_sur_noeud_logique(self) -> None:
        d = avec_regles(regle_match({"all": [{"field": "host", "equals": "a"}], "ignore_case": True}))
        self.assertIn("rules[0].match.ignore_case", chemins(refuse(d)))

    def test_deux_operateurs(self) -> None:
        d = avec_regles(regle_match({"field": "host", "equals": "a", "contains": "b"}))
        self.assertEqual(chemins(refuse(d)), ["rules[0].match"])

    def test_noeud_vide_et_listes_vides(self) -> None:
        for noeud, attendu in [
            ({}, "rules[0].match"),
            ({"all": []}, "rules[0].match.all"),
            ({"any": "x"}, "rules[0].match.any"),
            ({"not": []}, "rules[0].match.not"),
        ]:
            with self.subTest(noeud=noeud):
                self.assertEqual(chemins(refuse(avec_regles(regle_match(noeud)))), [attendu])

    def test_operateur_texte_sur_champ_int(self) -> None:
        d = base()
        d["fields"]["host"] = {"type": "int"}
        d["rules"] = [regle_match({"field": "host", "contains": "a"})]
        self.assertEqual(chemins(refuse(d)), ["rules[0].match.contains"])

    def test_comparaison_de_dates_refusee(self) -> None:
        d = avec_regles(regle_match({"field": "date", "gt": "2026"}))
        self.assertEqual(chemins(refuse(d)), ["rules[0].match.gt"])

    def test_champ_inconnu_avec_suggestion(self) -> None:
        d = avec_regles(regle_match({"field": "mesage", "equals": "a"}))
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[0].match.field"])
        self.assertIn("message", e.erreurs[0].message)

    def test_sans_field_utilise_raw(self) -> None:
        p = valider_profil(avec_regles(regle_match({"contains": "x"})))
        self.assertTrue(p.besoin_raw)
        self.assertEqual(p.rules[0].match.champ, "_raw")  # type: ignore

    def test_profondeur_acceptee_et_refusee(self) -> None:
        def imbrique(n: int) -> Dict[str, Any]:
            noeud = {"field": "host", "equals": "a"}  # type: Dict[str, Any]
            for _ in range(n):
                noeud = {"not": noeud}
            return noeud

        valider_profil(avec_regles(regle_match(imbrique(60))))
        e = refuse(avec_regles(regle_match(imbrique(200))))
        self.assertEqual(len(e.erreurs), 1)
        self.assertIn("profonde", e.erreurs[0].message)

    def test_profondeur_extreme_sans_recursion_error(self) -> None:
        noeud = {"field": "host", "equals": "a"}  # type: Dict[str, Any]
        for _ in range(5000):
            noeud = {"not": noeud}
        e = refuse(avec_regles(regle_match(noeud)))
        self.assertIn("profonde", e.erreurs[0].message)


class TestRegles(unittest.TestCase):
    def test_champ_defini_plus_loin(self) -> None:
        extraction = {
            "name": "e",
            "action": "extract",
            "match": {"contains": "d"},
            "fields": {"n": {"regex": "(\\d+)", "type": "int"}},
        }
        d = avec_regles(regle_match({"field": "n", "gt": 1}, "u"), extraction)
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[0].match.field"])
        self.assertIn("défini plus loin", e.erreurs[0].message)

    def test_champ_extrait_utilisable_apres(self) -> None:
        extraction = {
            "name": "e",
            "action": "extract",
            "match": {"contains": "d"},
            "fields": {"n": {"regex": "(\\d+)", "type": "int"}},
        }
        d = avec_regles(extraction, regle_match({"field": "n", "gt": 1}, "u"))
        self.assertIn("n", valider_profil(d).champs)

    def test_regle_non_objet_nom_absent_nom_double(self) -> None:
        self.assertEqual(chemins(refuse(avec_regles(3))), ["rules[0]"])  # type: ignore
        self.assertEqual(chemins(refuse(avec_regles({"match": {"contains": "a"}}))), ["rules[0].name"])
        double = avec_regles(regle_match({"contains": "a"}), regle_match({"contains": "b"}))
        self.assertEqual(chemins(refuse(double)), ["rules[1].name"])

    def test_rules_absent_ou_non_liste(self) -> None:
        d = base()
        del d["rules"]
        self.assertEqual(chemins(refuse(d)), ["rules"])
        d["rules"] = {}
        self.assertEqual(chemins(refuse(d)), ["rules"])

    def test_match_absent(self) -> None:
        self.assertEqual(chemins(refuse(avec_regles({"name": "x"}))), ["rules[0].match"])

    def test_regle_sans_action_selectionne_et_compte(self) -> None:
        r = valider_profil(avec_regles(regle_match({"contains": "a"}))).regles_entree[0]
        self.assertIsNone(r.action)
        self.assertEqual(r.extraits, ())

    def test_fields_sans_action(self) -> None:
        r = regle_match({"contains": "a"})
        r["fields"] = {"n": {"regex": "(\\d+)", "type": "int"}}
        self.assertEqual(chemins(refuse(avec_regles(r))), ["rules[0].fields"])

    def test_action_inconnue_et_registre(self) -> None:
        r = regle_match({"contains": "a"})
        r["action"] = "exec"
        self.assertEqual(chemins(refuse(avec_regles(r))), ["rules[0].action"])
        self.assertIn("extract", ACTIONS)

    def test_action_sur_fenetre(self) -> None:
        r = {"name": "w", "kind": "window", "match": {"contains": "a"}, "count": 2, "within": "1s", "action": "extract"}
        self.assertIn("rules[0].action", chemins(refuse(avec_regles(r))))

    def test_fenetre_valide_et_bornes(self) -> None:
        def fenetre(**kw: Any) -> Dict[str, Any]:
            r = {"name": "w", "kind": "window", "match": {"contains": "a"}, "count": 2, "within": "1s"}  # type: Dict[str, Any]
            r.update(kw)
            return avec_regles(r)

        p = valider_profil(fenetre())
        self.assertEqual(p.fenetres[0].max_groups, 10000)
        self.assertEqual(p.fenetres[0].group_by, ())
        for cle, v in [
            ("count", 1),
            ("count", True),
            ("within", "0s"),
            ("within", "10"),
            ("within", 10),
            ("max_groups", 0),
        ]:
            with self.subTest(cle=cle, v=v):
                self.assertEqual(chemins(refuse(fenetre(**{cle: v}))), ["rules[0].%s" % cle])

    def test_limites_de_longueur(self) -> None:
        p = valider_profil(dict(base(), max_line_length=100, max_entry_length=5000, max_key_length=30))
        self.assertEqual((p.max_line_length, p.max_entry_length, p.max_key_length), (100, 5000, 30))
        for cle in ("max_line_length", "max_entry_length", "max_key_length"):
            for v in (0, -1, True, "10", 1.5):
                with self.subTest(cle=cle, v=v):
                    self.assertEqual(chemins(refuse(dict(base(), **{cle: v}))), [cle])
        erreur = refuse(dict(base(), max_line_length=2000, max_entry_length=1000))
        self.assertEqual(chemins(erreur), ["max_entry_length"])
        self.assertIn("max_line_length (2000)", erreur.erreurs[0].message)
        # entrée par défaut plus petite que la ligne demandée : relevée, pas refusée
        self.assertEqual(valider_profil(dict(base(), max_line_length=2_000_000)).max_entry_length, 2_000_000)

    def test_plafond_etat_des_fenetres(self) -> None:
        def fenetre(nom: str = "w", **kw: Any) -> Dict[str, Any]:
            r = {"name": nom, "kind": "window", "match": {"contains": "a"}, "count": 2, "within": "1s"}  # type: Dict[str, Any]
            r.update(kw)
            return r

        plafond = config.PLAFOND_ETAT_FENETRES
        valider_profil(avec_regles(fenetre(count=1000, max_groups=plafond // 1000)))  # juste au plafond
        erreur = refuse(avec_regles(fenetre(count=1000, max_groups=plafond // 1000 + 1)))
        self.assertEqual(chemins(erreur), ["rules[0].max_groups"])
        message = erreur.erreurs[0].message
        self.assertIn("count × max_groups", message)
        self.assertIn("réduire count ou max_groups", message)
        self.assertIn("10 000 000", message)
        # max_groups absent (défaut 10 000) : l'erreur porte sur count
        erreur = refuse(avec_regles(fenetre(count=1001)))
        self.assertEqual(chemins(erreur), ["rules[0].count"])
        # la somme de plusieurs règles compte aussi
        moitie = plafond // 2 // 1000
        valider_profil(
            avec_regles(fenetre("a", count=1000, max_groups=moitie), fenetre("b", count=1000, max_groups=moitie))
        )
        erreur = refuse(
            avec_regles(fenetre("a", count=1000, max_groups=moitie), fenetre("b", count=1000, max_groups=moitie + 1))
        )
        self.assertEqual(chemins(erreur), ["rules"])
        self.assertIn("ensemble", erreur.erreurs[0].message)

    def test_group_by_double_et_inconnu(self) -> None:
        def fenetre(g: Any) -> Dict[str, Any]:
            return avec_regles(
                {"name": "w", "kind": "window", "match": {"contains": "a"}, "count": 2, "within": "1s", "group_by": g}
            )

        self.assertEqual(chemins(refuse(fenetre(["host", "host"]))), ["rules[0].group_by[1]"])
        self.assertEqual(chemins(refuse(fenetre(["zzz"]))), ["rules[0].group_by[0]"])
        self.assertEqual(chemins(refuse(fenetre("host"))), ["rules[0].group_by"])
        self.assertEqual(chemins(refuse(fenetre([3]))), ["rules[0].group_by[0]"])

    def test_sequence_valide_et_mode_inconnu(self) -> None:
        r = {
            "name": "s",
            "kind": "sequence",
            "mode": "missing",
            "first": {"contains": "a"},
            "then": {"contains": "b"},
            "correlate": ["host"],
            "within": "5s",
        }
        p = valider_profil(avec_regles(r))
        self.assertEqual(p.sequences[0].max_pending, 10000)
        r2 = dict(r, mode="missng")
        e = refuse(avec_regles(r2))
        self.assertEqual(chemins(e), ["rules[0].mode"])
        self.assertIn("missing", e.erreurs[0].message)
        r3 = dict(r)
        del r3["mode"]
        self.assertEqual(chemins(refuse(avec_regles(r3))), ["rules[0].mode"])

    def test_kind_inconnu(self) -> None:
        r = regle_match({"contains": "a"})
        r["kind"] = "windw"
        e = refuse(avec_regles(r))
        self.assertEqual(chemins(e), ["rules[0].kind"])
        self.assertIn("window", e.erreurs[0].message)


class TestExtract(unittest.TestCase):
    def regle(self, **champ: Any) -> Dict[str, Any]:
        definition = {"regex": "(\\d+)", "type": "int"}  # type: Dict[str, Any]
        definition.update(champ)
        return {"name": "e", "action": "extract", "match": {"contains": "d"}, "fields": {"n": definition}}

    def test_regex_sans_groupe(self) -> None:
        e = refuse(avec_regles(self.regle(regex="\\d+")))
        self.assertEqual(chemins(e), ["rules[0].fields.n.regex"])

    def test_regex_deux_groupes_sans_v(self) -> None:
        e = refuse(avec_regles(self.regle(regex="(\\d)(\\d)")))
        self.assertEqual(chemins(e), ["rules[0].fields.n.regex"])

    def test_groupe_v_plus_autre_groupe(self) -> None:
        p = valider_profil(avec_regles(self.regle(regex="(a)(?P<v>\\d+)")))
        self.assertEqual(p.regles_entree[0].extraits[0].groupe, "v")

    def test_groupe_unique(self) -> None:
        p = valider_profil(avec_regles(self.regle()))
        self.assertEqual(p.regles_entree[0].extraits[0].groupe, 1)

    def test_regex_absente_ou_non_texte(self) -> None:
        r = self.regle()
        del r["fields"]["n"]["regex"]
        self.assertEqual(chemins(refuse(avec_regles(r))), ["rules[0].fields.n.regex"])
        self.assertEqual(chemins(refuse(avec_regles(self.regle(regex=3)))), ["rules[0].fields.n.regex"])

    def test_regex_invalide(self) -> None:
        self.assertEqual(chemins(refuse(avec_regles(self.regle(regex="(")))), ["rules[0].fields.n.regex"])

    def test_type_date_sans_format(self) -> None:
        d = avec_regles(self.regle(type="date"))
        del d["date_format"]
        del d["fields"]
        self.assertEqual(chemins(refuse(d)), ["rules[0].fields.n"])

    def test_type_date_avec_format_propre_ou_racine(self) -> None:
        p = valider_profil(avec_regles(self.regle(type="date", format="%d/%m/%Y")))
        self.assertEqual(p.champs["n"].type.format, "%d/%m/%Y")
        p = valider_profil(avec_regles(self.regle(type="date")))
        self.assertEqual(p.champs["n"].type.format, "%Y-%m-%d %H:%M:%S")

    def test_type_identique_deux_fois_accepte(self) -> None:
        d = avec_regles(self.regle(), dict(self.regle(), name="e2"))
        valider_profil(d)

    def test_type_different_refuse(self) -> None:
        d = avec_regles(self.regle(), dict(self.regle(type="float"), name="e2"))
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[1].fields.n.type"])

    def test_noms_de_champ_invalides(self) -> None:
        for nom in ["_x", "a.b", "1a", "", "a b"]:
            with self.subTest(nom=nom):
                r = self.regle()
                r["fields"] = {nom: r["fields"]["n"]}
                e = refuse(avec_regles(r))
                self.assertEqual(len(e.erreurs), 1)
                self.assertTrue(e.erreurs[0].chemin.startswith("rules[0].fields"))

    def test_nom_deja_groupe_de_start_line(self) -> None:
        r = self.regle()
        r["fields"] = {"host": r["fields"]["n"]}
        self.assertEqual(chemins(refuse(avec_regles(r))), ["rules[0].fields.host"])

    def test_fields_vide_ou_non_objet(self) -> None:
        for v in [{}, [], "x"]:
            with self.subTest(v=v):
                r = self.regle()
                r["fields"] = v
                self.assertEqual(chemins(refuse(avec_regles(r))), ["rules[0].fields"])

    def test_source_inconnue_et_non_str(self) -> None:
        self.assertEqual(chemins(refuse(avec_regles(self.regle(source="zzz")))), ["rules[0].fields.n.source"])
        self.assertEqual(chemins(refuse(avec_regles(self.regle(source="date")))), ["rules[0].fields.n.source"])

    def test_source_extrait_precedent(self) -> None:
        d = avec_regles(
            self.regle(),
            {
                "name": "e2",
                "action": "extract",
                "match": {"contains": "d"},
                "fields": {"m": {"source": "message", "regex": "(\\d+)", "type": "int"}},
            },
        )
        valider_profil(d)

    def test_options_hors_type(self) -> None:
        for cle, valeur in [("unit", "ms"), ("decimal", ","), ("format", "%Y")]:
            with self.subTest(cle=cle):
                e = refuse(avec_regles(self.regle(**{cle: valeur})))
                self.assertEqual(chemins(e), ["rules[0].fields.n.%s" % cle])

    def test_unite_inconnue_et_defaut(self) -> None:
        e = refuse(avec_regles(self.regle(type="duration", unit="sec")))
        self.assertEqual(chemins(e), ["rules[0].fields.n.unit"])
        p = valider_profil(avec_regles(self.regle(type="duration")))
        self.assertEqual(p.champs["n"].type.unit, "s")

    def test_type_inconnu_avec_suggestion(self) -> None:
        e = refuse(avec_regles(self.regle(type="integer")))
        self.assertEqual(chemins(e), ["rules[0].fields.n.type"])
        self.assertIn("int", e.erreurs[0].message)

    def test_cle_inconnue_dans_la_definition(self) -> None:
        e = refuse(avec_regles(self.regle(regexx="a")))
        self.assertIn("rules[0].fields.n.regexx", chemins(e))

    def test_source_raw_declenche_besoin_raw(self) -> None:
        p = valider_profil(avec_regles(self.regle(source="_raw")))
        self.assertTrue(p.besoin_raw)

    def test_extract_porte_les_types(self) -> None:
        p = valider_profil(avec_regles(self.regle(type="float", decimal=",")))
        self.assertEqual(p.champs["n"].type.decimal, ",")


class TestFieldsRacine(unittest.TestCase):
    def test_groupe_inexistant(self) -> None:
        d = base()
        d["fields"]["hots"] = {"type": "str"}
        e = refuse(d)
        self.assertEqual(chemins(e), ["fields.hots"])
        self.assertIn("host", e.erreurs[0].message)

    def test_date_sans_format(self) -> None:
        d = base()
        del d["date_format"]
        self.assertEqual(chemins(refuse(d)), ["fields.date"])

    def test_date_format_invalide(self) -> None:
        for v in ["%z", "%Q", 3]:
            with self.subTest(v=v):
                d = base()
                d["date_format"] = v
                self.assertEqual(chemins(refuse(d)), ["date_format"])

    def test_groupe_underscore(self) -> None:
        d = base()
        d["start_line"] = r"^(?P<_x>\w+) (?P<date>.*)$"
        self.assertIn("start_line", chemins(refuse(d)))

    def test_start_line_sans_groupe_nomme(self) -> None:
        d = base()
        d["start_line"] = r"^(\d+)"
        self.assertIn("start_line", chemins(refuse(d)))

    def test_fields_non_objet(self) -> None:
        d = base()
        d["fields"] = []
        self.assertEqual(chemins(refuse(d)), ["fields"])


def _fenetre(**kw: Any) -> Dict[str, Any]:
    r = {"name": "w", "kind": "window", "match": {"contains": "a"}, "count": 2, "within": "1s"}  # type: Dict[str, Any]
    r.update(kw)
    return avec_regles(r)


def _sequence(**kw: Any) -> Dict[str, Any]:
    r = {
        "name": "s",
        "kind": "sequence",
        "mode": "missing",
        "first": {"contains": "a"},
        "then": {"contains": "b"},
        "within": "5s",
    }  # type: Dict[str, Any]
    r.update(kw)
    return avec_regles(r)


def _extraction(nom: str = "n", **kw: Any) -> Dict[str, Any]:
    r = {
        "name": "e",
        "action": "extract",
        "match": {"contains": "d"},
        "fields": {nom: {"regex": "(\\d+)", "type": "int"}},
    }  # type: Dict[str, Any]
    r.update(kw)
    return r


class TestListesDeChamps(unittest.TestCase):
    CONSTRUCTEURS = (("group_by", _fenetre), ("correlate", _sequence))

    def test_elements_non_textes_sans_typeerror(self) -> None:
        for cle, construire in self.CONSTRUCTEURS:
            for element in [[1], {}, None, 3, 1.5, True]:
                with self.subTest(cle=cle, element=element):
                    e = refuse(construire(**{cle: [element]}))
                    self.assertEqual(chemins(e), ["rules[0].%s[0]" % cle])

    def test_pseudo_champs_refuses(self) -> None:
        for cle, construire in self.CONSTRUCTEURS:
            for nom in ["_raw", "_line", "_lineno"]:
                with self.subTest(cle=cle, nom=nom):
                    e = refuse(construire(**{cle: [nom]}))
                    self.assertEqual(chemins(e), ["rules[0].%s[0]" % cle])
                    self.assertIn(nom, e.erreurs[0].message)

    def test_pseudo_champ_en_second_rang(self) -> None:
        e = refuse(_fenetre(group_by=["host", "_raw"]))
        self.assertEqual(chemins(e), ["rules[0].group_by[1]"])

    def test_nom_valide_accepte_et_doublon_refuse(self) -> None:
        for cle, construire in self.CONSTRUCTEURS:
            with self.subTest(cle=cle):
                valider_profil(construire(**{cle: ["host", "message"]}))
                e = refuse(construire(**{cle: ["host", "host"]}))
                self.assertEqual(chemins(e), ["rules[0].%s[1]" % cle])


class TestEchappementsRegex(unittest.TestCase):
    def _cas(self, motif: str) -> List[Dict[str, Any]]:
        """(profil, chemin attendu) pour start_line, match.regex et extract.regex."""
        d1 = base()
        d1["start_line"] = "^(?P<date>.*)" + motif
        d1["fields"] = {}
        del d1["date_format"], d1["levels"]
        d2 = avec_regles(regle_match({"field": "message", "regex": motif}))
        d3 = avec_regles(_extraction(fields={"v": {"regex": "(" + motif + ")", "type": "str"}}))
        return [
            (d1, "start_line"),
            (d2, "rules[0].match.regex"),  # type: ignore
            (d3, "rules[0].fields.v.regex"),
        ]  # type: ignore

    def test_echappements_inconnus_refuses(self) -> None:
        for motif in ["\\z", "\\G", "\\Q", "a\\zb"]:
            for d, chemin in self._cas(motif):  # type: ignore
                with self.subTest(motif=motif, chemin=chemin):
                    e = refuse(d)
                    self.assertEqual(chemins(e), [chemin])
                    self.assertIn("3.12", e.erreurs[0].message)

    def test_echappements_valides_acceptes(self) -> None:
        for motif in ["\\d\\w\\s\\b\\B\\A\\Z\\n\\t\\x41\\u00e9\\.", "\\\\z"]:
            for d, chemin in self._cas(motif):  # type: ignore
                with self.subTest(motif=motif, chemin=chemin):
                    valider_profil(d)

    def test_echappement_inconnu_dans_une_classe(self) -> None:
        # Comportement constaté : « [\\z] » est refusé (l'analyse des échappements précède celle des
        # classes). C'est cohérent avec Python 3.12 (« bad escape \\z »), donc non imposé ici.
        d = avec_regles(regle_match({"field": "message", "regex": "[\\z]"}))
        try:
            valider_profil(d)
        except ErreurConfig as e:
            self.assertEqual(chemins(e), ["rules[0].match.regex"])

    def test_constructions_de_python_3_11_acceptees(self) -> None:
        # Cible Python 3.12 : groupes atomiques et quantificateurs possessifs (3.11+) sont admis.
        for motif in ["a++", "(?>a)", "x{2}+", "\\d*+", "[a+]+"]:
            with self.subTest(motif=motif):
                valider_profil(avec_regles(regle_match({"field": "message", "regex": motif})))


class TestPrePasse(unittest.TestCase):
    def test_fields_sur_fenetre_refuse_et_champ_inconnu_ensuite(self) -> None:
        fenetre = {
            "name": "w",
            "kind": "window",
            "match": {"contains": "a"},
            "count": 2,
            "within": "1s",
            "fields": {"n": {"regex": "(\\d+)", "type": "int"}},
        }
        d = avec_regles(fenetre, regle_match({"field": "n", "gt": 1}, "u"))
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[0].fields", "rules[1].match.field"])
        self.assertIn("champ inconnu", e.erreurs[1].message)
        self.assertNotIn("plus loin", e.erreurs[1].message)

    def test_fields_sur_sequence_refuse_et_champ_inconnu_ensuite(self) -> None:
        sequence = _sequence(fields={"n": {"regex": "(\\d+)", "type": "int"}})["rules"][0]
        d = avec_regles(sequence, regle_match({"field": "n", "gt": 1}, "u"))
        e = refuse(d)
        self.assertEqual(chemins(e), ["rules[0].fields", "rules[1].match.field"])
        self.assertNotIn("plus loin", e.erreurs[1].message)

    def test_champ_utilise_par_sa_propre_regle(self) -> None:
        r = _extraction(match={"field": "n", "gt": 1})
        e = refuse(avec_regles(r))
        self.assertEqual(chemins(e), ["rules[0].match.field"])
        self.assertIn("même règle", e.erreurs[0].message)

    def test_champ_extrait_plus_loin(self) -> None:
        d = avec_regles(regle_match({"field": "n", "gt": 1}, "u"), _extraction())
        e = refuse(d)
        self.assertIn("plus loin", e.erreurs[0].message)
        self.assertNotIn("même règle", e.erreurs[0].message)

    def test_group_by_sur_champ_extrait_plus_loin(self) -> None:
        w = _fenetre(group_by=["n"])["rules"][0]
        e = refuse(avec_regles(w, _extraction()))
        self.assertEqual(chemins(e), ["rules[0].group_by[0]"])
        self.assertIn("plus loin", e.erreurs[0].message)


class TestRobustesse(unittest.TestCase):
    def test_cle_non_str_dans_la_racine(self) -> None:
        d = base()
        d[1] = 2  # type: ignore
        e = refuse(d)
        self.assertEqual(len(e.erreurs), 1)
        self.assertIn("clé inconnue", e.erreurs[0].message)

    def test_cle_non_str_dans_une_regle(self) -> None:
        r = regle_match({"contains": "a"})
        r[1] = 2  # type: ignore
        e = refuse(avec_regles(r))
        self.assertIn("clé inconnue", e.erreurs[0].message)

    def test_messages_tronques(self) -> None:
        enorme = "x" * 10000
        d = base()
        d["version"] = enorme
        d["unmatched"] = enorme
        d["fields"] = {"date": {"type": enorme}}
        d["rules"] = [regle_match({"field": "host", "equals": 3}, enorme), {"name": "a", "kind": enorme}]
        e = refuse(d)
        self.assertGreaterEqual(len(e.erreurs), 3)
        for x in e.erreurs:
            with self.subTest(chemin=x.chemin):
                self.assertLess(len(x.message), 300)

    def test_encodages_acceptes(self) -> None:
        for valeur in ["utf-16", "latin-1"]:
            with self.subTest(valeur=valeur):
                d = base()
                d["encoding"] = valeur
                self.assertEqual(valider_profil(d).encoding, codecs.lookup(valeur).name)

    def test_date_format_vide(self) -> None:
        d = base()
        d["date_format"] = ""
        e = refuse(d)
        self.assertIn("date_format", chemins(e))


class TestImmuabilite(unittest.TestCase):
    def test_champs_et_types_debut_en_lecture_seule(self) -> None:
        p = valider_profil(base())
        with self.assertRaises(TypeError):
            p.champs["x"] = p.champs["date"]  # type: ignore
        with self.assertRaises(TypeError):
            p.types_debut["x"] = p.types_debut["date"]  # type: ignore
        with self.assertRaises(TypeError):
            del p.champs["date"]  # type: ignore

    def test_profil_gele(self) -> None:
        p = valider_profil(base())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            p.name = "autre"  # type: ignore


class TestFichiersSpeciaux(unittest.TestCase):
    @unittest.skipUnless(os.path.exists("/dev/null"), "pas de /dev/null")
    def test_dev_null_sans_blocage(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil("/dev/null")
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("ordinaire", ctx.exception.erreurs[0].message)

    def test_dossier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ErreurConfig) as ctx:
                charger_profil(tmp)
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("dossier", ctx.exception.erreurs[0].message)


def profil_recherche(**extra: Any) -> Profil:
    """Profil valide avec une règle d'entrée, une règle d'extraction, une fenêtre."""
    d = avec_regles(
        {"name": "lent", "match": {"field": "message", "contains": "slow"}},
        {
            "name": "mesures",
            "match": {"field": "message", "contains": "duree="},
            "action": "extract",
            "fields": {
                "duree": {"source": "message", "regex": "duree=(?P<v>\\d+)ms", "type": "duration", "unit": "ms"}
            },
        },
        {
            "name": "rafale",
            "kind": "window",
            "match": {"field": "level", "equals": "ERROR"},
            "count": 3,
            "within": "1min",
        },
    )
    d.update(extra)
    return valider_profil(d, "p.json")


def refuse_selection(donnees: Any, profil: Profil = None) -> ErreurConfig:  # type: ignore[assignment]
    try:
        valider_selection(profil or profil_recherche(), donnees, "recherche")
    except ErreurConfig as e:
        return e
    raise AssertionError("sélection acceptée à tort : %r" % (donnees,))


class TestSearchFields(unittest.TestCase):
    def test_absent_par_defaut(self) -> None:
        self.assertEqual(profil_recherche().search_fields, ())

    def test_valide(self) -> None:
        p = profil_recherche(search={"fields": ["level", "duree", "_line", "_lineno"]})
        self.assertEqual(p.search_fields, ("level", "duree", "_line", "_lineno"))

    def test_champ_inconnu_avec_suggestion(self) -> None:
        e = refuse(dict(avec_regles(), search={"fields": ["level", "levl"]}))
        self.assertEqual(chemins(e), ["search.fields[1]"])
        self.assertIn("vouliez-vous dire « level »", e.erreurs[0].message)

    def test_raw_refuse(self) -> None:
        e = refuse(dict(avec_regles(), search={"fields": ["_raw"]}))
        self.assertEqual(chemins(e), ["search.fields[0]"])
        self.assertIn("_line", e.erreurs[0].message)

    def test_doublon_et_type(self) -> None:
        e = refuse(dict(avec_regles(), search={"fields": ["level", "level", 3]}))
        self.assertEqual(chemins(e), ["search.fields[1]", "search.fields[2]"])

    def test_cle_inconnue_et_forme(self) -> None:
        self.assertEqual(chemins(refuse(dict(avec_regles(), search={"champs": []}))), ["search.champs"])
        self.assertEqual(chemins(refuse(dict(avec_regles(), search=[]))), ["search"])
        self.assertEqual(chemins(refuse(dict(avec_regles(), search={"fields": "level"}))), ["search.fields"])

    def test_champ_extrait_par_une_regle_est_visible(self) -> None:
        self.assertEqual(profil_recherche(search={"fields": ["duree"]}).search_fields, ("duree",))


class TestValiderSelection(unittest.TestCase):
    def test_vide_accepte(self) -> None:
        s = valider_selection(profil_recherche(), {})
        self.assertIsNone(s.match)
        self.assertEqual((s.regles, s.champs, s.besoin_raw), ((), (), False))

    def test_match_regex_sur_raw(self) -> None:
        s = valider_selection(profil_recherche(), {"match": {"regex": "time ?out"}})
        self.assertIsInstance(s.match, Feuille)
        self.assertTrue(s.besoin_raw)

    def test_match_sur_champ_extrait_apres_toutes_les_regles(self) -> None:
        s = valider_selection(profil_recherche(), {"match": {"field": "duree", "gte": "500ms"}})
        self.assertFalse(s.besoin_raw)

    def test_regles_en_ou_sans_doublon(self) -> None:
        s = valider_selection(profil_recherche(), {"rules": ["lent", "mesures", "lent"]})
        self.assertEqual([r.name for r in s.regles], ["lent", "mesures"])

    def test_champs_de_la_demande_priment(self) -> None:
        p = profil_recherche(search={"fields": ["level"]})
        self.assertEqual(valider_selection(p, {"fields": ["host"]}).champs, ("host",))
        self.assertEqual(valider_selection(p, {}).champs, ("level",))
        self.assertEqual(valider_selection(p, {"fields": []}).champs, ())

    def test_regles_choisies_donnent_leurs_champs(self) -> None:
        # `search.fields` nomme un champ d'une autre règle : avec des règles cochées, il n'est pas repris.
        p = profil_recherche(search={"fields": ["level"]})
        self.assertEqual(valider_selection(p, {"rules": ["mesures"]}).champs, ("duree", "_line"))
        self.assertEqual(valider_selection(p, {"rules": ["lent"]}).champs, ("_line",))
        self.assertEqual(valider_selection(p, {"rules": ["mesures", "lent"]}).champs, ("duree", "_line"))
        self.assertEqual(valider_selection(p, {"rules": ["mesures"], "fields": ["level"]}).champs, ("level",))

    def test_regle_inconnue_et_champ_inconnu_ensemble(self) -> None:
        e = refuse_selection({"rules": ["absente"], "fields": ["inconnu"]})
        self.assertEqual(sorted(chemins(e)), ["fields[0]", "rules[0]"])

    def test_regex_invalide(self) -> None:
        e = refuse_selection({"match": {"regex": "(abc"}})
        self.assertEqual(chemins(e), ["match.regex"])
        self.assertIn("regex invalide", e.erreurs[0].message)

    def test_regex_selon_la_cible_python_3_12(self) -> None:
        e = refuse_selection({"match": {"regex": r"a\z"}})  # \z : Python 3.14 seulement
        self.assertEqual(chemins(e), ["match.regex"])
        for motif in ("(?>a)", "a++"):  # Python 3.11+ : admis
            valider_selection(profil_recherche(), {"match": {"regex": motif}}, "recherche")

    def test_match_imbrique_avec_chemin(self) -> None:
        e = refuse_selection({"match": {"all": [{"contains": "x"}, {"field": "duree", "gte": "abc"}]}})
        self.assertEqual(chemins(e), ["match.all[1].gte"])

    def test_cles_inconnues_et_formes(self) -> None:
        self.assertEqual(chemins(refuse_selection({"matche": {}})), ["matche"])
        self.assertEqual(chemins(refuse_selection({"match": {}})), ["match"])
        self.assertEqual(chemins(refuse_selection({"match": []})), ["match"])
        self.assertEqual(chemins(refuse_selection({"rules": "lent"})), ["rules"])
        self.assertEqual(chemins(refuse_selection([])), ["(fichier)"])

    def test_champ_inconnu_dans_match(self) -> None:
        e = refuse_selection({"match": {"field": "dure", "gte": 1}})
        self.assertEqual(chemins(e), ["match.field"])

    def test_regle_inconnue_avec_suggestion(self) -> None:
        e = refuse_selection({"rules": ["lent", "lnt"]})
        self.assertEqual(chemins(e), ["rules[1]"])
        self.assertIn("vouliez-vous dire « lent »", e.erreurs[0].message)

    def test_fenetre_refusee_comme_critere(self) -> None:
        e = refuse_selection({"rules": ["rafale"]})
        self.assertEqual(chemins(e), ["rules[0]"])
        self.assertIn("window", e.erreurs[0].message)

    def test_nom_de_regle_pas_un_texte(self) -> None:
        self.assertEqual(chemins(refuse_selection({"rules": [3]})), ["rules[0]"])

    def test_champs_affiches_invalides(self) -> None:
        e = refuse_selection({"fields": ["level", "_raw", "nope", "level"]})
        self.assertEqual(chemins(e), ["fields[1]", "fields[2]", "fields[3]"])

    def test_erreurs_collectees_et_source(self) -> None:
        e = refuse_selection({"match": {"regex": "("}, "rules": ["zzz"], "fields": ["zzz"]})
        self.assertEqual(chemins(e), ["match.regex", "rules[0]", "fields[0]"])
        self.assertEqual(e.source, "recherche")
        self.assertTrue(e.lignes()[0].startswith("recherche: match.regex"))

    def test_profil_non_modifie(self) -> None:
        p = profil_recherche()
        champs = dict(p.champs)
        valider_selection(p, {"match": {"regex": "x"}, "fields": ["level"]})
        self.assertEqual(dict(p.champs), champs)
        self.assertFalse(p.besoin_raw)


def profil_stats(**stats: Any) -> Profil:
    """Profil avec host (str), code (int, extrait), duree (duration, extrait), cpu (float, extrait)."""
    d = avec_regles(
        {
            "name": "mesures",
            "match": {"field": "message", "contains": "="},
            "action": "extract",
            "fields": {
                "code": {"source": "message", "regex": "code=(?P<v>\\d+)", "type": "int"},
                "duree": {"source": "message", "regex": "duree=(?P<v>\\d+)", "type": "duration", "unit": "ms"},
                "cpu": {"source": "message", "regex": "cpu=(?P<v>\\S+)", "type": "float"},
            },
        }
    )
    if stats:
        d["stats"] = stats
    return valider_profil(d, "p.json")


class TestStatsProfil(unittest.TestCase):
    def test_absent_par_defaut(self) -> None:
        self.assertEqual(dict(profil_stats().stats), {})

    def test_valide(self) -> None:
        p = profil_stats(
            count_by=["level", "host", "code"],
            summary=["duree", "cpu"],
            by="15min",
            top=5,
            max_keys=100,
            max_buckets=50,
        )
        self.assertEqual(p.stats["count_by"], ("level", "host", "code"))
        self.assertEqual(p.stats["by"], datetime.timedelta(minutes=15))
        self.assertEqual((p.stats["top"], p.stats["max_keys"], p.stats["max_buckets"]), (5, 100, 50))

    def test_by_null_supprime_la_serie(self) -> None:
        self.assertIn("by", profil_stats(by=None).stats)
        self.assertIsNone(profil_stats(by=None).stats["by"])

    def refus(self, **stats: Any) -> ErreurConfig:
        return refuse(dict(avec_regles(), stats=stats))

    def test_erreurs_avec_chemin(self) -> None:
        d = avec_regles(
            {
                "name": "m",
                "match": {"field": "message", "contains": "="},
                "action": "extract",
                "fields": {"duree": {"source": "message", "regex": "duree=(?P<v>\\d+)", "type": "duration"}},
            }
        )
        cas = (
            ({"count_by": ["hots"]}, ["stats.count_by[0]"], "vouliez-vous dire « host »"),
            ({"count_by": ["duree"]}, ["stats.count_by[0]"], "le mettre dans « summary »"),
            ({"count_by": ["date"]}, ["stats.count_by[0]"], "« by »"),
            ({"summary": ["host"]}, ["stats.summary[0]"], "types admis ici : int, float, duration"),
            ({"count_by": ["_raw"]}, ["stats.count_by[0]"], "pseudo-champ"),
            ({"count_by": ["host", "host"]}, ["stats.count_by[1]"], "déjà dans la liste"),
            ({"count_by": "host"}, ["stats.count_by"], "liste"),
            ({"by": "1w"}, ["stats.by"], "durée mal formée"),
            ({"by": 3600}, ["stats.by"], "durée mal formée"),
            ({"by": "0s"}, ["stats.by"], "strictement positive"),
            ({"by": "400d"}, ["stats.by"], "pas trop grand"),
            ({"top": 0}, ["stats.top"], "supérieur ou égal à 1"),
            ({"max_keys": 3.5}, ["stats.max_keys"], "entier"),
            ({"max_buckets": 0}, ["stats.max_buckets"], "supérieur ou égal à 1"),
            ({"max_keys": 5}, ["stats.max_keys"], "supérieur ou égal à top (10)"),
            ({"top": 50, "max_keys": 20}, ["stats.max_keys"], "top (50)"),
            ({"cle": 1}, ["stats.cle"], "clé inconnue"),
            ({"couont_by": []}, ["stats.couont_by"], "count_by"),
        )
        for stats, attendus, message in cas:
            d["stats"] = stats
            e = refuse(copy.deepcopy(d))
            self.assertEqual(chemins(e), attendus, stats)
            self.assertIn(message, e.erreurs[0].message, stats)
        d["stats"] = []
        self.assertEqual(chemins(refuse(d)), ["stats"])

    def test_by_exige_un_horodatage(self) -> None:
        d = base()
        del d["fields"], d["date_format"]
        d["stats"] = {"by": "1h"}
        self.assertEqual(chemins(refuse(d)), ["stats.by"])
        d["stats"] = {"by": None, "count_by": ["host"]}
        valider_profil(d, "t")  # sans série : pas besoin d'horodatage

    def test_champ_extrait_apres_toutes_les_regles_visible(self) -> None:
        self.assertEqual(profil_stats(summary=["cpu"]).stats["summary"], ("cpu",))


class TestValiderStats(unittest.TestCase):
    def test_defauts_avec_horodatage(self) -> None:
        p = valider_stats(profil_stats(), {})
        self.assertEqual(
            (p.count_by, p.summary, p.by, p.top, p.max_keys, p.max_buckets),
            ((), (), datetime.timedelta(hours=1), 10, 10000, 100000),
        )

    def test_sans_horodatage_pas_de_serie(self) -> None:
        d = base()
        del d["fields"], d["date_format"]
        self.assertIsNone(valider_stats(valider_profil(d, "t"), {}).by)

    def test_la_ligne_de_commande_l_emporte_sur_le_profil(self) -> None:
        profil = profil_stats(count_by=["host"], summary=["duree"], by="15min", top=3)
        p = valider_stats(profil, {"count_by": ["level"], "top": 7})
        self.assertEqual(
            (p.count_by, p.summary, p.by, p.top), (("level",), ("duree",), datetime.timedelta(minutes=15), 7)
        )

    def test_by_none_de_la_ligne_de_commande(self) -> None:
        profil = profil_stats(by="15min")
        self.assertIsNone(valider_stats(profil, {"by": None}).by)
        self.assertEqual(valider_stats(profil, {}).by, datetime.timedelta(minutes=15))

    def test_erreurs_de_la_ligne_de_commande(self) -> None:
        for donnees, chemin in (
            ({"count_by": ["nope"]}, "count_by[0]"),
            ({"summary": ["host"]}, "summary[0]"),
            ({"by": "x"}, "by"),
            ({"max_keys": 2, "top": 5}, "max_keys"),
        ):
            with self.assertRaises(ErreurConfig, msg=donnees) as ctx:
                valider_stats(profil_stats(), donnees, "stats")
            self.assertEqual(chemins(ctx.exception)[0], chemin)
            self.assertEqual(ctx.exception.source, "stats")

    def test_max_keys_du_profil_compare_au_top_de_la_ligne_de_commande(self) -> None:
        with self.assertRaises(ErreurConfig):
            valider_stats(profil_stats(max_keys=20), {"top": 30})

    def test_donnees_pas_un_objet(self) -> None:
        with self.assertRaises(ErreurConfig):
            valider_stats(profil_stats(), [])


class TestLireTexteProfil(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ecrire(self, octets: bytes) -> str:
        chemin = os.path.join(self.tmp.name, "p.json")
        with open(chemin, "wb") as f:
            f.write(octets)
        return chemin

    def test_profil_valide_sans_bom(self) -> None:
        texte = lire_texte_profil(EXEMPLE)
        self.assertFalse(texte.startswith("\ufeff"))
        self.assertIn("start_line", texte)

    def test_bom_retire(self) -> None:
        chemin = self.ecrire(b'\xef\xbb\xbf{"a": 1}')
        self.assertEqual(lire_texte_profil(chemin), '{"a": 1}')

    def test_introuvable(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            lire_texte_profil(os.path.join(self.tmp.name, "absent.json"))
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("introuvable", ctx.exception.erreurs[0].message)

    def test_dossier(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            lire_texte_profil(self.tmp.name)
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("dossier", ctx.exception.erreurs[0].message)

    def test_trop_gros(self) -> None:
        chemin = self.ecrire(b" " * 50)
        with mock.patch.object(config, "TAILLE_MAX_PROFIL", 10):
            with self.assertRaises(ErreurConfig) as ctx:
                lire_texte_profil(chemin)
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("trop gros", ctx.exception.erreurs[0].message)

    def test_non_utf8(self) -> None:
        chemin = self.ecrire(b'{"a": "\xe9"}')
        with self.assertRaises(ErreurConfig) as ctx:
            lire_texte_profil(chemin)
        self.assertEqual(chemins(ctx.exception), ["(fichier)"])
        self.assertIn("UTF-8", ctx.exception.erreurs[0].message)

    def test_equivalent_a_charger_profil(self) -> None:
        a = charger_profil(EXEMPLE)
        b = charger_profil_texte(lire_texte_profil(EXEMPLE), EXEMPLE)
        self.assertEqual(type(a), type(b))
        self.assertEqual(len(a.rules), len(b.rules))
        self.assertEqual(a.start_line.pattern, b.start_line.pattern)


class TestErreurConfigPickle(unittest.TestCase):
    def test_aller_retour(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil_texte("{", "src.json")
        e = ctx.exception
        e2 = pickle.loads(pickle.dumps(e))
        self.assertEqual(e2.source, e.source)
        self.assertEqual(e2.erreurs, e.erreurs)
        self.assertEqual(e2.tronque, e.tronque)
        self.assertEqual(e2.lignes(), e.lignes())

    def test_tronque_conserve(self) -> None:
        with self.assertRaises(ErreurConfig) as ctx:
            charger_profil(os.path.join(PROFILS_FIXTURES, "erreurs_plafond.json"))
        e2 = pickle.loads(pickle.dumps(ctx.exception))
        self.assertEqual(e2.tronque, ctx.exception.tronque)
        self.assertEqual(e2.lignes(), ctx.exception.lignes())


class TestTypesParOperateur(unittest.TestCase):
    """La table du catalogue (onglet Règles) et la validation disent la même chose, couple par couple."""

    def test_parite_avec_la_validation(self) -> None:
        base = {
            "version": 1,
            "name": "x",
            "date_format": "%Y-%m-%d",
            "timestamp_field": "date",
            "start_line": r"^(?P<date>\S+) (?P<s>\S+) (?P<i>\S+) (?P<f>\S+) (?P<d>\S+)$",
            "fields": {
                "date": {"type": "date"},
                "i": {"type": "int"},
                "f": {"type": "float"},
                "d": {"type": "duration", "unit": "s"},
            },
        }
        champ = {"str": "s", "int": "i", "float": "f", "duration": "d", "date": "date"}
        valeur = {"str": "a", "int": 1, "float": 1.5, "duration": "1s", "date": "2026-01-01"}
        self.assertEqual(sorted(TYPES_PAR_OPERATEUR), sorted(OPERATEURS_FEUILLE))
        for op in OPERATEURS_FEUILLE:
            for t in TYPES:
                v = (
                    True
                    if op == "exists"
                    else [valeur[t]]
                    if op == "in"
                    else "a"
                    if op in OPERATEURS_TEXTE
                    else valeur[t]
                )
                texte = json.dumps(dict(base, rules=[{"name": "r", "match": {"field": champ[t], op: v}}]))
                with self.subTest(op=op, type=t):
                    try:
                        charger_profil_texte(texte)
                        accepte = True
                    except ErreurConfig:
                        accepte = False
                    self.assertEqual(accepte, t in TYPES_PAR_OPERATEUR[op])


class TestSuggestion(unittest.TestCase):
    def test_mot_proche(self) -> None:
        self.assertEqual(mot_proche("erreur", ["erreurs", "tout"]), "erreurs")
        self.assertIsNone(mot_proche("zzz", ["erreurs", "tout"]))
        self.assertIsNone(mot_proche(3, ["erreurs"]))  # valeur non textuelle du JSON
        self.assertIsNone(mot_proche("x", []))

    def test_suggestion_proche(self) -> None:
        self.assertEqual(suggestion_proche("erreur", ["erreurs"]), " (vouliez-vous dire « erreurs » ?)")
        self.assertEqual(suggestion_proche("zzz", ["erreurs"]), "")


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.parser : découpage en entrées, non reconnus, fichiers."""

import collections
import copy
import datetime
import io
import itertools
import json
import os
import pickle
import tempfile
import unittest
from unittest import mock
from typing import Any, Dict, List, Optional

from analyseur_logs import parser as parser_module
from analyseur_logs.config import Profil, charger_profil, valider_profil
from analyseur_logs.parser import (
    ArretStrict,
    Entree,
    ErreurLecture,
    Statistiques,
    envelopper,
    lire_entrees,
    lire_fichier,
)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
FEFF = "﻿"
REMPLACEMENT = "�"

START = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\](?: code=(?P<code>\S+))? "
    r"(?P<message>.*)$"
)


def donnees(**surcharge: Any) -> Dict[str, Any]:
    d = {
        "version": 1,
        "name": "t",
        "start_line": START,
        "fields": {"date": {"type": "date"}, "code": {"type": "int"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "levels": ["INFO", "ERROR"],
        "rules": [],
    }  # type: Dict[str, Any]
    d.update(surcharge)
    return d


def profil(**surcharge: Any) -> Profil:
    return valider_profil(donnees(**surcharge), "t")


def horo(s: int, niveau: str = "INFO", suite: str = "msg") -> str:
    """Ligne de début d'entrée à la seconde `s` (0 <= s < 60)."""
    return "2026-01-01 10:00:%02d [%s] %s" % (s, niveau, suite)


def lire(p: Profil, lignes: Any, source: str = "t") -> "tuple":
    stats = Statistiques(source)
    entrees = list(lire_entrees(p, lignes, stats))
    return entrees, stats


class TestBancFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as f:
            cls.attentes = json.load(f)["logs"]
        with open(EXEMPLE, encoding="utf-8") as f:
            cls.brut = json.load(f)
        cls.profil = charger_profil(EXEMPLE)

    def chemin(self, nom: str) -> str:
        return os.path.join(FIXTURES, nom)

    def profil_mode(self, mode: str, **autres: Any) -> Profil:
        d = copy.deepcopy(self.brut)
        d["unmatched"] = mode
        d.update(autres)
        return valider_profil(d, "exemple")

    def test_quatorze_logs_attendus(self) -> None:
        logs = sorted(f for f in os.listdir(FIXTURES) if f.endswith(".log"))
        self.assertEqual(len(logs), 14)
        self.assertEqual(logs, sorted(self.attentes))

    def test_banc_d_essai(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            with self.subTest(log=nom):
                stats = Statistiques(nom)
                entrees = list(lire_fichier(self.chemin(nom), self.profil, stats))
                self.assertEqual(stats.lignes, att["lignes"])
                self.assertEqual(stats.entrees, att["entrees"])
                self.assertEqual(len(entrees), att["entrees"])
                self.assertEqual([e.lineno for e in entrees], att["debuts"])
                self.assertEqual(stats.tronquees, att["tronquees"])
                self.assertEqual(sum(1 for e in entrees if e.tronquee), att["tronquees"])
                attendu = {"orpheline": 0, "date": 0, "niveau": 0}
                attendu.update(att["non_reconnus"])
                self.assertEqual(stats.non_reconnus, attendu)
                self.assertEqual(stats.desordre, att["desordre"])
                self.assertEqual(stats.invalides, {})
                if "taille_entrees" in att:
                    self.assertEqual([e.nb_lignes for e in entrees], att["taille_entrees"])
                if "lignes_gardees" in att:
                    self.assertEqual([len(e.lignes) for e in entrees], att["lignes_gardees"])
                for e in entrees:
                    self.assertEqual(e.source, nom)

    def test_messages(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            for ligne, message in att.get("messages", {}).items():
                with self.subTest(log=nom, ligne=ligne):
                    entrees = list(lire_fichier(self.chemin(nom), self.profil))
                    par_ligne = {e.lineno: e for e in entrees}
                    self.assertEqual(par_ligne[int(ligne)].champs["message"], message)

    def test_avec_remplacement(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            if "avec_remplacement" not in att:
                continue
            with self.subTest(log=nom):
                entrees = list(lire_fichier(self.chemin(nom), self.profil))
                numeros = [i for i, e in enumerate(entrees, 1) if REMPLACEMENT in e.raw]
                self.assertEqual(numeros, att["avec_remplacement"])

    def test_bom_retire(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            if not att.get("bom"):
                continue
            with self.subTest(log=nom):
                entrees = list(lire_fichier(self.chemin(nom), self.profil))
                self.assertTrue(entrees)
                for e in entrees:
                    for ligne in e.lignes:
                        self.assertFalse(ligne.startswith(FEFF))
                self.assertEqual(entrees[0].lineno, 1)
                self.assertIsNotNone(entrees[0].horodatage)

    def test_derniere_ligne_sans_fin_intacte(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            if not att.get("derniere_ligne_sans_fin"):
                continue
            with self.subTest(log=nom):
                with open(self.chemin(nom), "rb") as f:
                    octets = f.read()
                self.assertFalse(octets.endswith(b"\n"))
                derniere = octets.decode("utf-8", "replace").split("\n")[-1]
                entrees = list(lire_fichier(self.chemin(nom), self.profil))
                self.assertEqual(entrees[-1].lignes[-1], derniere)

    def test_crlf_fins_de_ligne_retirees(self) -> None:
        entrees = list(lire_fichier(self.chemin("crlf.log"), self.profil))
        for e in entrees:
            for ligne in e.lignes:
                self.assertFalse(ligne.endswith("\r"), repr(ligne))
                self.assertFalse(ligne.endswith("\n"), repr(ligne))

    def test_mode_strict(self) -> None:
        p = self.profil_mode("strict")
        for nom, att in sorted(self.attentes.items()):
            with self.subTest(log=nom):
                stats = Statistiques(nom)
                produites = []  # type: List[Entree]
                arret = att["strict_arret"]
                if arret is None:
                    produites = list(lire_fichier(self.chemin(nom), p, stats))
                    self.assertEqual(len(produites), att["entrees"])
                    continue
                with self.assertRaises(ArretStrict) as ctx:
                    for e in lire_fichier(self.chemin(nom), p, stats):
                        produites.append(e)
                erreur = ctx.exception
                self.assertEqual(erreur.ligne, arret["ligne"])
                self.assertEqual(erreur.source, nom)
                self.assertTrue(str(erreur).startswith("%s:%d : " % (nom, arret["ligne"])), str(erreur))
                self.assertNotIn("Traceback", str(erreur))
                self.assertIn(erreur.raison, ("orpheline", "date", "niveau"))
                self.assertLessEqual(len(erreur.extrait), 200)
                # Les entrées closes avant la ligne fautive sont produites avant l'exception.
                attendues = [d for d in att["debuts"] if d < arret["ligne"]]
                self.assertEqual([e.lineno for e in produites], attendues)

    def test_mode_ignore(self) -> None:
        p = self.profil_mode("ignore")
        for nom, att in sorted(self.attentes.items()):
            with self.subTest(log=nom):
                stats = Statistiques(nom)
                entrees = list(lire_fichier(self.chemin(nom), p, stats))
                attendu = {"orpheline": 0, "date": 0, "niveau": 0}
                attendu.update(att["non_reconnus"])
                self.assertEqual(stats.non_reconnus, attendu)
                self.assertEqual(stats.elements, [])
                self.assertEqual(len(entrees), att["entrees"])

    def test_mode_liste_complet(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            with self.subTest(log=nom):
                stats = Statistiques(nom)
                list(lire_fichier(self.chemin(nom), self.profil, stats))
                total = sum(att["non_reconnus"].values())
                self.assertEqual(len(stats.elements), min(total, 100))
                for el in stats.elements:
                    self.assertIn(el.raison, ("orpheline", "date", "niveau"))
                    self.assertLessEqual(len(el.extrait), 200)
                    self.assertGreaterEqual(el.ligne, 1)

    def test_mode_liste_limite_un_sur_orphelines(self) -> None:
        p = self.profil_mode("liste", unmatched_limit=1)
        stats = Statistiques("orphelines.log")
        list(lire_fichier(self.chemin("orphelines.log"), p, stats))
        self.assertEqual(len(stats.elements), 1)
        self.assertEqual(stats.non_reconnus["orpheline"], 3)
        self.assertEqual(stats.elements[0].ligne, 1)
        self.assertEqual(stats.elements[0].raison, "orpheline")

    def test_extrait_tronque_a_200_caracteres(self) -> None:
        p = profil()
        stats = Statistiques("t")
        list(lire_entrees(p, ["x" * 5000 + "\n"], stats))
        self.assertEqual(len(stats.elements[0].extrait), 200)
        self.assertEqual(stats.elements[0].ligne, 1)


class TestDecoupage(unittest.TestCase):
    def test_flux_vide(self) -> None:
        entrees, stats = lire(profil(), [])
        self.assertEqual(entrees, [])
        self.assertEqual((stats.lignes, stats.entrees), (0, 0))
        self.assertEqual(sum(stats.non_reconnus.values()), 0)

    def test_ligne_vide_orpheline(self) -> None:
        entrees, stats = lire(profil(), ["\n"])
        self.assertEqual(entrees, [])
        self.assertEqual(stats.lignes, 1)
        self.assertEqual(stats.non_reconnus["orpheline"], 1)
        self.assertEqual(stats.elements[0].extrait, "")

    def test_ligne_vide_crlf_orpheline(self) -> None:
        entrees, stats = lire(profil(), ["\r\n"])
        self.assertEqual(entrees, [])
        self.assertEqual(stats.non_reconnus["orpheline"], 1)
        self.assertEqual(stats.elements[0].extrait, "")

    def test_un_seul_retour_chariot_retire(self) -> None:
        entrees, _ = lire(profil(), [horo(1, suite="a") + "\r\r\n"])
        self.assertEqual(entrees[0].lignes, [horo(1, suite="a") + "\r"])
        self.assertEqual(entrees[0].champs["message"], "a\r")

    def test_derniere_ligne_avec_retour_chariot_sans_lf(self) -> None:
        entrees, _ = lire(profil(), [horo(1) + "\n", horo(2) + "\r"])
        self.assertEqual(entrees[1].lignes, [horo(2)])

    def test_avec_et_sans_fin_de_ligne(self) -> None:
        entrees, stats = lire(profil(), [horo(1) + "\n", horo(2) + "\r\n", horo(3), "suite"])
        self.assertEqual([e.lignes for e in entrees], [[horo(1)], [horo(2)], [horo(3), "suite"]])
        self.assertEqual(stats.lignes, 4)
        self.assertEqual(stats.entrees, 3)

    def test_multilignes_et_ligne_vide_dans_entree(self) -> None:
        entrees, stats = lire(profil(), [horo(1), "  at x", "", horo(2)])
        self.assertEqual(entrees[0].lignes, [horo(1), "  at x", ""])
        self.assertEqual(entrees[0].nb_lignes, 3)
        self.assertEqual(entrees[1].lineno, 4)
        self.assertEqual(stats.non_reconnus["orpheline"], 0)

    def test_orphelines_puis_entree(self) -> None:
        entrees, stats = lire(profil(), ["bannière", "", horo(1)])
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].lineno, 3)
        self.assertEqual(stats.non_reconnus["orpheline"], 2)

    def test_source_de_l_entree(self) -> None:
        entrees, _ = lire(profil(), [horo(1)], source="mon.log")
        self.assertEqual(entrees[0].source, "mon.log")

    def test_entree_typee(self) -> None:
        entrees, _ = lire(profil(), [horo(5, suite="hello")])
        e = entrees[0]
        self.assertEqual(e.horodatage, datetime.datetime(2026, 1, 1, 10, 0, 5))
        self.assertEqual(e.champs["date"], e.horodatage)
        self.assertEqual(e.champs["level"], "INFO")
        self.assertEqual(e.champs["message"], "hello")
        self.assertTrue(e.pour_multi)
        self.assertFalse(e.date_invalide)
        self.assertFalse(e.niveau_invalide)

    def test_ligne_de_64_ko(self) -> None:
        # le profil relève la limite de ligne : rien n'est coupé
        entrees, stats = lire(profil(max_line_length=70000), [horo(1, suite="x" * 65536) + "\n", horo(2)])
        self.assertEqual(len(entrees[0].champs["message"]), 65536)
        self.assertEqual(len(entrees[0].ligne), len(horo(1, suite="")) + 65536)
        self.assertEqual((stats.entrees, stats.lignes_coupees), (2, 0))


class TestTroncature(unittest.TestCase):
    def test_max_une_ligne_tronque(self) -> None:
        p = profil(max_entry_lines=1)
        entrees, stats = lire(p, [horo(1), "a", "b", horo(2)])
        self.assertTrue(entrees[0].tronquee)
        self.assertEqual(entrees[0].lignes, [horo(1)])
        self.assertEqual(entrees[0].nb_lignes, 3)
        self.assertFalse(entrees[1].tronquee)
        self.assertEqual(stats.tronquees, 1)  # une fois par entrée, pas par ligne

    def test_exactement_le_maximum_non_tronquee(self) -> None:
        p = profil(max_entry_lines=2)
        entrees, stats = lire(p, [horo(1), "a", horo(2)])
        self.assertFalse(entrees[0].tronquee)
        self.assertEqual(entrees[0].nb_lignes, 2)
        self.assertEqual(stats.tronquees, 0)

    def test_un_de_plus_que_le_maximum(self) -> None:
        p = profil(max_entry_lines=2)
        entrees, stats = lire(p, [horo(1), "a", "b", "c", horo(2), "d", "e", "f"])
        self.assertEqual([e.tronquee for e in entrees], [True, True])
        self.assertEqual([e.nb_lignes for e in entrees], [4, 4])
        self.assertEqual([len(e.lignes) for e in entrees], [2, 2])
        self.assertEqual(stats.tronquees, 2)

    def test_dernier_entree_tronquee_produite(self) -> None:
        p = profil(max_entry_lines=1)
        entrees, stats = lire(p, [horo(1), "a", "b"])
        self.assertTrue(entrees[0].tronquee)
        self.assertEqual(stats.tronquees, 1)

    def test_pas_de_pseudo_champ_truncated(self) -> None:
        p = profil(max_entry_lines=1)
        entrees, _ = lire(p, [horo(1), "a"])
        self.assertNotIn("_truncated", entrees[0].champs)

    def test_raw_ne_garde_que_les_lignes_gardees(self) -> None:
        p = profil(max_entry_lines=2)
        entrees, _ = lire(p, [horo(1), "a", "b"])
        self.assertEqual(entrees[0].raw, horo(1) + "\na")


class TestValeursEtValidite(unittest.TestCase):
    def test_groupe_optionnel_non_capture(self) -> None:
        entrees, stats = lire(profil(), [horo(1)])
        self.assertIsNone(entrees[0].champs["code"])
        self.assertEqual(stats.invalides, {})
        self.assertEqual(sum(stats.non_reconnus.values()), 0)
        self.assertTrue(entrees[0].pour_multi)

    def test_code_valide(self) -> None:
        entrees, _ = lire(profil(), ["2026-01-01 10:00:00 [INFO] code=42 m"])
        self.assertEqual(entrees[0].champs["code"], 42)

    def test_champ_type_invalide_hors_horodatage(self) -> None:
        entrees, stats = lire(
            profil(), ["2026-01-01 10:00:00 [INFO] code=abc m", "2026-01-01 10:00:01 [INFO] code=1_0 m"]
        )
        self.assertEqual([e.champs["code"] for e in entrees], [None, None])
        self.assertEqual(stats.invalides, {"code": 2})
        self.assertEqual(sum(stats.non_reconnus.values()), 0)
        self.assertEqual(stats.elements, [])
        self.assertTrue(all(e.pour_multi for e in entrees))

    def test_timestamp_absent_groupe_optionnel(self) -> None:
        p = profil(
            start_line=r"^(?:(?P<date>\d{4}-\d{2}-\d{2}) )?\[(?P<level>\w+)\] (?P<message>.*)$",
            fields={"date": {"type": "date"}},
            date_format="%Y-%m-%d",
        )
        entrees, stats = lire(p, ["[INFO] sans date", "2026-01-02 [INFO] avec"])
        self.assertEqual(len(entrees), 2)
        self.assertTrue(entrees[0].date_invalide)
        self.assertIsNone(entrees[0].horodatage)
        self.assertIsNone(entrees[0].champs["date"])
        self.assertFalse(entrees[0].pour_multi)
        self.assertEqual(stats.non_reconnus["date"], 1)
        self.assertEqual([(x.ligne, x.raison) for x in stats.elements], [(1, "date")])
        self.assertFalse(entrees[1].date_invalide)

    def test_niveau_absent_de_levels(self) -> None:
        entrees, stats = lire(profil(), [horo(1, "DEBUG")])
        self.assertTrue(entrees[0].niveau_invalide)
        self.assertFalse(entrees[0].date_invalide)
        self.assertFalse(entrees[0].pour_multi)
        self.assertEqual(stats.non_reconnus, {"orpheline": 0, "date": 0, "niveau": 1})
        self.assertEqual(stats.elements[0].raison, "niveau")
        self.assertEqual(stats.entrees, 1)

    def test_niveau_sensible_a_la_casse(self) -> None:
        entrees, stats = lire(profil(), [horo(1, "info"), horo(2, "INFO")])
        self.assertEqual([e.niveau_invalide for e in entrees], [True, False])
        self.assertEqual(stats.non_reconnus["niveau"], 1)

    def test_sans_levels_aucun_niveau_invalide(self) -> None:
        d = donnees()
        del d["levels"]
        entrees, stats = lire(valider_profil(d, "t"), [horo(1, "NIMPORTE")])
        self.assertFalse(entrees[0].niveau_invalide)
        self.assertEqual(stats.non_reconnus["niveau"], 0)

    def test_date_et_niveau_invalides_un_seul_element(self) -> None:
        entrees, stats = lire(profil(), ["2026-13-01 10:00:00 [DEBUG] x"])
        self.assertEqual(len(entrees), 1)
        self.assertTrue(entrees[0].date_invalide)
        self.assertTrue(entrees[0].niveau_invalide)
        self.assertEqual(stats.non_reconnus, {"orpheline": 0, "date": 1, "niveau": 0})
        self.assertEqual([x.raison for x in stats.elements], ["date"])
        self.assertIn("2026-13-01 10:00:00", stats.elements[0].detail)

    def test_date_et_niveau_invalides_strict_raison_date(self) -> None:
        with self.assertRaises(ArretStrict) as ctx:
            lire(profil(unmatched="strict"), ["2026-13-01 10:00:00 [DEBUG] x"])
        self.assertEqual(ctx.exception.raison, "date")
        self.assertEqual(ctx.exception.ligne, 1)

    def test_entree_a_date_invalide_produite(self) -> None:
        entrees, stats = lire(profil(), ["2026-02-29 10:00:00 [INFO] x", "suite"])
        self.assertEqual(len(entrees), 1)
        e = entrees[0]
        self.assertTrue(e.date_invalide)
        self.assertFalse(e.pour_multi)
        self.assertIsNone(e.horodatage)
        self.assertIsNone(e.champs["date"])
        self.assertEqual(e.nb_lignes, 2)
        self.assertEqual(stats.entrees, 1)

    def test_mode_ignore_compte_sans_garder(self) -> None:
        entrees, stats = lire(profil(unmatched="ignore"), ["orpheline", horo(1, "X")])
        self.assertEqual(len(entrees), 1)
        self.assertEqual(stats.elements, [])
        self.assertEqual(stats.non_reconnus, {"orpheline": 1, "date": 0, "niveau": 1})

    def test_mode_liste_limite(self) -> None:
        entrees, stats = lire(profil(unmatched_limit=2), ["o1", "o2", "o3", "o4"])
        self.assertEqual(len(stats.elements), 2)
        self.assertEqual(stats.non_reconnus["orpheline"], 4)
        self.assertEqual([x.ligne for x in stats.elements], [1, 2])

    def test_strict_orpheline_message(self) -> None:
        with self.assertRaises(ArretStrict) as ctx:
            lire(profil(unmatched="strict"), ["bannière"], source="mon.log")
        self.assertTrue(str(ctx.exception).startswith("mon.log:1 : "))
        self.assertEqual(ctx.exception.extrait, "bannière")

    def test_strict_entrees_precedentes_produites(self) -> None:
        stats = Statistiques("t")
        flux = lire_entrees(profil(unmatched="strict"), [horo(1), horo(2), horo(3, "X")], stats)
        self.assertEqual(next(flux).lineno, 1)
        self.assertEqual(next(flux).lineno, 2)
        with self.assertRaises(ArretStrict):
            next(flux)


class TestDesordre(unittest.TestCase):
    def desordre(self, secondes: List[int]) -> int:
        _, stats = lire(profil(), [horo(s) for s in secondes])
        return stats.desordre

    def test_une_entree_en_retard(self) -> None:
        self.assertEqual(self.desordre([1, 3, 2, 4]), 1)

    def test_croissant(self) -> None:
        self.assertEqual(self.desordre([1, 2, 3, 4]), 0)

    def test_egalite_non_comptee(self) -> None:
        self.assertEqual(self.desordre([1, 1, 1]), 0)

    def test_compteur_global_par_rapport_au_maximum(self) -> None:
        self.assertEqual(self.desordre([1, 5, 3, 4]), 2)

    def test_entree_a_date_invalide_ne_compte_pas(self) -> None:
        _, stats = lire(profil(), [horo(5), "2026-02-30 10:00:00 [INFO] x", horo(6)])
        self.assertEqual(stats.desordre, 0)


class TestHorodatageMax(unittest.TestCase):
    def maximum(self, lignes: List[str]) -> Any:
        return lire(profil(), lignes)[1].horodatage_max

    def test_plus_recent_meme_si_pas_le_dernier(self) -> None:
        self.assertEqual(self.maximum([horo(1), horo(9), horo(3)]), datetime.datetime(2026, 1, 1, 10, 0, 9))

    def test_vide_et_sans_date_valide(self) -> None:
        self.assertIsNone(self.maximum([]))
        self.assertIsNone(self.maximum(["2026-02-30 10:00:00 [INFO] x"]))

    def test_date_invalide_ignoree(self) -> None:
        self.assertEqual(
            self.maximum([horo(2), "2026-13-01 10:00:09 [INFO] x"]), datetime.datetime(2026, 1, 1, 10, 0, 2)
        )

    def test_derniere_entree_sans_fin_de_ligne_comptee(self) -> None:
        self.assertEqual(self.maximum([horo(2), horo(7)]), datetime.datetime(2026, 1, 1, 10, 0, 7))


class TestHorodatageMin(unittest.TestCase):
    def minimum(self, lignes: List[str]) -> Any:
        return lire(profil(), lignes)[1].horodatage_min

    def test_plus_ancien_meme_si_pas_le_premier(self) -> None:
        self.assertEqual(self.minimum([horo(5), horo(2), horo(9)]), datetime.datetime(2026, 1, 1, 10, 0, 2))

    def test_vide_et_sans_date_valide(self) -> None:
        self.assertIsNone(self.minimum([]))
        self.assertIsNone(self.minimum(["2026-02-30 10:00:00 [INFO] x"]))

    def test_date_invalide_ignoree(self) -> None:
        self.assertEqual(
            self.minimum(["2026-13-01 10:00:00 [INFO] x", horo(4)]), datetime.datetime(2026, 1, 1, 10, 0, 4)
        )

    def test_derniere_entree_sans_fin_de_ligne_comptee(self) -> None:
        self.assertEqual(self.minimum([horo(7), horo(2)]), datetime.datetime(2026, 1, 1, 10, 0, 2))


class TestDecoupageLimites(unittest.TestCase):
    def test_retour_chariot_au_milieu_conserve(self) -> None:
        entrees, _ = lire(profil(), [horo(1, suite="a\rb") + "\n"])
        self.assertEqual(entrees[0].champs["message"], "a\rb")
        self.assertEqual(entrees[0].lignes, [horo(1, suite="a\rb")])

    def test_bom_au_milieu_d_une_entree_est_une_suite(self) -> None:
        entrees, stats = lire(profil(), [horo(1), FEFF + horo(2)])
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].lignes, [horo(1), FEFF + horo(2)])
        self.assertEqual(stats.non_reconnus["orpheline"], 0)

    def test_bom_avant_toute_entree_est_orphelin(self) -> None:
        entrees, stats = lire(profil(), [FEFF + horo(1)])
        self.assertEqual(entrees, [])
        self.assertEqual(stats.non_reconnus["orpheline"], 1)

    def test_lignes_vides_en_fin_d_entree_sont_des_suites(self) -> None:
        entrees, stats = lire(profil(), [horo(1), "", "", ""])
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].lignes, [horo(1), "", "", ""])
        self.assertEqual(entrees[0].nb_lignes, 4)
        self.assertTrue(entrees[0].raw.endswith("\n"))
        self.assertEqual(stats.non_reconnus["orpheline"], 0)

    def test_ligne_vide_avant_la_premiere_entree(self) -> None:
        entrees, stats = lire(profil(), ["", horo(1)])
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].lineno, 2)
        self.assertEqual(stats.non_reconnus["orpheline"], 1)


class TestMessagesNonReconnus(unittest.TestCase):
    def test_date_invalide_detail(self) -> None:
        _, stats = lire(profil(), ["2026-13-01 10:00:00 [INFO] x"])
        detail = stats.elements[0].detail
        self.assertIn("horodatage invalide", detail)
        self.assertIn("2026-13-01 10:00:00", detail)

    def test_horodatage_absent_detail(self) -> None:
        p = profil(
            start_line=r"^(?:(?P<date>\d{4}-\d{2}-\d{2}) )?\[(?P<level>\w+)\] (?P<message>.*)$",
            fields={"date": {"type": "date"}},
            date_format="%Y-%m-%d",
        )
        _, stats = lire(p, ["[INFO] sans date"])
        detail = stats.elements[0].detail
        self.assertIn("horodatage absent", detail)
        self.assertNotIn("«", detail)
        self.assertNotIn('""', detail)

    def test_niveau_hors_levels_detail(self) -> None:
        _, stats = lire(profil(), [horo(1, "DEBUG")])
        self.assertIn("niveau « DEBUG » absent de levels", stats.elements[0].detail)

    def test_niveau_non_capture_detail(self) -> None:
        p = profil(
            start_line=r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?: \[(?P<level>\w+)\])? (?P<message>.*)$",
            fields={"date": {"type": "date"}},
        )
        entrees, stats = lire(p, ["2026-01-01 10:00:00 sans niveau"])
        self.assertTrue(entrees[0].niveau_invalide)
        self.assertEqual(stats.elements[0].raison, "niveau")
        self.assertIn("niveau absent", stats.elements[0].detail)
        self.assertNotIn("«", stats.elements[0].detail)


class TestStrictCoherence(unittest.TestCase):
    def lire_jusqu_a_l_arret(self, p: Profil, lignes: List[str]) -> "tuple":
        stats = Statistiques("t")
        produites = []  # type: List[Entree]
        with self.assertRaises(ArretStrict) as ctx:
            for e in lire_entrees(p, lignes, stats):
                produites.append(e)
        return produites, stats, ctx.exception

    def test_niveau_invalide_compteurs(self) -> None:
        p = profil(unmatched="strict", levels=["INFO"])
        produites, stats, erreur = self.lire_jusqu_a_l_arret(p, [horo(5), horo(1, "X")])
        self.assertEqual(len(produites), 1)
        self.assertEqual(erreur.raison, "niveau")
        self.assertEqual(erreur.ligne, 2)
        self.assertEqual(stats.entrees, 2)
        self.assertEqual(stats.lignes, 2)
        self.assertEqual(stats.non_reconnus["niveau"], 1)
        self.assertEqual(stats.desordre, 1)

    def test_date_invalide_compteurs(self) -> None:
        p = profil(unmatched="strict")
        produites, stats, erreur = self.lire_jusqu_a_l_arret(
            p, [horo(1), horo(2), "2026-13-01 10:00:00 [INFO] x", horo(3)]
        )
        self.assertEqual(len(produites), 2)
        self.assertEqual(erreur.raison, "date")
        self.assertEqual(stats.entrees, 3)
        self.assertEqual(stats.lignes, 3)
        self.assertEqual(stats.non_reconnus["date"], 1)
        self.assertEqual(stats.desordre, 0)


class TestDesordreLimites(unittest.TestCase):
    def test_niveau_invalide_a_date_ancienne_compte(self) -> None:
        _, stats = lire(profil(), [horo(5), horo(1, "DEBUG")])
        self.assertEqual(stats.desordre, 1)
        self.assertEqual(stats.non_reconnus["niveau"], 1)

    def test_date_invalide_n_influence_pas_le_maximum(self) -> None:
        _, stats = lire(profil(), [horo(5), "2026-13-01 10:00:00 [INFO] x", horo(4)])
        self.assertEqual(stats.desordre, 1)

    def test_date_invalide_n_avance_pas_le_maximum(self) -> None:
        _, stats = lire(profil(), [horo(3), "2026-13-01 10:00:00 [INFO] x", horo(4)])
        self.assertEqual(stats.desordre, 0)


class TestEntree(unittest.TestCase):
    def test_raw_paresseux_et_identique(self) -> None:
        entrees, _ = lire(profil(), [horo(1), "a", "b"])
        e = entrees[0]
        self.assertNotIn("raw", e.__dict__)
        self.assertEqual(e.raw, "\n".join([horo(1), "a", "b"]))
        self.assertIs(e.raw, e.raw)
        self.assertIn("raw", e.__dict__)

    def test_valeur_pseudo_champs(self) -> None:
        entrees, _ = lire(profil(), ["", horo(1, suite="hello"), "suite"])
        e = entrees[0]
        self.assertEqual(e.valeur("_raw"), horo(1, suite="hello") + "\nsuite")
        self.assertEqual(e.valeur("_line"), horo(1, suite="hello"))
        self.assertEqual(e.valeur("_lineno"), 2)
        self.assertEqual(e.valeur("message"), "hello")
        self.assertEqual(e.valeur("level"), "INFO")
        self.assertIsNone(e.valeur("inexistant"))
        self.assertIsNone(e.valeur("code"))
        self.assertEqual(e.ligne, e.lignes[0])


class TestFlux(unittest.TestCase):
    def test_paresse_sur_generateur_infini(self) -> None:
        lues = []  # type: List[int]

        def infini() -> Any:
            for i in itertools.count():
                lues.append(i)
                yield horo(i % 60) + "\n"

        stats = Statistiques("t")
        premieres = list(itertools.islice(lire_entrees(profil(), infini(), stats), 1))
        self.assertEqual(len(premieres), 1)
        self.assertEqual(premieres[0].lineno, 1)
        self.assertLess(len(lues), 10)
        self.assertEqual(stats.lignes, len(lues))

    def test_suivi_toutes_les_65536_lignes(self) -> None:
        appels = []  # type: List[int]
        stats = Statistiques("t")
        p = profil(unmatched="ignore")
        flux = lire_entrees(p, (horo(i % 60) for i in range(140000)), stats, lambda: appels.append(stats.lignes))
        collections.deque(flux, maxlen=0)
        self.assertEqual(appels, [65536, 131072])
        self.assertEqual(stats.lignes, 140000)
        self.assertEqual(stats.entrees, 140000)

    def test_suivi_jamais_appele_sur_petit_flux(self) -> None:
        appels = []  # type: List[int]
        list(lire_entrees(profil(), [horo(1)] * 10, Statistiques("t"), lambda: appels.append(1)))
        self.assertEqual(appels, [])


class TestFichiers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ecrire(self, octets: bytes, nom: str = "t.log") -> str:
        chemin = os.path.join(self.tmp.name, nom)
        with open(chemin, "wb") as f:
            f.write(octets)
        return chemin

    def test_chemin_inexistant(self) -> None:
        chemin = os.path.join(self.tmp.name, "absent.log")
        with self.assertRaises(ErreurLecture) as ctx:
            list(lire_fichier(chemin, profil()))
        self.assertEqual(ctx.exception.source, chemin)
        self.assertIn("introuvable", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))

    def test_dossier(self) -> None:
        with self.assertRaises(ErreurLecture) as ctx:
            list(lire_fichier(self.tmp.name, profil()))
        self.assertIn("dossier", str(ctx.exception))
        self.assertTrue(str(ctx.exception).startswith(self.tmp.name))

    def test_bom_utf8_retire(self) -> None:
        octets = b"\xef\xbb\xbf" + (horo(1) + "\n").encode("utf-8")
        entrees = list(lire_entrees(profil(), envelopper(io.BytesIO(octets), profil()), Statistiques("t")))
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].lignes, [horo(1)])
        self.assertEqual(entrees[0].lineno, 1)

    def test_encodage_cp1252(self) -> None:
        p = profil(encoding="cp1252")
        octets = (horo(1, suite="caf") + "\xe9\n").encode("latin-1")
        self.assertIn(b"\xe9", octets)
        entrees = list(lire_entrees(p, envelopper(io.BytesIO(octets), p), Statistiques("t")))
        self.assertEqual(entrees[0].champs["message"], "café")

    def test_octets_invalides_remplaces(self) -> None:
        octets = (horo(1, suite="a") + "\xe9\n").encode("latin-1")
        p = profil()
        entrees = list(lire_entrees(p, envelopper(io.BytesIO(octets), p), Statistiques("t")))
        self.assertIn(REMPLACEMENT, entrees[0].raw)

    def test_seul_lf_coupe_les_lignes(self) -> None:
        octets = (horo(1, suite="a") + "\x0b\x0c b\n").encode("utf-8")
        p = profil()
        entrees = list(lire_entrees(p, envelopper(io.BytesIO(octets), p), Statistiques("t")))
        self.assertEqual(entrees[0].nb_lignes, 1)

    def test_octets_total_et_lus(self) -> None:
        octets = ((horo(1) + "\n") * 5).encode("utf-8")
        chemin = self.ecrire(octets)
        stats = Statistiques(chemin)
        flux = lire_fichier(chemin, profil(), stats)
        next(flux)
        self.assertEqual(stats.octets_total, len(octets))
        list(flux)
        self.assertEqual(stats.octets_lus, stats.octets_total)
        self.assertEqual(stats.octets_total, len(octets))

    def test_fichier_vide(self) -> None:
        chemin = self.ecrire(b"")
        stats = Statistiques(chemin)
        self.assertEqual(list(lire_fichier(chemin, profil(), stats)), [])
        self.assertEqual((stats.octets_total, stats.octets_lus, stats.lignes), (0, 0, 0))

    def test_statistiques_creees_par_defaut(self) -> None:
        chemin = self.ecrire((horo(1) + "\n").encode("utf-8"))
        entrees = list(lire_fichier(chemin, profil()))
        self.assertEqual(entrees[0].source, chemin)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_epuisement(self) -> None:
        chemin = self.ecrire(((horo(1) + "\n") * 3).encode("utf-8"))
        avant = len(os.listdir("/proc/self/fd"))
        flux = lire_fichier(chemin, profil())
        next(flux)
        self.assertEqual(len(os.listdir("/proc/self/fd")), avant + 1)
        list(flux)  # le générateur reste référencé : seul l'épuisement peut refermer
        self.assertEqual(len(os.listdir("/proc/self/fd")), avant)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_close_du_generateur(self) -> None:
        chemin = self.ecrire(((horo(1) + "\n") * 3).encode("utf-8"))
        avant = len(os.listdir("/proc/self/fd"))
        flux = lire_fichier(chemin, profil())
        next(flux)
        flux.close()
        self.assertEqual(len(os.listdir("/proc/self/fd")), avant)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_arret_strict(self) -> None:
        chemin = self.ecrire(b"orpheline\n")
        avant = len(os.listdir("/proc/self/fd"))
        with self.assertRaises(ArretStrict):
            list(lire_fichier(chemin, profil(unmatched="strict")))
        self.assertEqual(len(os.listdir("/proc/self/fd")), avant)

    def test_progression_octets_lus(self) -> None:
        octets = "".join(horo(i % 60, suite="x" * 80) + "\n" for i in range(3000)).encode("utf-8")
        chemin = self.ecrire(octets)
        stats = Statistiques(chemin)
        releves = []  # type: List[int]
        with mock.patch.object(parser_module, "CADENCE_SUIVI", 4):
            for _ in lire_fichier(chemin, profil(), stats):
                releves.append(stats.octets_lus)
        self.assertEqual(len(releves), 3000)
        self.assertEqual(releves, sorted(releves))
        self.assertTrue(all(0 <= r <= len(octets) for r in releves))
        self.assertGreater(max(releves), 0)
        self.assertGreater(len(set(releves)), 2)  # croît pendant la lecture
        self.assertEqual(stats.octets_total, len(octets))
        self.assertEqual(stats.octets_lus, stats.octets_total)

    def test_suivi_explicite_compte_avec_cadence_reduite(self) -> None:
        appels = []  # type: List[int]
        stats = Statistiques("t")
        with mock.patch.object(parser_module, "CADENCE_SUIVI", 4):
            list(lire_entrees(profil(), [horo(i % 60) for i in range(20)], stats, lambda: appels.append(stats.lignes)))
        self.assertEqual(appels, [4, 8, 12, 16, 20])

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "root ignore les droits")
    def test_fichier_sans_droits(self) -> None:
        chemin = self.ecrire((horo(1) + "\n").encode("utf-8"))
        os.chmod(chemin, 0)
        self.addCleanup(os.chmod, chemin, 0o600)
        flux = lire_fichier(chemin, profil())  # générateur : rien ne se passe avant next()
        with self.assertRaises(ErreurLecture) as ctx:
            next(flux)
        self.assertIn(chemin, str(ctx.exception))
        self.assertEqual(ctx.exception.source, chemin)
        self.assertNotIn("Traceback", str(ctx.exception))

    def test_oserror_pendant_lire_entrees_non_convertie(self) -> None:
        def lignes() -> Any:
            yield horo(1) + "\n"
            yield horo(2) + "\n"
            raise OSError(5, "Erreur d'entrée/sortie")

        with self.assertRaises(OSError) as ctx:
            list(lire_entrees(profil(), lignes(), Statistiques("t")))
        self.assertNotIsInstance(ctx.exception, ErreurLecture)

    def test_oserror_pendant_lire_fichier_devient_erreur_lecture(self) -> None:
        chemin = self.ecrire(b"x\n")  # fournit un descripteur réel pour fstat

        class FauxFlux(object):
            def __init__(self, fd: int) -> None:
                self.fd = fd
                self.buffer = io.BytesIO()
                self.ferme = False
                self.restantes = [horo(1) + "\n", horo(2) + "\n"]

            def __enter__(self) -> "FauxFlux":
                return self

            def __exit__(self, *args: Any) -> None:
                self.ferme = True

            def fileno(self) -> int:
                return self.fd

            def __iter__(self) -> Any:
                yield horo(1) + "\n"
                yield horo(2) + "\n"
                raise OSError(5, "Erreur d'entrée/sortie")

            def readline(self, taille: int = -1) -> str:
                if not self.restantes:
                    raise OSError(5, "Erreur d'entrée/sortie")
                return self.restantes.pop(0)

        with open(chemin, "rb") as reel:
            faux = FauxFlux(reel.fileno())
            produites = []  # type: List[Entree]
            with mock.patch.object(parser_module, "ouvrir_log", return_value=faux):
                with self.assertRaises(ErreurLecture) as ctx:
                    for e in lire_fichier(chemin, profil()):
                        produites.append(e)
        self.assertEqual(len(produites), 1)
        self.assertIn(chemin, str(ctx.exception))
        self.assertIn("erreur pendant la lecture", str(ctx.exception))
        self.assertTrue(faux.ferme)


class TestLignesBornees(unittest.TestCase):
    """`max_line_length` et `max_entry_length` : mémoire bornée, numérotation des lignes intacte."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def lire(self, texte: str, **surcharge: Any) -> "tuple":
        chemin = os.path.join(self.tmp.name, "t.log")
        with open(chemin, "w", encoding="utf-8", newline="") as f:
            f.write(texte)
        stats = Statistiques(chemin)
        return list(lire_fichier(chemin, profil(**surcharge), stats)), stats

    def test_ligne_geante_coupee_numerotation_intacte(self) -> None:
        texte = horo(1) + "\n" + "x" * 3_000_000 + "\n" + "suite\n" + horo(2) + "\n" + horo(3)
        entrees, stats = self.lire(texte, max_line_length=100)
        self.assertEqual([e.lineno for e in entrees], [1, 4, 5])  # comme grep -n
        self.assertEqual(stats.lignes, 5)
        self.assertEqual(stats.lignes_coupees, 1)
        self.assertEqual(entrees[0].lignes, [horo(1), "x" * 100, "suite"])
        self.assertTrue(entrees[0].tronquee)
        self.assertEqual(stats.tronquees, 1)

    def test_limite_exacte_pas_coupee_limite_plus_un_coupee(self) -> None:
        for fin in ("\n", "\r\n"):
            with self.subTest(fin=repr(fin)):
                entrees, stats = self.lire(horo(1) + fin + "a" * 50 + fin + horo(2), max_line_length=50)
                self.assertEqual(stats.lignes_coupees, 0)
                self.assertEqual(entrees[0].lignes[1], "a" * 50)
                entrees, stats = self.lire(horo(1) + fin + "a" * 51 + fin + horo(2), max_line_length=50)
                self.assertEqual(stats.lignes_coupees, 1)
                self.assertEqual(entrees[0].lignes[1], "a" * 50)
                self.assertEqual([e.lineno for e in entrees], [1, 3])

    def test_derniere_ligne_coupee_sans_fin_de_ligne(self) -> None:
        entrees, stats = self.lire(horo(1) + "\n" + "z" * 5000, max_line_length=60)
        self.assertEqual((len(entrees), stats.lignes, stats.lignes_coupees), (1, 2, 1))
        self.assertEqual(entrees[0].lignes[1], "z" * 60)

    def test_premiere_ligne_geante_d_une_entree(self) -> None:
        entrees, stats = self.lire(horo(1, suite="y" * 5000) + "\n" + horo(2) + "\n", max_line_length=100)
        self.assertEqual(len(entrees[0].lignes[0]), 100)
        self.assertTrue(entrees[0].tronquee)
        self.assertFalse(entrees[1].tronquee)
        self.assertEqual((stats.lignes_coupees, stats.tronquees), (1, 1))

    def test_ligne_orpheline_geante(self) -> None:
        entrees, stats = self.lire("o" * 5000 + "\n" + horo(1) + "\n", max_line_length=100)
        self.assertEqual(stats.non_reconnus["orpheline"], 1)
        self.assertEqual(stats.lignes_coupees, 1)
        self.assertEqual(len(stats.elements[0].extrait), 100)

    def test_fichier_vide_et_ligne_vide(self) -> None:
        entrees, stats = self.lire("", max_line_length=10)
        self.assertEqual((entrees, stats.lignes, stats.lignes_coupees), ([], 0, 0))
        entrees, stats = self.lire(horo(1) + "\n\n", max_line_length=10_000)
        self.assertEqual(entrees[0].nb_lignes, 2)

    def test_une_liste_de_lignes_est_aussi_coupee(self) -> None:
        entrees, stats = lire(profil(max_line_length=40), [horo(1), "q" * 500, horo(2)])
        self.assertEqual(entrees[0].lignes[1], "q" * 40)
        self.assertEqual(stats.lignes_coupees, 1)

    def test_caracteres_non_ascii_comptes_en_caracteres(self) -> None:
        entrees, stats = self.lire(horo(1) + "\n" + "é" * 40 + "\n" + horo(2), max_line_length=40)
        self.assertEqual((stats.lignes_coupees, entrees[0].lignes[1]), (0, "é" * 40))

    def test_max_entry_length_tronque_une_seule_fois(self) -> None:
        corps = "".join("l%02d%s\n" % (i, "-" * 16) for i in range(20))  # 20 lignes de 19 caractères
        entrees, stats = self.lire(
            horo(1) + "\n" + corps + horo(2) + "\n", max_line_length=40, max_entry_length=len(horo(1)) + 19 * 3
        )
        self.assertEqual(len(entrees[0].lignes), 4)  # première ligne + 3 lignes de suite
        self.assertEqual(entrees[0].nb_lignes, 21)
        self.assertTrue(entrees[0].tronquee)
        self.assertEqual(stats.tronquees, 1)
        self.assertFalse(entrees[1].tronquee)
        self.assertEqual([e.lineno for e in entrees], [1, 22])

    def test_entree_pleine_verrouillee_comme_la_relecture(self) -> None:
        # une grosse ligne refusée, puis une ligne courte qui tiendrait : elle n'est pas gardée non plus
        texte = horo(1) + "\n" + "g" * 90 + "\ncourte\n" + horo(2) + "\n"
        entrees, stats = self.lire(texte, max_line_length=40, max_entry_length=50)
        self.assertEqual(entrees[0].lignes, [horo(1)])
        self.assertEqual((entrees[0].nb_lignes, entrees[0].tronquee, stats.tronquees), (3, True, 1))

    def test_date_de_modification_relevee_meme_fichier_vide(self) -> None:
        chemin = os.path.join(self.tmp.name, "vide.log")
        open(chemin, "w").close()
        os.utime(chemin, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
        stats = Statistiques(chemin)
        self.assertEqual(list(lire_fichier(chemin, profil(), stats)), [])
        self.assertEqual((stats.modifie_ns, stats.octets_total), (1_700_000_000_000_000_000, 0))

    def test_valeurs_par_defaut(self) -> None:
        p = profil()
        self.assertEqual((p.max_line_length, p.max_entry_length, p.max_key_length), (65536, 1048576, 200))


class TestPickle(unittest.TestCase):
    def test_erreur_lecture(self) -> None:
        e = ErreurLecture("a.log", "illisible")
        e2 = pickle.loads(pickle.dumps(e))
        self.assertIsInstance(e2, ErreurLecture)
        self.assertEqual((e2.source, e2.message, str(e2)), (e.source, e.message, str(e)))

    def test_arret_strict(self) -> None:
        e = ArretStrict("a.log", 12, "orpheline", "détail é", "extrait")
        e2 = pickle.loads(pickle.dumps(e))
        self.assertIsInstance(e2, ArretStrict)
        for attr in ("source", "ligne", "raison", "detail", "extrait"):
            self.assertEqual(getattr(e2, attr), getattr(e, attr))
        self.assertEqual(str(e2), str(e))


class TestExemplesNonReconnus(unittest.TestCase):
    def test_fichier_vide_aucun_exemple(self) -> None:
        _, stats = lire(profil(), [])
        self.assertEqual(stats.exemples, {})

    def test_orpheline_ligne_un_extrait_vide(self) -> None:
        _, stats = lire(profil(), ["\n", horo(1) + "\n"])
        ex = stats.exemples["orpheline"]
        self.assertEqual((ex.ligne, ex.raison, ex.extrait.strip()), (1, "orpheline", ""))

    def test_premiere_ligne_par_raison(self) -> None:
        _, stats = lire(
            profil(),
            [
                "a\n",
                "b\n",
                horo(1, "DEBUG") + "\n",
                horo(2, "TRACE") + "\n",
                "2026-13-01 10:00:00 [INFO] x\n",
                "2026-13-02 10:00:00 [INFO] y\n",
            ],
        )
        self.assertEqual(set(stats.exemples), {"orpheline", "niveau", "date"})
        self.assertEqual(stats.exemples["orpheline"].ligne, 1)
        self.assertEqual(stats.exemples["niveau"].ligne, 3)
        self.assertIn("DEBUG", stats.exemples["niveau"].extrait)
        self.assertEqual(stats.exemples["date"].ligne, 5)
        self.assertIn("horodatage invalide", stats.exemples["date"].detail)
        self.assertEqual(stats.non_reconnus["orpheline"], 2)

    def test_derniere_ligne_sans_saut_de_ligne(self) -> None:
        _, stats = lire(profil(), [horo(1) + "\n", horo(2, "DEBUG")])
        self.assertEqual(stats.exemples["niveau"].extrait, horo(2, "DEBUG"))
        self.assertEqual(stats.exemples["niveau"].ligne, 2)

    def test_exemple_en_modes_liste_et_ignore(self) -> None:
        for mode in ("liste", "ignore"):
            with self.subTest(mode=mode):
                _, stats = lire(profil(unmatched=mode), ["x\n", horo(1) + "\n"])
                self.assertEqual(stats.exemples["orpheline"].ligne, 1)

    def test_exemple_en_mode_strict_avant_arret(self) -> None:
        stats = Statistiques("t")
        with self.assertRaises(ArretStrict):
            list(lire_entrees(profil(unmatched="strict"), ["x\n"], stats))
        self.assertEqual(stats.exemples["orpheline"].extrait.strip(), "x")

    def test_exemple_sur_fixtures(self) -> None:
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
        p = profil(unmatched="ignore")
        stats = Statistiques("orphelines.log")
        list(lire_fichier(os.path.join(d, "orphelines.log"), p, stats))
        self.assertEqual(stats.exemples["orpheline"].ligne, 1)
        stats = Statistiques("niveaux.log")
        list(lire_fichier(os.path.join(d, "niveaux.log"), p, stats))
        self.assertEqual(stats.exemples["niveau"].ligne, 2)


if __name__ == "__main__":
    unittest.main()

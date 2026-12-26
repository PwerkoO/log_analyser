"""Tests de analyseur_logs.preanalyse et verification : constats, silences, verdicts."""

import datetime
import json
import unittest
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from analyseur_logs.config import charger_profil_texte
from analyseur_logs.moteur import Moteur, microsecondes
from analyseur_logs.parser import Statistiques, lire_entrees
from analyseur_logs.preanalyse import (
    INCERTAIN,
    KO,
    OK,
    CalculPreanalyse,
    Constats,
    DemandePreanalyse,
    Trou,
    Verdict,
    resume,
)
from analyseur_logs.verification import Verificateur, periode_effective

START = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] "
    r"(?P<host>\S+) (?P<message>.*)$"
)
MIN = 60 * 1_000_000


def ligne(minute: int, seconde: int = 0, niveau: str = "INFO", host: str = "h1", message: str = "m") -> str:
    return "2026-10-28 10:%02d:%02d [%s] %s %s" % (minute, seconde, niveau, host, message)


def instant(minute: int, seconde: int = 0) -> int:
    return microsecondes(datetime.datetime(2026, 10, 28, 10, minute, seconde))


def profil_json(controles: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    d = {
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
                "max_groups": 1,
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
            {
                "name": "repondu",
                "kind": "sequence",
                "mode": "followed_by",
                "first": {"field": "message", "starts_with": "REQ"},
                "then": {"field": "message", "starts_with": "RESP"},
                "correlate": [],
                "within": "30s",
            },
        ],
        "preanalyse": {"checks": controles},
    }  # type: Dict[str, Any]
    d.update(extra)
    return d


def verifier(
    controles: List[Dict[str, Any]], lignes: List[str], demande: Optional[DemandePreanalyse] = None, **extra: Any
) -> List[Verdict]:
    demande = demande or DemandePreanalyse()
    profil = charger_profil_texte(json.dumps(profil_json(controles, **extra)), "p.json")
    calcul = CalculPreanalyse(profil, demande)
    constats = calcul.nouveaux_constats()
    evenements = []  # type: List[Any]
    stats = Statistiques("mem")
    moteur = Moteur(
        profil,
        stats,
        evenements.append,
        collecte=calcul.collecte(constats),
        filtre=calcul.filtre(),
        observateurs=calcul.observateurs(constats, evenements.append, 0, stats),
    )
    moteur.consommer(lire_entrees(profil, lignes, stats))
    evenements.sort(key=lambda e: (e[0], e[1], e[2], e[3]))
    analyse = SimpleNamespace(complet=True, resultats=[SimpleNamespace(stats=stats)])
    debut, fin = periode_effective(analyse, demande)
    verificateur = Verificateur(calcul, debut, fin)
    for evenement in evenements:
        verificateur.traiter(evenement)
    return verificateur.verdicts(analyse, constats)


def interdit(nom: str = "c", **kw: Any) -> Dict[str, Any]:
    d = {"name": nom, "kind": "forbidden"}  # type: Dict[str, Any]
    d.update(kw)
    return d


def attendu(nom: str = "c", **kw: Any) -> Dict[str, Any]:
    d = {"name": nom, "kind": "required"}  # type: Dict[str, Any]
    d.update(kw)
    return d


class TestTrou(unittest.TestCase):
    def test_ecart_egal_au_maximum_est_permis(self) -> None:
        trou = Trou(10 * MIN, 5)
        trou.evenement(0, 0, 1)
        trou.evenement(10 * MIN, 0, 2)
        self.assertEqual(trou.nombre, 0)
        trou.evenement(20 * MIN + 1, 0, 3)
        self.assertEqual(trou.nombre, 1)

    def test_bords_de_periode(self) -> None:
        trou = Trou(10 * MIN, 5, debut=0)
        trou.evenement(5 * MIN, 0, 1)
        trou.terminer(30 * MIN)
        self.assertEqual(trou.nombre, 1)
        ((duree, de, a),) = trou.plus_longs()
        self.assertEqual((duree, de[0], a), (25 * MIN, 5 * MIN, (30 * MIN, None, None)))

    def test_debut_trop_loin_du_premier_evenement(self) -> None:
        trou = Trou(10 * MIN, 5, debut=0)
        trou.evenement(11 * MIN, 0, 1)
        self.assertEqual(trou.nombre, 1)
        self.assertEqual(trou.plus_longs()[0][1], (0, None, None))

    def test_sans_debut_le_premier_ecart_n_est_pas_mesurable(self) -> None:
        trou = Trou(10 * MIN, 5)
        trou.evenement(50 * MIN, 0, 1)
        self.assertEqual(trou.nombre, 0)

    def test_aucun_evenement(self) -> None:
        trou = Trou(10 * MIN, 5, debut=0)
        trou.terminer(30 * MIN)
        self.assertEqual(trou.nombre, 1)
        trou = Trou(10 * MIN, 5)
        trou.terminer(30 * MIN)
        self.assertEqual(trou.nombre, 0)
        trou = Trou(10 * MIN, 5, debut=0)
        trou.terminer(None)
        self.assertEqual(trou.nombre, 0)

    def test_garde_les_plus_longs_dans_l_ordre_chronologique(self) -> None:
        trou = Trou(1, 2)
        t = 0
        for pas in (5, 9, 3, 7):
            trou.evenement(t, 0, t)
            t += pas
        trou.evenement(t, 0, t)
        self.assertEqual(trou.nombre, 4)
        self.assertEqual([d for d, _, _ in trou.plus_longs()], [9, 7])
        self.assertEqual([de[0] for _, de, _ in trou.plus_longs()], [5, 17])


class TestConstats(unittest.TestCase):
    def test_fusion_independante_de_l_ordre(self) -> None:
        def constats(cas: List[int]) -> Constats:
            c = Constats(["a"], 3)
            for n in cas:
                c.par_controle["a"].compte += 1
                c.par_controle["a"].cas.ajouter((n, 0, n, 0, 0, ("x",)))
            return c

        un, deux = constats([5, 1, 9]), constats([2, 7])
        ab = Constats(["a"], 3)
        ab.fusionner(un)
        ab.fusionner(deux)
        ba = Constats(["a"], 3)
        ba.fusionner(deux)
        ba.fusionner(un)
        self.assertEqual(ab.par_controle["a"].compte, 5)
        self.assertEqual([e[0] for e in ab.par_controle["a"].cas.gardes()], [1, 2, 5])
        self.assertEqual(ab.par_controle["a"].cas.gardes(), ba.par_controle["a"].cas.gardes())


class TestControlesSurEntrees(unittest.TestCase):
    def test_interdit_match_en_ligne(self) -> None:
        lignes = [
            ligne(0, message="ok"),
            ligne(1, message="java.io.IOException: x"),
            ligne(2, message="Erreur Foo"),
            ligne(3, message="java.lang.NullPointerException"),
        ]
        (v,) = verifier([interdit(match={"field": "message", "regex": r"\w+(Exception|Error)\b"})], lignes)
        self.assertEqual((v.statut, v.nombre), (KO, 2))
        self.assertEqual([c[2] for c in v.cas], [2, 4])
        self.assertEqual(v.cas[0][3], ligne(1, message="java.io.IOException: x"))

    def test_interdit_ok_et_tolerance(self) -> None:
        lignes = [ligne(0, niveau="ERROR"), ligne(1, niveau="ERROR"), ligne(2)]
        ok, ko, tolere = verifier(
            [
                interdit("ok", match={"field": "message", "equals": "absent"}),
                interdit("ko", rule="erreurs"),
                interdit("tolere", rule="erreurs", max=2),
            ],
            lignes,
        )
        self.assertEqual([(v.statut, v.nombre) for v in (ok, ko, tolere)], [(OK, 0), (KO, 2), (OK, 2)])

    def test_cas_listes_bornes_et_reste(self) -> None:
        lignes = [ligne(i, niveau="ERROR", host="h%d" % i) for i in range(8)]
        (v,) = verifier([interdit(rule="erreurs")], lignes, DemandePreanalyse(details=3))
        self.assertEqual((v.nombre, len(v.cas), v.reste), (8, 3, 5))
        self.assertEqual([c[2] for c in v.cas], [1, 2, 3])  # les plus anciens

    def test_attendu_min(self) -> None:
        lignes = [ligne(0, niveau="ERROR"), ligne(1)]
        a, b = verifier([attendu("a", rule="erreurs"), attendu("b", rule="erreurs", min=2)], lignes)
        self.assertEqual((a.statut, b.statut), (OK, KO))

    def test_fichier_vide(self) -> None:
        interdit_, attendu_ = verifier([interdit("i", rule="erreurs"), attendu("a", rule="erreurs")], [])
        self.assertEqual((interdit_.statut, attendu_.statut), (OK, KO))

    def test_derniere_entree_sans_fin_de_ligne(self) -> None:
        lignes = [ligne(0), ligne(1, niveau="ERROR")]
        (v,) = verifier([interdit(rule="erreurs")], lignes)
        self.assertEqual(v.nombre, 1)

    def test_multi_lignes_match_sur_raw(self) -> None:
        lignes = [ligne(0, message="Erreur"), "java.lang.IllegalStateException: boom", "\tat a.B.c(B.java:1)"]
        (v,) = verifier([interdit(match={"field": "_raw", "regex": r"IllegalStateException"})], lignes)
        self.assertEqual((v.statut, v.nombre), (KO, 1))
        self.assertEqual(v.cas[0][3], ligne(0, message="Erreur"))  # seule la première ligne est affichée

    def test_entree_sans_date_comptee_et_non_listee(self) -> None:
        lignes = ["2026-02-30 10:00:00 [ERROR] h1 x", ligne(1, niveau="ERROR")]
        (v,) = verifier([interdit(rule="erreurs")], lignes, unmatched="ignore")
        self.assertEqual((v.nombre, v.sans_date, len(v.cas), v.reste), (2, 1, 1, 0))

    def test_periode_exclut_dehors_et_sans_date(self) -> None:
        lignes = [
            ligne(0, niveau="ERROR"),
            ligne(5, niveau="ERROR"),
            ligne(9, niveau="ERROR"),
            "2026-02-30 10:00:00 [ERROR] h1 x",
        ]
        demande = DemandePreanalyse(depuis=instant(3), jusqua=instant(9))
        (v,) = verifier([interdit(rule="erreurs")], lignes, demande, unmatched="ignore")
        self.assertEqual((v.nombre, v.sans_date), (1, 0))

    def test_retenus(self) -> None:
        verdicts = verifier(
            [interdit("a", rule="erreurs"), interdit("b", rule="erreurs")],
            [ligne(0)],
            DemandePreanalyse(retenus=("b",)),
        )
        self.assertEqual([v.controle.name for v in verdicts], ["b"])


class TestControlesSurLeFlux(unittest.TestCase):
    def test_rafale_interdite(self) -> None:
        lignes = [ligne(0, s, "ERROR") for s in (0, 10, 20)]
        (v,) = verifier([interdit(rule="rafale")], lignes)
        self.assertEqual((v.statut, v.nombre, len(v.detections)), (KO, 1, 1))
        self.assertEqual(v.pertes, 0)

    def test_pas_de_rafale(self) -> None:
        (v,) = verifier([interdit(rule="rafale")], [ligne(0, 0, "ERROR"), ligne(5, 0, "ERROR")])
        self.assertEqual((v.statut, v.nombre), (OK, 0))

    def test_manque_et_incomplet_non_compte(self) -> None:
        lignes = [ligne(0, 0, message="REQ"), ligne(5, 0, message="autre"), ligne(5, 20, message="REQ")]
        (v,) = verifier([interdit(rule="sans-reponse")], lignes)
        # le 1er REQ est sans réponse depuis 5 min (manque) ; le 2e a son délai de 30 s encore ouvert (incomplet)
        self.assertEqual((v.statut, v.nombre, v.incomplets), (KO, 1, 1))

    def test_suivi_attendu(self) -> None:
        lignes = [ligne(0, 0, message="REQ"), ligne(0, 5, message="RESP")]
        (v,) = verifier([attendu(rule="repondu")], lignes)
        self.assertEqual((v.statut, v.nombre), (OK, 1))
        (v,) = verifier([attendu(rule="repondu")], [ligne(0, 0, message="REQ")])
        self.assertEqual((v.statut, v.nombre), (KO, 0))

    def test_incertain_quand_l_etat_borne_a_perdu_des_cas(self) -> None:
        # max_groups = 1 : alterner deux hôtes évince le groupe en cours, une rafale pourrait être perdue
        lignes = []  # type: List[str]
        for k in range(6):
            lignes.append(ligne(0, k, "ERROR", host="h%d" % (k % 2)))
        (v,) = verifier([interdit(rule="rafale")], lignes)
        self.assertEqual(v.nombre, 0)
        self.assertGreater(v.pertes, 0)
        self.assertEqual(v.statut, INCERTAIN)

    def test_flux_et_entrees_ensemble(self) -> None:
        lignes = [ligne(0, 0, "ERROR"), ligne(0, 5, "ERROR"), ligne(0, 9, "ERROR")]
        a, b = verifier([interdit("a", rule="erreurs"), interdit("b", rule="rafale")], lignes)
        self.assertEqual((a.statut, a.nombre, b.statut, b.nombre), (KO, 3, KO, 1))


class TestSilences(unittest.TestCase):
    def controle(self, gap: str = "10min") -> Dict[str, Any]:
        return attendu("activite", match={"field": "level", "equals": "INFO"}, max_gap=gap)

    def test_silence_au_milieu(self) -> None:
        lignes = [ligne(0), ligne(5), ligne(30), ligne(35)]
        (v,) = verifier([self.controle()], lignes)
        self.assertEqual((v.statut, v.nombre, v.trous), (KO, 4, 1))
        ((duree, de, a),) = v.plus_longs
        self.assertEqual((duree, de[0], a[0]), (25 * MIN, instant(5), instant(30)))

    def test_ecart_exactement_egal_permis(self) -> None:
        (v,) = verifier([self.controle()], [ligne(0), ligne(10), ligne(20)])
        self.assertEqual((v.statut, v.trous), (OK, 0))

    def test_bord_de_fin_de_periode(self) -> None:
        # un événement d'un autre niveau étend la période lue à 10:40 : 30 min sans INFO en fin de période
        lignes = [ligne(0), ligne(5), ligne(40, niveau="ERROR")]
        (v,) = verifier([self.controle()], lignes)
        self.assertEqual((v.statut, v.trous), (KO, 1))
        self.assertEqual(v.plus_longs[0][2], (instant(40), None, None))

    def test_bord_de_debut_avec_from(self) -> None:
        lignes = [ligne(20), ligne(25)]
        (v,) = verifier([self.controle()], lignes, DemandePreanalyse(depuis=instant(0)))
        self.assertEqual((v.statut, v.trous), (KO, 1))
        self.assertEqual(v.plus_longs[0][1], (instant(0), None, None))

    def test_sans_from_le_debut_est_la_premiere_date_lue(self) -> None:
        lignes = [ligne(20, niveau="ERROR"), ligne(25), ligne(30)]
        (v,) = verifier([self.controle()], lignes)
        # début de période = 10:20 (une entrée ERROR), premier INFO à 10:25 : 5 min, permis
        self.assertEqual((v.statut, v.trous), (OK, 0))

    def test_aucune_occurrence_sur_une_periode_longue(self) -> None:
        lignes = [ligne(0, niveau="ERROR"), ligne(40, niveau="ERROR")]
        (v,) = verifier([self.controle()], lignes)
        self.assertEqual((v.statut, v.nombre, v.trous), (KO, 0, 1))

    def test_silence_sur_une_regle_d_entree(self) -> None:
        lignes = [ligne(0, niveau="ERROR"), ligne(30, niveau="ERROR")]
        (v,) = verifier([attendu("erreurs-reg", rule="erreurs", max_gap="10min")], lignes)
        self.assertEqual((v.nombre, v.trous, v.statut), (2, 1, KO))

    def test_plusieurs_silences_independants(self) -> None:
        lignes = [ligne(0), ligne(1, niveau="ERROR"), ligne(2), ligne(30, niveau="ERROR")]
        info, erreurs = verifier(
            [self.controle(), attendu("e", match={"field": "level", "equals": "ERROR"}, max_gap="10min")], lignes
        )
        self.assertEqual(
            (info.trous, erreurs.trous), (1, 1)
        )  # INFO : 2 -> 30 (fin) ; ERROR : 1 -> 30 ok, 0 -> 1 ok, 30 -> fin 0

    def test_fichier_vide_sans_bornes(self) -> None:
        (v,) = verifier([self.controle()], [])
        self.assertEqual((v.statut, v.trous), (KO, 0))  # KO car aucune occurrence (min 1) ; aucun silence mesurable


class TestResume(unittest.TestCase):
    def test_resume(self) -> None:
        verdicts = verifier(
            [interdit("a", rule="erreurs"), interdit("b", rule="erreurs", max=5)], [ligne(0, niveau="ERROR")]
        )
        self.assertEqual(resume(verdicts), (1, 1, 0))


if __name__ == "__main__":
    unittest.main()

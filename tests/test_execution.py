"""Tests de analyseur_logs.execution : événements des règles d'entrée, compteurs, période, règles voulues."""

import datetime
import json
import unittest
from typing import Any, Dict, List, Optional, Tuple

from analyseur_logs.config import ErreurConfig, charger_profil_texte
from analyseur_logs.execution import CalculExecution, DemandeExecution, Retenues, regles_voulues
from analyseur_logs.moteur import Moteur, microsecondes
from analyseur_logs.parser import Statistiques, lire_entrees

START = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] "
    r"(?P<host>\S+) (?P<message>.*)$"
)


def ligne(minute: int, niveau: str = "INFO", host: str = "h1", message: str = "m") -> str:
    return "2026-10-28 10:%02d:00 [%s] %s %s" % (minute, niveau, host, message)


def instant(minute: int) -> int:
    return microsecondes(datetime.datetime(2026, 10, 28, 10, minute, 0))


def profil_json(**extra: Any) -> Dict[str, Any]:
    d = {
        "version": 1,
        "name": "test",
        "start_line": START,
        "fields": {"date": {"type": "date"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "levels": ["INFO", "ERROR"],
        "rules": [
            {"name": "erreurs", "match": {"field": "level", "equals": "ERROR"}},
            {"name": "tout", "match": {"field": "message", "regex": "."}},
            {
                "name": "rafale",
                "kind": "window",
                "match": {"field": "level", "equals": "ERROR"},
                "count": 2,
                "within": "1min",
                "group_by": ["host"],
                "max_groups": 1,
            },
        ],
    }  # type: Dict[str, Any]
    d.update(extra)
    return d


def executer(
    demande: DemandeExecution, lignes: List[str], **extra: Any
) -> Tuple[List[Any], Retenues, Statistiques, CalculExecution]:
    profil = charger_profil_texte(json.dumps(profil_json(**extra)), "p.json")
    calcul = CalculExecution(profil, demande)
    retenues = calcul.nouvelles_retenues()
    stats = Statistiques("mem")
    evenements = []  # type: List[Any]
    observateurs, collecte, vider = calcul.brancher(retenues)
    moteur = Moteur(
        profil, stats, evenements.append, collecte=collecte, filtre=calcul.filtre(), observateurs=observateurs
    )
    moteur.consommer(lire_entrees(profil, lignes, stats))
    evenements.extend(vider())
    evenements.sort(key=lambda e: (e[0], e[1], e[2], e[3]))
    return evenements, retenues, stats, calcul


class TestEvenements(unittest.TestCase):
    def test_un_evenement_par_entree_et_par_regle(self) -> None:
        lignes = [ligne(0), ligne(1, "ERROR"), ligne(2)]
        ev, retenues, stats, calcul = executer(DemandeExecution(("erreurs", "tout")), lignes)
        index = {r.name: r.index for r in calcul.regles_entree}
        # l'entrée 2 est retenue par les deux règles : deux événements, triés par index de règle
        self.assertEqual(
            [(e[0], e[2], e[3]) for e in ev],
            [
                (instant(0), 1, index["tout"]),
                (instant(1), 2, index["erreurs"]),
                (instant(1), 2, index["tout"]),
                (instant(2), 3, index["tout"]),
            ],
        )
        self.assertEqual(retenues.par_regle, {"erreurs": 1, "tout": 3})
        self.assertEqual(stats.evenements, 4)
        self.assertEqual(stats.selections["erreurs"], 1)  # le comptage du moteur est inchangé

    def test_regles_non_choisies_ignorees(self) -> None:
        ev, retenues, _, _ = executer(DemandeExecution(("erreurs",)), [ligne(0), ligne(1, "ERROR")])
        self.assertEqual(len(ev), 1)
        self.assertEqual(retenues.par_regle, {"erreurs": 1})

    def test_valeurs_par_defaut_premiere_ligne(self) -> None:
        ev, _, _, calcul = executer(DemandeExecution(("erreurs",)), [ligne(1, "ERROR", message="boom")])
        self.assertEqual(calcul.champs, ("_line",))
        self.assertIn("boom", ev[0][5][0])

    def test_champs_demandes(self) -> None:
        ev, _, _, calcul = executer(
            DemandeExecution(("erreurs",), champs=("host", "level")), [ligne(1, "ERROR", host="srv")]
        )
        self.assertEqual(calcul.types, ("str", "str"))
        self.assertEqual(ev[0][5], ("srv", "ERROR"))

    def test_champ_extrait_par_une_regle_posterieure_visible(self) -> None:
        regles = profil_json()["rules"]
        regles.append(
            {
                "name": "ex",
                "match": {"field": "message", "regex": "tag="},
                "action": "extract",
                "fields": {"tag": {"source": "message", "regex": "tag=(?P<v>\\w+)", "type": "str"}},
            }
        )
        ev, _, _, _ = executer(
            DemandeExecution(("erreurs",), champs=("tag",)), [ligne(1, "ERROR", message="tag=abc")], rules=regles
        )
        self.assertEqual(ev[0][5], ("abc",))

    def test_fenetre_choisie_produit_ses_evenements(self) -> None:
        lignes = [ligne(1, "ERROR"), ligne(1, "ERROR")]
        ev, _, _, calcul = executer(DemandeExecution(("rafale",)), lignes)
        self.assertEqual(calcul.regles_entree, ())
        self.assertTrue(ev)
        self.assertTrue(all(e[3] == calcul.regles_multi[0].index for e in ev))

    def test_sans_regle_multi_aucun_evenement_de_fenetre(self) -> None:
        ev, _, _, calcul = executer(DemandeExecution(("erreurs",)), [ligne(1, "ERROR"), ligne(1, "ERROR")])
        self.assertEqual(calcul.indices_multi(), frozenset())
        self.assertEqual([e[3] for e in ev], [calcul.regles_entree[0].index] * 2)

    def test_compter_n_emet_rien(self) -> None:
        ev, retenues, stats, _ = executer(
            DemandeExecution(("erreurs", "tout"), compter=True), [ligne(0), ligne(1, "ERROR")]
        )
        self.assertEqual(ev, [])
        self.assertEqual(retenues.par_regle, {"erreurs": 1, "tout": 2})
        self.assertEqual(stats.evenements, 0)

    def test_periode(self) -> None:
        lignes = [ligne(0), ligne(1), ligne(2), ligne(3)]
        ev, retenues, _, _ = executer(DemandeExecution(("tout",), depuis=instant(1), jusqua=instant(3)), lignes)
        self.assertEqual([e[0] for e in ev], [instant(1), instant(2)])
        self.assertEqual(retenues.par_regle, {"tout": 2})

    def test_entree_sans_date_comptee_et_non_emise(self) -> None:
        lignes = ["2026-99-99 10:00:00 [ERROR] h1 date impossible", ligne(1, "ERROR")]
        ev, retenues, _, _ = executer(DemandeExecution(("erreurs",)), lignes)
        self.assertEqual(len(ev), 1)
        self.assertEqual(retenues.par_regle, {"erreurs": 1})
        self.assertEqual(retenues.sans_date, {"erreurs": 1})

    def test_fichier_vide_et_derniere_entree_sans_fin_de_ligne(self) -> None:
        ev, retenues, _, _ = executer(DemandeExecution(("tout",)), [])
        self.assertEqual((ev, retenues.par_regle), ([], {"tout": 0}))
        ev, retenues, _, _ = executer(DemandeExecution(("tout",)), [ligne(0), "suite", ligne(1)])
        self.assertEqual(retenues.par_regle, {"tout": 2})

    def test_profil_sans_horodatage_refuse(self) -> None:
        donnees = profil_json(
            start_line=r"^(?P<level>\w+) (?P<message>.*)$",
            fields={},
            rules=[{"name": "erreurs", "match": {"field": "level", "equals": "ERROR"}}],
        )
        del donnees["date_format"]
        profil = charger_profil_texte(json.dumps(donnees), "p.json")
        with self.assertRaises(ErreurConfig):
            CalculExecution(profil, DemandeExecution(("erreurs",)))


class TestLimite(unittest.TestCase):
    def test_garde_les_plus_anciens_par_regle_sans_perdre_les_totaux(self) -> None:
        lignes = [ligne(m, "ERROR") for m in (5, 1, 3, 2, 4)]  # fichier dans le désordre
        ev, retenues, stats, _ = executer(DemandeExecution(("erreurs", "tout"), limite=2), lignes)
        self.assertEqual(retenues.par_regle, {"erreurs": 5, "tout": 5})
        par_regle = {}  # type: Dict[int, List[int]]
        for e in ev:
            par_regle.setdefault(e[3], []).append(e[0])
        self.assertEqual(sorted(par_regle.values()), [[instant(1), instant(2)]] * 2)
        self.assertEqual(stats.evenements, 10)

    def test_limite_plus_grande_que_le_tampon_ignoree(self) -> None:
        profil = charger_profil_texte(json.dumps(profil_json()), "p.json")
        calcul = CalculExecution(profil, DemandeExecution(("tout",), limite=100))
        retenues = calcul.nouvelles_retenues()
        stats, ev = Statistiques("mem"), []  # type: Statistiques, List[Any]
        observateurs, collecte, vider = calcul.brancher(retenues, capacite=10)
        Moteur(
            profil, stats, ev.append, collecte=collecte, filtre=calcul.filtre(), observateurs=observateurs
        ).consommer(lire_entrees(profil, [ligne(m) for m in range(5)], stats))
        self.assertEqual((len(ev), vider()), (5, []))


class TestRetenues(unittest.TestCase):
    def test_fusion(self) -> None:
        a, b = Retenues(["x", "y"]), Retenues(["x", "y"])
        a.par_regle["x"], b.par_regle["x"], b.par_regle["y"], b.sans_date["y"] = 2, 3, 1, 4
        a.fusionner(b)
        self.assertEqual((a.par_regle, a.sans_date), ({"x": 5, "y": 1}, {"x": 0, "y": 4}))


class TestReglesVoulues(unittest.TestCase):
    def profil(self) -> Any:
        return charger_profil_texte(json.dumps(profil_json()), "p.json")

    def test_toutes_par_defaut_dans_l_ordre_du_profil(self) -> None:
        self.assertEqual(regles_voulues(self.profil(), None), ("erreurs", "tout", "rafale"))
        self.assertEqual(regles_voulues(self.profil(), []), ("erreurs", "tout", "rafale"))

    def test_ordre_donne_et_doublons(self) -> None:
        self.assertEqual(regles_voulues(self.profil(), ["rafale", "erreurs", "rafale"]), ("rafale", "erreurs"))

    def test_inconnue_avec_suggestion(self) -> None:
        with self.assertRaises(ErreurConfig) as c:
            regles_voulues(self.profil(), ["erreur", "x"])
        texte = str(c.exception)
        self.assertIn("--rule[0]", texte)
        self.assertIn("vouliez-vous dire « erreurs »", texte)
        self.assertIn("--rule[1]", texte)

    def test_option_nomme_le_reglage(self) -> None:
        with self.assertRaises(ErreurConfig) as c:
            regles_voulues(self.profil(), ["x"], option="rules")
        self.assertIn("rules[0]", str(c.exception))
        self.assertNotIn("--rule", str(c.exception))

    def test_profil_sans_regle(self) -> None:
        profil = charger_profil_texte(json.dumps(profil_json(rules=[])), "p.json")
        with self.assertRaises(ErreurConfig) as c:
            regles_voulues(profil, None)
        self.assertIn("aucune règle", str(c.exception))


if __name__ == "__main__":
    unittest.main()

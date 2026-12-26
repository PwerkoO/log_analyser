"""Tests des réponses des cônes (`trajectories.cones.results`) : grammaire, rattachement par id, vue JSON.

Les lignes sont celles du profil `profiles/trajectoires-enu.json` (forme « Beam result {id=…, result=…} » proposée,
fictive tant qu'un vrai log ne l'a pas confirmée)."""

import copy
import datetime
import json
import os
import tempfile
import unittest
from typing import Any, Dict, List

from analyseur_logs.config import ErreurConfig, charger_profil_texte
from analyseur_logs.ordre import Reglages
from analyseur_logs.trajectoires import Collecteur, analyser, demande
from analyseur_logs.vues_json import vue_scene

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFIL = os.path.join(RACINE, "profiles", "trajectoires-enu.json")
with open(PROFIL, encoding="utf-8") as _f:
    ENU = json.load(_f)


def cone(hms: str, ident: Any = None, type_: str = "Beam1") -> str:
    fin = ", id=%s}" % ident if ident is not None else "}"
    return "2026-12-22 %s INFO  Cone played {type=%s, elStart=0, elStop=10, azStart=10, azStop=40%s" % (hms, type_, fin)


def reponse(hms: str, ident: Any, resultat: Any) -> str:
    return "2026-12-22 %s INFO  Beam result {id=%s, result=%s}" % (hms, ident, resultat)


def lire(lignes: List[str], texte_profil: str = "", fin: str = "\n") -> Any:
    with tempfile.TemporaryDirectory() as dossier:
        chemin = os.path.join(dossier, "a.log")
        with open(chemin, "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(lignes) + fin)
        if not texte_profil:
            with open(PROFIL, encoding="utf-8") as f:
                texte_profil = f.read()
        return analyser([chemin], texte_profil, PROFIL, Reglages(processus=1))[0]


def profil_resultats(**modifs: Any) -> Dict[str, Any]:
    """Le profil ENU, avec `cones.results` modifiée (clé -> valeur ; None supprime la clé)."""
    d = copy.deepcopy(ENU)
    cible = d["trajectories"]["cones"]["results"]
    for cle, valeur in modifs.items():
        if valeur is None:
            cible.pop(cle, None)
        else:
            cible[cle] = valeur
    return d


def erreurs(d: Dict[str, Any]) -> List[str]:
    try:
        charger_profil_texte(json.dumps(d), "p.json")
    except ErreurConfig as e:
        return [x.chemin + " : " + x.message for x in e.erreurs]
    return []


class TestGrammaire(unittest.TestCase):
    def test_profil_enu(self) -> None:
        c = charger_profil_texte(json.dumps(ENU), "p.json").trajectoires.cones
        r = c.resultats
        self.assertEqual((c.id, r.regle, r.id, r.valeur), ("cone_id", "reponse", "reponse_id", "resultat"))
        self.assertEqual(r.fenetre, datetime.timedelta(milliseconds=100))
        self.assertEqual([v.cle for v in r.valeurs], ["1", "2", "3", "4", "5", "6", "7"])
        self.assertEqual((r.aucun.libelle, r.aucun.couleur), ("Rien trouvé", "#6e7b8f"))

    def test_defauts(self) -> None:
        d = profil_resultats(within=None, values=None, none=None)
        r = charger_profil_texte(json.dumps(d), "p.json").trajectoires.cones.resultats
        self.assertEqual(
            (r.fenetre, r.valeurs, r.aucun.libelle, r.aucun.couleur),
            (datetime.timedelta(milliseconds=100), (), "Rien trouvé", None),
        )

    def test_sans_results(self) -> None:
        d = copy.deepcopy(ENU)
        del d["trajectories"]["cones"]["results"]
        c = charger_profil_texte(json.dumps(d), "p.json").trajectoires.cones
        self.assertEqual((c.id, c.resultats), ("cone_id", None))

    def test_erreurs(self) -> None:
        sans_id = copy.deepcopy(ENU)
        del sans_id["trajectories"]["cones"]["id"]
        cas = [
            (sans_id, "trajectories.cones.results : exige « id » (champ qui porte l'id de chaque cône)"),
            (profil_resultats(rule="inconnue"), "trajectories.cones.results.rule : règle inconnue"),
            (profil_resultats(rule=None), "trajectories.cones.results.rule : obligatoire"),
            (profil_resultats(id=None), "trajectories.cones.results.id : obligatoire (nom d'un champ)"),
            (profil_resultats(value="x"), "trajectories.cones.results.value : le champ « x » est de type float"),
            (profil_resultats(value="absent"), "trajectories.cones.results.value : champ inconnu « absent »"),
            (profil_resultats(within="vite"), "trajectories.cones.results.within : durée mal formée"),
            (profil_resultats(valeur="1"), "trajectories.cones.results.valeur : clé inconnue"),
            (
                profil_resultats(values={"1": {"color": "vert"}}),
                'trajectories.cones.results.values["1"].color : couleur',
            ),
            (profil_resultats(none={"label": ""}), "trajectories.cones.results.none.label : texte non vide attendu"),
            (profil_resultats(none="rien"), "trajectories.cones.results.none : objet attendu"),
        ]
        for d, attendu in cas:
            with self.subTest(attendu=attendu):
                trouvees = erreurs(d)
                self.assertTrue(any(e.startswith(attendu) for e in trouvees), trouvees)
        d = copy.deepcopy(ENU)
        d["trajectories"]["cones"]["results"] = []
        self.assertEqual(erreurs(d), ["trajectories.cones.results : objet attendu (« rule », « id », « value »…)"])

    def test_demande_lit_la_regle_et_les_champs_des_reponses(self) -> None:
        param = charger_profil_texte(json.dumps(ENU), "p.json").trajectoires
        dem = demande(param)
        self.assertEqual(dem.regles, ("position", "cone", "reponse"))
        self.assertTrue({"cone_id", "reponse_id", "resultat"} <= set(dem.champs))


class TestRattachement(unittest.TestCase):
    def test_reponses(self) -> None:
        s = lire(
            [
                cone("10:00:00:000", 42),
                reponse("10:00:00:038", 42, 3),  # dans la fenêtre
                cone("10:00:01:000", 43),  # sans réponse : rien trouvé
                cone("10:00:02:000", 44, "Beam2"),
                reponse("10:00:02:150", 44, 7),  # après 100 ms, cône encore affiché (1 s) : tardive
                cone("10:00:03:000", 45),
                reponse("10:00:04:500", 45, 1),  # après l'affichage : orpheline
                reponse("10:00:05:000", 999, 2),  # id inconnu : orpheline
                reponse("10:00:05:000", 42, 2),  # cône déjà répondu : orpheline
                "2026-12-22 10:00:05:500 INFO  Beam result {id=46}",  # sans valeur : incomplète
                cone("10:00:06:000"),  # sans id : jamais de réponse
            ]
        )
        self.assertEqual(
            [(c.id, c.resultat, c.delai, c.tardive) for c in s.cones],
            [
                ("42", "3", 38000, False),
                ("43", None, None, False),
                ("44", "7", 150000, True),
                ("45", None, None, False),
                (None, None, None, False),
            ],
        )
        self.assertEqual((s.reponses, s.reponses_tardives, s.reponses_orphelines, s.reponses_incompletes), (2, 1, 3, 1))
        self.assertEqual(s.fenetre_resultats, 0.1)

    def test_id_reutilise_va_au_plus_recent(self) -> None:
        s = lire([cone("10:00:00:000", 7), cone("10:00:00:050", 7), reponse("10:00:00:080", 7, 5)])
        self.assertEqual([c.resultat for c in s.cones], [None, "5"])
        self.assertEqual(s.cones[1].delai, 30000)

    def test_valeur_inconnue_gardee_sans_couleur(self) -> None:
        s = lire([cone("10:00:00:000", 1), reponse("10:00:00:010", 1, 12)])
        self.assertEqual(s.cones[0].resultat, "12")
        self.assertEqual(s.valeurs_resultats[-1], ("12", "12", None))
        self.assertEqual(len(s.valeurs_resultats), 8)

    def test_meme_instant_et_derniere_ligne_sans_fin(self) -> None:
        s = lire([cone("10:00:00:000", 5), reponse("10:00:00:000", 5, 4)], fin="")
        self.assertEqual((s.cones[0].resultat, s.cones[0].delai), ("4", 0))

    def test_fichier_vide(self) -> None:
        s = lire([], fin="")
        self.assertEqual((s.cones, s.reponses, s.reponses_orphelines), ([], 0, 0))

    def test_sans_section_results(self) -> None:
        d = copy.deepcopy(ENU)
        del d["trajectories"]["cones"]["results"]
        s = lire([cone("10:00:00:000", 42), reponse("10:00:00:010", 42, 3)], json.dumps(d))
        self.assertEqual(
            (s.cones[0].id, s.cones[0].resultat, s.fenetre_resultats, s.reponses_orphelines), ("42", None, None, 0)
        )
        self.assertIsNone(vue_scene(s)["resultats"])

    def test_regle_partagee_cone_et_reponse(self) -> None:
        """`results.rule` = règle des cônes : la réponse est sur la ligne du cône ; sans valeur, rien d'incomplet."""
        d = copy.deepcopy(ENU)
        r = d["trajectories"]["cones"]["results"]
        r.update(rule=d["trajectories"]["cones"]["rule"], id="cone_id", value="resultat_cone")
        regle = next(x for x in d["rules"] if x["name"] == r["rule"])
        regle["fields"]["resultat_cone"] = {
            "source": "message",
            "regex": r"\bresult\s*[=:]\s*(?P<v>\d+)",
            "type": "str",
        }
        s = lire(
            [cone("10:00:00:000", 1), cone("10:00:01:000", 2)[:-1] + ", result=4}", cone("10:00:02:000")], json.dumps(d)
        )
        self.assertEqual(
            [(c.id, c.resultat, c.delai) for c in s.cones], [("1", None, None), ("2", "4", 0), (None, None, None)]
        )
        self.assertEqual((s.reponses, s.reponses_incompletes, s.reponses_orphelines), (1, 0, 0))

    def test_attente_bornee(self) -> None:
        """Les cônes joués depuis plus de max(within, display) sont purgés : l'état ne grossit pas avec le fichier."""
        param = charger_profil_texte(json.dumps(ENU), "p.json").trajectoires
        champs = (
            "site",
            "application",
            "entity",
            "x",
            "y",
            "z",
            "sorte",
            "az_debut",
            "az_fin",
            "el_debut",
            "el_fin",
            "cone_id",
            "reponse_id",
            "resultat",
        )
        col = Collecteur(param, 0, 1, champs, ("a.log",), 2)
        for k in range(5000):
            t = k * 500000  # un cône toutes les 500 ms, jamais de réponse
            col.ajouter((t, 0, k + 1, 1, None, (None,) * 6 + ("Beam1", 1.0, 2.0, 0.0, 5.0, str(k), None, None)))
            self.assertLessEqual(len(col._en_attente), 3)
            self.assertLessEqual(len(col._file), 3)
        self.assertEqual(len(col.scene.cones), 5000)


class TestVueJson(unittest.TestCase):
    def test_colonnes_et_bilan(self) -> None:
        s = lire(
            [
                cone("10:00:00:000", 42),
                reponse("10:00:00:038", 42, 3),
                cone("10:00:01:000", 43),
                reponse("10:00:09:000", 1, 1),
            ]
        )
        v = vue_scene(s)
        c = v["cones"]
        self.assertEqual(
            (c["id"], c["resultat"], c["delai_ms"], c["tardive"]),
            (["42", "43"], ["3", None], [38.0, None], [False, False]),
        )
        r = v["resultats"]
        self.assertEqual(
            (r["fenetre_ms"], r["reponses"], r["tardives"], r["orphelines"], r["incompletes"]), (100.0, 1, 0, 1, 0)
        )
        self.assertEqual(r["valeurs"][0], {"cle": "1", "libelle": "Résultat 1", "couleur": "#3fb950"})
        self.assertEqual(r["sans_reponse"], {"libelle": "Rien trouvé", "couleur": "#6e7b8f"})
        json.dumps(v)  # sérialisable tel quel


if __name__ == "__main__":
    unittest.main()

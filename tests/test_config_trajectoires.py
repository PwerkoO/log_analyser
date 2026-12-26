"""Tests de la section `trajectories` du profil (analyseur_logs.config)."""

import copy
import datetime
import json
import os
import unittest
from typing import Any, Dict, List

from analyseur_logs.config import ErreurConfig, charger_profil_texte

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(RACINE, "profiles", "trajectoires-exemple.json"), encoding="utf-8") as _f:
    EXEMPLE = json.load(_f)


def profil(**modifs: Any) -> Dict[str, Any]:
    """Le profil d'exemple, avec `trajectories` modifiée (clé -> valeur ; None supprime la clé)."""
    d = copy.deepcopy(EXEMPLE)
    for cle, valeur in modifs.items():
        partie, _, sous = cle.partition("__")
        cible = d["trajectories"] if not sous else d["trajectories"][partie]
        nom = sous or partie
        if valeur is None:
            cible.pop(nom, None)
        else:
            cible[nom] = valeur
    return d


def erreurs(d: Dict[str, Any]) -> List[str]:
    try:
        charger_profil_texte(json.dumps(d), "p.json")
    except ErreurConfig as e:
        return [x.chemin + " : " + x.message for x in e.erreurs]
    return []


class TestValide(unittest.TestCase):
    def test_exemple(self) -> None:
        p = charger_profil_texte(json.dumps(EXEMPLE), "p.json").trajectoires
        self.assertEqual((p.unite, p.max_points, p.max_entites), ("km", 20000, 100))
        self.assertEqual((p.positions.regle, p.positions.entite, p.positions.z), ("position", ("objet",), "z"))
        self.assertEqual(p.positions.coupure, datetime.timedelta(seconds=5))
        self.assertEqual((p.cones.regle, p.cones.type, p.cones.portee), ("cone", "type_cone", 300.0))
        self.assertEqual(p.cones.affichage, datetime.timedelta(seconds=1))
        self.assertEqual(
            [(t.cle, t.libelle, t.couleur) for t in p.cones.types],
            [("suivi", "Suivi", "#ffb547"), ("recherche", "Recherche", "#4fd1c5")],
        )

    def test_entite_en_liste_de_champs(self) -> None:
        d = profil(positions__entity=["objet", "type_cone"], positions__entity_separator="/")
        p = charger_profil_texte(json.dumps(d), "p.json").trajectoires.positions
        self.assertEqual((p.entite, p.separateur), (("objet", "type_cone"), "/"))
        d = profil(positions__entity=["objet"])
        self.assertEqual(charger_profil_texte(json.dumps(d), "p.json").trajectoires.positions.separateur, ".")

    def test_entite_en_liste_refusee(self) -> None:
        cas = [
            (
                profil(positions__entity=[]),
                ["trajectories.positions.entity : liste non vide de noms de champs attendue"],
            ),
            (
                profil(positions__entity=["objet", "objet"]),
                ["trajectories.positions.entity[1] : champ « objet » déjà cité"],
            ),
            (
                profil(positions__entity=["objet", 3]),
                ["trajectories.positions.entity[1] : nom de champ (texte) attendu"],
            ),
            (profil(positions__entity=["objet", "x"]), None),  # float : refusé, type
            (
                profil(positions__entity_separator=1),
                ["trajectories.positions.entity_separator : texte attendu (ex. « . »)"],
            ),
        ]
        for d, attendu in cas:
            trouve = erreurs(d)
            if attendu is None:
                self.assertEqual(len(trouve), 1, trouve)
                self.assertTrue(trouve[0].startswith("trajectories.positions.entity[1] : "), trouve)
            else:
                self.assertEqual(trouve, attendu)

    def test_minimal(self) -> None:
        d = profil(
            cones=None,
            positions={"rule": "position", "entity": "objet", "x": "x", "y": "y"},
            unit=None,
            max_points=None,
        )
        p = charger_profil_texte(json.dumps(d), "p.json").trajectoires
        self.assertIsNone(p.cones)
        self.assertIsNone(p.positions.z)
        self.assertIsNone(p.positions.coupure)
        self.assertEqual(p.unite, "km")

    def test_absente(self) -> None:
        d = copy.deepcopy(EXEMPLE)
        del d["trajectories"]
        self.assertIsNone(charger_profil_texte(json.dumps(d), "p.json").trajectoires)

    def test_cones_sans_types_et_affichage_par_defaut(self) -> None:
        d = profil(cones__types=None, cones__type=None, cones__display=None)
        c = charger_profil_texte(json.dumps(d), "p.json").trajectoires.cones
        self.assertEqual((c.type, c.types, c.affichage), (None, (), datetime.timedelta(seconds=1)))


class TestErreurs(unittest.TestCase):
    def verifier(self, d: Dict[str, Any], attendu: str) -> None:
        messages = erreurs(d)
        self.assertTrue(any(m.startswith(attendu) for m in messages), messages)

    def test_cles_et_types(self) -> None:
        self.verifier(profil(couleur="rouge"), "trajectories.couleur : clé inconnue")
        self.verifier(profil(unit="miles"), "trajectories.unit : unité inconnue")
        self.verifier(profil(max_points=10), "trajectories.max_points : entier supérieur ou égal à 100")
        self.verifier(
            profil(max_points=100000, max_entities=100), "trajectories.max_points : max_points × max_entities"
        )
        self.verifier(profil(positions=None), "trajectories.positions : obligatoire")
        self.verifier(profil(positions=[1]), "trajectories.positions : objet attendu")

    def test_regles(self) -> None:
        self.verifier(profil(positions__rule="positon"), "trajectories.positions.rule : règle inconnue")
        self.verifier(profil(cones__rule=None), "trajectories.cones.rule : obligatoire")
        d = profil()
        d["rules"].append(
            {
                "name": "rafale",
                "kind": "window",
                "match": {"field": "level", "equals": "ERROR"},
                "count": 3,
                "within": "1min",
            }
        )
        d["trajectories"]["positions"]["rule"] = "rafale"
        self.verifier(d, "trajectories.positions.rule : « rafale » n'est pas une règle d'entrée")

    def test_champs(self) -> None:
        self.verifier(profil(positions__x="abscisse"), "trajectories.positions.x : champ inconnu")
        self.verifier(profil(positions__x="objet"), "trajectories.positions.x : le champ « objet » est de type str")
        self.verifier(
            profil(positions__entity="date"), "trajectories.positions.entity : le champ « date » est de type date"
        )
        self.verifier(profil(positions__y="_lineno"), "trajectories.positions.y : pseudo-champ")
        self.verifier(profil(positions__entity=None), "trajectories.positions.entity : obligatoire")
        self.verifier(profil(cones__azimuth_end=None), "trajectories.cones.azimuth_end : obligatoire")
        self.verifier(profil(cones__type="x"), "trajectories.cones.type : le champ « x » est de type float")

    def test_cones(self) -> None:
        for portee in (0, -1, "300", True, None):
            self.verifier(profil(cones__range=portee), "trajectories.cones.range")
        self.verifier(profil(cones__display="1 seconde"), "trajectories.cones.display : durée mal formée")
        self.verifier(profil(positions__break_after="0s"), "trajectories.positions.break_after")
        self.verifier(profil(cones__types={"suivi": {"color": "orange"}}), "trajectories.cones.types.suivi.color")
        self.verifier(profil(cones__types={"suivi": {"label": ""}}), "trajectories.cones.types.suivi.label")
        self.verifier(
            profil(cones__types={"suivi": {"taille": 3}}), "trajectories.cones.types.suivi.taille : clé inconnue"
        )
        self.verifier(profil(cones__types=[]), "trajectories.cones.types : objet attendu")
        self.verifier(profil(cones__type=None), "trajectories.cones.types : exige « type »")

    def test_sans_horodatage(self) -> None:
        d = profil()
        d["start_line"] = "^(?P<level>[A-Z]+)\\s+\\[(?P<thread>[^\\]]+)\\] (?P<message>.*)$"
        del d["fields"]
        self.verifier(d, "trajectories : exige un timestamp_field")

    def test_section_non_objet(self) -> None:
        d = copy.deepcopy(EXEMPLE)
        d["trajectories"] = []
        self.verifier(d, "trajectories : objet attendu")

    def test_regle_invalide_ne_cascade_pas(self) -> None:
        d = profil()
        d["rules"][0]["match"] = {"field": "message", "starts_with": 3}
        messages = erreurs(d)
        self.assertTrue(messages)
        self.assertFalse([m for m in messages if m.startswith("trajectories.positions.rule")], messages)


if __name__ == "__main__":
    unittest.main()

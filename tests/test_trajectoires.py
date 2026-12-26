"""Tests de analyseur_logs.trajectoires : réduction des positions et scène lue dans les logs fictifs."""

import datetime
import json
import math
import os
import random
import tempfile
import unittest
from typing import Any, List

from analyseur_logs.config import ErreurConfig
from analyseur_logs.ordre import Reglages
from analyseur_logs.report import lignes_bilan_trajectoires
from analyseur_logs.trajectoires import Reduction, analyser
from analyseur_logs.vues_json import vue_scene

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as _f:
    ATTENTES = json.load(_f)["trajectoires"]
PROFIL = os.path.join(RACINE, ATTENTES["profil"])
FICHIERS = [os.path.join(FIXTURES, *f.split("/")) for f in ATTENTES["fichiers"]]
UN = Reglages(processus=1)


def micro(hms: str) -> int:
    texte = "2026-10-28 " + hms + ("" if "." in hms else ".000")
    d = datetime.datetime.strptime(texte, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=datetime.timezone.utc)
    return int(d.timestamp()) * 1000000 + d.microsecond


def lire_profil() -> str:
    with open(PROFIL, encoding="utf-8") as f:
        return f.read()


def point(t: int, x: float = 0.0, y: float = 0.0, z: float = 0.0, segment: int = 1) -> Any:
    return (t, x, y, z, 0, t + 1, segment)


class TestReduction(unittest.TestCase):
    def test_peu_de_points_tous_gardes(self) -> None:
        r = Reduction(100)
        for i in range(50):
            r.ajouter(point(i * 250000, x=i))
        self.assertEqual([p[1] for p in r.points()], list(range(50)))

    def test_borne_respectee_et_points_reels(self) -> None:
        r, alea, tous = Reduction(200), random.Random(7), []
        for i in range(20000):
            p = point(i * 250000, alea.uniform(-5, 5), alea.uniform(-5, 5), alea.uniform(0, 3))
            tous.append(p)
            r.ajouter(p)
            self.assertLessEqual(r.gardes, 200)
        gardes = r.points()
        self.assertLessEqual(len(gardes), 200)
        self.assertTrue(set(gardes) <= set(tous))  # jamais de point inventé
        self.assertEqual([p[0] for p in gardes], sorted(p[0] for p in gardes))
        self.assertEqual((gardes[0], gardes[-1]), (tous[0], tous[-1]))  # premier et dernier gardés

    def test_extremes_gardes(self) -> None:
        r = Reduction(64)
        for i in range(10000):
            x = 1000.0 if i == 4321 else 0.0  # pic isolé : il doit survivre à la réduction
            z = -50.0 if i == 777 else 1.0
            r.ajouter(point(i * 250000, x=x, z=z))
        xs, zs = [p[1] for p in r.points()], [p[3] for p in r.points()]
        self.assertIn(1000.0, xs)
        self.assertIn(-50.0, zs)

    def test_coupures_jamais_effacees(self) -> None:
        r = Reduction(16)
        for i in range(5000):
            r.ajouter(point(i * 250000, x=i, segment=1 if i < 2500 else 2))
        segments = [p[6] for p in r.points()]
        self.assertEqual(sorted(set(segments)), [1, 2])
        debut_2 = [p for p in r.points() if p[6] == 2][0]
        self.assertEqual(debut_2[1], 2500)  # premier point après la coupure

    def test_trop_de_segments(self) -> None:
        """Chaque position est un segment : au-delà de la limite, la fin est raccordée et la borne tient."""
        r, tous, perdues = Reduction(160), [], 0
        for i in range(5000):
            p = point(i * 1000000, x=1000.0 if i == 4321 else 0.0, segment=min(i + 1, r.segments_max))
            tous.append(p[:6])
            perdues += r.ajouter(p if r.raccorde else p[:6] + (i + 1,))
            self.assertLessEqual(r.gardes, 160)
        gardes = r.points()
        self.assertEqual(r.gardes, len(gardes))
        self.assertEqual(perdues, 161 - 10)  # raccord au premier point de trop : 161 segments ramenés à 10
        self.assertEqual(sorted(set(p[6] for p in gardes)), list(range(1, 11)))  # les 9 premiers intacts, puis la fin
        self.assertEqual([p[0] for p in gardes], sorted(p[0] for p in gardes))
        self.assertTrue({p[:6] for p in gardes} <= set(tous))
        self.assertEqual((gardes[0][:6], gardes[-1][:6]), (tous[0], tous[-1]))
        self.assertIn(1000.0, [p[1] for p in gardes])  # extrême de la partie raccordée
        self.assertGreater(len([p for p in gardes if p[6] == 10]), 40)  # la fin garde du détail

    def test_segments_qui_tiennent_inchanges(self) -> None:
        r = Reduction(160)
        for i in range(160):
            self.assertEqual(r.ajouter(point(i * 1000000, segment=i + 1)), 0)
        self.assertEqual([p[6] for p in r.points()], list(range(1, 161)))
        self.assertFalse(r.raccorde)

    def test_max_points_trop_petit(self) -> None:
        with self.assertRaises(ValueError):
            Reduction(4)


class TestScene(unittest.TestCase):
    def setUp(self) -> None:
        self.scene, self.bilan = analyser(FICHIERS, lire_profil(), PROFIL, UN)

    def test_entites(self) -> None:
        s = self.scene
        self.assertEqual([e.nom for e in s.entites], ATTENTES["ordre_entites"])
        for e in s.entites:
            att = ATTENTES["entites"][e.nom]
            self.assertEqual((e.positions, e.segments), (att["positions"], att["segments"]), e.nom)
            self.assertEqual((e.debut, e.fin), (micro(att["debut"]), micro(att["fin"])), e.nom)
            points = e.reduction.points()
            self.assertEqual(len(points), e.positions)  # peu de points : rien n'est réduit
            self.assertEqual([p[0] for p in points], sorted(p[0] for p in points))
        self.assertEqual(s.positions_incompletes, ATTENTES["positions_incompletes"])

    def test_desordre_rattrape(self) -> None:
        obj3 = [e for e in self.scene.entites if e.nom == "OBJ-3"][0]
        self.assertEqual([p[1] for p in obj3.reduction.points()], [99.0, 100.0, 101.0])
        noms = {os.path.basename(f): s.desordre for f, s in zip(self.bilan.fichiers, self.bilan.par_fichier)}
        self.assertEqual(noms["b.log"], ATTENTES["desordre"]["trajectoires/b.log"])

    def test_coupure(self) -> None:
        obj1 = [e for e in self.scene.entites if e.nom == "OBJ-1"][0]
        self.assertEqual([p[6] for p in obj1.reduction.points()], [1, 1, 1, 1, 1, 2, 2])
        self.assertAlmostEqual(obj1.portee, math.hypot(31, 5))
        self.assertEqual(obj1.reduction.points()[-1][4:6], (FICHIERS.index(FICHIERS[1]), 7))  # fichier b, ligne 7

    def test_cones(self) -> None:
        s = self.scene
        self.assertEqual([(c.t, c.type) for c in s.cones], [(micro(h), ty) for h, ty in ATTENTES["cones"]])
        self.assertEqual(s.cones_incomplets, ATTENTES["cones_incomplets"])
        self.assertEqual([ty[0] for ty in s.types_cones], ATTENTES["types_cones"])
        self.assertEqual(s.types_cones[2], ("balayage", "balayage", None))  # type absent du profil : sans couleur
        balayage = s.cones[2]
        self.assertEqual((balayage.az1, balayage.az2, balayage.el1, balayage.el2), (350.0, 20.0, 0.0, 5.0))
        self.assertEqual((s.portee_cones, s.affichage_cones, s.unite), (300.0, 1.0, "km"))

    def test_bornes_de_la_scene(self) -> None:
        self.assertEqual((self.scene.debut, self.scene.fin), (micro("08:00:00"), micro("08:00:21")))
        self.assertTrue(self.scene.complet)


class TestOptions(unittest.TestCase):
    def profil(self, **trajectoires: Any) -> str:
        profil = json.loads(lire_profil())
        profil["trajectories"].update(trajectoires)
        return json.dumps(profil)

    def analyser(self, **trajectoires: Any) -> Any:
        return analyser(FICHIERS, self.profil(**trajectoires), PROFIL, UN)[0]

    def test_break_after_plus_court_que_la_periode(self) -> None:
        """Toutes les positions sont isolées : mémoire bornée, et le bilan dit que des coupures sont ignorées."""
        with tempfile.TemporaryDirectory() as dossier:
            log = os.path.join(dossier, "p.log")
            with open(FICHIERS[0], encoding="utf-8") as f:
                modele = next(l for l in f if "OBJ-1" in l)
            debut = datetime.datetime(2026, 10, 28, 8)
            with open(log, "w", encoding="utf-8") as f:
                for i in range(400):
                    quand = (debut + datetime.timedelta(seconds=10 * i)).strftime("%Y-%m-%d %H:%M:%S.000")
                    f.write(quand + modele[len(quand) :])
            scene, bilan = analyser([log], self.profil(max_points=100), PROFIL, UN)
        (entite,) = scene.entites
        self.assertEqual(entite.positions, 400)
        self.assertLessEqual(entite.reduction.gardes, 100)
        self.assertEqual(entite.segments, max(p[6] for p in entite.reduction.points()))
        self.assertEqual(entite.segments + scene.coupures_ignorees, 400)
        texte = "\n".join(lignes_bilan_trajectoires(scene, bilan))
        self.assertIn("%d coupure(s) ignorée(s)" % scene.coupures_ignorees, texte)
        self.assertIn("break_after", texte)
        self.assertEqual(vue_scene(scene)["compteurs"]["coupures_ignorees"], scene.coupures_ignorees)

    def test_max_entities(self) -> None:
        s = self.analyser(max_entities=2)
        self.assertEqual([e.nom for e in s.entites], ["OBJ-1", "OBJ-2"])
        self.assertEqual((s.entites_ignorees, s.positions_ignorees), (1, 3))

    def test_max_cones(self) -> None:
        s = self.analyser(max_cones=1)
        self.assertEqual((len(s.cones), s.cones_ignores), (1, 2))

    def test_sans_cones_ni_z(self) -> None:
        profil = json.loads(lire_profil())
        del profil["trajectories"]["cones"]
        del profil["trajectories"]["positions"]["z"]
        s = analyser(FICHIERS, json.dumps(profil), PROFIL, UN)[0]
        self.assertEqual((s.cones, s.portee_cones), ([], None))
        obj2 = [e for e in s.entites if e.nom == "OBJ-2"][0]
        self.assertEqual(obj2.positions, 3)  # la ligne sans z compte : z n'est pas lu
        self.assertEqual({p[3] for p in obj2.reduction.points()}, {0.0})
        self.assertEqual(s.positions_incompletes, 1)

    def test_periode(self) -> None:
        s = analyser(FICHIERS, lire_profil(), PROFIL, UN, depuis=micro("08:00:02"), jusqua=micro("08:00:04"))[0]
        self.assertEqual(s.debut, micro("08:00:02"))
        self.assertLess(s.fin, micro("08:00:04"))
        self.assertEqual([c.type for c in s.cones], ["suivi", "recherche"])

    def test_profil_sans_section(self) -> None:
        profil = json.loads(lire_profil())
        del profil["trajectories"]
        with self.assertRaises(ErreurConfig) as e:
            analyser(FICHIERS, json.dumps(profil), PROFIL, UN)
        self.assertIn("trajectories", e.exception.erreurs[0].message)

    def test_annulee(self) -> None:
        s = analyser(FICHIERS, lire_profil(), PROFIL, UN, arret=lambda: True)[0]
        self.assertFalse(s.complet)
        self.assertEqual(s.entites, [])

    def test_parallele(self) -> None:
        sequentiel = analyser(FICHIERS, lire_profil(), PROFIL, UN)[0]
        parallele = analyser(FICHIERS, lire_profil(), PROFIL, Reglages(processus=2))[0]
        self.assertEqual(
            [(e.nom, e.reduction.points()) for e in parallele.entites],
            [(e.nom, e.reduction.points()) for e in sequentiel.entites],
        )
        self.assertEqual(parallele.cones, sequentiel.cones)


if __name__ == "__main__":
    unittest.main()

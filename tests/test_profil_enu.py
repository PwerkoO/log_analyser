"""Tests de profiles/trajectoires-enu.json sur les lignes réelles données par l'utilisateur (2026-12-22)."""

import os
import tempfile
import unittest

from analyseur_logs.ordre import Reglages
from analyseur_logs.trajectoires import analyser

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFIL = os.path.join(RACINE, "profiles", "trajectoires-enu.json")
LIGNES = [
    "2026-12-22 10:00:00:000 INFO  Entity EntitiId{siteId=A, applicationId=B, entityId=C} is now at ENU position x:1500.25, y:-2000, z:300.5",
    "2026-12-22 10:00:00:250 INFO  Pixel (elStart 0.5, elStop 12, azStart 350, azStop 20.75)",
    "2026-12-22 10:00:00:500 INFO  Entity EntitiId{siteId=A, applicationId=B, entityId=C} is now at ENU position x:1.5E3, y:-1999.5, z:1.0E-4",
    "2026-12-22 10:00:01:000 DEBUG Entity EntityId{siteId=site 2, applicationId=app, entityId=42} is now at ENU position x:-0.5, y:0.0, z:-3",
    "2026-12-22 10:00:01:500 INFO  Entity EntitiId{siteId=A, applicationId=B, entityId=C} is now at ENU position x:abc, y:1, z:1",
    "2026-12-22 10:00:02:000 INFO  Entity EntitiId{siteId=A, entityId=C} is now at ENU position x:1, y:1, z:1",
    "2026-12-22 10:00:02:500 INFO  autre message",
    "2026-12-22 10:00:02:750 INFO  For Entity{siteId=A, applicationId=B, entityId=C} is now at ENU position x:9, y:9, z:9",
    "2026-12-22 10:00:03:000 INFO  Beam1 (elStart 0, elStop 25, azStart 10, azStop 60)",
    "2026-12-22 10:00:03:500 INFO  Beam-Large_2 (elStart 0, elStop 5, azStart 100, azStop 220)",
    # Forme proposée : clés dans n'importe quel ordre, « = » ou « : », exposant Java admis.
    "2026-12-22 10:00:04:000 INFO  Cone played {type=Beam2, elStart=1.5, elStop=30, azStart=200, azStop=260.5}",
    "2026-12-22 10:00:04:000 INFO  Cone played {azStop:1.0E1, type=Beam3, elStart: 0, elStop:5, azStart=355}",
    "2026-12-22 10:00:04:500 INFO  Cone played {type=Beam1, elStart=1, elStop=2, azStart=3}",
]


class TestProfilEnu(unittest.TestCase):
    def lire(self, lignes, fin: str = "\n"):  # type: ignore[no-untyped-def]
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "a.log")
            with open(chemin, "w", encoding="utf-8", newline="") as f:
                f.write("\n".join(lignes) + fin)
            with open(PROFIL, encoding="utf-8") as f:
                return analyser([chemin], f.read(), PROFIL, Reglages(processus=1))[0]

    def test_lignes_reelles(self) -> None:
        scene = self.lire(LIGNES)
        self.assertEqual([(e.nom, e.positions) for e in scene.entites], [("A.B.C", 2), ("site 2.app.42", 1)])
        # x:abc (valeur invalide) et l'entité sans « application » : positions incomplètes, comptées.
        self.assertEqual(scene.positions_incompletes, 2)
        self.assertEqual(len(scene.cones), 5)
        cone = scene.cones[0]
        self.assertEqual((cone.el1, cone.el2, cone.az1, cone.az2), (0.5, 12.0, 350.0, 20.75))
        # Le type est le mot devant « (elStart » : un onglet par valeur trouvée, sans liste à tenir.
        self.assertEqual([c.type for c in scene.cones], ["Pixel", "Beam1", "Beam-Large_2", "Beam2", "Beam3"])
        self.assertEqual([t[0] for t in scene.types_cones], ["Pixel", "Beam1", "Beam-Large_2", "Beam2", "Beam3"])
        self.assertEqual(
            (scene.cones[3].el1, scene.cones[3].el2, scene.cones[3].az1, scene.cones[3].az2), (1.5, 30.0, 200.0, 260.5)
        )
        self.assertEqual(
            (scene.cones[4].el1, scene.cones[4].el2, scene.cones[4].az1, scene.cones[4].az2), (0.0, 5.0, 355.0, 10.0)
        )
        # azStop manquant : cône incomplet, compté, jamais inventé.
        self.assertEqual(scene.cones_incomplets, 1)
        self.assertEqual((scene.unite, scene.portee_cones), ("m", 300000.0))

    def test_derniere_ligne_sans_fin_de_ligne_et_fichier_vide(self) -> None:
        self.assertEqual(len(self.lire(LIGNES[:1], fin="").entites), 1)
        self.assertEqual(self.lire([], fin="").entites, [])


if __name__ == "__main__":
    unittest.main()

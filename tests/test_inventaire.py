"""Tests de analyseur_logs.inventaire (fichiers choisis dépliés pour la page d'accueil)."""

import os
import tempfile
import unittest

from analyseur_logs.inventaire import inventorier


class TestInventaire(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.racine = self.tmp.name
        self.ecrire("logs/a.log", "abc\n")
        self.ecrire("logs/b.LOG", "")  # fichier vide, motif sans tenir compte des majuscules
        self.ecrire("logs/notes.txt", "xx")  # pas un .log : ignoré dans un dossier
        self.ecrire("logs/sous/c.log", "12345")  # sous-dossier : seulement en récursif
        self.ecrire("logs/.cache.log", "z")  # caché : jamais
        self.ecrire("vide/lisezmoi.txt", "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def ecrire(self, relatif: str, texte: str) -> str:
        chemin = os.path.join(self.racine, relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(texte)
        return chemin

    def chemin(self, relatif: str) -> str:
        return os.path.join(self.racine, relatif)

    def test_dossier_deplie_avec_tailles(self) -> None:
        d = inventorier([self.chemin("logs")], False)
        self.assertEqual([os.path.basename(f["chemin"]) for f in d["fichiers"]], ["a.log", "b.LOG"])
        self.assertEqual([f["taille"] for f in d["fichiers"]], [4, 0])
        self.assertRegex(d["fichiers"][0]["modifie"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual((d["nombre"], d["octets"], d["tronque"], d["problemes"]), (2, 4, False, []))

    def test_recursif(self) -> None:
        d = inventorier([self.chemin("logs")], True)
        self.assertEqual((d["nombre"], d["octets"]), (3, 9))

    def test_fichier_donne_tel_quel_et_motif(self) -> None:
        d = inventorier([self.chemin("logs/notes.txt"), self.chemin("logs/*.log")], False)
        self.assertEqual([os.path.basename(f["chemin"]) for f in d["fichiers"]], ["notes.txt", "a.log"])

    def test_doublons_comptes_une_fois(self) -> None:
        d = inventorier(
            [self.chemin("logs/a.log"), self.chemin("logs"), "  " + self.chemin("logs/a.log") + "  "], False
        )
        self.assertEqual(d["nombre"], 2)
        self.assertEqual([os.path.basename(f["chemin"]) for f in d["fichiers"]], ["a.log", "b.LOG"])

    def test_problemes_par_ligne_sans_bloquer_les_autres(self) -> None:
        absent, motif, vide = self.chemin("absent.log"), self.chemin("logs/*.csv"), self.chemin("vide")
        d = inventorier([absent, "", motif, vide, self.chemin("logs/a.log")], False)
        self.assertEqual(d["nombre"], 1)
        messages = {p["ligne"]: p["message"] for p in d["problemes"]}
        self.assertEqual(messages[absent], "introuvable")
        self.assertEqual(messages[motif], "aucun fichier ne correspond à ce motif")
        self.assertIn("aucun fichier correspondant à *.log", messages[vide])
        self.assertEqual(len(d["problemes"]), 3)  # la ligne vide est ignorée

    def test_rien_de_saisi(self) -> None:
        self.assertEqual(
            inventorier([], False),
            {"fichiers": [], "nombre": 0, "octets": 0, "tronque": False, "partiel": False, "problemes": []},
        )
        self.assertEqual(inventorier(["", "   "], True)["nombre"], 0)

    def test_liste_bornee_mais_totaux_complets(self) -> None:
        d = inventorier([self.chemin("logs")], True, maximum=2)
        self.assertEqual((len(d["fichiers"]), d["nombre"], d["octets"], d["tronque"]), (2, 3, 9, True))
        self.assertFalse(d["partiel"])

    def test_compte_plafonne(self) -> None:
        d = inventorier([self.chemin("logs"), self.chemin("logs/notes.txt")], True, plafond=2)
        self.assertEqual((d["nombre"], d["octets"], d["partiel"]), (2, 4, True))
        self.assertEqual(len(d["fichiers"]), 2)  # notes.txt, après le plafond, n'est pas examiné

    @unittest.skipUnless(hasattr(os, "symlink"), "liens symboliques indisponibles")
    def test_liens_symboliques(self) -> None:
        lien = self.chemin("lien.log")
        casse = self.chemin("casse.log")
        try:
            os.symlink(self.chemin("logs/a.log"), lien)
            os.symlink(self.chemin("disparu.log"), casse)
        except OSError:
            self.skipTest("création de liens refusée sur ce système de fichiers")
        d = inventorier([self.chemin("logs/a.log"), lien, casse], False)
        self.assertEqual(d["nombre"], 1)  # même fichier par son lien : compté une fois
        self.assertEqual(d["problemes"], [{"ligne": casse, "message": "introuvable"}])

    def test_illisible(self) -> None:
        from unittest import mock

        with mock.patch(
            "analyseur_logs.inventaire.os.stat", side_effect=PermissionError(13, "Permission non accordée")
        ):
            d = inventorier([self.chemin("logs/a.log")], False)
        self.assertEqual(d["nombre"], 0)
        self.assertIn("illisible : ", d["problemes"][0]["message"])
        self.assertIn("Permission non accordée", d["problemes"][0]["message"])


if __name__ == "__main__":
    unittest.main()

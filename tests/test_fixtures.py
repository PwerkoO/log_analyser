"""Tests de scripts/generer_fixtures.py et de la cohérence des fixtures commitées."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections import OrderedDict
from typing import Any, Dict, List
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "scripts"))

import generer_fixtures  # noqa: E402

FIXTURES = os.path.join(RACINE, "tests", "fixtures")
PROFILS_FIXTURES = os.path.join(FIXTURES, "profils")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
BOM = b"\xef\xbb\xbf"


def lire(*morceaux: str) -> bytes:
    with open(os.path.join(FIXTURES, *morceaux), "rb") as f:
        return f.read()


def attentes() -> Dict[str, Any]:
    return json.loads(lire("attentes.json").decode("utf-8"))


def compter_lignes(octets: bytes) -> int:
    morceaux = octets.split(b"\n")
    if morceaux[-1] == b"":
        morceaux.pop()
    return len(morceaux)


def verifier(racine: str) -> int:
    """Lance `main(["--verifier"])` sur une racine redirigée, sorties muettes."""
    with mock.patch.object(generer_fixtures, "RACINE", racine):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return generer_fixtures.main(["--verifier"])


class TestGenerateur(unittest.TestCase):
    def test_verifier_sur_disque_conforme(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(generer_fixtures.main(["--verifier"]), 0)

    def test_fichiers_deterministes(self) -> None:
        self.assertEqual(generer_fixtures.fichiers(), generer_fixtures.fichiers())

    def test_ecriture_puis_verification_dans_dossier_temporaire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(generer_fixtures, "RACINE", tmp):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(generer_fixtures.main([]), 0)
            self.assertEqual(verifier(tmp), 0)
            for relatif, octets in generer_fixtures.fichiers().items():
                with open(os.path.join(tmp, *relatif.split("/")), "rb") as f:
                    self.assertEqual(f.read(), octets, relatif)

    def test_verifier_detecte_octet_altere(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(generer_fixtures, "RACINE", tmp):
                with contextlib.redirect_stdout(io.StringIO()):
                    generer_fixtures.main([])
            chemin = os.path.join(tmp, "tests", "fixtures", "simple.log")
            with open(chemin, "rb") as f:
                donnees = bytearray(f.read())
            donnees[0] ^= 0x01
            with open(chemin, "wb") as f:
                f.write(bytes(donnees))
            self.assertEqual(verifier(tmp), 1)

    def test_verifier_detecte_fichier_supprime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(generer_fixtures, "RACINE", tmp):
                with contextlib.redirect_stdout(io.StringIO()):
                    generer_fixtures.main([])
            os.remove(os.path.join(tmp, "tests", "fixtures", "profils", "valide_bom.json"))
            self.assertEqual(verifier(tmp), 1)

    def test_verifier_dossier_vide_echoue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(verifier(tmp), 1)

    def test_verifier_n_ecrit_rien(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            verifier(tmp)
            self.assertEqual(os.listdir(tmp), [])


class TestOctetsParticuliers(unittest.TestCase):
    def test_vide(self) -> None:
        self.assertEqual(lire("vide.log"), b"")

    def test_crlf(self) -> None:
        d = lire("crlf.log")
        self.assertIn(b"\r\n", d)
        self.assertIn(b"retour\rchariot", d)  # \r isolé (non suivi de \n)
        self.assertFalse(d.endswith(b"\n"))
        self.assertFalse(d.endswith(b"\r"))

    def test_sans_fin_ligne(self) -> None:
        d = lire("sans_fin_ligne.log")
        self.assertTrue(d)
        self.assertFalse(d.endswith(b"\n"))

    def test_bom(self) -> None:
        self.assertTrue(lire("encodage_bom.log").startswith(BOM))

    def test_encodage(self) -> None:
        d = lire("encodage.log")
        for octet in (b"\xe9", b"\xff", b"\x00"):
            self.assertIn(octet, d)
        with self.assertRaises(UnicodeDecodeError):
            d.decode("utf-8")
        self.assertIn("�", d.decode("utf-8", errors="replace"))

    def test_entree_geante(self) -> None:
        d = lire("entree_geante.log")
        self.assertEqual(compter_lignes(d), 1403)
        self.assertLess(len(d), 200 * 1024)


class TestAttentes(unittest.TestCase):
    def test_logs_et_attentes_correspondent(self) -> None:
        sur_disque = set(n for n in os.listdir(FIXTURES) if n.endswith(".log"))
        self.assertEqual(sur_disque, set(attentes()["logs"]))

    def test_nombre_de_lignes(self) -> None:
        for nom, att in attentes()["logs"].items():
            with self.subTest(log=nom):
                self.assertEqual(att["lignes"], compter_lignes(lire(nom)))

    def test_coherence_internes_des_attentes(self) -> None:
        for nom, att in attentes()["logs"].items():
            with self.subTest(log=nom):
                self.assertEqual(att["entrees"], len(att["debuts"]))
                self.assertEqual(att["debuts"], sorted(att["debuts"]))
                if "taille_entrees" in att:
                    self.assertEqual(len(att["taille_entrees"]), att["entrees"])
                    self.assertLessEqual(sum(att["taille_entrees"]), att["lignes"])
                    self.assertEqual(sum(att["taille_entrees"]) + att["non_reconnus"]["orpheline"],
                                     att["lignes"])

    def test_profils_et_attentes_correspondent(self) -> None:
        sur_disque = set(n for n in os.listdir(PROFILS_FIXTURES) if n.endswith(".json"))
        self.assertEqual(sur_disque, set(attentes()["profils"]))

    def test_profil_des_attentes_existe(self) -> None:
        self.assertTrue(os.path.isfile(os.path.join(RACINE, attentes()["profil"])))


class TestProfils(unittest.TestCase):
    NON_CHARGEABLES = ("json_mal_forme", "vide", "racine_non_objet", "cle_double")

    def charger(self, nom: str) -> Any:
        encodage = "utf-8-sig" if nom == "valide_bom" else "utf-8"
        with open(os.path.join(PROFILS_FIXTURES, nom + ".json"), encoding=encodage) as f:
            return json.load(f)

    def test_profils_chargeables(self) -> None:
        for fichier in sorted(os.listdir(PROFILS_FIXTURES)):
            nom = fichier[:-5]
            if nom in self.NON_CHARGEABLES:
                continue
            with self.subTest(profil=nom):
                self.assertIsInstance(self.charger(nom), dict)

    def test_profil_bom_illisible_sans_utf8_sig(self) -> None:
        with self.assertRaises(ValueError):
            json.loads(lire("profils", "valide_bom.json").decode("utf-8"))

    def test_exemple_charge_et_regles_referencees_existent(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            exemple = json.load(f)
        noms = set(r["name"] for r in exemple["rules"])
        for nom, att in attentes()["logs"].items():
            for compteur in ("selections", "detections", "incomplets", "sans_cle"):
                for regle in att[compteur]:
                    with self.subTest(log=nom, compteur=compteur, regle=regle):
                        self.assertIn(regle, noms)

    def test_profils_casses(self) -> None:
        for nom in ("json_mal_forme", "vide"):
            with self.subTest(profil=nom):
                with self.assertRaises(ValueError):
                    self.charger(nom)
        self.assertNotIsInstance(self.charger("racine_non_objet"), dict)

    def test_cle_double_detectee(self) -> None:
        def crochet(paires: List[Any]) -> Any:
            cles = [c for c, _ in paires]
            if len(cles) != len(set(cles)):
                raise KeyError("doublon")
            return OrderedDict(paires)

        texte = lire("profils", "cle_double.json").decode("utf-8")
        with self.assertRaises(KeyError):
            json.loads(texte, object_pairs_hook=crochet)

    def test_valides_marques_valides(self) -> None:
        profils = attentes()["profils"]
        valides = sorted(n for n, a in profils.items() if a.get("valide") is True)
        self.assertEqual(valides, ["valide_bom.json", "valide_minimal.json", "valide_sans_regle.json"])

    def test_invalides_ont_chemin_ou_nombre(self) -> None:
        for nom, att in attentes()["profils"].items():
            if att.get("valide") is True:
                continue
            with self.subTest(profil=nom):
                self.assertTrue("chemin" in att or "nombre" in att)
                self.assertNotIn("valide", att)


if __name__ == "__main__":
    unittest.main()

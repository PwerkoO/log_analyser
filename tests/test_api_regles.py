"""Tests des routes de l'onglet Règles (analyseur_logs.api : /api/regles…)."""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from typing import Any

from analyseur_logs.api import Api, Reponse
from analyseur_logs.ordre import Reglages

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
SIMPLE = os.path.join(FIXTURES, "simple.log")


def lire_fichier(chemin: str) -> str:
    with open(chemin, encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dossier = os.path.join(self.tmp.name, "profils")
        os.mkdir(self.dossier)
        self.chemin = os.path.join(self.dossier, "exemple.json")
        shutil.copy(EXEMPLE, self.chemin)
        self.api = Api(
            {"HOME": self.tmp.name, "SENTINELLE_PROFILS": self.dossier}, Reglages(processus=1, dossier=self.tmp.name)
        )
        self.api.maintenant = lambda: datetime.datetime(2026, 12, 22, 3, 4)

    def tearDown(self) -> None:
        self.assertTrue(self.api.fermer(10))
        self.tmp.cleanup()

    def appeler(self, methode: str, route: str, corps: Any = None, **parametres: Any) -> Reponse:
        return self.api.traiter(methode, route, {k: [str(v)] for k, v in parametres.items()}, corps)

    def ouvrir(self, profil: str = "exemple") -> dict:
        reponse = self.appeler("GET", "/api/regles", profil=profil)
        self.assertEqual(reponse.code, 200, reponse.donnees)
        return reponse.donnees

    def lire(self) -> str:
        with open(self.chemin, encoding="utf-8") as f:
            return f.read()


class TestCaractereInvalide(Base):
    """Demi-caractère Unicode isolé (collage abîmé) : profil refusé avec sa position, fichier intact."""

    def test_refuse_partout(self) -> None:
        vue, avant = self.ouvrir(), self.lire()
        texte = avant.replace('"name": "', '"name": "\ud800', 1)
        regles = [{"name": "x", "match": {"contains": "a\ud800"}}]
        for corps in ({"texte": texte}, {"regles": regles}):
            for route in ("/api/regles/verifier", "/api/regles/enregistrer"):
                with self.subTest(route=route, corps=list(corps)):
                    reponse = self.appeler("POST", route, dict(corps, profil="exemple", sha256=vue["sha256"]))
                    self.assertEqual(reponse.code, 422)
                    message = " ".join(e["message"] for e in reponse.donnees["erreurs"])
                    self.assertIn("caractère Unicode invalide", message)
                    self.assertRegex(message, r"ligne \d+, colonne \d+")
        self.assertEqual(self.lire(), avant)
        self.assertEqual(os.listdir(self.dossier), ["exemple.json"])  # aucun .bak ni temporaire


class TestOuvrir(Base):
    def test_vue(self) -> None:
        vue = self.ouvrir()
        self.assertTrue(vue["valide"] and vue["modifiable"] and vue["lisible"])
        self.assertEqual(vue["chemin"], self.chemin)
        self.assertEqual(
            [r["nom"] for r in vue["regles"]][:3], ["extraire-requete", "extraire-mesures", "erreur-lente"]
        )
        self.assertEqual(vue["regles"][3]["kind"], "window")
        self.assertEqual(vue["regles"][2]["en_clair"]["texte"], "Règle « erreur-lente »")
        self.assertEqual(vue["texte"], self.lire())
        ops = [o["op"] for o in vue["catalogue"]["operateurs"]]
        self.assertIn("gte", ops)
        self.assertIn({"nom": "duree", "type": "duration"}, vue["champs_types"])

    def test_profil_par_chemin_en_lecture_seule(self) -> None:
        vue = self.ouvrir(EXEMPLE)
        self.assertFalse(vue["modifiable"])
        self.assertIn("lecture seule", vue["raison"])

    def test_chemin_d_un_profil_des_dossiers_modifiable(self) -> None:
        # Chrome garde souvent le chemin dans le champ Profil : il suffit qu'il désigne un profil des dossiers.
        vue = self.ouvrir(self.chemin)
        self.assertTrue(vue["modifiable"], vue.get("raison"))
        texte = self.lire().replace('"count": 5', '"count": 6')
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": self.chemin, "sha256": vue["sha256"], "texte": texte}
        )
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertEqual(self.lire(), texte)

    def test_profil_invalide_ou_illisible_reste_ouvrable(self) -> None:
        texte = self.lire().replace('"count": 5', '"count": 0')
        with open(self.chemin, "w", encoding="utf-8") as f:
            f.write(texte)
        vue = self.ouvrir()
        self.assertFalse(vue["valide"])
        self.assertTrue(vue["lisible"])
        self.assertEqual(vue["erreurs"][0]["champ"], "rules[3].count")
        self.assertEqual(len(vue["regles"]), 6)
        with open(self.chemin, "w", encoding="utf-8") as f:
            f.write('{"rules": [')
        vue = self.ouvrir()
        self.assertFalse(vue["lisible"])
        self.assertEqual(vue["regles"], [])
        self.assertIn("JSON mal formé", vue["erreurs"][0]["message"])

    def test_requetes_refusees(self) -> None:
        self.assertEqual(self.appeler("GET", "/api/regles").code, 400)
        self.assertEqual(self.appeler("GET", "/api/regles", profil="inexistant").code, 422)
        self.assertEqual(self.appeler("POST", "/api/regles/verifier", [1]).code, 400)
        self.assertEqual(self.appeler("POST", "/api/regles/verifier", {"profil": "exemple"}).code, 400)


class TestVerifier(Base):
    def test_regles_editees_converties_et_racontees(self) -> None:
        regles = [r["json"] for r in self.ouvrir()["regles"]]
        regles[2] = {
            "name": "erreur-lente",
            "match": {
                "all": [
                    {"feuille": {"field": "level", "op": "equals", "valeur": "ERROR"}},
                    {"feuille": {"field": "duree", "op": "gte", "valeur": "2s"}},
                    {"feuille": {"field": "code", "op": "gte", "valeur": "500"}},
                ]
            },
        }
        reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "regles": regles})
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertEqual(reponse.donnees["regles"][2]["json"]["match"]["all"][2], {"field": "code", "gte": 500})
        self.assertIn("« code » ≥ 500", json.dumps(reponse.donnees["regles"][2]["en_clair"], ensure_ascii=False))
        self.assertNotEqual(reponse.donnees["texte"], self.lire())  # rien n'est écrit par une vérification
        self.assertEqual(self.lire(), lire_fichier(EXEMPLE))

    def test_erreurs_avec_leur_chemin(self) -> None:
        regles = [r["json"] for r in self.ouvrir()["regles"]]
        regles[2] = {"name": "y", "match": {"feuille": {"field": "code", "op": "gte", "valeur": "abc"}}}
        regles.append({"name": "x", "match": {"feuille": {"field": "message", "op": "regex", "valeur": "("}}})
        reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "regles": regles})
        self.assertEqual(reponse.code, 422)
        self.assertEqual(
            [e["champ"] for e in reponse.donnees["erreurs"]], ["rules[2].match.gte", "rules[6].match.regex"]
        )

    def test_renommer_une_regle_citee_ailleurs_refuse(self) -> None:
        texte = self.lire()
        donnees = json.loads(texte)
        donnees["preanalyse"] = {"checks": [{"name": "c", "kind": "forbidden", "rule": "erreur-lente"}]}
        with open(self.chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f, ensure_ascii=False, indent=2)
        regles = [r["json"] for r in self.ouvrir()["regles"]]
        regles[2] = dict(regles[2], name="erreurs-lentes")
        reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "regles": regles})
        self.assertEqual(reponse.code, 422)
        self.assertEqual(reponse.donnees["erreurs"][0]["champ"], "preanalyse.checks[0].rule")

    def test_modeles_de_regles_valides(self) -> None:
        vue = self.ouvrir()
        regles = [r["json"] for r in vue["regles"]]
        for kind, modele in vue["catalogue"]["modeles"].items():
            reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "regles": regles + [modele]})
            self.assertEqual(reponse.code, 200, (kind, reponse.donnees))

    def test_json_brut(self) -> None:
        reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "texte": "{"})
        self.assertEqual(reponse.code, 422)
        self.assertIn("JSON mal formé", reponse.donnees["erreurs"][0]["message"])
        reponse = self.appeler("POST", "/api/regles/verifier", {"profil": "exemple", "texte": self.lire()})
        self.assertEqual(reponse.code, 200)


class TestEnregistrer(Base):
    def test_enregistre_puis_conflit(self) -> None:
        vue = self.ouvrir()
        origine = self.lire()
        regles = [r["json"] for r in vue["regles"]][:3]  # sans fenêtre ni séquences
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": "exemple", "sha256": vue["sha256"], "regles": regles}
        )
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertEqual(reponse.donnees["sauvegarde"], self.chemin + ".2026-12-22-0304.bak")
        self.assertEqual(
            [r["nom"] for r in reponse.donnees["regles"]], ["extraire-requete", "extraire-mesures", "erreur-lente"]
        )
        self.assertEqual(len(json.loads(self.lire())["rules"]), 3)
        with open(reponse.donnees["sauvegarde"], encoding="utf-8") as f:
            self.assertEqual(f.read(), origine)
        # Deuxième enregistrement avec l'ancienne empreinte : le fichier a changé entre-temps.
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": "exemple", "sha256": vue["sha256"], "regles": regles[:1]}
        )
        self.assertEqual(reponse.code, 409)
        self.assertEqual(len(json.loads(self.lire())["rules"]), 3)

    def test_profil_refuse_rien_n_est_ecrit(self) -> None:
        vue = self.ouvrir()
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": "exemple", "sha256": vue["sha256"], "texte": '{"version": 1}'}
        )
        self.assertEqual(reponse.code, 422)
        self.assertEqual(self.lire(), vue["texte"])
        self.assertEqual(os.listdir(self.dossier), ["exemple.json"])

    def test_lecture_seule_par_chemin(self) -> None:
        vue = self.ouvrir(EXEMPLE)
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": EXEMPLE, "sha256": vue["sha256"], "texte": vue["texte"]}
        )
        self.assertEqual(reponse.code, 403)

    def test_lecture_seule_avant_validation(self) -> None:
        vue = self.ouvrir(EXEMPLE)
        reponse = self.appeler(
            "POST", "/api/regles/enregistrer", {"profil": EXEMPLE, "sha256": vue["sha256"], "texte": "{"}
        )
        self.assertEqual(reponse.code, 403)

    def test_autre_travail_en_cours(self) -> None:
        import threading
        from unittest import mock

        bloque = threading.Event()
        with mock.patch("analyseur_logs.api.tache_recherche", side_effect=lambda f, r, ctx: bloque.wait(5)):
            corps = {"profil": "exemple", "texte": self.lire(), "regle": "erreur-lente", "files": [SIMPLE]}
            self.assertEqual(self.appeler("POST", "/api/regles/tester", corps).code, 202)
            self.assertEqual(self.appeler("POST", "/api/regles/tester", corps).code, 409)
            bloque.set()

    def test_sans_empreinte(self) -> None:
        reponse = self.appeler("POST", "/api/regles/enregistrer", {"profil": "exemple", "texte": self.lire()})
        self.assertEqual(reponse.code, 400)


class TestTester(Base):
    def lancer_test(self, **corps: Any) -> dict:
        reponse = self.appeler("POST", "/api/regles/tester", dict({"profil": "exemple", "files": [SIMPLE]}, **corps))
        self.assertEqual(reponse.code, 202, reponse.donnees)
        self.api.travaux.courant.join(10)
        return self.appeler("GET", "/api/travail").donnees["travail"]

    def test_regle_editee_testee_sans_enregistrer(self) -> None:
        regles = [r["json"] for r in self.ouvrir()["regles"]]
        avant = self.lancer_test(regles=regles, regle="erreur-lente")
        self.assertEqual(avant["statut"], "termine", avant)
        regles[2] = {
            "name": "erreur-lente",
            "match": {"feuille": {"field": "level", "op": "equals", "valeur": "ERROR"}},
        }
        apres = self.lancer_test(regles=regles, regle="erreur-lente")
        self.assertGreater(apres["resultat"]["retenues"], avant["resultat"]["retenues"])
        self.assertLessEqual(apres["resultat"]["total"], 20)
        self.assertEqual(self.lire(), lire_fichier(EXEMPLE))

    def test_colonnes_de_la_regle_testee(self) -> None:
        # `search.fields` nomme les champs d'une autre règle : le test montre ceux de la règle testée.
        profil = json.loads(self.lire())
        profil["search"] = {"fields": ["req_id"]}
        texte = json.dumps(profil)
        travail = self.lancer_test(texte=texte, regle="extraire-mesures")
        self.assertEqual(travail["statut"], "termine", travail)
        self.assertEqual(travail["resultat"]["colonnes"], ["date", "fichier:ligne", "duree", "cpu", "code", "entrée"])
        travail = self.lancer_test(texte=texte, regle="erreur-lente")
        self.assertEqual(travail["resultat"]["colonnes"], ["date", "fichier:ligne", "entrée"])

    def test_fenetre_refusee(self) -> None:
        travail = self.lancer_test(texte=self.lire(), regle="rafale-erreurs")
        self.assertEqual(travail["statut"], "erreur")

    def test_demandes_refusees(self) -> None:
        self.assertEqual(
            self.appeler(
                "POST", "/api/regles/tester", {"profil": "exemple", "texte": self.lire(), "files": [SIMPLE]}
            ).code,
            400,
        )
        reponse = self.appeler(
            "POST",
            "/api/regles/tester",
            {
                "profil": "exemple",
                "texte": self.lire(),
                "regle": "erreur-lente",
                "files": [SIMPLE],
                "from": "2026-13-01",
            },
        )
        self.assertEqual(reponse.code, 400)
        self.assertEqual(reponse.donnees["erreurs"][0]["champ"], "from")
        reponse = self.appeler(
            "POST", "/api/regles/tester", {"profil": "exemple", "texte": "{", "regle": "x", "files": [SIMPLE]}
        )
        self.assertEqual(reponse.code, 422)

    def test_fichier_vide(self) -> None:
        vide = os.path.join(self.tmp.name, "vide.log")
        open(vide, "w").close()
        travail = self.lancer_test(texte=self.lire(), regle="erreur-lente", files=[vide])
        self.assertEqual(travail["statut"], "termine")
        self.assertEqual(travail["resultat"]["retenues"], 0)


if __name__ == "__main__":
    unittest.main()

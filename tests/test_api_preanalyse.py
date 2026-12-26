"""Tests de l'onglet Pré-analyse : formulaire, tâche, verdicts et routes /api/preanalyse…"""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from typing import Any, Dict
from unittest import mock

from analyseur_logs.api import Api, Reponse
from analyseur_logs.cli import main
from analyseur_logs.config import ErreurConfig
from analyseur_logs.demandes import formulaire_preanalyse
from analyseur_logs.ordre import Reglages

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
SEQUENCE = os.path.join(FIXTURES, "sequence.log")
RAFALE = os.path.join(FIXTURES, "rafale.log")
CONTROLES = [
    {"name": "pas-d-erreur-lente", "kind": "forbidden", "rule": "erreur-lente"},
    {
        "name": "aucune-erreur",
        "kind": "forbidden",
        "match": {"field": "level", "equals": "ERROR"},
        "description": "aucune ligne ERROR",
    },
    {"name": "requetes", "kind": "required", "rule": "extraire-requete", "min": 1},
    {"name": "pas-de-rafale", "kind": "forbidden", "rule": "rafale-erreurs"},
    {"name": "activite", "kind": "required", "match": {"contains": " "}, "max_gap": "5s"},
]


class TestFormulaire(unittest.TestCase):
    def test_nominal_et_erreurs(self) -> None:
        f = formulaire_preanalyse({"profile": "p", "files": ["f"], "checks": ["a", "a"], "details": 3})
        self.assertEqual((f.controles, f.details), (("a", "a"), 3))
        self.assertEqual(formulaire_preanalyse({"profile": "p", "files": ["f"]}).details, None)
        self.assertEqual(formulaire_preanalyse({"profile": "p", "files": ["f"], "details": 1000}).details, 1000)
        for details in (0, True, "3", 1.5, 1001):
            with self.assertRaises(ErreurConfig) as c:
                formulaire_preanalyse({"profile": "p", "files": ["f"], "details": details})
            self.assertEqual([e.chemin for e in c.exception.erreurs], ["details"])
        with self.assertRaises(ErreurConfig) as c:
            formulaire_preanalyse({"checks": [1], "to": "2026-13-01"})
        self.assertEqual(sorted(e.chemin for e in c.exception.erreurs), ["checks", "files", "profile"])


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        dossier = os.path.join(self.tmp.name, "profils")
        os.mkdir(dossier)
        with open(EXEMPLE, encoding="utf-8") as f:
            profil = json.load(f)
        profil["preanalyse"] = {"checks": CONTROLES, "max_details": 3}
        self.profil = os.path.join(dossier, "controle.json")
        with open(self.profil, "w", encoding="utf-8") as f:
            json.dump(profil, f, ensure_ascii=False)
        self.api = Api(
            {"HOME": self.tmp.name, "SENTINELLE_PROFILS": dossier}, Reglages(processus=1, dossier=self.tmp.name)
        )

    def tearDown(self) -> None:
        self.assertTrue(self.api.fermer(10))
        self.tmp.cleanup()

    def appeler(self, methode: str, route: str, corps: Any = None, **parametres: Any) -> Reponse:
        return self.api.traiter(methode, route, {k: [str(v)] for k, v in parametres.items()}, corps)

    def lancer(self, **corps: Any) -> Dict[str, Any]:
        reponse = self.appeler(
            "POST", "/api/preanalyse", dict({"profile": "controle", "files": [SEQUENCE, RAFALE]}, **corps)
        )
        self.assertEqual(reponse.code, 202, reponse.donnees)
        self.api.travaux.courant.join(10)
        return self.appeler("GET", "/api/travail").donnees["travail"]


class TestRoutes(Base):
    def test_verdicts_comme_la_cli(self) -> None:
        travail = self.lancer()
        self.assertEqual(travail["statut"], "termine", travail)
        self.assertEqual(travail["nature"], "preanalyse")
        res = travail["resultat"]
        self.assertTrue(res["conclu"])
        statuts = {c["nom"]: c["statut"] for c in res["controles"]}
        self.assertEqual(list(statuts), [c["name"] for c in CONTROLES])
        # Même verdict que `pre-analyse` en texte (dernière ligne « Verdict : … »).
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(io.StringIO()):
            main(["pre-analyse", self.profil, SEQUENCE, RAFALE, "--processes", "1", "--details", "3"])
        self.assertEqual(res["verdict"], sortie.getvalue().strip().splitlines()[-1])
        for c in res["controles"]:
            self.assertIn("[%s] %s" % (c["statut"], c["nom"]), sortie.getvalue().replace("  ", " ").replace("  ", " "))
        self.assertEqual(statuts["pas-d-erreur-lente"], "OK")
        self.assertEqual(statuts["aucune-erreur"], "KO")
        self.assertEqual(res["resume"]["ok"] + res["resume"]["ko"] + res["resume"]["incertain"], len(CONTROLES))
        self.assertTrue(res["periode"].startswith("Période : "))

    def test_titre_raison_et_cas(self) -> None:
        res = self.lancer()["resultat"]
        erreurs = [c for c in res["controles"] if c["nom"] == "aucune-erreur"][0]
        self.assertEqual(erreurs["titre"], "aucune ligne ERROR")
        self.assertTrue(erreurs["raison"].endswith(" entrées trouvées, aucune n'est permise"), erreurs["raison"])
        self.assertNotIn("type", erreurs)
        groupe = erreurs["groupes"][0]
        self.assertRegex(groupe["titre"], r"^\d+ entrées, les 3 plus anciennes$")
        self.assertEqual(len(groupe["lignes"]), 3)  # max_details du profil
        self.assertTrue(groupe["reste"].startswith("… et "))
        lente = [c for c in res["controles"] if c["nom"] == "pas-d-erreur-lente"][0]
        self.assertEqual(lente["titre"], "pas-d-erreur-lente")  # sans description : le nom
        rafales = [c for c in res["controles"] if c["nom"] == "pas-de-rafale"][0]
        self.assertTrue(rafales["raison"].startswith("3 rafales trouvées"), rafales["raison"])
        self.assertTrue(all(l["lieu"].startswith("rafale.log:") for l in rafales["groupes"][0]["lignes"]))
        activite = [c for c in res["controles"] if c["nom"] == "activite"][0]
        silences = activite["groupes"][-1]
        self.assertTrue(silences["titre"].startswith("5 silences, "), silences["titre"])
        self.assertTrue(all(l["texte"].startswith("silence de ") for l in silences["lignes"]))
        position = groupe["lignes"][0]
        reponse = self.appeler("GET", "/api/preanalyse/entree", fichier=position["fichier"], ligne=position["ligne"])
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertIn("ERROR", "\n".join(reponse.donnees["lignes"]))
        self.assertEqual(self.appeler("GET", "/api/preanalyse/entree", fichier=9, ligne=1).code, 404)
        self.assertEqual(self.appeler("GET", "/api/preanalyse/entree", fichier=0, ligne=0).code, 400)

    def test_controles_choisis_et_details(self) -> None:
        res = self.lancer(checks=["aucune-erreur"], details=1)["resultat"]
        self.assertEqual([c["nom"] for c in res["controles"]], ["aucune-erreur"])
        self.assertEqual(len(res["controles"][0]["groupes"][0]["lignes"]), 1)
        travail = self.lancer(checks=["inconnu"])
        self.assertEqual(travail["statut"], "erreur")
        self.assertIn("checks[0]", " ".join(travail["messages"]))

    def test_exports(self) -> None:
        self.lancer()
        csv = b"".join(self.appeler("GET", "/api/preanalyse/export.csv").flux).decode("utf-8")
        self.assertTrue(csv.startswith("﻿section,champ,cle,valeur,erreur_max\n"))
        self.assertIn("controle,aucune-erreur,verdict,KO", csv)
        self.assertIn("provenance,", csv)
        reponse = self.appeler("GET", "/api/preanalyse/rapport.html")
        page = b"".join(reponse.flux).decode("utf-8")
        self.assertEqual(reponse.type_contenu, "text/html; charset=utf-8")
        self.assertIn("attachment", dict(reponse.en_tetes)["Content-Disposition"])
        self.assertIn("aucune-erreur", page)
        self.assertNotIn("<script", page)

    def test_exporter_dans_un_dossier(self) -> None:
        self.assertEqual(
            self.appeler("POST", "/api/exporter", {"quoi": "preanalyse-csv", "dossier": self.tmp.name}).code, 409
        )
        self.lancer()
        for quoi, extension, route in (
            ("preanalyse-csv", ".csv", "/api/preanalyse/export.csv"),
            ("preanalyse-html", ".html", "/api/preanalyse/rapport.html"),
        ):
            reponse = self.appeler("POST", "/api/exporter", {"quoi": quoi, "dossier": self.tmp.name})
            self.assertEqual(reponse.code, 200, reponse.donnees)
            self.assertTrue(os.path.basename(reponse.donnees["chemin"]).startswith("pre-analyse-"))
            self.assertTrue(reponse.donnees["chemin"].endswith(extension))
            with open(reponse.donnees["chemin"], "rb") as f:
                ecrit = f.read()
            if quoi == "preanalyse-csv":  # le HTML porte la date de génération : comparé au contenu seulement
                self.assertEqual(ecrit, b"".join(self.appeler("GET", route).flux))
            else:
                self.assertIn(b"aucune-erreur", ecrit)

    def test_sans_resultat_et_profil_sans_controle(self) -> None:
        for route in ("/api/preanalyse/export.csv", "/api/preanalyse/rapport.html", "/api/preanalyse/entree"):
            self.assertEqual(self.appeler("GET", route, fichier=0, ligne=1).code, 409)
        reponse = self.appeler("POST", "/api/preanalyse", {"profile": EXEMPLE, "files": [SEQUENCE]})
        self.assertEqual(reponse.code, 202)
        self.api.travaux.courant.join(10)
        travail = self.appeler("GET", "/api/travail").donnees["travail"]
        self.assertEqual(travail["statut"], "erreur")
        self.assertIn("aucun contrôle", " ".join(travail["messages"]))
        self.assertEqual(self.appeler("POST", "/api/preanalyse", {"files": [SEQUENCE]}).code, 400)
        self.assertEqual(self.appeler("POST", "/api/preanalyse", {"profile": "inconnu", "files": [SEQUENCE]}).code, 400)

    def test_fichier_vide(self) -> None:
        travail = self.lancer(files=[os.path.join(FIXTURES, "vide.log")])
        self.assertEqual(travail["statut"], "termine")
        statuts = {c["nom"]: c["statut"] for c in travail["resultat"]["controles"]}
        self.assertEqual(statuts["aucune-erreur"], "OK")
        self.assertEqual(statuts["requetes"], "KO")  # attendu au moins une fois

    def test_annulee_pas_de_verdict(self) -> None:
        from analyseur_logs.ordre import Analyse

        vraie_lecture = Analyse.lire

        def lire_puis_interrompre(analyse: Analyse) -> Any:  # comme une annulation pendant la lecture
            bilan = vraie_lecture(analyse)
            analyse.complet = False
            return bilan

        with mock.patch.object(Analyse, "lire", lire_puis_interrompre):
            travail = self.lancer()
        self.assertFalse(travail["resultat"]["conclu"])
        self.assertEqual(travail["resultat"]["controles"], [])
        self.assertEqual(self.appeler("GET", "/api/preanalyse/export.csv").code, 409)

    def test_profil_expose_ses_controles(self) -> None:
        vue = self.appeler("POST", "/api/profil", {"profile": "controle"}).donnees
        self.assertEqual([c["nom"] for c in vue["controles"]], [c["name"] for c in CONTROLES])
        self.assertEqual(
            vue["controles"][1], {"nom": "aucune-erreur", "type": "interdit", "description": "aucune ligne ERROR"}
        )

    def test_profil_d_exemple_du_dossier_d_essai(self) -> None:
        # profiles/controle-exemple.json (copié en profils/essai.json pour l'essai sur la VM) : valeurs de la fiche.
        reponse = self.appeler(
            "POST",
            "/api/preanalyse",
            {"profile": os.path.join(RACINE, "profiles", "controle-exemple.json"), "files": [SEQUENCE, RAFALE]},
        )
        self.assertEqual(reponse.code, 202)
        self.api.travaux.courant.join(10)
        res = self.appeler("GET", "/api/travail").donnees["travail"]["resultat"]
        self.assertEqual(res["verdict"], "Verdict : 3 KO, 2 OK sur 5 contrôle(s)")

    def test_occupe(self) -> None:
        bloque = threading.Event()
        with mock.patch("analyseur_logs.api.tache_preanalyse", side_effect=lambda f, r, ctx: bloque.wait(5)):
            corps = {"profile": "controle", "files": [SEQUENCE]}
            self.assertEqual(self.appeler("POST", "/api/preanalyse", corps).code, 202)
            self.assertEqual(self.appeler("POST", "/api/preanalyse", corps).code, 409)
            bloque.set()


if __name__ == "__main__":
    unittest.main()

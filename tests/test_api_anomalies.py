"""Tests de l'onglet Anomalies : formulaire, tâche, résultat paginé et routes /api/anomalies…"""

import io
import os
import tempfile
import threading
import unittest
from typing import Any, Dict, List
from unittest import mock

from analyseur_logs.anomalies import Detecteur
from analyseur_logs.api import Api, Reponse
from analyseur_logs.config import ErreurConfig, lire_texte_profil
from analyseur_logs.demandes import formulaire_anomalies
from analyseur_logs.detection import INCOMPLET, Detection, decoder_detection, encoder_detection
from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.report import ecrire_csv_detections
from analyseur_logs.config import cles_des_regles
from analyseur_logs.ordre import noms_fichiers_courts

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILS = os.path.join(RACINE, "profiles")
EXEMPLE = os.path.join(PROFILS, "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
SEQUENCE = os.path.join(FIXTURES, "sequence.log")
RAFALE = os.path.join(FIXTURES, "rafale.log")


def detections_cli(chemins: List[str], sans_incomplets: bool = False) -> List[Detection]:
    """Ce que rend `sentinelle anomalies` sur les mêmes fichiers (même flux, même ordre)."""
    with Analyse(chemins, lire_texte_profil(EXEMPLE), EXEMPLE, Reglages(processus=1)) as a:
        a.lire()
        return list(Detecteur(a.profil).flux(a, None, sans_incomplets))


class TestCodage(unittest.TestCase):
    def test_aller_retour(self) -> None:
        cas = [
            Detection("r", 3, "rafale", 10, 20, ("h1",), ((10, 0, 1), (20, 1, 9)), 7),
            Detection("s", 4, "suivi", 1, 2, (1700000000000000,), ((1, 0, 1), (2, 0, 2))),
            Detection("s", 4, "manque", 1, 31, (), ((1, 0, 1),)),
            Detection("f", 1, "rafale", 5, 6, (2.5, None), ((5, 0, 3), (6, 0, 4))),
        ]
        import marshal

        for d in cas:
            self.assertEqual(decoder_detection(marshal.loads(marshal.dumps(encoder_detection(d), 4))), d)
            self.assertEqual(encoder_detection(d)[0], d.fin)  # clé de tri du cahier


class TestFormulaire(unittest.TestCase):
    def test_nominal(self) -> None:
        f = formulaire_anomalies(
            {
                "profile": "exemple",
                "files": [SEQUENCE],
                "anomaly_rules": ["a", "b"],
                "count": True,
                "no_incomplete": True,
                "details": True,
                "from": "2026-10-28",
            }
        )
        self.assertEqual((f.regles, f.compter, f.sans_incomplets, f.details), (("a", "b"), True, True, True))
        self.assertIsNotNone(f.commun.depuis)
        f = formulaire_anomalies({"profile": "exemple", "files": [SEQUENCE]})
        self.assertEqual((f.regles, f.compter, f.sans_incomplets, f.details), ((), False, False, False))

    def test_erreurs_nommees(self) -> None:
        with self.assertRaises(ErreurConfig) as c:
            formulaire_anomalies({"files": [], "anomaly_rules": "x,y", "count": "oui", "from": "2026-13-01"})
        self.assertEqual(sorted(e.chemin for e in c.exception.erreurs), ["count", "files", "profile"])
        with self.assertRaises(ErreurConfig) as c:
            formulaire_anomalies({"profile": "p", "files": ["f"], "anomaly_rules": [1]})
        self.assertEqual([e.chemin for e in c.exception.erreurs], ["anomaly_rules"])
        with self.assertRaises(ErreurConfig) as c:
            formulaire_anomalies({"profile": "p", "files": ["f"], "from": "2026-12-02", "to": "2026-12-01"})
        self.assertEqual([e.chemin for e in c.exception.erreurs], ["from"])
        with self.assertRaises(ErreurConfig):
            formulaire_anomalies([1])


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.api = Api(
            {"HOME": self.tmp.name, "SENTINELLE_PROFILS": PROFILS}, Reglages(processus=1, dossier=self.tmp.name)
        )

    def tearDown(self) -> None:
        self.assertTrue(self.api.fermer(10))
        self.tmp.cleanup()

    def appeler(self, methode: str, route: str, corps: Any = None, **parametres: Any) -> Reponse:
        return self.api.traiter(methode, route, {k: [str(v)] for k, v in parametres.items()}, corps)

    def lancer(self, **corps: Any) -> Dict[str, Any]:
        reponse = self.appeler(
            "POST", "/api/anomalies", dict({"profile": "exemple", "files": [SEQUENCE, RAFALE]}, **corps)
        )
        self.assertEqual(reponse.code, 202, reponse.donnees)
        self.api.travaux.courant.join(10)
        return self.appeler("GET", "/api/travail").donnees["travail"]

    def page(self, regle: str = "", debut: int = 0, n: int = 1000) -> Dict[str, Any]:
        reponse = self.appeler("GET", "/api/anomalies/page", regle=regle, debut=debut, n=n)
        self.assertEqual(reponse.code, 200, reponse.donnees)
        return reponse.donnees


class TestRoutes(Base):
    def test_meme_resultat_que_la_cli(self) -> None:
        travail = self.lancer()
        self.assertEqual(travail["statut"], "termine", travail)
        self.assertEqual(travail["nature"], "anomalies")
        attendues = detections_cli([SEQUENCE, RAFALE])
        res = travail["resultat"]
        self.assertEqual(res["publies"], len(attendues))
        self.assertTrue(
            res["bilan"][0].startswith("%d détection(s)" % sum(1 for d in attendues if d.genre != INCOMPLET))
        )
        lignes = self.page()["lignes"]
        self.assertEqual([(l["regle"], l["genre"]) for l in lignes], [(d.regle, d.genre) for d in attendues])
        self.assertEqual([l["t"] for l in lignes], sorted(l["t"] for l in lignes))
        # Une règle seule : son cahier, dans le même ordre.
        par_regle = {r["nom"]: r for r in res["regles"]}
        for nom, r in par_regle.items():
            page = self.page(nom)
            self.assertEqual(len(page["lignes"]), r["publies"])
            self.assertEqual({l["regle"] for l in page["lignes"]} - {nom}, set())
        self.assertEqual(sum(r["publies"] for r in res["regles"]), res["publies"])

    def test_textes_comme_le_terminal(self) -> None:
        self.lancer()
        ligne = [l for l in self.page("rafale-erreurs")["lignes"]][0]
        self.assertEqual(ligne["genre"], "rafale")
        self.assertRegex(ligne["description"], r"^5 entrées en ")
        self.assertTrue(ligne["cle"].startswith("host="))
        self.assertEqual(len(ligne["entrees"]), 2)
        self.assertEqual(ligne["omises"], 3)

    def test_toutes_les_entrees_des_rafales(self) -> None:
        self.lancer(details=True)
        ligne = self.page("rafale-erreurs")["lignes"][0]
        self.assertEqual((len(ligne["entrees"]), ligne["omises"]), (5, 0))

    def test_saut_a_une_date_et_entree(self) -> None:
        self.lancer()
        lignes = self.page()["lignes"]
        milieu = lignes[len(lignes) // 2]
        quand = milieu["debut"][:10] + " " + (milieu["fin"] if len(milieu["fin"]) <= 12 else milieu["fin"][11:])
        reponse = self.appeler("GET", "/api/anomalies/date", quand=quand)
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertLessEqual(reponse.donnees["index"], milieu["index"])
        self.assertEqual(self.appeler("GET", "/api/anomalies/date", quand="2026-13-01").code, 400)
        self.assertEqual(self.appeler("GET", "/api/anomalies/date", quand="2099-01-01").donnees["index"], len(lignes))
        entree = self.appeler("GET", "/api/anomalies/entree", index=0, k=0)
        self.assertEqual(entree.code, 200, entree.donnees)
        self.assertEqual(entree.donnees["ligne"], lignes[0]["entrees"][0]["ligne"])
        self.assertTrue(entree.donnees["lignes"])
        self.assertEqual(self.appeler("GET", "/api/anomalies/entree", index=0, k=99).code, 404)
        self.assertEqual(self.appeler("GET", "/api/anomalies/entree", index=10**6).code, 404)

    def test_export_csv_comme_la_cli(self) -> None:
        self.lancer()
        reponse = self.appeler("GET", "/api/anomalies/export.csv")
        self.assertEqual(reponse.code, 200)
        texte = b"".join(reponse.flux).decode("utf-8")
        attendu = io.StringIO()
        with Analyse([SEQUENCE, RAFALE], lire_texte_profil(EXEMPLE), EXEMPLE, Reglages(processus=1)) as a:
            a.lire()
            ecrire_csv_detections(
                Detecteur(a.profil).flux(a), attendu, cles_des_regles(a.profil), noms_fichiers_courts(a.fichiers)
            )
        self.assertEqual(texte, "﻿" + attendu.getvalue())
        une = b"".join(self.appeler("GET", "/api/anomalies/export.csv", regle="rafale-erreurs").flux).decode("utf-8")
        self.assertEqual(len(une.splitlines()) - 1, self.page("rafale-erreurs")["publies"])

    def test_exporter_dans_un_dossier(self) -> None:
        self.lancer()
        reponse = self.appeler(
            "POST",
            "/api/exporter",
            {"quoi": "anomalies", "regle": "rafale-erreurs", "dossier": self.tmp.name, "nom": "rafales"},
        )
        self.assertEqual(reponse.code, 200, reponse.donnees)
        with open(reponse.donnees["chemin"], "rb") as f:
            self.assertEqual(
                f.read(), b"".join(self.appeler("GET", "/api/anomalies/export.csv", regle="rafale-erreurs").flux)
            )
        sans_nom = self.appeler("POST", "/api/exporter", {"quoi": "anomalies", "dossier": self.tmp.name})
        self.assertRegex(os.path.basename(sans_nom.donnees["chemin"]), r"^anomalies-\d{4}-\d{2}-\d{2}-\d{4}\.csv$")
        self.assertEqual(
            self.appeler(
                "POST", "/api/exporter", {"quoi": "anomalies", "regle": "absente", "dossier": self.tmp.name}
            ).code,
            400,
        )

    def test_compter_et_sans_incomplets(self) -> None:
        travail = self.lancer(count=True)
        self.assertTrue(travail["resultat"]["compte_seulement"])
        self.assertEqual(travail["resultat"]["publies"], 0)
        self.assertGreater(sum(r["detections"] for r in travail["resultat"]["regles"]), 0)
        self.assertEqual(self.appeler("GET", "/api/anomalies/export.csv").code, 409)
        travail = self.lancer(no_incomplete=True)
        self.assertNotIn("incomplet", {l["genre"] for l in self.page()["lignes"]})
        self.assertEqual(travail["resultat"]["publies"], len(detections_cli([SEQUENCE, RAFALE], sans_incomplets=True)))

    def test_regles_choisies(self) -> None:
        travail = self.lancer(anomaly_rules=["requete-sans-reponse"])
        self.assertEqual([r["nom"] for r in travail["resultat"]["regles"]], ["requete-sans-reponse"])
        self.assertEqual({l["regle"] for l in self.page()["lignes"]}, {"requete-sans-reponse"})
        self.assertEqual(self.appeler("GET", "/api/anomalies/page", regle="rafale-erreurs").code, 400)

    def test_erreurs(self) -> None:
        travail = self.lancer(anomaly_rules=["inconnue", "erreur-lente"])
        self.assertEqual(travail["statut"], "erreur")
        texte = " ".join(travail["messages"])
        self.assertIn("anomaly_rules[0]", texte)
        self.assertIn("anomaly_rules[1]", texte)
        reponse = self.appeler("POST", "/api/anomalies", {"profile": "trajectoires-exemple", "files": [SEQUENCE]})
        self.api.travaux.courant.join(10)
        self.assertIn(
            "aucune règle de fenêtre", " ".join(self.appeler("GET", "/api/travail").donnees["travail"]["messages"])
        )
        self.assertEqual(self.appeler("POST", "/api/anomalies", {"profile": "inconnu", "files": [SEQUENCE]}).code, 400)
        self.assertEqual(self.appeler("POST", "/api/anomalies", {"files": [SEQUENCE]}).code, 400)

    def test_pas_de_resultat_d_anomalies(self) -> None:
        self.assertEqual(self.appeler("GET", "/api/anomalies/page").code, 409)
        reponse = self.appeler("POST", "/api/recherche", {"profile": "exemple", "files": [SEQUENCE]})
        self.assertEqual(reponse.code, 202)
        self.api.travaux.courant.join(10)
        self.assertEqual(self.appeler("GET", "/api/anomalies/page").code, 409)

    def test_fichier_vide(self) -> None:
        vide = os.path.join(FIXTURES, "vide.log")
        reponse = self.appeler("POST", "/api/anomalies", {"profile": "exemple", "files": [vide]})
        self.assertEqual(reponse.code, 202)
        self.api.travaux.courant.join(10)
        travail = self.appeler("GET", "/api/travail").donnees["travail"]
        self.assertEqual(travail["statut"], "termine")
        self.assertEqual(travail["resultat"]["publies"], 0)
        self.assertEqual(self.page()["lignes"], [])

    def test_annulation_pendant_le_rangement(self) -> None:
        # Le flux s'arrête à la première détection : ce qui est rangé reste lisible, marqué partiel.
        vrai_flux = Detecteur.flux

        def flux_puis_annule(detecteur: Detecteur, *args: Any, **kwargs: Any) -> Any:
            for i, d in enumerate(vrai_flux(detecteur, *args, **kwargs)):
                yield d
                if i == 0:
                    self.api.travaux.courant.annuler()

        with mock.patch.object(Detecteur, "flux", flux_puis_annule):
            travail = self.lancer()
        self.assertEqual(travail["statut"], "annule")
        self.assertTrue(travail["resultat"]["partiel"])
        self.assertEqual(travail["resultat"]["publies"], 1)
        self.assertEqual(len(self.page()["lignes"]), 1)

    def test_cas_limites_des_routes(self) -> None:
        self.lancer()
        total = self.page()["publies"]
        self.assertEqual(self.page(debut=10**6)["lignes"], [])
        reponse = self.appeler("GET", "/api/anomalies/page", n=10**6)
        self.assertEqual(len(reponse.donnees["lignes"]), min(total, 500))
        self.assertEqual(self.appeler("GET", "/api/anomalies/page", debut=-1).code, 400)
        self.assertEqual(self.appeler("GET", "/api/anomalies/date", quand="").code, 400)

    def test_nom_d_export_sur(self) -> None:
        from analyseur_logs.api import nom_export

        self.assertEqual(nom_export(None), "anomalies.csv")
        self.assertEqual(nom_export("rafale-erreurs"), "anomalies-rafale-erreurs.csv")
        self.assertEqual(nom_export('é "a b"\r\n;x'), "anomalies-___a_b____x.csv")

    def test_remplace_par_une_recherche_puis_ferme(self) -> None:
        self.lancer()
        resultat = self.api.travaux.courant.resultat
        dossiers = [os.path.dirname(c.chemin) for c in resultat.cahiers.values()]
        self.assertTrue(all(os.path.isdir(d) for d in dossiers))
        # Un export commencé garde les cahiers jusqu'à sa fin, même si une recherche remplace le résultat.
        export = self.appeler("GET", "/api/anomalies/export.csv").flux
        reponse = self.appeler("POST", "/api/recherche", {"profile": "exemple", "files": [SEQUENCE]})
        self.assertEqual(reponse.code, 202)
        self.api.travaux.courant.join(10)
        self.assertTrue(all(os.path.exists(c.chemin) for c in resultat.cahiers.values()))
        self.assertIn(b"type,regle", b"".join(export))
        self.assertFalse(any(os.path.exists(c.chemin) for c in resultat.cahiers.values()))
        self.assertFalse(any(os.path.isdir(d) for d in dossiers))
        for route in ("/api/anomalies/page", "/api/anomalies/export.csv"):
            self.assertEqual(self.appeler("GET", route).code, 409)

    def test_arret_du_serveur_nettoie(self) -> None:
        self.lancer()
        resultat = self.api.travaux.courant.resultat
        self.assertTrue(self.api.fermer(10))
        self.assertFalse(any(os.path.exists(c.chemin) for c in resultat.cahiers.values()))

    def test_erreur_pendant_le_rangement(self) -> None:
        from analyseur_logs.pagination import Cahier
        from analyseur_logs.suites import ErreurTri

        avant = set(os.listdir(self.tmp.name))
        with mock.patch.object(Cahier, "ecrire", side_effect=ErreurTri("disque plein")):
            travail = self.lancer()
        self.assertEqual(travail["statut"], "erreur")
        self.assertIn("disque plein", " ".join(travail["messages"]))
        self.assertEqual(set(os.listdir(self.tmp.name)) - avant, set())  # cahiers et session supprimés

    def test_occupe(self) -> None:
        bloque = threading.Event()
        with mock.patch("analyseur_logs.api.tache_anomalies", side_effect=lambda f, r, ctx: bloque.wait(5)):
            corps = {"profile": "exemple", "files": [SEQUENCE]}
            self.assertEqual(self.appeler("POST", "/api/anomalies", corps).code, 202)
            self.assertEqual(self.appeler("POST", "/api/anomalies", corps).code, 409)
            bloque.set()


if __name__ == "__main__":
    unittest.main()

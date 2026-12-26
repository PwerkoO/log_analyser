"""Tests de analyseur_logs.api (routes JSON de l'interface) et du parcours complet par HTTP."""

import datetime
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse
from typing import Any, Dict, Optional, Tuple
from unittest import mock

from analyseur_logs.api import Api, Reponse
from analyseur_logs.ordre import Progression, Reglages
from analyseur_logs.serveur import ServeurLocal
from tests.test_noms_non_utf8 import dossier_mal_nomme

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILS = os.path.join(RACINE, "profiles")
PROFIL = os.path.join(PROFILS, "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
SIMPLE = os.path.join(FIXTURES, "simple.log")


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

    def rechercher(self, **formulaire: Any) -> Dict[str, Any]:
        reponse = self.appeler("POST", "/api/recherche", dict({"profile": "exemple", "files": [SIMPLE]}, **formulaire))
        self.assertEqual(reponse.code, 202, reponse.donnees)
        self.api.travaux.courant.join(10)
        return self.appeler("GET", "/api/travail").donnees["travail"]


class TestRoutes(Base):
    def test_inconnue_et_methode(self) -> None:
        self.assertEqual(self.appeler("GET", "/api/rien").code, 404)
        self.assertEqual(self.appeler("GET", "/api/recherche").code, 405)
        self.assertEqual(self.appeler("HEAD", "/api/etat").code, 200)

    def test_etat(self) -> None:
        donnees = self.appeler("GET", "/api/etat").donnees
        self.assertIn("version", donnees)
        self.assertEqual(donnees["accueil"], self.tmp.name)
        self.assertIsNone(donnees["travail"])
        self.assertEqual(donnees["avertissements"], [])  # Python 3.12 et dossier de profils : rien à dire

    def test_etat_avertit_sans_profil(self) -> None:
        api = Api({"HOME": self.tmp.name}, Reglages(processus=1, dossier=self.tmp.name))
        try:
            avertissements = api.traiter("GET", "/api/etat", {}, None).donnees["avertissements"]
            with mock.patch("analyseur_logs.api.sys.version_info", (3, 14, 0)):
                autre = api.avertissements()
        finally:
            api.fermer(10)
        self.assertEqual(len(avertissements), 1)
        self.assertIn("SENTINELLE_PROFILS n'est pas définie", avertissements[0])
        self.assertIn("Python 3.14.0", autre[0])

    def test_profils(self) -> None:
        noms = [p["nom"] for p in self.appeler("GET", "/api/profils").donnees["profils"]]
        self.assertIn("exemple", noms)

    def test_profil_valide_par_nom_ou_chemin(self) -> None:
        for argument in ("exemple", PROFIL):
            donnees = self.appeler("POST", "/api/profil", {"profile": argument}).donnees
            self.assertEqual(donnees["chemin"], PROFIL)
            self.assertIn("erreur-lente", [r["nom"] for r in donnees["regles"]])
            self.assertEqual(len(donnees["sha256"]), 64)

    def test_profil_listes_du_formulaire(self) -> None:
        donnees = self.appeler("POST", "/api/profil", {"profile": "exemple"}).donnees
        types = {c["nom"]: c["type"] for c in donnees["champs_types"]}
        self.assertEqual(sorted(types), donnees["champs"])
        self.assertEqual(types["_raw"], "str")
        self.assertIn("duration", types.values())
        # Seules les règles d'entrée se choisissent dans une recherche : ni fenêtre ni séquence.
        tous = {r["nom"]: r["type"] for r in donnees["regles"]}
        self.assertEqual(donnees["regles_entree"], [n for n, t in tous.items() if t == "RegleEntree"])
        self.assertLess(len(donnees["regles_entree"]), len(tous))

    def test_profil_refuse(self) -> None:
        reponse = self.appeler("POST", "/api/profil", {"profile": os.path.join(FIXTURES, "profils", "version_2.json")})
        self.assertEqual(reponse.code, 422)
        self.assertEqual(reponse.donnees["erreurs"][0]["champ"], "version")
        for corps in (None, {}, {"profile": "  "}, {"profile": 3}):
            self.assertEqual(self.appeler("POST", "/api/profil", corps).code, 400, corps)
        self.assertEqual(self.appeler("POST", "/api/profil", {"profile": "inexistant"}).code, 422)

    def test_dossier(self) -> None:
        os.mkdir(os.path.join(self.tmp.name, "zeta"))
        with open(os.path.join(self.tmp.name, "a.log"), "w") as f:
            f.write("x\n")
        donnees = self.appeler("GET", "/api/dossier").donnees  # sans chemin : le dossier d'accueil
        self.assertEqual(donnees["chemin"], self.tmp.name)
        self.assertEqual(
            [(e["nom"], e["dossier"], e["taille"]) for e in donnees["elements"]],
            [("zeta", True, None), ("a.log", False, 2)],
        )
        self.assertEqual(donnees["parent"], os.path.dirname(self.tmp.name))
        self.assertIsNone(self.appeler("GET", "/api/dossier", chemin="/").donnees["parent"])

    def test_fichiers(self) -> None:
        with open(os.path.join(self.tmp.name, "a.log"), "w") as f:
            f.write("x\n")
        absent = os.path.join(self.tmp.name, "absent.log")
        reponse = self.appeler("POST", "/api/fichiers", {"files": [self.tmp.name, absent], "recursive": False})
        self.assertEqual(reponse.code, 200)
        self.assertEqual((reponse.donnees["nombre"], reponse.donnees["octets"]), (1, 2))
        self.assertEqual(reponse.donnees["problemes"], [{"ligne": absent, "message": "introuvable"}])
        self.assertEqual(self.appeler("POST", "/api/fichiers", {"files": [SIMPLE]}).donnees["nombre"], 1)

    def test_fichiers_erreurs(self) -> None:
        for corps in (None, [], {"files": "a.log"}, {"files": [3]}, {"files": [], "recursive": "oui"}):
            self.assertEqual(self.appeler("POST", "/api/fichiers", corps).code, 400, corps)

    def test_dossier_erreurs(self) -> None:
        self.assertEqual(self.appeler("GET", "/api/dossier", chemin=os.path.join(self.tmp.name, "absent")).code, 404)
        self.assertEqual(self.appeler("GET", "/api/dossier", chemin=SIMPLE).code, 400)

    def test_dossier_borne(self) -> None:
        for i in range(5):
            open(os.path.join(self.tmp.name, "f%d" % i), "w").close()
        with mock.patch("analyseur_logs.api.ENTREES_DOSSIER_MAX", 3):
            donnees = self.appeler("GET", "/api/dossier", chemin=self.tmp.name).donnees
        self.assertEqual((len(donnees["elements"]), donnees["tronque"], donnees["total"]), (3, True, 5))

    def test_texte_de_progression(self) -> None:
        def lecture(ctx: Any) -> None:
            ctx.progression(Progression("lecture", 1, 2, 512, 2048))

        self.api.travaux.lancer("essai", lecture).join(5)
        etat = self.appeler("GET", "/api/travail").donnees["travail"]
        self.assertTrue(
            etat["progression_texte"].startswith("lecture : 1/2 fichier(s), 512 o/2,0 Ko (25 %)"),
            etat["progression_texte"],
        )
        self.assertEqual(etat["pourcent"], 25)
        self.api.travaux.lancer("essai", lambda ctx: ctx.progression(Progression("fusion", fusionnes=7))).join(5)
        etat = self.appeler("GET", "/api/travail").donnees["travail"]
        self.assertEqual((etat["progression_texte"], etat["pourcent"]), ("tri et rangement des résultats : 7", None))

    def test_sans_resultat(self) -> None:
        for chemin in ("/api/resultats", "/api/export.csv"):
            self.assertEqual(self.appeler("GET", chemin).code, 409, chemin)


class TestRecherche(Base):
    def test_parcours(self) -> None:
        travail = self.rechercher(regex="ERROR", fields=["level", "host"])
        self.assertEqual(travail["statut"], "termine", travail)
        resultat = travail["resultat"]
        self.assertEqual((resultat["total"], resultat["publies"]), (4, 4))
        self.assertEqual(resultat["colonnes"], ["date", "fichier:ligne", "level", "host"])
        self.assertIn("4 résultat(s)", resultat["bilan"][0])
        page = self.appeler("GET", "/api/resultats", debut=1, n=2).donnees
        self.assertEqual(
            [(l["index"], l["ligne"], l["fichier"]) for l in page["lignes"]],
            [(1, 5, "simple.log"), (2, 6, "simple.log")],
        )
        self.assertEqual(page["lignes"][0]["valeurs"], ["ERROR", "web-02"])
        self.assertEqual(self.appeler("GET", "/api/resultats/date", quand="2026-10-28 10:00:05").donnees, {"index": 2})
        self.assertEqual(self.appeler("GET", "/api/resultats/date", quand="hier").code, 400)
        entree = self.appeler("GET", "/api/entree", index=1).donnees
        self.assertIn("Timeout amont", entree["lignes"][0])
        self.assertEqual(self.appeler("GET", "/api/entree", index=99).code, 404)
        self.assertEqual(self.appeler("GET", "/api/entree").code, 400)
        self.assertEqual(self.appeler("GET", "/api/resultats", n=0).code, 400)
        csv = b"".join(self.appeler("GET", "/api/export.csv").flux).decode("utf-8")
        self.assertTrue(csv.startswith("\ufeffdate,fichier,ligne,level,host\n"))
        self.assertEqual(csv.count("\n"), 5)

    def test_export_par_lots(self) -> None:
        self.rechercher()
        with mock.patch("analyseur_logs.api.LOT_EXPORT", 3):
            csv = b"".join(self.appeler("GET", "/api/export.csv").flux).decode("utf-8")
        self.assertEqual(csv.count("\n"), 11)  # en-tête + 10 entrées, une seule fois

    def test_export_va_au_bout_si_une_recherche_le_remplace(self) -> None:
        self.rechercher()
        ancien = self.api.travaux.courant.resultat
        with mock.patch("analyseur_logs.api.LOT_EXPORT", 2):
            flux = self.appeler("GET", "/api/export.csv").flux
            morceaux = [next(flux), next(flux)]
            self.rechercher(regex="ERROR")  # remplace le résultat pendant le téléchargement
            self.assertTrue(os.path.exists(ancien.cahier.chemin))  # suppression différée
            morceaux.extend(flux)
        self.assertEqual(b"".join(morceaux).decode("utf-8").count("\n"), 11)
        self.assertFalse(os.path.exists(ancien.cahier.chemin))  # supprimé à la fin de l'export
        self.assertEqual(self.api.travaux.courant.resultat.total, 4)

    def test_export_abandonne_libere_le_resultat(self) -> None:
        self.rechercher()
        ancien = self.api.travaux.courant.resultat
        flux = self.appeler("GET", "/api/export.csv").flux
        next(flux)
        flux.close()  # téléchargement annulé dans Chrome : le serveur ferme le flux
        self.rechercher(regex="ERROR")
        self.assertFalse(os.path.exists(ancien.cahier.chemin))

    def test_exporter_dans_un_dossier(self) -> None:
        self.rechercher(regex="ERROR", fields=["level", "host"])
        self.api.maintenant = lambda: datetime.datetime(2026, 12, 21, 23, 27)
        sortie = os.path.join(self.tmp.name, "exports")
        os.mkdir(sortie)
        reponse = self.appeler("POST", "/api/exporter", {"quoi": "recherche", "dossier": sortie})
        self.assertEqual(reponse.code, 200, reponse.donnees)
        self.assertEqual(reponse.donnees["chemin"], os.path.join(sortie, "recherche-2026-12-21-2327.csv"))
        with open(reponse.donnees["chemin"], "rb") as f:
            contenu = f.read()
        self.assertEqual(contenu, b"".join(self.appeler("GET", "/api/export.csv").flux))  # même CSV
        self.assertEqual(reponse.donnees["octets"], len(contenu))
        # Même minute : jamais par-dessus ; nom choisi, extension ajoutée.
        self.assertTrue(
            self.appeler("POST", "/api/exporter", {"quoi": "recherche", "dossier": sortie})
            .donnees["chemin"]
            .endswith("recherche-2026-12-21-2327-2.csv")
        )
        self.assertTrue(
            self.appeler("POST", "/api/exporter", {"quoi": "recherche", "dossier": sortie, "nom": "erreurs"})
            .donnees["chemin"]
            .endswith("erreurs.csv")
        )

    def test_exporter_refus(self) -> None:
        self.assertEqual(
            self.appeler("POST", "/api/exporter", {"quoi": "recherche", "dossier": self.tmp.name}).code, 409
        )
        self.rechercher()
        for corps, code in (
            ({"quoi": "autre", "dossier": self.tmp.name}, 400),
            ({"quoi": "recherche"}, 400),
            ({"quoi": "recherche", "dossier": os.path.join(self.tmp.name, "absent")}, 400),
            ({"quoi": "recherche", "dossier": self.tmp.name, "nom": "../x"}, 400),
            ([], 400),
        ):
            reponse = self.appeler("POST", "/api/exporter", corps)
            self.assertEqual(reponse.code, code, (corps, reponse.donnees))
        reponse = self.appeler(
            "POST", "/api/exporter", {"quoi": "recherche", "dossier": os.path.join(self.tmp.name, "absent")}
        )
        self.assertIn("dossier introuvable", reponse.donnees["message"])
        # Le résultat n'est pas retenu par un export refusé : une nouvelle recherche le supprime.
        ancien = self.api.travaux.courant.resultat
        self.rechercher(regex="ERROR")
        self.assertFalse(os.path.exists(ancien.cahier.chemin))

    def test_exporter_echec_en_cours_libere_le_resultat(self) -> None:
        self.rechercher()
        ancien = self.api.travaux.courant.resultat
        vrai_open = os.fdopen

        class Plein:
            def __init__(self, fd: int, mode: str) -> None:
                self.f = vrai_open(fd, mode)

            def __enter__(self) -> "Plein":
                return self

            def __exit__(self, *a: Any) -> None:
                self.f.close()

            def write(self, morceau: bytes) -> int:
                raise OSError(28, "No space left on device")

        with mock.patch("analyseur_logs.export_fichier.os.fdopen", Plein):
            reponse = self.appeler(
                "POST", "/api/exporter", {"quoi": "recherche", "dossier": self.tmp.name, "nom": "plein"}
            )
        self.assertEqual(reponse.code, 400, reponse.donnees)
        self.assertIn("écriture interrompue", reponse.donnees["message"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "plein.csv")))
        self.rechercher(regex="ERROR")  # la lecture a été rendue : l'ancien cahier est supprimé
        self.assertFalse(os.path.exists(ancien.cahier.chemin))

    def test_comptage(self) -> None:
        travail = self.rechercher(regex="ERROR", count=True)
        self.assertTrue(travail["resultat"]["compte_seulement"])
        self.assertEqual(self.appeler("GET", "/api/export.csv").code, 409)
        self.assertEqual(self.appeler("GET", "/api/resultats").donnees["lignes"], [])

    def test_formulaire_refuse(self) -> None:
        reponse = self.appeler("POST", "/api/recherche", {"profile": "exemple", "files": [], "limit": 0})
        self.assertEqual(reponse.code, 400)
        self.assertEqual(sorted(e["champ"] for e in reponse.donnees["erreurs"]), ["files", "limit"])
        reponse = self.appeler("POST", "/api/recherche", {"profile": "inconnu", "files": [SIMPLE]})
        self.assertEqual(reponse.donnees["erreurs"][0]["champ"], "profile")

    def test_formulaire_en_listes(self) -> None:
        # Forme envoyée par le formulaire simplifié : règles cochées et colonnes en listes, champ vide = toute l'entrée.
        tout = self.rechercher(rules=[], fields=[])
        une = self.rechercher(rules=["erreur-lente"], fields=["level", "host"])
        deux = self.rechercher(rules=["erreur-lente", "extraire-requete"], fields=[])
        for travail in (tout, une, deux):
            self.assertEqual(travail["statut"], "termine", travail)
        total = lambda t: t["resultat"]["total"]
        self.assertLessEqual(total(une), total(deux))  # deux règles : l'une OU l'autre
        self.assertLess(total(deux), total(tout))
        self.assertGreater(total(une), 0)
        self.assertEqual(une["resultat"]["colonnes"], ["date", "fichier:ligne", "level", "host"])

    def test_erreur_du_critere_apres_lancement(self) -> None:
        travail = self.rechercher(rules=["inconnue"])
        self.assertEqual(travail["statut"], "erreur")
        self.assertTrue(any("rules[0]" in m for m in travail["messages"]))

    def test_occupe_et_annulation(self) -> None:
        bloque = threading.Event()
        with mock.patch("analyseur_logs.api.tache_recherche", side_effect=lambda f, r, ctx: bloque.wait(5)):
            self.assertEqual(
                self.appeler("POST", "/api/recherche", {"profile": "exemple", "files": [SIMPLE]}).code, 202
            )
            reponse = self.appeler("POST", "/api/recherche", {"profile": "exemple", "files": [SIMPLE]})
            self.assertEqual(reponse.code, 409)
            self.assertIn("annulez", reponse.donnees["message"])
            self.assertEqual(self.appeler("POST", "/api/travail/annuler").donnees, {"annulation": True})
            bloque.set()
            self.api.travaux.courant.join(5)
        self.assertEqual(self.appeler("GET", "/api/travail").donnees["travail"]["statut"], "annule")


class TestTrajectoires(Base):
    TRAJ = os.path.join(FIXTURES, "trajectoires")

    def lancer(self, **formulaire: Any) -> Reponse:
        return self.appeler(
            "POST",
            "/api/trajectoires",
            dict(
                {
                    "profile": os.path.join(PROFILS, "trajectoires-exemple.json"),
                    "files": [os.path.join(self.TRAJ, "*.log")],
                },
                **formulaire,
            ),
        )

    def test_parcours(self) -> None:
        self.assertEqual(self.appeler("GET", "/api/scene").code, 409)
        reponse = self.lancer(regex="ignoré")  # les champs propres à la recherche sont ignorés
        self.assertEqual(reponse.code, 202, reponse.donnees)
        self.api.travaux.courant.join(10)
        travail = self.appeler("GET", "/api/travail").donnees["travail"]
        self.assertEqual((travail["statut"], travail["nature"]), ("termine", "trajectoires"))
        self.assertEqual((travail["resultat"]["entites"], travail["resultat"]["cones"]), (3, 3))
        self.assertIn("3 entité(s)", travail["resultat"]["bilan"][0])
        scene = self.appeler("GET", "/api/scene").donnees
        self.assertEqual([e["nom"] for e in scene["entites"]], ["OBJ-1", "OBJ-2", "OBJ-3"])
        self.assertEqual(scene["noms_fichiers"], ["a.log", "b.log"])
        self.assertEqual(self.appeler("GET", "/api/resultats").code, 409)  # pas une recherche

    def test_periode(self) -> None:
        self.lancer(**{"from": "2026-10-28 08:00:03"})
        self.api.travaux.courant.join(10)
        scene = self.appeler("GET", "/api/scene").donnees
        self.assertNotIn("OBJ-2", [e["nom"] for e in scene["entites"]])

    def test_refus(self) -> None:
        reponse = self.lancer(files=[], to="hier")
        self.assertEqual(reponse.code, 400)
        self.assertEqual(sorted(e["champ"] for e in reponse.donnees["erreurs"]), ["files"])
        reponse = self.lancer(profile="exemple")
        self.assertEqual(reponse.code, 400)
        self.assertIn("trajectories", reponse.donnees["erreurs"][0]["message"])
        self.assertEqual(self.lancer(profile="inconnu").donnees["erreurs"][0]["champ"], "profile")
        reponse = self.lancer(**{"from": "2026-10-29", "to": "2026-10-28"})
        self.assertEqual(reponse.donnees["erreurs"][0]["champ"], "from")


class TestHttp(unittest.TestCase):
    """Parcours de la page par HTTP réel : ouverture, recherche, attente, page, export."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.serveur = ServeurLocal(0, api=Api({"HOME": self.tmp.name}, Reglages(processus=1, dossier=self.tmp.name)))
        self.fil = threading.Thread(target=self.serveur.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.fil.start()
        url = urllib.parse.urlsplit(self.serveur.gardien.url_ouverture)
        reponse, _ = self.requete("GET", url.path + "?" + url.query)
        self.cookie = reponse.getheader("Set-Cookie").split(";")[0]

    def tearDown(self) -> None:
        self.serveur.shutdown()
        self.fil.join(5)
        self.serveur.server_close()
        self.assertTrue(self.serveur.api.fermer(10))
        self.tmp.cleanup()

    def requete(
        self, methode: str, chemin: str, corps: Optional[bytes] = None, en_tetes: Optional[Dict[str, str]] = None
    ) -> Tuple[Any, bytes]:
        connexion = http.client.HTTPConnection("127.0.0.1", self.serveur.port, timeout=10)
        try:
            entetes = {"Cookie": getattr(self, "cookie", "")}
            if methode == "POST":
                entetes["Origin"] = "http://127.0.0.1:%d" % self.serveur.port
                entetes["Content-Type"] = "application/json"
            entetes.update(en_tetes or {})
            connexion.request(methode, chemin, body=corps, headers=entetes)
            reponse = connexion.getresponse()
            return reponse, reponse.read()
        finally:
            connexion.close()

    def test_octet_non_utf8_dans_chaque_parametre(self) -> None:
        """`%E9` seul dans l'URL : refus lisible ou réponse normale, jamais une erreur interne."""
        self.json("POST", "/api/recherche", {"profile": PROFIL, "files": [SIMPLE], "regex": "ERROR"})
        self.serveur.api.travaux.courant.join(10)
        for chemin in (
            "/api/dossier?chemin=%E9",
            "/api/regles?profil=%E9",
            "/api/profil?profil=%E9&nom=%E9",
            "/api/resultats?debut=%E9&n=%E9",
            "/api/resultats/date?quand=%E9",
            "/api/anomalies/page?regle=%E9&debut=0&n=1",
            "/api/anomalies/date?regle=%E9&quand=%E9",
            "/api/anomalies/entree?regle=%E9&index=%E9&k=0",
            "/api/anomalies/export.csv?regle=%E9",
        ):
            with self.subTest(chemin=chemin):
                self.assertLess(self.json("GET", chemin)[0], 500)
        self.json("POST", "/api/anomalies", {"profile": PROFIL, "files": [SIMPLE]})
        self.serveur.api.travaux.courant.join(10)
        for route in ("page", "date", "export.csv"):
            with self.subTest(route=route):
                self.assertLess(self.json("GET", "/api/anomalies/%s?regle=%%E9&quand=%%E9" % route)[0], 500)

    def test_nom_non_utf8(self) -> None:
        """Le nom reçu par la page est celui qu'elle renvoie : lister, inventorier, rechercher, exporter."""
        dossier, log = dossier_mal_nomme(self)
        code, vue = self.json("GET", "/api/dossier?chemin=" + urllib.parse.quote(os.fsencode(dossier)))
        self.assertEqual((code, vue.get("chemin")), (200, dossier))
        self.assertEqual([e["chemin"] for e in vue["elements"]], [log])
        self.assertEqual(self.json("POST", "/api/fichiers", {"files": [log], "recursive": False})[0], 200)
        code, donnees = self.json("POST", "/api/recherche", {"profile": PROFIL, "files": [log], "regex": "ERROR"})
        self.assertEqual(code, 202, donnees)
        self.serveur.api.travaux.courant.join(10)
        code, donnees = self.json("GET", "/api/travail")
        self.assertEqual((code, donnees["travail"]["statut"]), (200, "termine"))
        reponse, corps = self.requete("GET", "/api/export.csv")
        self.assertEqual(reponse.status, 200)
        self.assertIn("caf?.log", corps.decode("utf-8"))

    def json(self, methode: str, chemin: str, donnees: Any = None) -> Tuple[int, Any]:
        reponse, corps = self.requete(
            methode, chemin, json.dumps(donnees).encode("utf-8") if methode == "POST" else None
        )
        return reponse.status, json.loads(corps.decode("utf-8"))

    def test_parcours(self) -> None:
        code, donnees = self.json("POST", "/api/recherche", {"profile": PROFIL, "files": [SIMPLE], "regex": "ERROR"})
        self.assertEqual(code, 202, donnees)
        for _ in range(200):
            code, donnees = self.json("GET", "/api/travail")
            if donnees["travail"]["statut"] != "en_cours":
                break
            time.sleep(0.02)
        self.assertEqual(donnees["travail"]["resultat"]["total"], 4)
        code, page = self.json("GET", "/api/resultats?debut=0&n=10")
        self.assertEqual(len(page["lignes"]), 4)
        reponse, corps = self.requete("GET", "/api/export.csv")
        self.assertEqual(reponse.status, 200)
        self.assertIn("attachment", reponse.getheader("Content-Disposition"))
        self.assertEqual(reponse.getheader("Connection"), "close")
        self.assertEqual(corps.decode("utf-8").count("\n"), 5)

    def test_corps_json_invalide(self) -> None:
        reponse, corps = self.requete("POST", "/api/recherche", b"{pas du json")
        self.assertEqual(reponse.status, 400)
        self.assertIn("JSON", json.loads(corps.decode("utf-8"))["message"])

    def test_post_sans_corps(self) -> None:
        reponse, _ = self.requete("POST", "/api/recherche", b"")
        self.assertEqual(reponse.status, 400)


if __name__ == "__main__":
    unittest.main()

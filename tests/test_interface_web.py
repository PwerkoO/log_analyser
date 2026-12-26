"""Tests de l'interface web locale : securite_web (pur), serveur (vrai serveur sur 127.0.0.1), navigateur, CLI."""

import ast
import contextlib
import http.client
import io
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.parse
from typing import Dict, Optional, Tuple
from unittest import mock

from analyseur_logs import navigateur
from analyseur_logs.cli import CODE_ECRITURE, CODE_INTERNE, CODE_OK, main
from analyseur_logs.securite_web import (
    EN_TETES_SECURITE,
    NOM_COOKIE,
    STATIQUES,
    Gardien,
    chemin_statique,
    en_tetes_reponse,
    lire_cookie,
)
from analyseur_logs.serveur import ServeurLocal, StatiqueManquant, charger_statiques, lire_statique
from analyseur_logs.signaux import ArretSignal

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = os.path.join(RACINE, "src", "analyseur_logs")
CLE = "cle-de-test"
JETON = "jeton-de-test"
SERVIR = ServeurLocal.serve_forever  # l'original, appelé par le faux de TestCommandeInterface


class TestLireCookie(unittest.TestCase):
    def test_cas(self) -> None:
        self.assertEqual(lire_cookie("a=1; %s=xyz; b=2" % NOM_COOKIE), "xyz")
        self.assertEqual(lire_cookie("%s=xyz" % NOM_COOKIE), "xyz")
        self.assertIsNone(lire_cookie(None))
        self.assertIsNone(lire_cookie(""))
        self.assertIsNone(lire_cookie("autre=1"))
        self.assertIsNone(lire_cookie(NOM_COOKIE))  # sans « = »
        self.assertEqual(lire_cookie("x%s=1; %s=bon" % (NOM_COOKIE, NOM_COOKIE)), "bon")  # nom exact


class TestStatiques(unittest.TestCase):
    def test_liste_blanche(self) -> None:
        self.assertEqual(chemin_statique("/statique/app.js"), "app.js")
        for chemin in (
            "/statique/../serveur.py",
            "/statique/",
            "/statique/APP.JS",
            "/statique/app.js/",
            "/statique/sous/app.js",
            "/app.js",
            "/statique/%2e%2e/cli.py",
        ):
            self.assertIsNone(chemin_statique(chemin), chemin)

    def test_chaque_fichier_existe_et_se_lit(self) -> None:
        for nom in STATIQUES:
            self.assertTrue(lire_statique(nom))
        with self.assertRaises(KeyError):
            lire_statique("serveur.py")

    def test_aucun_script_en_ligne_ni_ressource_externe(self) -> None:
        page = lire_statique("index.html").decode("utf-8")
        self.assertNotIn("<script>", page)
        self.assertNotIn("style=", page)
        self.assertNotIn("http", page.replace("http-equiv", ""))
        script = lire_statique("app.js").decode("utf-8")
        for interdit in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(interdit, script)


class TestCoherencePage(unittest.TestCase):
    """Contrôles statiques de la page (aucun moteur JavaScript dans la suite de tests)."""

    def setUp(self) -> None:
        self.page = lire_statique("index.html").decode("utf-8")
        self.script = lire_statique("app.js").decode("utf-8")
        self.scripts = {nom: lire_statique(nom).decode("utf-8") for nom in STATIQUES if nom.endswith(".js")}

    def test_chaque_identifiant_du_script_existe(self) -> None:
        import re

        ids = set(re.findall(r'id="([^"]+)"', self.page))
        for nom, script in self.scripts.items():
            utilises = set(re.findall(r'\$\("([^"]+)"\)', script))
            self.assertTrue(utilises, nom)
            self.assertEqual(utilises - ids, set(), nom)
            self.assertIn('src="/statique/%s"' % nom, self.page)
        self.assertEqual(len(re.findall(r'id="', self.page)), len(ids), "identifiant en double")

    def test_champs_d_erreur_relies_aux_saisies(self) -> None:
        import re

        ids = set(re.findall(r'id="([^"]+)"', self.page))
        champs = set(re.findall(r'data-champ="([^"]+)"', self.page))
        table = dict(
            re.findall(r'"?([a-z_]+)"?: "([a-z-]+)"', self.script.split("CHAMP_VERS_SAISIE = ")[1].split("};")[0])
        )
        self.assertEqual(champs - set(table), set())
        self.assertEqual(set(table.values()) - ids, set())

    def test_grille_garde_les_aides_vides(self) -> None:
        import re

        style = lire_statique("style.css").decode("utf-8")
        # Une aide vide retirée de la grille décalait tout le formulaire d'une colonne (essai du 2026-12-21).
        self.assertRegex(style, r"\.grille \.aide:empty\s*\{[^}]*display:\s*block")
        # Chaque aide de la page Recherche suit une case vide : quatre cellules par champ dans la grille.
        recherche = self.page.split('<div id="onglet-recherche" hidden>')[1].split('<div class="ligne actions">')[0]
        aides = re.findall(r'(.{13})<p class="aide" data-champ=', recherche)
        self.assertGreaterEqual(len(aides), 5)
        self.assertEqual([a for a in aides if a != "<span></span>"], [])

    def test_formulaire_recherche_sans_noms_a_taper(self) -> None:
        # Règles et colonnes se choisissent dans des listes tirées du profil ; la condition JSON est repliée.
        self.assertRegex(self.page, r'<div id="regles" class="choix"')
        self.assertNotIn('id="dans"', self.page)  # « Dans le champ » retiré : la regex porte sur toute l'entrée
        self.assertRegex(self.page, r'<select id="colonnes-ajout">')
        self.assertRegex(
            self.page,
            r'<details id="avance"[^>]*>\s*<summary>Avancé</summary>\s*<div class="grille">\s*'
            r'<label for="condition">',
        )
        self.assertIn("rules: reglesCochees()", self.script)
        self.assertIn("fields: colonnesChoisies()", self.script)
        self.assertIn("p.regles_entree", self.script)

    def test_onglet_regles_branche(self) -> None:
        from analyseur_logs.config import OPERATEURS_FEUILLE

        regles = self.scripts["regles.js"]
        self.assertIn('data-onglet="regles"', self.page)
        self.assertIn(
            'var ONGLETS = ["accueil", "recherche", "anomalies", "preanalyse", "trajectoires", "regles"];', self.script
        )
        self.assertIn("window.Regles.ouvrir(false)", self.script)
        for interdit in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(interdit, regles)
        # Opérateurs, types et modèles viennent du catalogue du serveur : aucun nom de la grammaire en dur.
        for op in OPERATEURS_FEUILLE + ("_raw", "str", "extract", 'fields"'):
            self.assertNotIn('"%s"' % op, regles, op)
        for route in ("/api/regles?profil=", "/api/regles/verifier", "/api/regles/enregistrer", "/api/regles/tester"):
            self.assertIn(route, regles)

    def test_onglet_anomalies_branche(self) -> None:
        ano = self.scripts["anomalies.js"]
        self.assertIn('data-onglet="anomalies"', self.page)
        self.assertIn("ZONES", self.script)
        self.assertIn('anomalies: { barre: "ano-barre"', self.script)
        self.assertIn("window.Anomalies.montrer(travail)", self.script)  # fin du suivi commun (app.js)
        for interdit in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(interdit, ano)
        for route in (
            "/api/anomalies",
            "/api/anomalies/page?",
            "/api/anomalies/date?",
            "/api/anomalies/entree?",
            'quoi: "anomalies"',
        ):  # export : panneau commun d'app.js (POST /api/exporter)
            self.assertIn(route, ano + self.page)
        self.assertIn('"/api/exporter"', self.script)
        self.assertNotIn("Regle", ano)  # types de règle : listes prêtes du serveur (regles_anomalies)

    def test_onglet_preanalyse_branche(self) -> None:
        pa = self.scripts["preanalyse.js"]
        self.assertIn('data-onglet="preanalyse"', self.page)
        self.assertIn('preanalyse: { barre: "pa-barre"', self.script)
        self.assertIn("window.Preanalyse.montrer(travail)", self.script)
        for interdit in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(interdit, pa)
        for route in (
            "/api/preanalyse",
            "/api/preanalyse/entree?",
            'quoi: "preanalyse-csv"',
            'quoi: "preanalyse-html"',
        ):
            self.assertIn(route, pa + self.page)
        self.assertNotIn("forbidden", pa)  # types de contrôle : textes prêts du serveur

    def test_onglet_accueil_branche(self) -> None:
        import re

        ac = self.scripts["accueil.js"]
        self.assertIn('data-onglet="accueil"', self.page)
        self.assertIn('<script src="/statique/accueil.js" defer></script>', self.page)
        self.assertIn('"accueil"', self.script)  # liste des onglets d'app.js
        self.assertIn("window.Accueil.noter(", self.script)  # fin du suivi commun (app.js)
        self.assertIn('"/api/fichiers"', ac)
        for interdit in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(interdit, ac)
        for nom in re.findall(r'data-aller="([a-z]+)"', self.page):  # raccourcis vers des onglets existants
            self.assertIn('id="onglet-%s"' % nom, self.page)

    def test_bandeau_d_avertissements(self) -> None:
        self.assertIn('id="avertissements"', self.page)
        self.assertIn("e.avertissements", self.script)

    def test_route_inconnue_reconnue_par_la_page(self) -> None:
        # Serveur lancé avant une mise à jour : la page traduit son « introuvable » en « relancez l'interface ».
        from analyseur_logs.api import Api
        from analyseur_logs.ordre import Reglages

        with tempfile.TemporaryDirectory() as tmp:
            api = Api({"HOME": tmp}, Reglages(processus=1, dossier=tmp))
            try:
                reponse = api.traiter("POST", "/api/route-a-venir", {}, {})
            finally:
                api.fermer(10)
        self.assertEqual((reponse.code, reponse.donnees["message"]), (404, "introuvable"))
        self.assertIn('donnees.message === "introuvable"', self.script)
        self.assertIn("relancez-la", self.script)

    def test_data_champ_reserve_aux_messages_d_erreur(self) -> None:
        # effacerErreurs vide tout élément [data-champ] : un script qui en pose sur autre chose voit son texte
        # disparaître au lancement (les étiquettes de colonnes, vu à l'essai du 2026-12-22).
        for nom, script in self.scripts.items():
            self.assertNotIn("dataset.champ", script, nom)
            self.assertNotIn('setAttribute("data-champ"', script, nom)

    def test_aucun_symbole_absent_des_polices_courantes(self) -> None:
        for texte in [self.page] + list(self.scripts.values()):  # ⏸ s'affichait en carré vide sous WSL
            self.assertNotIn("\u23f8", texte)

    def test_barre_compacte_et_plein_ecran_branches(self) -> None:
        app, traj = self.scripts["app.js"], self.scripts["trajectoires.js"]
        for identifiant in ("resume-modifier", "resume-lire"):
            self.assertIn('$("%s").addEventListener' % identifiant, app)
        self.assertIn('$("v3-plein-ecran").addEventListener', traj)
        self.assertIn("mode-traj", app)

    def test_cone_choisi_et_cones_simultanes(self) -> None:
        traj, css = self.scripts["trajectoires.js"], lire_statique("style.css").decode("utf-8")
        # Cône choisi : seul affiché (avec ceux du même instant), et la liste resurlignée même si l'indice n'a pas changé.
        self.assertIn("choisi = k;", traj)
        self.assertIn("listeAJour = false;", traj)
        self.assertIn("k === courant && !change && listeAJour", traj)
        # Cônes joués au même instant : rang et nombre calculés au chargement, signalés dans la liste et le panneau.
        self.assertIn("cones[j].simultanes = m - k + 1", traj)
        self.assertIn('"v3-simultane"', traj)
        self.assertIn(".v3-simultane", css)
        # Zone « cône actif » à hauteur fixe : le panneau ne saute pas en lecture rapide.
        self.assertRegex(css, r"\.v3-cone-actif \{[^}]*height: 7\.5em")
        self.assertIn("cones.slice(-2)", traj)

    def test_curseur_de_temps_a_l_echelle_du_script(self) -> None:
        import re

        maximum = re.search(r'id="v3-temps"[^>]*max="(\d+)"', self.page).group(1)
        echelle = re.search(r"ECHELLE_TEMPS = (\d+)", self.scripts["trajectoires.js"]).group(1)
        self.assertEqual(maximum, echelle)

    def test_tampons_dessines_sont_remplis(self) -> None:
        import re

        script = self.scripts["trajectoires.js"]  # un tampon lié puis dessiné sans bufferData ne trace rien
        for tampon in set(re.findall(r"bindBuffer\(gl\.ARRAY_BUFFER, tampons\.(\w+)", script)):
            liaisons = [m.end() for m in re.finditer(r"bindBuffer\(gl\.ARRAY_BUFFER, tampons\.%s\)" % tampon, script)]
            self.assertTrue(any("bufferData(" in script[fin : fin + 600] for fin in liaisons), tampon)

    def test_delimiteurs_equilibres(self) -> None:
        for script in self.scripts.values():
            self.verifier_delimiteurs(script)

    def verifier_delimiteurs(self, script: str) -> None:
        import re

        sans_commentaires = re.sub(r"//[^\n]*", "", script)
        sans_chaines = re.sub(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\^[^/\n]*/', '""', sans_commentaires)
        for ouvrant, fermant in ("()", "[]", "{}"):
            self.assertEqual(sans_chaines.count(ouvrant), sans_chaines.count(fermant), ouvrant + fermant)


class TestGardien(unittest.TestCase):
    def setUp(self) -> None:
        self.g = Gardien(8765, cle=CLE, jeton=JETON)
        self.cookie = "%s=%s" % (NOM_COOKIE, CLE)

    def en_tetes(
        self, host: Optional[str] = "127.0.0.1:8765", origin: Optional[str] = None, cookie: Optional[str] = ""
    ) -> Dict[str, Optional[str]]:
        return {"Host": host, "Origin": origin, "Cookie": self.cookie if cookie == "" else cookie}

    def test_admis(self) -> None:
        self.assertIsNone(self.g.controler("GET", "/", self.en_tetes()))
        self.assertIsNone(self.g.controler("GET", "/", self.en_tetes(host="localhost:8765")))
        self.assertIsNone(self.g.controler("POST", "/api/quitter", self.en_tetes(origin="http://127.0.0.1:8765")))

    def test_hote_refuse(self) -> None:  # rebinding DNS : un autre nom pointé sur 127.0.0.1
        for host in ("evil.example:8765", "127.0.0.1:8766", "127.0.0.1", None, ""):
            refus = self.g.controler("GET", "/", self.en_tetes(host=host))
            self.assertIsNotNone(refus, host)
            self.assertEqual(refus.code, 421)

    def test_origine(self) -> None:
        self.assertEqual(self.g.controler("GET", "/", self.en_tetes(origin="http://evil.example")).code, 403)
        self.assertEqual(self.g.controler("POST", "/api/quitter", self.en_tetes()).code, 403)  # POST sans Origin
        self.assertEqual(self.g.controler("POST", "/api/quitter", self.en_tetes(origin="null")).code, 403)
        self.assertEqual(
            self.g.controler("POST", "/api/quitter", self.en_tetes(origin="http://127.0.0.1:8766")).code, 403
        )

    def test_cle(self) -> None:
        for cookie in (None, "%s=mauvaise" % NOM_COOKIE, "%s=" % NOM_COOKIE, "autre=%s" % CLE):
            self.assertEqual(self.g.controler("GET", "/api/etat", self.en_tetes(cookie=cookie)).code, 403, cookie)

    def test_ouverture_sans_cookie_mais_pas_en_post(self) -> None:
        self.assertIsNone(self.g.controler("GET", "/ouvrir", self.en_tetes(cookie=None)))
        self.assertEqual(self.g.controler("GET", "/ouvrir", self.en_tetes(host="evil:8765", cookie=None)).code, 421)
        self.assertEqual(
            self.g.controler("POST", "/ouvrir", self.en_tetes(origin="http://127.0.0.1:8765", cookie=None)).code, 403
        )

    def test_jeton_a_usage_unique(self) -> None:
        self.assertIn("jeton=" + JETON, self.g.url_ouverture)
        self.assertFalse(self.g.echanger_jeton("faux"))
        self.assertFalse(self.g.echanger_jeton(""))
        self.assertFalse(self.g.echanger_jeton(None))
        self.assertFalse(self.g.jeton_utilise)  # un essai faux ne consomme pas le jeton
        self.assertTrue(self.g.echanger_jeton(JETON))
        self.assertTrue(self.g.jeton_utilise)
        self.assertFalse(self.g.echanger_jeton(JETON))
        self.assertEqual(self.g.url_ouverture, "")

    def test_cookie_emis(self) -> None:
        en_tete = self.g.en_tete_cookie()
        self.assertTrue(en_tete.startswith("%s=%s;" % (NOM_COOKIE, CLE)))
        for attribut in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(attribut, en_tete)
        self.assertNotIn("Expires", en_tete)  # cookie de session

    def test_cles_aleatoires_distinctes(self) -> None:
        a, b = Gardien(1), Gardien(1)
        self.assertNotEqual(a.cle, b.cle)
        self.assertNotEqual(a.url_ouverture, b.url_ouverture)
        self.assertGreaterEqual(len(a.cle), 40)

    def test_port_invalide(self) -> None:
        for port in (0, -1, 65536):
            with self.assertRaises(ValueError):
                Gardien(port)

    def test_en_tetes_reponse(self) -> None:
        en_tetes = dict(en_tetes_reponse("text/plain", 3, [("Location", "/")]))
        self.assertEqual(en_tetes["Content-Length"], "3")
        self.assertEqual(en_tetes["Location"], "/")
        for nom, _ in EN_TETES_SECURITE:
            self.assertIn(nom, en_tetes)
        self.assertIn("script-src 'self'", en_tetes["Content-Security-Policy"])
        self.assertNotIn("unsafe", en_tetes["Content-Security-Policy"])


class TestServeur(unittest.TestCase):
    """Un vrai serveur sur 127.0.0.1 (port libre), interrogé par http.client."""

    def setUp(self) -> None:
        self.serveur = ServeurLocal(0)
        self.port = self.serveur.port
        self.fil = threading.Thread(target=self.serveur.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.fil.start()

    def tearDown(self) -> None:
        if not self.serveur.arret_demande.is_set():
            self.serveur.shutdown()
        self.fil.join(5)
        self.serveur.server_close()

    def requete(
        self, methode: str, chemin: str, en_tetes: Optional[Dict[str, str]] = None, corps: Optional[bytes] = None
    ) -> Tuple[http.client.HTTPResponse, bytes]:
        connexion = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connexion.request(methode, chemin, body=corps, headers=en_tetes or {})
            reponse = connexion.getresponse()
            return reponse, reponse.read()
        finally:
            connexion.close()

    def ouvrir(self) -> str:
        """Échange le jeton et rend l'en-tête Cookie à renvoyer."""
        url = urllib.parse.urlsplit(self.serveur.gardien.url_ouverture)
        reponse, corps = self.requete("GET", url.path + "?" + url.query)
        self.assertEqual(reponse.status, 200)
        self.assertIn(b'content="0;url=/"', corps)  # la page renvoie vers / depuis le serveur lui-même
        return reponse.getheader("Set-Cookie").split(";")[0]

    def test_statiques_lus_au_demarrage_seulement(self) -> None:
        # Page et serveur de la même version : un fichier changé (ou disparu) après le lancement n'est pas servi.
        cookie = self.ouvrir()
        attendu = lire_statique("app.js")
        with mock.patch("analyseur_logs.serveur.pkgutil.get_data", side_effect=AssertionError("relu sur disque")):
            reponse, corps = self.requete("GET", "/statique/app.js", {"Cookie": cookie})
            self.assertEqual((reponse.status, corps), (200, attendu))
            reponse, corps = self.requete("HEAD", "/statique/app.js", {"Cookie": cookie})
            self.assertEqual((reponse.status, corps), (200, b""))
            self.assertEqual(reponse.getheader("Content-Length"), str(len(attendu)))

    def test_ecoute_seulement_sur_127_0_0_1(self) -> None:
        self.assertEqual(self.serveur.server_address[0], "127.0.0.1")
        self.assertEqual(self.serveur.gardien.port, self.port)

    def test_parcours_complet(self) -> None:
        reponse, _ = self.requete("GET", "/")
        self.assertEqual(reponse.status, 403)
        cookie = self.ouvrir()
        reponse, corps = self.requete("GET", "/", {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)
        self.assertIn(b"<title>Sentinelle</title>", corps)
        self.assertIn("default-src 'none'", reponse.getheader("Content-Security-Policy"))
        self.assertEqual(reponse.getheader("X-Content-Type-Options"), "nosniff")
        reponse, corps = self.requete("GET", "/statique/app.js", {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)
        self.assertTrue(reponse.getheader("Content-Type").startswith("text/javascript"))
        reponse, corps = self.requete("GET", "/api/etat", {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)
        self.assertIn("version", json.loads(corps.decode("utf-8")))

    def test_jeton_rejoue(self) -> None:
        url = urllib.parse.urlsplit(self.serveur.gardien.url_ouverture)
        cookie = self.ouvrir()
        reponse, _ = self.requete("GET", url.path + "?" + url.query)
        self.assertEqual(reponse.status, 403)  # sans cookie, le jeton déjà utilisé ne sert plus
        reponse, _ = self.requete("GET", url.path + "?" + url.query, {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)  # page rechargée dans Chrome : déjà ouverte
        self.assertIsNone(reponse.getheader("Set-Cookie"))

    def test_head_ne_consomme_pas_le_jeton(self) -> None:
        url = urllib.parse.urlsplit(self.serveur.gardien.url_ouverture)
        reponse, _ = self.requete("HEAD", url.path + "?" + url.query)
        self.assertEqual(reponse.status, 403)
        self.assertFalse(self.serveur.gardien.jeton_utilise)

    def test_jeton_absent_du_journal(self) -> None:
        url = urllib.parse.urlsplit(self.serveur.gardien.url_ouverture)
        jeton = urllib.parse.parse_qs(url.query)["jeton"][0]
        with self.assertLogs("analyseur_logs", level="DEBUG") as journal:
            self.ouvrir()
            self.requete("GET", url.path + "?" + url.query)  # rejoué : refusé, journalisé
        self.assertTrue(journal.output)
        self.assertFalse([ligne for ligne in journal.output if jeton in ligne])

    def test_post_route_inconnue(self) -> None:
        cookie = self.ouvrir()
        reponse, _ = self.requete(
            "POST", "/api/inconnue", {"Cookie": cookie, "Origin": "http://127.0.0.1:%d" % self.port}, b"{}"
        )
        self.assertEqual(reponse.status, 404)

    def test_corps_decoupe_refuse(self) -> None:
        cookie = self.ouvrir()
        reponse, _ = self.requete(
            "POST",
            "/api/quitter",
            {"Cookie": cookie, "Origin": "http://127.0.0.1:%d" % self.port, "Transfer-Encoding": "chunked"},
            b"2\r\n{}\r\n0\r\n\r\n",
        )
        self.assertEqual(reponse.status, 411)
        self.assertFalse(self.serveur.arret_demande.is_set())

    def test_refus_ferme_la_connexion(self) -> None:
        """Après un refus, le corps non lu d'un POST n'est pas lu comme une seconde requête."""
        connexion = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connexion.request("POST", "/api/quitter", body=b"GET / HTTP/1.1\r\n\r\n")
            reponse = connexion.getresponse()
            reponse.read()
            self.assertEqual(reponse.status, 403)
            self.assertEqual(reponse.getheader("Connection"), "close")
        finally:
            connexion.close()

    def test_delai_de_connexion(self) -> None:
        from analyseur_logs.serveur import Gestionnaire

        self.assertGreater(Gestionnaire.timeout, 0)

    def test_refus(self) -> None:
        cookie = self.ouvrir()
        reponse, _ = self.requete("GET", "/", {"Cookie": cookie, "Host": "evil.example:%d" % self.port})
        self.assertEqual(reponse.status, 421)
        for chemin in ("/statique/../serveur.py", "/statique/x.js", "/serveur.py", "/api/inconnue"):
            reponse, _ = self.requete("GET", chemin, {"Cookie": cookie})
            self.assertEqual(reponse.status, 404, chemin)
        reponse, _ = self.requete("POST", "/api/quitter", {"Cookie": cookie}, b"{}")
        self.assertEqual(reponse.status, 403)
        self.assertFalse(self.serveur.arret_demande.is_set())

    def test_head_sans_corps(self) -> None:
        cookie = self.ouvrir()
        reponse, corps = self.requete("HEAD", "/", {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)
        self.assertEqual(corps, b"")

    def test_corps_trop_grand(self) -> None:
        cookie = self.ouvrir()
        origine = "http://127.0.0.1:%d" % self.port
        with mock.patch("analyseur_logs.serveur.TAILLE_MAX_CORPS", 10):
            reponse, corps = self.requete("POST", "/api/quitter", {"Cookie": cookie, "Origin": origine}, b"x" * 11)
        self.assertEqual(reponse.status, 413)
        self.assertIn("trop grand", json.loads(corps)["message"])  # `message` : la clé que la page affiche
        reponse, corps = self.requete(
            "POST", "/api/quitter", {"Cookie": cookie, "Origin": origine, "Content-Length": "abc"}
        )
        self.assertEqual(reponse.status, 400)
        self.assertIn("invalide", json.loads(corps)["message"])
        self.assertFalse(self.serveur.arret_demande.is_set())

    def test_erreur_interne_rend_500_et_le_serveur_continue(self) -> None:
        cookie = self.ouvrir()
        with mock.patch("analyseur_logs.api.lister_profils", side_effect=RuntimeError("panne")):
            with self.assertLogs("analyseur_logs", level="ERROR"):
                reponse, corps = self.requete("GET", "/api/profils", {"Cookie": cookie})
        self.assertEqual(reponse.status, 500)
        self.assertNotIn(b"panne", corps)
        reponse, _ = self.requete("GET", "/api/profils", {"Cookie": cookie})
        self.assertEqual(reponse.status, 200)

    def test_quitter(self) -> None:
        cookie = self.ouvrir()
        reponse, corps = self.requete(
            "POST", "/api/quitter", {"Cookie": cookie, "Origin": "http://127.0.0.1:%d" % self.port}, b"{}"
        )
        self.assertEqual(reponse.status, 200)
        self.assertEqual(json.loads(corps.decode("utf-8")), {"arret": True})
        self.fil.join(5)
        self.assertFalse(self.fil.is_alive())

    def test_gardien_d_un_autre_port_refuse(self) -> None:
        with self.assertRaises(ValueError):
            ServeurLocal(0, Gardien(1))


class TestNavigateur(unittest.TestCase):
    def test_trouver_chrome(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            self.assertIsNone(navigateur.trouver_chrome(chemin_recherche=dossier))
            chrome = os.path.join(dossier, "chromium")
            with open(chrome, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(chrome, stat.S_IRWXU)
            self.assertEqual(navigateur.trouver_chrome(chemin_recherche=dossier), chrome)
            self.assertIsNone(navigateur.trouver_chrome("google-chrome", chemin_recherche=dossier))
            self.assertEqual(navigateur.trouver_chrome(chrome, chemin_recherche=dossier), chrome)

    def test_chromium_en_snap(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            script = os.path.join(dossier, "chromium-browser")
            with open(script, "w") as f:
                f.write('#!/bin/sh\n# wrapper Ubuntu\nexec /snap/bin/chromium "$@"\n')
            normal = os.path.join(dossier, "google-chrome")
            with open(normal, "wb") as f:
                f.write(b"\x7fELF binaire")
            self.assertEqual(navigateur.nom_snap(script), "chromium")
            self.assertEqual(navigateur.nom_snap("/snap/bin/chromium"), "chromium")
            self.assertIsNone(navigateur.nom_snap(normal))
            self.assertIsNone(navigateur.nom_snap(os.path.join(dossier, "absent")))
            self.assertEqual(navigateur.dossier_snap(script, {"HOME": "/h"}), "/h/snap/chromium/common/analyseur-logs")
            self.assertEqual(
                navigateur.dossier_profil({"HOME": "/h"}, script), "/h/snap/chromium/common/analyseur-logs/chrome"
            )
            self.assertEqual(navigateur.dossier_profil({"HOME": "/h"}, normal), "/h/.cache/analyseur-logs/chrome")
            self.assertIsNone(navigateur.dossier_snap(None, {"HOME": "/h"}))

    def test_dossier_profil(self) -> None:
        self.assertEqual(navigateur.dossier_profil({"XDG_CACHE_HOME": "/c", "HOME": "/h"}), "/c/analyseur-logs/chrome")
        self.assertEqual(navigateur.dossier_profil({"HOME": "/h"}), "/h/.cache/analyseur-logs/chrome")

    def test_commande(self) -> None:
        commande = navigateur.commande_chrome("/bin/chrome", "http://127.0.0.1:1/ouvrir?jeton=x", "/p")
        self.assertEqual(commande[0], "/bin/chrome")
        self.assertIn("--user-data-dir=/p", commande)
        self.assertEqual(commande[-1], "--app=http://127.0.0.1:1/ouvrir?jeton=x")

    def test_page_ouverture_privee(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            url = 'http://127.0.0.1:1/ouvrir?jeton=abc&x="<'
            chemin = navigateur.ecrire_page_ouverture(dossier, url)
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
            with open(chemin, encoding="utf-8") as f:
                page = f.read()
            self.assertIn("url=http://127.0.0.1:1/ouvrir?jeton=abc&amp;x=&quot;&lt;", page)
            self.assertTrue(navigateur.url_fichier(chemin).startswith("file:///"))
            with self.assertRaises(FileExistsError):  # jamais réécrite par-dessus un fichier posé par un autre
                navigateur.ecrire_page_ouverture(dossier, url)

    def test_preparer_profil(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            profil = os.path.join(dossier, "a", "chrome")
            navigateur.preparer_profil(profil)
            self.assertEqual(stat.S_IMODE(os.stat(profil).st_mode) & 0o077, 0)
            os.chmod(profil, 0o755)
            with self.assertRaises(navigateur.ErreurProfil):
                navigateur.preparer_profil(profil)

    def test_jeton_jamais_dans_les_arguments(self) -> None:
        with (
            tempfile.TemporaryDirectory() as dossier,
            mock.patch("analyseur_logs.navigateur.subprocess.Popen") as popen,
        ):
            page = navigateur.ecrire_page_ouverture(dossier, "http://127.0.0.1:1/ouvrir?jeton=SECRET")
            navigateur.lancer_chrome("/bin/chrome", page, {"HOME": dossier})
        arguments = popen.call_args[0][0]
        self.assertFalse([a for a in arguments if "SECRET" in a])
        self.assertEqual(arguments[-1], "--app=file://" + page)

    def test_fermer_chrome(self) -> None:
        navigateur.fermer_chrome(None)
        fini = mock.Mock(**{"poll.return_value": 0})
        navigateur.fermer_chrome(fini)
        fini.terminate.assert_not_called()
        vivant = mock.Mock(**{"poll.return_value": None})
        navigateur.fermer_chrome(vivant)
        vivant.terminate.assert_called_once_with()

    def test_ouvrir_sans_affichage_ni_chrome(self) -> None:
        o = navigateur.ouvrir("http://127.0.0.1:1/ouvrir?jeton=x", None, {})
        self.assertEqual((o.processus, o.session), (None, None))
        self.assertIn("DISPLAY", o.raison)
        o = navigateur.ouvrir("http://127.0.0.1:1/ouvrir?jeton=x", "/nulle/part/chrome", {"DISPLAY": ":0"})
        self.assertEqual(o.raison, "Chrome introuvable (/nulle/part/chrome)")
        self.assertIsNone(o.session)

    def _faux_chrome(self, dossier: str) -> str:
        chrome = os.path.join(dossier, "chrome")
        with open(chrome, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(chrome, stat.S_IRWXU)
        return chrome

    def test_ouvrir_lance_chrome_sur_une_page_locale(self) -> None:
        with (
            tempfile.TemporaryDirectory() as dossier,
            mock.patch("analyseur_logs.navigateur.subprocess.Popen") as popen,
            mock.patch("analyseur_logs.navigateur.tempfile.mkdtemp", return_value=os.path.join(dossier, "s")),
        ):
            os.mkdir(os.path.join(dossier, "s"), 0o700)
            o = navigateur.ouvrir(
                "http://127.0.0.1:1/ouvrir?jeton=SECRET", self._faux_chrome(dossier), {"DISPLAY": ":0", "HOME": dossier}
            )
            self.assertIsNone(o.raison)
            self.assertIs(o.processus, popen.return_value)
            self.assertEqual(o.session, os.path.join(dossier, "s"))
            self.assertTrue(os.path.isfile(os.path.join(o.session, navigateur.NOM_PAGE_OUVERTURE)))

    def test_ouvrir_echec_rend_la_session_a_nettoyer(self) -> None:
        with (
            tempfile.TemporaryDirectory() as dossier,
            mock.patch(
                "analyseur_logs.navigateur.subprocess.Popen", side_effect=PermissionError(13, "Permission non accordée")
            ),
            mock.patch("analyseur_logs.navigateur.tempfile.mkdtemp", return_value=os.path.join(dossier, "s")),
        ):
            os.mkdir(os.path.join(dossier, "s"), 0o700)
            o = navigateur.ouvrir(
                "http://127.0.0.1:1/ouvrir?jeton=x", self._faux_chrome(dossier), {"DISPLAY": ":0", "HOME": dossier}
            )
            self.assertEqual(o.raison, "Chrome n'a pas pu être lancé (Permission non accordée)")
            self.assertIsNone(o.processus)
            self.assertEqual(o.session, os.path.join(dossier, "s"))  # créée : la CLI la supprime à l'arrêt

    def test_affichage(self) -> None:
        self.assertIsNone(navigateur.raison_sans_affichage({"DISPLAY": "localhost:10.0"}))
        self.assertIsNone(navigateur.raison_sans_affichage({"WAYLAND_DISPLAY": "wayland-0"}))
        self.assertIn("DISPLAY", navigateur.raison_sans_affichage({}))


class TestImportsReseau(unittest.TestCase):
    """Règle du projet : aucune connexion sortante ; seul serveur.py importe http.server et socketserver."""

    RESERVES_AU_SERVEUR = {"http.server", "socketserver"}
    INTERDITS = {
        "socket",
        "http.client",
        "urllib.request",
        "ssl",
        "ftplib",
        "smtplib",
        "webbrowser",
        "tkinter",
        "xmlrpc",
        "asyncio",
    }

    def modules_importes(self, chemin: str) -> set:
        with open(chemin, encoding="utf-8") as f:
            arbre = ast.parse(f.read(), filename=chemin)
        noms = set()
        for noeud in ast.walk(arbre):
            if isinstance(noeud, ast.Import):
                noms.update(a.name for a in noeud.names)
            elif isinstance(noeud, ast.ImportFrom) and noeud.level == 0 and noeud.module:
                noms.add(noeud.module)
                noms.update("%s.%s" % (noeud.module, a.name) for a in noeud.names)
        return noms

    def test_imports(self) -> None:
        fichiers = sorted(f for f in os.listdir(SOURCES) if f.endswith(".py"))
        self.assertIn("serveur.py", fichiers)
        for fichier in fichiers:
            noms = self.modules_importes(os.path.join(SOURCES, fichier))
            racines = {n.split(".")[0] for n in noms}
            interdits = {n for n in noms | racines if n in self.INTERDITS}
            self.assertEqual(interdits, set(), fichier)
            if fichier != "serveur.py":
                self.assertEqual({n for n in noms if n in self.RESERVES_AU_SERVEUR or n == "http"}, set(), fichier)

    def test_adresse_d_ecoute_unique(self) -> None:
        with open(os.path.join(SOURCES, "serveur.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn('ADRESSE = "127.0.0.1"', source)
        self.assertNotIn('"0.0.0.0"', source)
        self.assertNotIn("'0.0.0.0'", source)
        self.assertNotIn('("", ', source)  # adresse vide = toutes les interfaces


class TestChargerStatiques(unittest.TestCase):
    def test_tous_les_fichiers_de_la_liste_blanche(self) -> None:
        statiques = charger_statiques()
        self.assertEqual(set(statiques), set(STATIQUES))
        self.assertEqual(statiques["index.html"], lire_statique("index.html"))

    def test_statiques_donnes_servis(self) -> None:
        faux = {nom: b"/* essai */" for nom in STATIQUES}
        serveur = ServeurLocal(0, statiques=faux)
        try:
            self.assertEqual(serveur.statiques["app.js"], b"/* essai */")
        finally:
            serveur.server_close()

    def test_fichier_manquant_ne_prend_aucun_port(self) -> None:
        with (
            mock.patch("analyseur_logs.serveur.pkgutil.get_data", return_value=None),
            mock.patch("http.server.HTTPServer.__init__", side_effect=AssertionError("port ouvert")),
        ):
            with self.assertRaises(StatiqueManquant) as e:
                ServeurLocal(0)
        self.assertIn("installation incomplète", str(e.exception))


class TestCommandeInterface(unittest.TestCase):
    def lancer(self, argv: list, env: Dict[str, str]) -> Tuple[int, str, str]:
        sortie, erreur = io.StringIO(), io.StringIO()
        demarre = threading.Event()
        vu = {}

        def servir(serveur: ServeurLocal, poll_interval: float = 0.5) -> None:
            vu["url"] = serveur.gardien.url_ouverture
            vu["reglages"] = serveur.api.reglages
            serveur.demander_arret()  # arrêt immédiat, comme le bouton « Quitter »
            demarre.set()
            SERVIR(serveur, poll_interval=0.05)

        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(ServeurLocal, "serve_forever", autospec=True, side_effect=servir),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            code = main(argv)
        self.assertTrue(demarre.is_set())
        self.vu = vu
        return code, sortie.getvalue(), erreur.getvalue()

    def test_sans_navigateur_affiche_l_url(self) -> None:
        env = {"PATH": "", "SENTINELLE_PROFILS": os.path.join(RACINE, "profiles")}
        code, sortie, erreur = self.lancer(
            ["interface", "--no-browser", "--port", "0"], env
        )  # port libre : l'habituel peut être pris par une interface ouverte
        self.assertEqual(code, CODE_OK)
        self.assertEqual(sortie.strip(), self.vu["url"])
        self.assertIn("/ouvrir?jeton=", sortie)
        self.assertIn("interface arrêtée", erreur)
        self.assertNotIn("attention", erreur)

    def test_reglages_de_ressources_transmis_aux_analyses(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            code, _, _ = self.lancer(
                [
                    "interface",
                    "--no-browser",
                    "--port",
                    "0",
                    "--processes",
                    "1",
                    "--memory",
                    "64M",
                    "--tmp-dir",
                    dossier,
                ],
                {"PATH": ""},
            )
        self.assertEqual(code, CODE_OK)
        r = self.vu["reglages"]
        self.assertEqual((r.processus, r.memoire, r.dossier), (1, 64 << 20, dossier))

    def test_dossier_temporaire_introuvable_refuse_au_lancement(self) -> None:
        sortie, erreur = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, {"PATH": ""}, clear=True),
            mock.patch.object(ServeurLocal, "__init__", side_effect=AssertionError("aucun port pris")),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            code = main(["interface", "--no-browser", "--tmp-dir", "/nulle/part"])
        self.assertEqual(code, CODE_ECRITURE)
        self.assertIn("--tmp-dir : dossier temporaire introuvable : /nulle/part", erreur.getvalue())

    def test_avertit_sans_dossier_de_profils(self) -> None:
        code, _, erreur = self.lancer(["interface", "--no-browser", "--port", "0"], {"PATH": ""})
        self.assertEqual(code, CODE_OK)  # un avertissement n'empêche jamais de démarrer
        self.assertIn("attention : SENTINELLE_PROFILS n'est pas définie", erreur)

    def test_installation_incomplete(self) -> None:
        sortie, erreur = io.StringIO(), io.StringIO()
        with (
            mock.patch("analyseur_logs.serveur.pkgutil.get_data", return_value=None),
            mock.patch.dict(os.environ, {"PATH": ""}, clear=True),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            code = main(["interface", "--no-browser", "--port", "0"])
        self.assertEqual(code, CODE_INTERNE)
        self.assertIn("installation incomplète : statique/", erreur.getvalue())
        self.assertNotIn("Traceback", erreur.getvalue())
        self.assertNotIn("port", erreur.getvalue())

    def test_sans_affichage(self) -> None:
        code, sortie, erreur = self.lancer(["interface"], {"PATH": ""})
        self.assertEqual(code, CODE_OK)
        self.assertIn("DISPLAY", erreur)
        self.assertIn("/ouvrir?jeton=", sortie)

    def test_sans_chrome(self) -> None:
        code, sortie, erreur = self.lancer(["interface"], {"PATH": "", "DISPLAY": ":0"})
        self.assertIn("Chrome introuvable", erreur)
        self.assertIn("/ouvrir?jeton=", sortie)

    def test_chrome_lance(self) -> None:
        pages = []

        def lancer(chrome: str, page: str, env: object) -> mock.Mock:
            with open(page, encoding="utf-8") as f:
                pages.append((page, f.read()))
            return processus

        processus = mock.Mock(**{"poll.return_value": None})
        with (
            mock.patch("analyseur_logs.navigateur.trouver_chrome", return_value="/bin/chrome"),
            mock.patch("analyseur_logs.navigateur.lancer_chrome", side_effect=lancer),
        ):
            code, sortie, erreur = self.lancer(["interface"], {"PATH": "", "DISPLAY": ":0"})
        self.assertEqual(code, CODE_OK)
        self.assertEqual(sortie, "")  # l'URL à clé ne s'affiche pas quand Chrome l'a reçue
        page, contenu = pages[0]
        self.assertIn(self.vu["url"], contenu)
        self.assertFalse(os.path.exists(page))  # dossier de session supprimé à l'arrêt
        processus.terminate.assert_called_once_with()  # la fenêtre ne survit pas au serveur

    def test_chrome_ne_demarre_pas(self) -> None:
        with (
            mock.patch("analyseur_logs.navigateur.trouver_chrome", return_value="/bin/chrome"),
            mock.patch("analyseur_logs.navigateur.lancer_chrome", side_effect=OSError(13, "Permission denied")),
        ):
            code, sortie, erreur = self.lancer(["interface"], {"PATH": "", "DISPLAY": ":0"})
        self.assertIn("n'a pas pu être lancé", erreur)
        self.assertIn("/ouvrir?jeton=", sortie)

    def test_ctrl_c(self) -> None:
        erreur = io.StringIO()
        with (
            mock.patch.object(ServeurLocal, "serve_forever", side_effect=KeyboardInterrupt),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(erreur),
        ):
            code = main(["interface", "--no-browser"])
        self.assertEqual(code, 130)
        self.assertIn("interface arrêtée", erreur.getvalue())

    def test_signal_d_arret(self) -> None:
        import signal

        erreur = io.StringIO()
        with (
            mock.patch.object(ServeurLocal, "serve_forever", side_effect=ArretSignal(signal.SIGHUP)),
            mock.patch.object(
                ServeurLocal, "server_close", autospec=True, side_effect=ServeurLocal.server_close
            ) as fermer,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(erreur),
        ):
            code = main(["interface", "--no-browser", "--port", "0"])
        self.assertEqual(code, 128 + signal.SIGHUP)
        self.assertIn("interface arrêtée (SIGHUP)", erreur.getvalue())
        self.assertNotIn("fichiers temporaires", erreur.getvalue())
        fermer.assert_called_once()

    def test_port_habituel_puis_port_libre(self) -> None:
        from analyseur_logs.cli import PORT_INTERFACE

        ports = []

        def servir(serveur: ServeurLocal, poll_interval: float = 0.5) -> None:
            ports.append(serveur.port)
            serveur.demander_arret()
            SERVIR(serveur, poll_interval=0.05)

        def lancer() -> str:
            erreur = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"PATH": ""}, clear=True),
                mock.patch.object(ServeurLocal, "serve_forever", autospec=True, side_effect=servir),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(erreur),
            ):
                self.assertEqual(main(["interface", "--no-browser"]), CODE_OK)
            return erreur.getvalue()

        try:
            occupant = ServeurLocal(PORT_INTERFACE)
        except OSError:
            self.skipTest("port %d déjà pris sur cette machine" % PORT_INTERFACE)
        try:
            message = lancer()  # port habituel pris : un port libre, signalé
        finally:
            occupant.server_close()
        self.assertNotEqual(ports[-1], PORT_INTERFACE)
        self.assertIn("port %d déjà pris" % PORT_INTERFACE, message)
        lancer()  # port libéré : le port habituel
        self.assertEqual(ports[-1], PORT_INTERFACE)

    def test_port_occupe(self) -> None:
        occupant = ServeurLocal(0)
        try:
            erreur = io.StringIO()
            with contextlib.redirect_stderr(erreur):
                code = main(["interface", "--no-browser", "--port", str(occupant.port)])
            self.assertEqual(code, CODE_ECRITURE)
            self.assertIn("port déjà pris", erreur.getvalue())
        finally:
            occupant.server_close()

    def test_port_invalide(self) -> None:
        for port in ("abc", "70000", "-1"):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as fin:
                    main(["interface", "--port", port])
            self.assertEqual(fin.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

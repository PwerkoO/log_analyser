"""Tests de scripts/cdp.py et scripts/essai_navigateur.py, sans Chrome (un faux navigateur répond sur des tubes)."""
import json
import os
import sys
import threading
import unittest
from typing import Any, Callable, Dict, List
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "scripts"))

import cdp  # noqa: E402
import essai_navigateur  # noqa: E402

PAGE = os.path.join(RACINE, "src", "analyseur_logs", "statique", "index.html")
CAPTURES = os.path.join(RACINE, "docs", "captures")


class TestMessages(unittest.TestCase):
    def test_aller_retour(self) -> None:
        message = {"id": 1, "method": "Runtime.evaluate", "params": {"expression": "« é »"}}
        octets = cdp.encoder_message(message)
        self.assertTrue(octets.endswith(b"\0"))
        self.assertEqual(cdp.decouper_messages(octets), ([message], b""))

    def test_message_coupe_et_plusieurs(self) -> None:
        a, b = cdp.encoder_message({"id": 1}), cdp.encoder_message({"id": 2})
        tout = a + b
        messages, reste = cdp.decouper_messages(tout[:len(a) + 3])
        self.assertEqual((messages, reste), ([{"id": 1}], b[:3]))
        messages, reste = cdp.decouper_messages(reste + tout[len(a) + 3:])
        self.assertEqual((messages, reste), ([{"id": 2}], b""))
        self.assertEqual(cdp.decouper_messages(b""), ([], b""))


class FauxChrome:
    """Lit les commandes sur un tube et y répond par `repondre(message) -> [messages]` sur l'autre."""

    def __init__(self, repondre: Callable[[Dict[str, Any]], List[Dict[str, Any]]]) -> None:
        self.commandes_l, self.commandes_e = os.pipe()
        self.reponses_l, self.reponses_e = os.pipe()
        self.repondre = repondre
        self.recus = []  # type: List[Dict[str, Any]]
        self.fil = threading.Thread(target=self._boucle, daemon=True)
        self.fil.start()

    def _boucle(self) -> None:
        tampon = b""
        while True:
            morceau = os.read(self.commandes_l, 65536)
            if not morceau:
                break
            messages, tampon = cdp.decouper_messages(tampon + morceau)
            for m in messages:
                self.recus.append(m)
                for r in self.repondre(m):
                    os.write(self.reponses_e, cdp.encoder_message(r))
        os.close(self.reponses_e)

    def client(self, delai: float = 2.0) -> cdp.ClientCdp:
        return cdp.ClientCdp(self.commandes_e, self.reponses_l, delai)

    def fermer(self) -> None:
        os.close(self.commandes_e)
        self.fil.join(2)
        for fd in (self.commandes_l, self.reponses_l):
            try:
                os.close(fd)
            except OSError:
                pass


def navigateur_simple(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    methode = m["method"]
    if methode == "Target.createTarget":
        return [{"id": m["id"], "result": {"targetId": "T1"}}]
    if methode == "Target.attachToTarget":
        return [{"id": m["id"], "result": {"sessionId": "S1"}}]
    if methode == "Runtime.evaluate":
        expression = m["params"]["expression"]
        if expression == "boum()":
            return [{"id": m["id"], "result": {"result": {}, "exceptionDetails": {
                "text": "Uncaught", "exception": {"description": "ReferenceError: boum is not defined"}}}}]
        evenement = {"method": "Runtime.exceptionThrown", "sessionId": "S1",
                     "params": {"exceptionDetails": {"exception": {"description": "TypeError: x"}}}}
        return [evenement, {"id": m["id"], "result": {"result": {"value": 42 if expression == "6*7" else False}}}]
    if methode == "Inconnue":
        return [{"id": m["id"], "error": {"code": -32601, "message": "'Inconnue' wasn't found"}}]
    if methode == "Muet":
        return []
    return [{"id": m["id"], "result": {}}]


class TestClient(unittest.TestCase):
    def setUp(self) -> None:
        self.chrome = FauxChrome(navigateur_simple)
        self.client = self.chrome.client()

    def tearDown(self) -> None:
        self.chrome.fermer()

    def test_page_attachee_puis_session_dans_chaque_commande(self) -> None:
        self.client.ouvrir_page(800, 600)
        self.assertEqual(self.client.session, "S1")
        self.assertEqual(self.client.evaluer("6*7"), 42)
        sans_session = [m["method"] for m in self.chrome.recus if "sessionId" not in m]
        self.assertEqual(sans_session, ["Target.createTarget", "Target.attachToTarget"])
        self.assertEqual(self.client.exceptions, ["TypeError: x"])   # événement reçu avant la réponse

    def test_erreurs(self) -> None:
        with self.assertRaises(cdp.ErreurCdp) as e:
            self.client.appel("Inconnue")
        self.assertIn("wasn't found", str(e.exception))
        with self.assertRaises(cdp.ErreurCdp) as e:
            self.client.evaluer("boum()")
        self.assertIn("ReferenceError", str(e.exception))
        with self.assertRaises(cdp.ErreurCdp) as e:
            self.client.appel("Muet", delai=0.2)
        self.assertIn("délai", str(e.exception))

    def test_attendre_sonde_puis_abandonne(self) -> None:
        self.assertEqual(self.client.attendre("6*7", 1), 42)
        with self.assertRaises(cdp.ErreurCdp) as e:
            self.client.attendre("faux", 0.3, pas=0.05)
        self.assertIn("délai dépassé", str(e.exception))


class TestChromeArrete(unittest.TestCase):
    def test_tube_ferme(self) -> None:
        chrome = FauxChrome(lambda m: [])
        client = chrome.client()
        os.close(chrome.commandes_e)   # le faux Chrome s'arrête et ferme son tube de réponses
        chrome.fil.join(2)
        client.ecriture = os.open(os.devnull, os.O_WRONLY)
        try:
            with self.assertRaises(cdp.ErreurCdp) as e:
                client.appel("Browser.getVersion", session=False)
            self.assertIn("fermé", str(e.exception))
        finally:
            os.close(client.ecriture)
            os.close(chrome.commandes_l)
            os.close(chrome.reponses_l)


class TestEssai(unittest.TestCase):
    def test_ids_des_scenarios_presents_dans_la_page(self) -> None:
        with open(PAGE, encoding="utf-8") as f:
            page = f.read()
        for scenario, ids in essai_navigateur.IDS_UTILISES.items():
            for ident in ids:
                self.assertIn('id="%s"' % ident, page, "%s : %s" % (scenario, ident))
        self.assertEqual(set(essai_navigateur.IDS_UTILISES), set(essai_navigateur.SCENARIOS))

    def test_captures_du_guide_produites_par_un_scenario(self) -> None:
        with open(essai_navigateur.__file__, encoding="utf-8") as f:
            source = f.read()
        for etape in essai_navigateur.CAPTURES_DOC.values():
            self.assertIn('ctx.capture("%s")' % etape, source)

    def test_arguments(self) -> None:
        args = essai_navigateur.analyser_arguments(["--seulement", "exports,recherche"])
        self.assertEqual(args.scenarios, ["demarrage", "exports", "recherche"])
        self.assertEqual(essai_navigateur.analyser_arguments([]).scenarios, list(essai_navigateur.SCENARIOS))
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            essai_navigateur.analyser_arguments(["--seulement", "inconnu"])

    def test_sans_chrome_code_environnement(self) -> None:
        with mock.patch("analyseur_logs.navigateur.trouver_chrome", return_value=None), mock.patch("sys.stderr"):
            self.assertEqual(essai_navigateur.main([]), essai_navigateur.CODE_ENVIRONNEMENT)

    def test_empreintes(self) -> None:
        empreintes = essai_navigateur.empreintes(os.path.join(RACINE, "profiles"))
        self.assertIn("exemple.json", empreintes)
        self.assertEqual(len(empreintes["exemple.json"]), 64)


class TestCapturesDuGuide(unittest.TestCase):
    """Les captures commitées restent petites : 6 fichiers au plus, 200 Ko chacun, 1,2 Mo en tout."""

    def test_plafonds(self) -> None:
        if not os.path.isdir(CAPTURES):
            self.skipTest("pas encore de captures")
        fichiers = [os.path.join(CAPTURES, n) for n in os.listdir(CAPTURES)]
        self.assertLessEqual(len(fichiers), 6)
        tailles = {os.path.basename(f): os.path.getsize(f) for f in fichiers}
        for nom, taille in tailles.items():
            self.assertLessEqual(taille, 200 * 1024, nom)
            self.assertTrue(nom.endswith(".png"), nom)
        self.assertLessEqual(sum(tailles.values()), 1200 * 1024)
        self.assertEqual(set(tailles) - set(essai_navigateur.CAPTURES_DOC), set())

    def test_images_du_guide_presentes(self) -> None:
        import re
        with open(os.path.join(RACINE, "docs", "guide-interface.md"), encoding="utf-8") as f:
            citees = re.findall(r"!\[[^\]]*\]\((captures/[^)]+)\)", f.read())
        self.assertTrue(citees)
        for chemin in citees:
            self.assertTrue(os.path.isfile(os.path.join(RACINE, "docs", chemin)), chemin)


if __name__ == "__main__":
    unittest.main()

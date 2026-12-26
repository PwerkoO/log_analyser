"""Tests de analyseur_logs.rendu_html : page autonome, échappement strict, CSP, aucune ressource externe."""

import contextlib
import html.parser
import io
import json
import os
import tempfile
import unittest
from typing import Any, Dict, List, Tuple

from analyseur_logs.cli import main

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")

HOTE = "<svg/onload=alert(1)>"
MESSAGES = [
    "<script>alert('x')</script>",
    '"><img src=x onerror=alert(1)>',
    "</style><b>gras</b>",
    "a&b &amp; &lt;",
    "=cmd|' /C calc'!A0",
    "rtl\u202etxt.exe",
    "\x1b[31mrouge\x1b[0m",
    "nul\x00octet",
    "javascript:alert(1)",
]


class Analyseur(html.parser.HTMLParser):
    """Relit la page : balises, attributs et texte tels qu'un navigateur les verrait."""

    def __init__(self) -> None:
        html.parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.balises = []  # type: List[str]
        self.attributs = []  # type: List[Tuple[str, str, str]]
        self.textes = []  # type: List[str]
        self.meta = []  # type: List[Dict[str, str]]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Any]]) -> None:
        self.balises.append(tag)
        for nom, valeur in attrs:
            self.attributs.append((tag, nom, valeur or ""))
        if tag == "meta":
            self.meta.append({n: v or "" for n, v in attrs})

    def handle_data(self, data: str) -> None:
        self.textes.append(data)


def log_hostile(dossier: str) -> Tuple[str, str]:
    """(profil, log) : hôte et messages hostiles, une rafale (même hôte) pour la section anomalies."""
    profil = {
        "version": 1,
        "name": "<b>profil</b>\u202e",
        "start_line": r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<host>\S+) (?P<message>.*)$",
        "fields": {"date": {"type": "date"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "unmatched": "ignore",
        "rules": [
            {
                "name": "rafale<x>",
                "kind": "window",
                "match": {"field": "level", "equals": "ERROR"},
                "count": 2,
                "within": "1min",
                "group_by": ["host"],
            }
        ],
    }
    chemin_profil = os.path.join(dossier, "hostile.json")
    with open(chemin_profil, "w", encoding="utf-8") as f:
        json.dump(profil, f)
    chemin_log = os.path.join(dossier, 'a<b>&"x.log')
    with open(chemin_log, "w", encoding="utf-8") as f:
        for i, message in enumerate(MESSAGES):
            f.write("2026-10-28 10:00:%02d [ERROR] %s %s\n" % (i, HOTE, message))
    return chemin_profil, chemin_log


def page(*args: str) -> str:
    sortie, erreur = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(list(args))
    assert code == 0, erreur.getvalue()
    return sortie.getvalue()


class TestPageHostile(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        profil, log = log_hostile(cls.tmp.name)
        cls.page = page(
            "report",
            profil,
            log,
            "--processes",
            "1",
            "--format",
            "html",
            "--quiet",
            "--count-by",
            "host,message",
            "--top",
            "20",
        )
        cls.lecture = Analyseur()
        cls.lecture.feed(cls.page)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_aucun_script_ni_gestionnaire_d_evenement(self) -> None:
        self.assertNotIn("script", self.lecture.balises)
        self.assertNotIn("<script", self.page)
        self.assertEqual([a for a in self.lecture.attributs if a[1].startswith("on")], [])

    def test_aucune_balise_injectee(self) -> None:
        connues = {
            "html",
            "head",
            "meta",
            "title",
            "style",
            "body",
            "main",
            "h1",
            "h2",
            "h3",
            "p",
            "span",
            "ul",
            "li",
            "section",
            "details",
            "summary",
            "table",
            "thead",
            "tbody",
            "tr",
            "th",
            "td",
            "svg",
            "rect",
        }
        self.assertEqual(sorted(set(self.lecture.balises) - connues), [])
        self.assertEqual(self.page.count("</style>"), 1)  # le « </style> » du log n'a pas fermé la feuille de style

    def test_le_texte_hostile_apparait_comme_texte(self) -> None:
        texte = "".join(self.lecture.textes)
        for attendu in (
            "<script>alert('x')</script>",
            '"><img src=x onerror=alert(1)>',
            "</style><b>gras</b>",
            "a&b &amp; &lt;",
            HOTE,
        ):
            self.assertIn(attendu, texte)

    def test_aucun_attribut_issu_du_log(self) -> None:
        autorises = {
            ("meta", "charset"),
            ("meta", "http-equiv"),
            ("meta", "content"),
            ("meta", "name"),
            ("html", "lang"),
            ("svg", "class"),
            ("svg", "viewbox"),
            ("svg", "role"),
            ("svg", "aria-hidden"),
            ("svg", "aria-label"),
            ("svg", "preserveaspectratio"),
            ("rect", "class"),
            ("rect", "x"),
            ("rect", "y"),
            ("rect", "width"),
            ("rect", "height"),
            ("rect", "rx"),
            ("th", "class"),
            ("td", "class"),
            ("p", "class"),
            ("span", "class"),
        }
        for tag, nom, valeur in self.lecture.attributs:
            self.assertIn((tag, nom), autorises, (tag, nom, valeur))
        for tag, nom, valeur in self.lecture.attributs:
            if (tag, nom) != ("meta", "content"):
                self.assertNotIn("alert", valeur)
                self.assertNotIn("http", valeur)

    def test_aucune_ressource_externe(self) -> None:
        for tag, nom, valeur in self.lecture.attributs:
            self.assertNotIn(nom, ("href", "src", "action", "data", "srcset", "style", "id", "formaction"))
            self.assertNotIn("//", valeur if (tag, nom) != ("meta", "content") else "")
        for balise in ("link", "iframe", "img", "audio", "video", "source", "object", "embed", "form", "input", "base"):
            self.assertNotIn(balise, self.lecture.balises)
        self.assertNotIn("@import", self.page)
        self.assertNotIn("url(", self.page)

    def test_politique_de_securite(self) -> None:
        csp = [m["content"] for m in self.lecture.meta if m.get("http-equiv") == "Content-Security-Policy"]
        self.assertEqual(len(csp), 1)
        self.assertTrue(csp[0].startswith("default-src 'none'"))
        self.assertNotIn("script-src", csp[0])
        self.assertNotIn("unsafe-eval", csp[0])

    def test_caracteres_de_controle_et_bidirectionnels_remplaces(self) -> None:
        self.assertNotIn("\u202e", self.page)
        self.assertNotIn("\x1b", self.page)
        self.assertNotIn("\x00", self.page)
        self.assertIn("rtl txt.exe", "".join(self.lecture.textes))

    def test_formule_de_tableur_reste_du_texte_inerte(self) -> None:
        self.assertIn("=cmd|' /C calc'!A0", "".join(self.lecture.textes))

    def test_nom_de_fichier_et_de_regle_echappes(self) -> None:
        texte = "".join(self.lecture.textes)
        self.assertIn('a<b>&"x.log', texte)
        self.assertIn("rafale<x>", texte)
        self.assertIn("<b>profil</b>", texte)
        titre = [t for t in self.lecture.textes if "Rapport" in t and "profil" in t]
        self.assertTrue(titre)

    def test_document_bien_forme(self) -> None:
        self.assertTrue(self.page.startswith("<!DOCTYPE html>"))
        self.assertEqual(self.lecture.balises.count("main"), 1)
        self.assertEqual(self.lecture.balises.count("html"), 1)
        self.assertEqual(
            self.lecture.balises.index("title"), self.lecture.balises.index("style") - 1
        )  # <title> du <head>


class TestPage(unittest.TestCase):
    def rapport(self, *options: str, fichiers: Tuple[str, ...] = ("rafale.log", "sequence.log", "simple.log")) -> str:
        chemins = [os.path.join(FIXTURES, f) for f in fichiers]
        return page("report", EXEMPLE, *chemins, "--processes", "1", "--format", "html", "--quiet", *options)

    def test_sections_et_donnees(self) -> None:
        p = self.rapport("--count-by", "level", "--summary", "duree")
        for attendu in (
            "<h2>Bilan</h2>",
            "<h2>Statistiques</h2>",
            "<h2>Anomalies — 9 détection(s)</h2>",
            "ERROR",
            "rafale-erreurs",
            "req_id=R3",
            "p99 ≈",
            "sans suite en 30s",
        ):
            self.assertIn(attendu, p)
        self.assertIn("<svg", p)
        self.assertGreater(p.count("<rect"), 3)

    def test_ecriture_dans_un_fichier_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sortie = os.path.join(tmp, "rapport.html")
            code = main(
                [
                    "report",
                    EXEMPLE,
                    os.path.join(FIXTURES, "simple.log"),
                    "--processes",
                    "1",
                    "--format",
                    "html",
                    "-o",
                    sortie,
                    "--quiet",
                    "--count-by",
                    "level",
                ]
            )
            self.assertEqual(code, 0)
            with open(sortie, encoding="utf-8") as f:
                contenu = f.read()
        self.assertTrue(contenu.startswith("<!DOCTYPE html>"))
        self.assertIn("Anomalies", contenu)

    def test_fichier_vide(self) -> None:
        p = self.rapport("--count-by", "level", fichiers=("vide.log",))
        lecture = Analyseur()
        lecture.feed(p)
        self.assertIn("0 entrée(s) comptée(s)", "".join(lecture.textes))
        self.assertIn("aucune entrée datée", p)

    def test_beaucoup_de_lignes_repliees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "gros.log")
            with open(chemin, "w", encoding="utf-8") as f:
                for i in range(300):
                    f.write("2026-10-28 10:%02d:%02d [INFO] h%d msg\n" % (i // 60, i % 60, i))
            p = page(
                "report",
                EXEMPLE,
                chemin,
                "--processes",
                "1",
                "--format",
                "html",
                "--quiet",
                "--count-by",
                "host",
                "--top",
                "300",
            )
        self.assertIn("<details><summary>300 lignes (afficher)</summary>", p)

    def test_approximation_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "gros.log")
            with open(chemin, "w", encoding="utf-8") as f:
                for i in range(100):
                    f.write("2026-10-28 10:00:%02d [INFO] h%d msg\n" % (i % 60, i))
            p = page(
                "report",
                EXEMPLE,
                chemin,
                "--processes",
                "1",
                "--format",
                "html",
                "--quiet",
                "--count-by",
                "host",
                "--max-keys",
                "5",
                "--top",
                "5",
            )
        self.assertIn("comptes approchés", p)

    def test_serie_creuse_et_plafond_signales(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "dates.log")
            with open(chemin, "w", encoding="utf-8") as f:
                f.write("1990-01-01 00:00:00 [INFO] h msg\n2026-10-28 00:00:00 [INFO] h msg\n")
            p = page("report", EXEMPLE, chemin, "--processes", "1", "--format", "html", "--quiet", "--by", "1min")
        self.assertIn("série creuse", p)
        self.assertLess(len(p), 100000)  # une date aberrante ne fait pas exploser la page

    def test_sans_serie(self) -> None:
        p = self.rapport("--by", "none")
        self.assertNotIn("Série par pas de temps", p)


if __name__ == "__main__":
    unittest.main()

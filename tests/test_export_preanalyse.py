"""Exports de la pré-analyse : CSV, page HTML autonome, option -o."""

import csv
import io
import os
import re
import unittest
from typing import Any, List

from analyseur_logs.cli import CODE_CONFIG_INVALIDE, CODE_DETECTION, CODE_OK
from tests.test_cli_preanalyse import Base, lancer
from tests.test_preanalyse import attendu, interdit, ligne


def lire_csv(texte: str) -> List[List[str]]:
    return list(csv.reader(io.StringIO(texte)))


class TestExports(Base):
    def log_avec_erreurs(self) -> str:
        return self.ecrire(
            "a.log",
            "\n".join(
                [
                    ligne(0),
                    ligne(1, niveau="ERROR", message="boom"),
                    ligne(5, niveau="ERROR", message="=HYPERLINK(1)"),
                    ligne(40, niveau="ERROR"),
                ]
            )
            + "\n",
        )

    def argv(self, profil: str, log: str, *options: str) -> List[str]:
        return ["pre-analyse", profil, log, "--processes", "1", "--quiet"] + list(options)

    def test_csv_colonnes_et_sections(self) -> None:
        profil = self.profil(
            [
                interdit("erreurs", rule="erreurs"),
                attendu("activite", match={"field": "level", "equals": "INFO"}, max_gap="10min"),
            ]
        )
        code, out, _ = lancer(self.argv(profil, self.log_avec_erreurs(), "--format", "csv"))
        self.assertEqual(code, CODE_OK)
        lignes = lire_csv(out)
        self.assertEqual(lignes[0], ["section", "champ", "cle", "valeur", "erreur_max"])
        self.assertTrue(all(len(x) == 5 for x in lignes))
        controles = {(x[1], x[2]): x[3] for x in lignes if x[0] == "controle"}
        self.assertEqual(controles[("erreurs", "verdict")], "KO")
        self.assertEqual(controles[("erreurs", "cas")], "3")
        self.assertEqual(controles[("erreurs", "type")], "forbidden")
        self.assertEqual(controles[("erreurs", "raison")], "3 entrées trouvées, aucune n'est permise")
        self.assertEqual(controles[("activite", "silences")], "1")
        self.assertEqual(
            [x[3] for x in lignes if x[0] == "silence"], ["2400.0"]
        )  # seul INFO à 10:00 -> fin de période 10:40
        resume = {x[2]: x[3] for x in lignes if x[0] == "resume"}
        self.assertEqual(resume, {"ok": "0", "ko": "2", "incertain": "0"})
        sections = {x[0] for x in lignes}
        self.assertIn("provenance", sections)
        self.assertIn("cas", sections)

    def test_csv_protege_des_formules(self) -> None:
        profil = self.profil([interdit("formule", match={"field": "message", "starts_with": "="})])
        _, out, _ = lancer(self.argv(profil, self.log_avec_erreurs(), "--format", "csv"))
        extraits = [x[3] for x in lire_csv(out) if x[0] == "cas"]
        self.assertEqual(len(extraits), 1)
        self.assertFalse(extraits[0].startswith(("=", "+", "-", "@")), extraits[0])
        self.assertIn("HYPERLINK", extraits[0])

    def test_csv_detections(self) -> None:
        profil = self.profil([interdit("raf", rule="rafale")])
        log = self.ecrire("r.log", "\n".join(ligne(0, k * 10, "ERROR") for k in range(3)) + "\n")
        _, out, _ = lancer(self.argv(profil, log, "--format", "csv"))
        detections = [x for x in lire_csv(out) if x[0] == "detection"]
        self.assertEqual(len(detections), 1)
        self.assertEqual(detections[0][3], "rafale")

    def test_html_autonome_et_echappe(self) -> None:
        profil = self.profil(
            [
                interdit("erreurs", rule="erreurs", description="<b>pas d'erreur</b>"),
                interdit("rien", match={"field": "message", "equals": "absent"}),
            ]
        )
        log = self.ecrire("a.log", ligne(1, niveau="ERROR", message="<script>alert(1)</script>") + "\n")
        code, out, _ = lancer(self.argv(profil, log, "--format", "html"))
        self.assertEqual(code, CODE_OK)
        self.assertTrue(out.startswith("<!DOCTYPE html>"))
        self.assertNotIn("<script", out)
        self.assertNotIn("<b>", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)
        self.assertIn("Content-Security-Policy", out)
        self.assertIn("default-src &#x27;none&#x27;", out)
        self.assertNotRegex(out, r"\b(href|src|on\w+)=")
        # le titre est la description (échappée), le nom suit en petit ; la raison remplace « résultat »
        self.assertIn(
            '<strong>&lt;b&gt;pas d&#x27;erreur&lt;/b&gt;</strong><br><span class="doux mono">erreurs</span>', out
        )
        self.assertIn("1 entrée trouvée, aucune n&#x27;est permise", out)
        self.assertIn("<strong>rien</strong></td>", out)  # sans description : le nom seul
        self.assertIn('<td class="ko"><strong>KO</strong></td>', out)
        self.assertIn('<td class="ok"><strong>OK</strong></td>', out)
        self.assertIn("Provenance", out)
        self.assertEqual(out.count("<h3>"), 1)  # détail du seul contrôle KO

    def test_html_tout_ok_sans_detail(self) -> None:
        profil = self.profil([interdit("rien", match={"field": "message", "equals": "absent"})])
        _, out, _ = lancer(self.argv(profil, self.ecrire("a.log", ligne(0) + "\n"), "--format", "html"))
        self.assertNotIn("<h3>", out)
        self.assertNotIn("<h2>Détail</h2>", out)

    def test_html_noms_hostiles(self) -> None:
        profil = self.profil([interdit("a\x1b[31m<i>", rule="erreurs")])
        log = self.ecrire("a.log", ligne(0, niveau="ERROR") + "\n")
        _, out, _ = lancer(self.argv(profil, log, "--format", "html"))
        self.assertNotIn("\x1b", out)
        self.assertNotIn("<i>", out)

    def test_output_ecrit_atomiquement_et_laisse_stdout_vide(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        sortie = os.path.join(self.dossier, "rapport.html")
        with open(sortie, "w", encoding="utf-8") as f:
            f.write("ancien")
        code, out, _ = lancer(self.argv(profil, self.log_avec_erreurs(), "--format", "html", "-o", sortie))
        self.assertEqual((code, out), (CODE_OK, ""))
        with open(sortie, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("<!DOCTYPE html>"))
        self.assertEqual([n for n in os.listdir(self.dossier) if n.startswith(".")], [])  # aucun temporaire laissé

    def test_output_texte_sans_couleur(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        sortie = os.path.join(self.dossier, "r.txt")
        lancer(self.argv(profil, self.log_avec_erreurs(), "--color", "-o", sortie))
        with open(sortie, encoding="utf-8") as f:
            texte = f.read()
        self.assertIn("[KO]", texte)
        self.assertNotIn("\x1b", texte)

    def test_output_refuse_d_ecraser_un_log(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        log = self.log_avec_erreurs()
        with open(log, encoding="utf-8") as f:
            avant = f.read()
        code, _, err = lancer(self.argv(profil, log, "--format", "csv", "-o", log))
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("--output : désigne le log d'entrée", err)
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read(), avant)

    def test_dossier_de_sortie_introuvable(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        code, _, err = lancer(
            self.argv(profil, self.log_avec_erreurs(), "-o", os.path.join(self.dossier, "x", "r.txt"))
        )
        self.assertEqual(code, 5)
        self.assertIn("erreur de fichier", err)

    def test_fail_on_ko_avec_export(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        sortie = os.path.join(self.dossier, "r.csv")
        code, _, _ = lancer(self.argv(profil, self.log_avec_erreurs(), "--format", "csv", "-o", sortie, "--fail-on-ko"))
        self.assertEqual(code, CODE_DETECTION)
        self.assertTrue(os.path.getsize(sortie) > 0)

    def test_fichier_vide(self) -> None:
        profil = self.profil([attendu("a", rule="erreurs")])
        _, csv_out, _ = lancer(self.argv(profil, self.ecrire("v.log", ""), "--format", "csv"))
        self.assertIn(["controle", "a", "verdict", "KO", ""], lire_csv(csv_out))
        _, html_out, _ = lancer(self.argv(profil, self.ecrire("v.log", ""), "--format", "html"))
        self.assertIn("<strong>KO</strong>", html_out)


if __name__ == "__main__":
    unittest.main()

"""Sous-commande `pre-analyse` : verdicts, options, codes de sortie, rendu."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from typing import Any, Dict, List, Tuple

from analyseur_logs.cli import CODE_CONFIG_INVALIDE, CODE_DETECTION, CODE_OK, main
from analyseur_logs.preanalyse import INCERTAIN, KO, OK, Verdict, resume
from analyseur_logs.report import lignes_preanalyse
from tests.test_preanalyse import attendu, interdit, ligne, profil_json

LOGBACK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles", "java-logback.json")


def lancer(argv: List[str]) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.dossier = tempfile.mkdtemp(prefix="test-cli-preanalyse-")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, nom: str, contenu: str) -> str:
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8", newline="\n") as f:
            f.write(contenu)
        return chemin

    def profil(self, controles: List[Dict[str, Any]], **extra: Any) -> str:
        return self.ecrire("p.json", json.dumps(profil_json(controles, **extra)))


class TestCommande(Base):
    def test_ok_et_ko_avec_detail_seulement_pour_les_ko(self) -> None:
        profil = self.profil(
            [
                interdit("erreurs", rule="erreurs", description="pas d'erreur"),
                interdit("rien", match={"field": "message", "equals": "absent"}),
            ]
        )
        log = self.ecrire("a.log", "\n".join([ligne(0), ligne(1, niveau="ERROR", message="boom")]) + "\n")
        code, out, err = lancer(["pre-analyse", profil, log, "--processes", "1", "--quiet"])
        self.assertEqual(code, CODE_OK)
        self.assertIn("[KO]", out)
        self.assertIn("[OK]", out)
        self.assertIn("-- erreurs : 1 cas, tous --", out)
        self.assertNotIn("-- rien", out)
        self.assertIn("a.log:2", out)
        self.assertIn("Verdict : 1 KO, 1 OK sur 2 contrôle(s)", out)
        self.assertEqual(err, "")

    def test_fail_on_ko(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        ko = self.ecrire("ko.log", ligne(0, niveau="ERROR") + "\n")
        ok = self.ecrire("ok.log", ligne(0) + "\n")
        self.assertEqual(lancer(["pre-analyse", profil, ko, "--processes", "1", "--quiet"])[0], CODE_OK)
        self.assertEqual(
            lancer(["pre-analyse", profil, ko, "--processes", "1", "--quiet", "--fail-on-ko"])[0], CODE_DETECTION
        )
        self.assertEqual(lancer(["pre-analyse", profil, ok, "--processes", "1", "--quiet", "--fail-on-ko"])[0], CODE_OK)

    def test_incertain_ne_fait_pas_echouer(self) -> None:
        profil = self.profil([interdit(rule="rafale")])  # max_groups = 1 dans le profil de test
        log = self.ecrire("a.log", "\n".join(ligne(0, k, "ERROR", host="h%d" % (k % 2)) for k in range(6)) + "\n")
        code, out, _ = lancer(["pre-analyse", profil, log, "--processes", "1", "--quiet", "--fail-on-ko"])
        self.assertEqual(code, CODE_OK)
        self.assertIn("[INCERTAIN]", out)
        self.assertIn("1 INCERTAIN", out)

    def test_only_et_details(self) -> None:
        profil = self.profil([interdit("a", rule="erreurs"), interdit("b", rule="erreurs")])
        log = self.ecrire("a.log", "\n".join(ligne(i, niveau="ERROR") for i in range(5)) + "\n")
        _, out, _ = lancer(["pre-analyse", profil, log, "--processes", "1", "--quiet", "--only", "b", "--details", "2"])
        self.assertNotIn("-- a", out)
        self.assertIn("-- b : 5 cas, les 2 plus anciens --", out)
        self.assertIn("… et 3 autre(s)", out)

    def test_only_inconnu(self) -> None:
        profil = self.profil([interdit("a", rule="erreurs")])
        log = self.ecrire("a.log", ligne(0) + "\n")
        code, out, err = lancer(["pre-analyse", profil, log, "--only", "zzz"])
        self.assertEqual((code, out), (CODE_CONFIG_INVALIDE, ""))
        self.assertIn("--only[0] : contrôle inconnu « zzz » ; contrôles du profil : a", err)

    def test_only_proche_suggere(self) -> None:
        profil = self.profil([interdit("absence", rule="erreurs")])
        log = self.ecrire("a.log", ligne(0) + "\n")
        code, _, err = lancer(["pre-analyse", profil, log, "--only", "absense"])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("(vouliez-vous dire « absence » ?)", err)

    def test_profil_sans_controle(self) -> None:
        d = profil_json([interdit(rule="erreurs")])
        del d["preanalyse"]
        profil = self.ecrire("p.json", json.dumps(d))
        log = self.ecrire("a.log", ligne(0) + "\n")
        code, out, err = lancer(["pre-analyse", profil, log])
        self.assertEqual((code, out), (CODE_CONFIG_INVALIDE, ""))
        self.assertIn("ce profil ne définit aucun contrôle de pré-analyse", err)

    def test_periode(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        log = self.ecrire("a.log", "\n".join([ligne(0, niveau="ERROR"), ligne(30, niveau="ERROR")]) + "\n")
        _, out, _ = lancer(
            [
                "pre-analyse",
                profil,
                log,
                "--processes",
                "1",
                "--quiet",
                "--from",
                "2026-10-28 10:10",
                "--to",
                "2026-10-28 10:40",
            ]
        )
        self.assertIn("1 cas", out)
        code, _, err = lancer(["pre-analyse", profil, log, "--from", "2026-10-29", "--to", "2026-10-28"])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("--from : doit être antérieure à --to", err)

    def test_fichier_vide(self) -> None:
        profil = self.profil([interdit("i", rule="erreurs"), attendu("a", rule="erreurs")])
        log = self.ecrire("vide.log", "")
        code, out, _ = lancer(["pre-analyse", profil, log, "--processes", "1", "--quiet", "--fail-on-ko"])
        self.assertEqual(code, CODE_DETECTION)
        self.assertIn("[OK]", out)
        self.assertIn("[KO]", out)

    def test_silence_affiche_les_bords(self) -> None:
        profil = self.profil([attendu("activite", match={"field": "level", "equals": "INFO"}, max_gap="10min")])
        log = self.ecrire("a.log", "\n".join([ligne(0), ligne(5), ligne(40, niveau="ERROR")]) + "\n")
        _, out, _ = lancer(["pre-analyse", profil, log, "--processes", "1", "--quiet"])
        self.assertIn(
            "2 entrées trouvées, au moins 1 attendue, mais 1 silence de plus de 10min (le plus long : 35min)", out
        )
        self.assertIn("(fin de période)", out)

    def test_couleurs_seulement_si_demandees(self) -> None:
        profil = self.profil([interdit(rule="erreurs")])
        log = self.ecrire("a.log", ligne(0, niveau="ERROR") + "\n")
        base = ["pre-analyse", profil, log, "--processes", "1", "--quiet"]
        self.assertNotIn("\x1b", lancer(base)[1])
        colore = lancer(base + ["--color"])[1]
        self.assertIn("\x1b[31m[KO]", colore)
        self.assertIn("[KO]", colore)

    def test_sequentiel_egal_parallele(self) -> None:
        profil = self.profil([interdit("e", rule="erreurs"), interdit("r", rule="rafale")])
        a = self.ecrire("a.log", "\n".join([ligne(0, 0, "ERROR"), ligne(0, 20, "ERROR")]) + "\n")
        b = self.ecrire("b.log", ligne(0, 40, "ERROR") + "\n")
        un = lancer(["pre-analyse", profil, a, b, "--processes", "1", "--quiet"])
        deux = lancer(["pre-analyse", profil, a, b, "--processes", "2", "--quiet"])
        self.assertEqual(un, deux)

    def test_entree_multi_lignes_et_logback(self) -> None:
        log = self.ecrire(
            "app.log",
            "2026-11-02 10:00:00:123 INFO  Demarrage\n"
            "2026-11-02 10:00:02:500 ERROR Echec\n"
            "java.lang.IllegalStateException: boom\n\tat com.x.Y.run(Y.java:42)\n"
            "2026-11-02 10:30:00:000 INFO  fin",
        )  # dernière ligne sans \n
        code, out, _ = lancer(["pre-analyse", LOGBACK, log, "--processes", "1", "--quiet", "--fail-on-ko"])
        self.assertEqual(code, CODE_DETECTION)
        self.assertIn("-- aucune-exception : 1 cas, tous --", out)
        self.assertIn("[OK]", out)  # pas de rafale

    def test_aide(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            with self.assertRaises(SystemExit) as erreur:
                main(["pre-analyse", "--help"])
        self.assertEqual(erreur.exception.code, 0)
        texte = sortie.getvalue()
        for mot in ("--only", "--details", "--fail-on-ko", "interdit", "attendu"):
            self.assertIn(mot, texte)

    def test_check_annonce_les_controles(self) -> None:
        code, out, _ = lancer(["check", LOGBACK])
        self.assertEqual(code, CODE_OK)
        self.assertIn("3 contrôle(s) de pré-analyse", out)


class TestRendu(unittest.TestCase):
    def verdict(self, statut: str, **kw: Any) -> Verdict:
        from analyseur_logs.config import Controle

        c = Controle("c\x1b[31m", 0, "preanalyse.checks[0]", "forbidden", "desc\nsuite", None, None, 0, None)
        return Verdict(c, statut, kw.pop("nombre", 0), **kw)

    def test_caracteres_de_controle_neutralises(self) -> None:
        v = self.verdict(KO, nombre=1, cas=[(0, 0, 1, "texte\x1b[2Jdangereux")])
        texte = "\n".join(lignes_preanalyse("p\x1b", [v], ["f.log"], {}))
        self.assertNotIn("\x1b", texte)

    def test_resume(self) -> None:
        self.assertEqual(resume([self.verdict(OK), self.verdict(KO), self.verdict(INCERTAIN)]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()

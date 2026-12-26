"""Tests de analyseur_logs.cli et du lancement `python -m analyseur_logs`."""

import argparse
import contextlib
import importlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import List, Tuple
from unittest import mock

import analyseur_logs
from analyseur_logs.cli import (
    CODE_CONFIG_INVALIDE,
    CODE_DETECTION,
    CODE_INTERNE,
    CODE_OK,
    construire_demande,
    construire_parseur,
    _progression,
    executer_analyse,
    lire_taille,
    main,
)
from analyseur_logs.demandes import lire_date
from analyseur_logs.config import ErreurConfig, ErreurValidation
from analyseur_logs.ordre import Progression
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurProcessus, ErreurTri

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
INVALIDE = os.path.join(RACINE, "tests", "fixtures", "profils", "version_2.json")
PLAFOND = os.path.join(RACINE, "tests", "fixtures", "profils", "erreurs_plafond.json")


def lancer(argv: List[str]) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
        code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class TestMain(unittest.TestCase):
    def test_profil_valide(self) -> None:
        code, out, err = lancer(["check", EXEMPLE])
        self.assertEqual(code, CODE_OK)
        self.assertIn("profil valide", out)
        self.assertIn("exemple-fictif", out)
        self.assertIn("6 règle(s)", out)
        self.assertEqual(err, "")

    def test_check_nettoie_le_nom_du_profil(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            chemin = os.path.join(d, "p.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                texte = f.read().replace("exemple-fictif", "a\\u001b[31mb")
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(texte)
            code, out, _ = lancer(["check", chemin])
        self.assertEqual(code, CODE_OK)
        self.assertNotIn("\x1b", out)

    def test_report_refuse_d_ecraser_un_log_d_entree(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            copie = os.path.join(d, "a.log")
            shutil.copy(RAFALE, copie)
            with open(copie, "rb") as f:
                avant = f.read()
            code, _, err = lancer(["report", EXEMPLE, copie, "-o", copie, "--quiet"])
            self.assertNotEqual(code, CODE_OK)
            self.assertIn("--output", err)
            with open(copie, "rb") as f:
                self.assertEqual(f.read(), avant)

    def test_check_affiche_l_empreinte_du_fichier(self) -> None:
        import hashlib

        with open(EXEMPLE, "rb") as f:
            attendu = hashlib.sha256(f.read()).hexdigest()
        code, out, _ = lancer(["check", EXEMPLE])
        self.assertEqual(code, CODE_OK)
        self.assertIn("empreinte SHA-256 : " + attendu, out)

    def test_profil_invalide(self) -> None:
        code, out, err = lancer(["check", INVALIDE])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertEqual(out, "")
        self.assertIn("version", err)
        self.assertNotIn("Traceback", err)
        self.assertTrue(err.endswith("\n"))

    def test_chemin_inexistant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            absent = os.path.join(tmp, "absent.json")
            code, out, err = lancer(["check", absent])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("introuvable", err)
        self.assertIn(absent, err)

    def test_repertoire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["check", tmp])
        self.assertEqual(code, 2)
        self.assertIn("dossier", err)

    def test_profil_introuvable_message_explicite(self) -> None:
        code, out, err = lancer(["search", "test", SIMPLE])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("test: (fichier) : profil JSON introuvable", err)
        self.assertIn("le premier argument de la commande doit être le fichier de profil", err)

    def test_log_donne_a_la_place_du_profil(self) -> None:
        for commande in ("search", "stats", "anomalies", "report", "check"):
            argv = [commande, SIMPLE] + ([] if commande == "check" else [MULTI])
            code, out, err = lancer(argv)
            self.assertEqual((code, out), (2, ""), commande)
            self.assertIn("JSON mal formé", err)
            self.assertIn("ne ressemble pas à un profil JSON", err, commande)
            self.assertIn("les fichiers de log viennent ensuite", err)

    def test_vrai_json_invalide_sans_indice_de_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "p.json")
            with open(profil, "w", encoding="utf-8") as f:
                f.write('{"version": 1,}')
            code, _, err = lancer(["check", profil])
        self.assertEqual(code, 2)
        self.assertIn("JSON mal formé", err)
        self.assertNotIn("ne ressemble pas", err)

    def test_dossier_sans_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["check", tmp])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("dossier", err)
        self.assertNotIn("Traceback", err)

    def test_plafond_affiche_avis_d_arret(self) -> None:
        code, out, err = lancer(["check", PLAFOND])
        self.assertEqual(code, 2)
        lignes = err.splitlines()
        self.assertEqual(len(lignes), 51)
        self.assertIn("arrêt après 50 erreurs", lignes[-1])

    def test_profil_vide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "vide.json")
            open(chemin, "wb").close()
            code, out, err = lancer(["check", chemin])
        self.assertEqual(code, 2)
        self.assertIn("vide", err)

    def test_sans_sous_commande(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as ctx:
                main([])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("COMMANDE", err.getvalue())

    def test_sans_chemin(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main(["check"])
        self.assertEqual(ctx.exception.code, 2)

    def test_sous_commande_inconnue(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main(["zzz"])
        self.assertEqual(ctx.exception.code, 2)

    def test_aide_sort_en_0(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("check", out.getvalue())


def lever(erreur: BaseException):  # type: ignore[no-untyped-def]
    def travail() -> int:
        raise erreur

    return travail


class TestExecuterAnalyse(unittest.TestCase):
    def executer(self, travail) -> Tuple[int, str]:  # type: ignore[no-untyped-def]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = executer_analyse(travail)
        return code, err.getvalue()

    def test_retour_normal(self) -> None:
        self.assertEqual(self.executer(lambda: 0), (0, ""))

    def test_config(self) -> None:
        code, err = self.executer(lever(ErreurConfig("p.json", [ErreurValidation("levels", "absent")])))
        self.assertEqual(code, 2)
        self.assertIn("p.json: levels : absent", err)

    def test_strict(self) -> None:
        code, err = self.executer(lever(ArretStrict("a.log", 3, "ligne", "ligne non reconnue", "x")))
        self.assertEqual(code, 3)
        self.assertIn("a.log:3", err)

    def test_lecture(self) -> None:
        code, err = self.executer(lever(ErreurLecture("a.log", "introuvable")))
        self.assertEqual(code, 4)
        self.assertIn("a.log: introuvable", err)

    def test_tri_disque_plein(self) -> None:
        code, err = self.executer(lever(ErreurTri("disque plein")))
        self.assertEqual(code, 5)
        self.assertIn("disque plein", err)
        self.assertIn("--tmp-dir", err)
        self.assertNotIn("Traceback", err)

    def test_processus_de_lecture_message_et_code_propres(self) -> None:
        code, err = self.executer(lever(ErreurProcessus("un processus d'analyse s'est arrêté brutalement")))
        self.assertEqual(code, 5)
        self.assertIn("--processes 1", err)
        self.assertNotIn("--tmp-dir", err)

    def test_log_illisible_reste_4(self) -> None:
        code, _ = self.executer(lever(ErreurLecture("a.log", "droits")))
        self.assertEqual(code, 4)

    def test_interruption(self) -> None:
        code, err = self.executer(lever(KeyboardInterrupt()))
        self.assertEqual(code, 130)
        self.assertIn("annulée", err)

    def test_tube_ferme(self) -> None:
        with mock.patch("os.dup2"), mock.patch("os.open", return_value=3):
            code, err = self.executer(lever(BrokenPipeError()))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")


class TestRegexLentes(unittest.TestCase):
    """Une regex à risque de lenteur extrême est signalée, jamais refusée."""

    def profil_lent(self, tmp: str) -> str:
        with open(EXEMPLE, encoding="utf-8") as f:
            donnees = json.load(f)
        donnees["rules"].append({"name": "lente", "match": {"field": "message", "regex": "(\\w+\\s?)+$"}})
        chemin = os.path.join(tmp, "lent.json")
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f)
        return chemin

    def test_check_avertit_et_sort_en_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["check", self.profil_lent(tmp)])
        self.assertEqual(code, CODE_OK)
        self.assertIn("profil valide", out)
        self.assertIn("rules[6].match.regex : avertissement : quantificateurs imbriqués", out)
        self.assertEqual(err, "")

    def test_check_sans_risque_sans_avertissement(self) -> None:
        self.assertNotIn("avertissement", lancer(["check", EXEMPLE])[1])

    def test_critere_lent_dans_le_bilan_masque_par_quiet(self) -> None:
        code, _, err = lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--regex", "(x+)+y", "--count"])
        self.assertEqual(code, CODE_OK)
        self.assertIn("critère de recherche : avertissement : quantificateurs imbriqués", err)
        _, _, err = lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--regex", "(x+)+y", "--count", "--quiet"])
        self.assertEqual(err, "")

    def test_profil_lent_dans_le_bilan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = lancer(
                ["search", self.profil_lent(tmp), SIMPLE, "--processes", "1", "--regex", "x", "--count"]
            )
        self.assertEqual(code, CODE_OK)
        self.assertIn("rules[6].match.regex : avertissement", err)


class TestProvenanceDuRapport(unittest.TestCase):
    """`report` écrit de quoi refaire la même exécution (texte en tête, CSV après l'en-tête, HTML en fin de page)."""

    def lancer_report(self, *options: str) -> Tuple[int, str, str]:
        with mock.patch("analyseur_logs.cli._genere_le", return_value="2026-10-31T14:05:12+01:00"):
            return lancer(["report", EXEMPLE, RAFALE, "--processes", "1", "--quiet"] + list(options))

    def empreinte(self) -> str:
        import hashlib

        with open(EXEMPLE, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def test_texte_en_tete_avant_le_bilan(self) -> None:
        code, out, _ = self.lancer_report()
        self.assertEqual(code, 0)
        lignes = out.splitlines()
        i, j = lignes.index("== Provenance =="), lignes.index("== Bilan ==")
        self.assertLess(i, j)
        bloc = "\n".join(lignes[i:j])
        self.assertIn("outil : sentinelle %s (Python " % analyseur_logs.__version__, bloc)
        self.assertIn("généré le : 2026-10-31T14:05:12+01:00", bloc)
        self.assertIn("profil : %s (grammaire 1)" % EXEMPLE, bloc)
        self.assertIn("empreinte SHA-256 du profil : " + self.empreinte(), bloc)
        self.assertIn("dossier : " + os.getcwd(), bloc)
        self.assertIn("commande : sentinelle report %s %s --processes 1 --quiet" % (EXEMPLE, RAFALE), bloc)
        self.assertIn("fichiers : 1 (%d octets)" % os.path.getsize(RAFALE), bloc)
        self.assertIn("%s : %d octets, modifié le " % (os.path.abspath(RAFALE), os.path.getsize(RAFALE)), bloc)

    def test_csv_premiere_ligne_inchangee_et_cinq_colonnes(self) -> None:
        import csv

        code, out, _ = self.lancer_report("--format", "csv")
        self.assertEqual(code, 0)
        lignes = out.splitlines()
        self.assertEqual(lignes[0], "section,champ,cle,valeur,erreur_max")
        lecture = list(csv.reader(io.StringIO(out)))
        self.assertTrue(all(len(l) == 5 for l in lecture))
        provenance = {l[2]: l[3] for l in lecture if l[0] == "provenance" and not l[1]}
        self.assertEqual(provenance["profil_sha256"], self.empreinte())
        self.assertEqual(provenance["genere_le"], "2026-10-31T14:05:12+01:00")
        self.assertEqual(provenance["grammaire"], "1")
        fichiers = [l for l in lecture if l[0] == "provenance" and l[1] == "fichier"]
        self.assertEqual([(l[2], l[3]) for l in fichiers], [(os.path.abspath(RAFALE), str(os.path.getsize(RAFALE)))])
        premiere_donnee = next(i for i, l in enumerate(lecture) if l[0] == "total")
        self.assertTrue(all(l[0] == "provenance" for l in lecture[1:premiere_donnee]))  # juste après l'en-tête

    def test_html_section_et_generator(self) -> None:
        code, out, _ = self.lancer_report("--format", "html")
        self.assertEqual(code, 0)
        self.assertIn('<meta name="generator" content="sentinelle %s">' % analyseur_logs.__version__, out)
        self.assertIn("<h2>Provenance</h2>", out)
        self.assertIn(self.empreinte(), out)
        self.assertLess(out.index("<h2>Anomalies"), out.index("<h2>Provenance</h2>"))  # la page commence par le bilan

    def test_source_date_epoch_rend_le_rapport_reproductible(self) -> None:
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "0"}):
            un = lancer(["report", EXEMPLE, RAFALE, "--processes", "1", "--quiet"])
            deux = lancer(["report", EXEMPLE, RAFALE, "--processes", "1", "--quiet"])
        self.assertEqual(un, deux)
        self.assertIn("généré le : 1970-01-01T00:00:00+00:00", un[1])

    def test_autres_commandes_sans_en_tete(self) -> None:
        _, out, _ = lancer(
            ["search", EXEMPLE, RAFALE, "--processes", "1", "--quiet", "--format", "csv", "--regex", "ERROR"]
        )
        self.assertTrue(out.startswith("date,"), out[:40])
        self.assertNotIn("provenance", out)
        _, out, _ = lancer(["stats", EXEMPLE, RAFALE, "--processes", "1", "--quiet", "--format", "csv"])
        self.assertNotIn("provenance", out)

    def test_dossier_en_argument_liste_les_fichiers_elargis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for nom in ("a.log", "b.log"):
                shutil.copyfile(RAFALE, os.path.join(tmp, nom))
            with mock.patch("analyseur_logs.cli._genere_le", return_value="t"):
                _, out, _ = lancer(["report", EXEMPLE, tmp, "--processes", "1", "--quiet"])
        self.assertIn("fichiers : 2 (%d octets)" % (2 * os.path.getsize(RAFALE)), out)
        self.assertIn("commande : sentinelle report %s %s" % (EXEMPLE, shlex.quote(tmp)), out)

    def test_fichier_vide(self) -> None:
        with mock.patch("analyseur_logs.cli._genere_le", return_value="t"):
            _, out, _ = lancer(["report", EXEMPLE, os.path.join(FIX, "vide.log"), "--processes", "1", "--quiet"])
        self.assertIn("fichiers : 1 (0 octets)", out)


class TestJournalCli(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "run.log")

    def lire(self) -> str:
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def test_journal_complet_d_un_report(self) -> None:
        code, _, err = lancer(["report", EXEMPLE, RAFALE, SEQUENCE, "--processes", "1", "--quiet", "--log", self.log])
        self.assertEqual((code, err), (0, ""))  # rien sur la sortie d'erreur : tout va dans le fichier
        texte = self.lire()
        for attendu in (
            "INFO début : sentinelle %s" % analyseur_logs.__version__,
            "INFO commande : sentinelle report",
            "INFO profil : %s, sha256 " % EXEMPLE,
            "INFO fichiers : 2,",
            "INFO lecture %s : " % os.path.abspath(RAFALE),
            "INFO lecture %s : " % os.path.abspath(SEQUENCE),
            "INFO phase lecture : ",
            "INFO phase fusion : ",
            "INFO fin : code 0, ",
        ):
            self.assertIn(attendu, texte)
        self.assertRegex(texte, r"(?m)^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO début")
        self.assertRegex(texte, r"\d+ entrées, \d+\.\d s \(")
        self.assertNotIn("DEBUG", texte)

    def test_ajout_en_fin_de_fichier(self) -> None:
        for _ in range(2):
            lancer(["check", EXEMPLE, "--log", self.log])
        self.assertEqual(self.lire().count("INFO début"), 2)

    def test_check_journalise(self) -> None:
        code, out, err = lancer(["check", EXEMPLE, "--log", self.log])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("INFO fin : code 0", self.lire())

    def test_erreur_du_profil_dans_le_journal_avec_le_code(self) -> None:
        code, _, _ = lancer(["check", INVALIDE, "--log", self.log])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        texte = self.lire()
        self.assertIn("INFO fin : code 2", texte)

    def test_debordement_sur_disque_chiffre(self) -> None:
        from analyseur_logs import ordre

        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            code, _, _ = lancer(
                [
                    "search",
                    EXEMPLE,
                    RAFALE,
                    SEQUENCE,
                    "--processes",
                    "1",
                    "--quiet",
                    "--regex",
                    ".",
                    "--memory",
                    "1",
                    "--count",
                    "--log",
                    self.log,
                ]
            )
        self.assertEqual(code, 0)
        self.assertRegex(
            self.lire(), r"INFO lecture .*rafale\.log : .* 0 suite\(s\) sur disque"
        )  # --count n'écrit rien
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            lancer(
                [
                    "search",
                    EXEMPLE,
                    RAFALE,
                    SEQUENCE,
                    "--processes",
                    "1",
                    "--quiet",
                    "--regex",
                    ".",
                    "--memory",
                    "1",
                    "--log",
                    self.log,
                ]
            )
        self.assertRegex(self.lire(), r"[1-9]\d* suite\(s\) sur disque \([1-9]\d* octets\)")

    def test_avertissements_journalises(self) -> None:
        with mock.patch("analyseur_logs.suites.diagnostiquer_dossier", return_value=["dossier en mémoire"]):
            from analyseur_logs import ordre

            with mock.patch.object(ordre, "CAPACITE_MIN", 3):
                lancer(
                    [
                        "search",
                        EXEMPLE,
                        RAFALE,
                        "--processes",
                        "1",
                        "--quiet",
                        "--regex",
                        ".",
                        "--memory",
                        "1",
                        "--log",
                        self.log,
                    ]
                )
        self.assertIn("WARNING dossier en mémoire", self.lire())

    def test_erreur_interne_journalisee_avec_trace_en_debug(self) -> None:
        with mock.patch("analyseur_logs.cli.charger_profil_texte", side_effect=ValueError("boum")):
            code, _, err = lancer(["check", EXEMPLE, "--log", self.log, "--debug"])
        self.assertEqual(code, CODE_INTERNE)
        texte = self.lire()
        self.assertIn("ERROR erreur interne : ValueError : boum", texte)
        self.assertIn("Traceback", texte)
        self.assertIn("INFO fin : code 70", texte)

    def test_log_impossible_a_ouvrir_code_5_sans_trace(self) -> None:
        code, _, err = lancer(["check", EXEMPLE, "--log", os.path.join(self.tmp.name, "absent", "j.log")])
        self.assertEqual(code, 5)
        self.assertIn("journal impossible à ouvrir", err)
        self.assertNotIn("Traceback", err)

    def test_log_ne_peut_pas_etre_un_log_analyse_ni_la_sortie(self) -> None:
        copie = os.path.join(self.tmp.name, "a.log")
        shutil.copyfile(RAFALE, copie)
        code, _, err = lancer(["report", EXEMPLE, copie, "--quiet", "--log", copie])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("un log à analyser", err)
        with open(copie, encoding="utf-8") as f, open(RAFALE, encoding="utf-8") as origine:
            self.assertEqual(f.read(), origine.read())  # rien n'y a été écrit
        sortie = os.path.join(self.tmp.name, "rapport.txt")
        open(sortie, "w").close()
        code, _, err = lancer(["report", EXEMPLE, RAFALE, "--quiet", "-o", sortie, "--log", sortie])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("fichier de sortie", err)

    def test_log_dans_un_dossier_analyse_refuse(self) -> None:
        shutil.copyfile(RAFALE, os.path.join(self.tmp.name, "a.log"))
        dedans = os.path.join(self.tmp.name, "run.log")
        open(dedans, "w").close()
        code, _, err = lancer(["report", EXEMPLE, self.tmp.name, "--quiet", "--log", dedans])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("un log à analyser", err)

    def test_log_et_sortie_identiques_meme_inexistants(self) -> None:
        cible = os.path.join(self.tmp.name, "meme.txt")
        code, _, err = lancer(["report", EXEMPLE, RAFALE, "--quiet", "-o", cible, "--log", cible])
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        self.assertIn("fichier de sortie", err)
        self.assertFalse(os.path.exists(cible))  # ni le journal ni le rapport n'ont été créés

    def test_debug_sans_log_une_seule_trace_et_pas_de_doublon_d_erreur(self) -> None:
        with mock.patch("analyseur_logs.cli.charger_profil_texte", side_effect=ValueError("boum")):
            _, _, err = lancer(["check", EXEMPLE, "--debug"])
        self.assertEqual(err.count("Traceback"), 1)
        self.assertEqual(err.count("erreur interne inattendue"), 1)
        _, _, err = lancer(["check", INVALIDE, "--debug"])
        self.assertFalse([l for l in err.splitlines() if " ERROR " in l])

    def test_ctrl_c_journalise_avec_sa_cause(self) -> None:
        with mock.patch("analyseur_logs.cli._search", side_effect=KeyboardInterrupt()):
            code, _, _ = lancer(["search", EXEMPLE, SIMPLE, "--log", self.log])
        self.assertEqual(code, 130)
        self.assertIn("ERROR interrompu (Ctrl+C)", self.lire())

    def test_sans_log_ni_debug_rien_n_est_ecrit(self) -> None:
        code, out, err = lancer(["check", EXEMPLE])
        self.assertEqual(err, "")
        self.assertNotIn("INFO", out)

    def test_debug_sans_log_ecrit_le_journal_sur_la_sortie_d_erreur(self) -> None:
        code, _, err = lancer(["check", EXEMPLE, "--debug"])
        self.assertEqual(code, 0)
        self.assertIn("INFO début", err)
        self.assertIn("INFO fin : code 0", err)

    def test_gestionnaires_retires_apres_l_execution(self) -> None:
        import logging

        avant = list(logging.getLogger("analyseur_logs").handlers)
        lancer(["check", EXEMPLE, "--log", self.log])
        lancer(["check", EXEMPLE, "--debug"])
        self.assertEqual(logging.getLogger("analyseur_logs").handlers, avant)
        self.assertTrue(logging.getLogger("analyseur_logs").propagate)

    def test_arret_par_signal_ecrit_la_ligne_de_fin(self) -> None:
        from analyseur_logs.signaux import ArretSignal
        import signal as _signal

        with mock.patch("analyseur_logs.cli._search", side_effect=ArretSignal(_signal.SIGTERM)):
            code, _, _ = lancer(["search", EXEMPLE, SIMPLE, "--log", self.log])
        self.assertEqual(code, 143)
        texte = self.lire()
        self.assertIn("ERROR interrompu par SIGTERM", texte)
        self.assertIn("INFO fin : code 143", texte)


class TestVersion(unittest.TestCase):
    def test_version_sur_la_sortie_standard_code_0(self) -> None:
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie), self.assertRaises(SystemExit) as ctx:
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        texte = sortie.getvalue()
        self.assertTrue(texte.startswith("sentinelle %s (Python " % analyseur_logs.__version__), texte)
        self.assertIn("grammaire de profil 1", texte)
        self.assertEqual(len(texte.splitlines()), 1)

    def test_numero_au_format_majeur_mineur_correctif(self) -> None:
        self.assertRegex(analyseur_logs.__version__, r"^\d+\.\d+\.\d+$")

    def test_aide_mentionne_version(self) -> None:
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie), self.assertRaises(SystemExit):
            main(["--help"])
        self.assertIn("--version", sortie.getvalue())
        self.assertIn("affiche la version", sortie.getvalue())

    def test_bibliotheque_muette_sans_journal(self) -> None:
        import logging

        manipulateurs = logging.getLogger("analyseur_logs").handlers
        self.assertTrue(any(isinstance(h, logging.NullHandler) for h in manipulateurs))


class TestErreurInterne(unittest.TestCase):
    """Filet de `main` : une erreur inattendue donne un message court et le code 70, jamais une trace."""

    def test_message_court_sans_trace(self) -> None:
        with mock.patch("analyseur_logs.cli.charger_profil_texte", side_effect=ValueError("boum")):
            code, out, err = lancer(["check", EXEMPLE])
        self.assertEqual(code, CODE_INTERNE)
        self.assertEqual(out, "")
        self.assertIn("erreur interne inattendue (ValueError : boum)", err)
        self.assertIn("--debug", err)
        self.assertNotIn("Traceback", err)

    def test_debug_affiche_la_trace(self) -> None:
        with mock.patch("analyseur_logs.cli.charger_profil_texte", side_effect=RuntimeError("boum")):
            code, _, err = lancer(["check", EXEMPLE, "--debug"])
        self.assertEqual(code, CODE_INTERNE)
        self.assertIn("Traceback", err)
        self.assertIn("RuntimeError: boum", err)

    def test_memoire_message_dedie(self) -> None:
        with mock.patch("analyseur_logs.cli.charger_profil_texte", side_effect=MemoryError()):
            code, _, err = lancer(["check", EXEMPLE])
        self.assertEqual(code, CODE_INTERNE)
        self.assertIn("mémoire insuffisante", err)
        self.assertIn("--memory", err)
        self.assertNotIn("Traceback", err)

    def test_commande_d_analyse(self) -> None:
        with mock.patch("analyseur_logs.cli._search", side_effect=ValueError("boum")):
            code, _, err = lancer(["search", EXEMPLE, os.path.join(RACINE, "tests", "fixtures", "simple.log")])
        self.assertEqual(code, CODE_INTERNE)
        self.assertNotIn("Traceback", err)

    def test_debug_accepte_par_toutes_les_commandes(self) -> None:
        parseur = construire_parseur()
        for ligne in (
            ["check", "p.json"],
            ["search", "p.json", "a.log"],
            ["stats", "p.json", "a.log"],
            ["anomalies", "p.json", "a.log"],
            ["report", "p.json", "a.log"],
        ):
            self.assertTrue(parseur.parse_args(ligne + ["--debug"]).debug, ligne)
            self.assertFalse(parseur.parse_args(ligne).debug, ligne)

    def test_ecriture_impossible_ne_leve_rien(self) -> None:
        with mock.patch("sys.stderr", mock.Mock(write=mock.Mock(side_effect=OSError(5, "EIO")))):
            from analyseur_logs.cli import _ecrire_erreur

            _ecrire_erreur("message")

    def test_code_dans_l_aide(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            main(["--help"])
        self.assertIn("70 erreur interne", out.getvalue())


FIX = os.path.join(RACINE, "tests", "fixtures")
SIMPLE = os.path.join(FIX, "simple.log")
MULTI = os.path.join(FIX, "multilignes.log")
DATES = os.path.join(FIX, "dates_invalides.log")


def chercher(*options: str, fichiers: Tuple[str, ...] = (SIMPLE,)) -> Tuple[int, str, str]:
    return lancer(["search", EXEMPLE] + list(fichiers) + ["--processes", "1"] + list(options))


class TestSearch(unittest.TestCase):
    def test_champs_choisis_et_bilan_sur_stderr(self) -> None:
        code, out, err = chercher("--regex", "ERROR", "--fields", "level,host,duree")
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines()[0], "2026-10-28 10:00:03  simple.log:4  level=ERROR  host=web-01  duree=750ms"
        )
        self.assertEqual(len(out.splitlines()), 4)
        self.assertIn("4 résultat(s) dans 1 fichier(s)", err)

    def test_defaut_premiere_ligne(self) -> None:
        code, out, _ = chercher("--regex", "démarrage")
        self.assertEqual(
            out, "2026-10-28 10:00:00  simple.log:1  2026-10-28 10:00:00 [INFO] web-01 démarrage du service\n"
        )

    def test_ordre_chronologique_sur_plusieurs_fichiers(self) -> None:
        code, out, _ = chercher("--regex", "ERROR", fichiers=(MULTI, SIMPLE))
        dates = [l[:19] for l in out.splitlines()]
        self.assertEqual(dates, sorted(dates))
        self.assertIn("multilignes.log:2", out)
        self.assertIn("simple.log:4", out)

    def test_aucun_resultat_code_0(self) -> None:
        code, out, err = chercher("--regex", "introuvable-xyz")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("0 résultat(s)", err)

    def test_quiet_sans_bilan(self) -> None:
        code, out, err = chercher("--regex", "ERROR", "--quiet")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out)

    def test_count_demande_a_ne_rien_trier(self) -> None:
        vues = []  # type: list
        vrai = construire_demande

        def espion(args: argparse.Namespace) -> object:
            demande = vrai(args)
            vues.append(demande.compter)
            return demande

        with mock.patch("analyseur_logs.cli.construire_demande", espion):
            chercher("--regex", "ERROR", "--count", "--quiet")
            chercher("--regex", "ERROR", "--quiet")
        self.assertEqual(vues, [True, False])

    def test_count(self) -> None:
        self.assertEqual(chercher("--regex", "ERROR", "--count", "--quiet")[1], "4\n")
        self.assertEqual(chercher("--regex", "ERROR", "--count", "--limit", "3", "--quiet")[1], "3\n")

    def test_limit(self) -> None:
        code, out, err = chercher("--limit", "2")
        self.assertEqual(len(out.splitlines()), 2)
        self.assertIn("(limite atteinte)", err)
        _, out, err = chercher("--limit", "10")
        self.assertEqual(len(out.splitlines()), 10)
        self.assertNotIn("limite atteinte", err)

    def test_bornes_de_dates(self) -> None:
        _, out, _ = chercher("--from", "2026-10-28 10:00:02", "--to", "2026-10-28 10:00:04", "--quiet")
        self.assertEqual([l.split()[2] for l in out.splitlines()], ["simple.log:3", "simple.log:4"])

    def test_csv(self) -> None:
        _, out, _ = chercher("--format", "csv", "--fields", "level,duree", "--limit", "5", "--quiet")
        lignes = out.splitlines()
        self.assertEqual(lignes[0], "date,fichier,ligne,level,duree")
        self.assertEqual(lignes[4], "2026-10-28 10:00:03,simple.log,4,ERROR,0.75")

    def test_regle_et_match_en_et(self) -> None:
        # erreur-lente : lignes 4 et 6 (web-01) ; la ligne 5 contient « Timeout » et la 7 dure 499ms
        _, out, _ = chercher("--rule", "erreur-lente", "--fields", "host", "--quiet")
        self.assertEqual([l.split()[2] for l in out.splitlines()], ["simple.log:4", "simple.log:6"])
        _, out, _ = chercher("--rule", "erreur-lente", "--match", '{"field": "host", "equals": "web-02"}', "--quiet")
        self.assertEqual(out, "")

    def test_un_seul_champ_par_match(self) -> None:
        # Chercher dans un seul champ passe par --match (l'option --in a été retirée).
        _, out, _ = chercher(
            "--match", '{"field": "host", "regex": "^WEB-02$", "ignore_case": true}', "--quiet", "--fields", "host"
        )
        self.assertEqual(len(out.splitlines()), 4)  # lignes 3, 5, 7 et 9
        code, out, err = chercher("--regex", "x", "--in", "host")  # pas lue comme l'abréviation de --include
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--in : option retirée", err)
        self.assertIn('--match \'{"field": "host", "regex"', err)

    def test_sans_date_comptee_sur_stderr(self) -> None:
        code, out, err = chercher("--regex", "ERROR", fichiers=(DATES,))
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("5 résultat(s) sans date valide", err)

    def test_couleur_forcee_et_absente(self) -> None:
        self.assertIn("\x1b[2m", chercher("--limit", "1", "--color")[1])
        self.assertNotIn("\x1b", chercher("--limit", "1")[1])
        self.assertNotIn("\x1b", chercher("--limit", "1", "--color", "--no-color")[1])

    def test_full_affiche_l_entree_complete(self) -> None:
        code, out, err = chercher("--regex", "ValueError", "--full", "--quiet", fichiers=(MULTI,))
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "2026-10-28 11:00:01  multilignes.log:2",
                "  2026-10-28 11:00:01 [ERROR] app-01 exception non gérée",
                "  Traceback (most recent call last):",
                '    File "app.py", line 10, in run',
                '      raise ValueError("duree=999ms")',
                "  ValueError: échec",
            ],
        )

    def test_full_sans_full_une_seule_ligne(self) -> None:
        _, out, _ = chercher("--regex", "ValueError", "--quiet", fichiers=(MULTI,))
        self.assertEqual(len(out.splitlines()), 1)

    def test_full_plusieurs_fichiers_chronologique_et_limit(self) -> None:
        _, out, _ = chercher("--regex", "ERROR", "--full", "--quiet", fichiers=(MULTI, SIMPLE))
        entetes = [l for l in out.splitlines() if not l.startswith(" ")]
        self.assertEqual(
            [e.split()[-1] for e in entetes],
            ["simple.log:4", "simple.log:5", "simple.log:6", "simple.log:7", "multilignes.log:2", "multilignes.log:11"],
        )  # ordre chronologique : simple.log (10:00) avant multilignes.log (11:00)
        _, limite, _ = chercher("--regex", "ERROR", "--full", "--limit", "2", "--quiet", fichiers=(MULTI, SIMPLE))
        self.assertEqual(len([l for l in limite.splitlines() if not l.startswith(" ")]), 2)

    def test_full_avec_champs_les_ajoute_a_l_entete(self) -> None:
        _, out, _ = chercher("--regex", "ValueError", "--full", "--fields", "host,level", "--quiet", fichiers=(MULTI,))
        self.assertEqual(out.splitlines()[0], "2026-10-28 11:00:01  multilignes.log:2  host=app-01  level=ERROR")

    def test_full_csv_ajoute_une_colonne_entree(self) -> None:
        _, out, _ = chercher(
            "--regex", "ValueError", "--full", "--format", "csv", "--fields", "level", "--quiet", fichiers=(MULTI,)
        )
        self.assertTrue(out.startswith("date,fichier,ligne,level,entree\n"))
        self.assertIn(
            '"2026-10-28 11:00:01 [ERROR] app-01 exception non gérée\nTraceback (most recent call last):', out
        )
        self.assertIn('ValueError: échec"', out)

    def test_full_incompatible_avec_count(self) -> None:
        code, out, err = chercher("--full", "--count")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--full : incompatible avec --count", err)

    def test_full_fichier_change_code_4(self) -> None:
        from analyseur_logs.parser import ErreurLecture

        with mock.patch(
            "analyseur_logs.relecture.Relecteur.entree",
            side_effect=ErreurLecture("x.log", "la ligne 2 n'existe plus : le fichier a changé"),
        ):
            code, out, err = chercher("--full", "--limit", "1")
        self.assertEqual(code, 4)
        self.assertIn("le fichier a changé", err)
        self.assertNotIn("Traceback", err)

    def test_erreurs_de_critere_avec_option_et_code_2(self) -> None:
        cas = (
            (("--regex", "("), "--regex : regex invalide"),
            (("--from", "28/10"), "--from : date invalide"),
            (("--rule", "zzz"), "--rule[0] : règle inconnue"),
            (("--rule", "rafale-erreurs"), "--rule[0]"),
            (("--fields", "level,nope"), "--fields[1] : champ inconnu"),
            (("--match", '{"regex":'), "--match : JSON mal formé (ligne 1, colonne 10)"),
            (("--match", '{"contains": 3}'), "--match.contains"),
            (("-i",), "-i : exige --regex"),
            (("--from", "2026-10-29", "--to", "2026-10-28"), "--from : doit être antérieure"),
        )
        for options, attendu in cas:
            code, out, err = chercher(*options)
            self.assertEqual((code, out), (2, ""), options)
            self.assertIn(attendu, err)
            self.assertNotIn("Traceback", err)

    def test_match_doit_etre_un_objet(self) -> None:
        for json_texte in ("null", "[1]", '"x"', "3"):
            code, out, err = chercher("--match", json_texte)
            self.assertEqual((code, out), (2, ""), json_texte)
            self.assertIn("--match : objet JSON attendu", err)

    def test_chemins_corrects_avec_regex_et_match_ensemble(self) -> None:
        code, _, err = chercher("--regex", "(", "--match", '{"contains": "x"}')
        self.assertEqual(code, 2)
        self.assertIn("--regex : regex invalide", err)
        code, _, err = chercher("--regex", "x", "--match", '{"all": [{"contains": "x"}, {"contains": 3}]}')
        self.assertEqual(code, 2)
        self.assertIn("--match.all[1].contains", err)

    def test_fichier_introuvable_code_4(self) -> None:
        code, out, err = chercher(fichiers=(os.path.join(FIX, "absent.log"),))
        self.assertEqual((code, out), (4, ""))
        self.assertIn("introuvable", err)

    def test_dossier_temporaire_introuvable_code_5(self) -> None:
        code, _, err = chercher("--tmp-dir", os.path.join(FIX, "absent"))
        self.assertEqual(code, 5)
        self.assertIn("dossier temporaire introuvable", err)

    def test_profil_invalide_code_2(self) -> None:
        code, _, err = lancer(["search", INVALIDE, SIMPLE])
        self.assertEqual(code, 2)
        self.assertIn("version", err)

    def test_strict_code_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "strict.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                donnees = json.load(f)
            donnees["unmatched"] = "strict"
            with open(profil, "w", encoding="utf-8") as f:
                json.dump(donnees, f)
            code, _, err = lancer(["search", profil, os.path.join(FIX, "orphelines.log"), "--processes", "1"])
        self.assertEqual(code, 3)
        self.assertIn("mode strict", err)

    def test_erreur_de_tri_simulee_code_5(self) -> None:
        with mock.patch("analyseur_logs.ordre.Analyse.lire", side_effect=ErreurTri("No space left on device")):
            code, out, err = chercher()
        self.assertEqual((code, out), (5, ""))
        self.assertIn("No space left on device", err)
        self.assertNotIn("Traceback", err)

    def test_tube_ferme(self) -> None:
        with (
            mock.patch("analyseur_logs.cli.ecrire_csv", side_effect=BrokenPipeError()),
            mock.patch("os.dup2"),
            mock.patch("os.open", return_value=3),
        ):
            code, _, _ = chercher("--format", "csv")
        self.assertEqual(code, 0)

    def test_aide(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["search", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        for option in ("--regex", "--rule", "--match", "--fields", "--from", "--limit", "--format", "--tmp-dir"):
            self.assertIn(option, out.getvalue())


RAFALE = os.path.join(FIX, "rafale.log")
SEQUENCE = os.path.join(FIX, "sequence.log")


def anomalies(*options: str, fichiers: Tuple[str, ...] = (RAFALE, SEQUENCE)) -> Tuple[int, str, str]:
    return lancer(["anomalies", EXEMPLE] + list(fichiers) + ["--processes", "1"] + list(options))


class TestAnomalies(unittest.TestCase):
    def test_detections_dans_l_ordre_de_constat_et_bilan(self) -> None:
        code, out, err = anomalies()
        self.assertEqual(code, 0)
        lignes = out.splitlines()
        self.assertEqual(sum(1 for l in lignes if "rafale-erreurs" in l), 3)
        self.assertEqual(sum(1 for l in lignes if "requete-repondue" in l), 3)
        self.assertEqual(sum(1 for l in lignes if "requete-sans-reponse" in l and "sans suite en 30s" in l), 3)
        self.assertIn("rafale.log:3 … rafale.log:8", out)
        self.assertIn("req_id=R3  sans suite en 30s  sequence.log:3", out)
        self.assertIn("9 détection(s)", err)
        self.assertIn("1 incomplet(s)", err)

    def test_incomplets_a_part(self) -> None:
        _, out, _ = anomalies()
        avant, _, apres = out.partition("--- incomplets")
        self.assertNotIn("R7", avant)
        self.assertIn("req_id=R7", apres)
        _, out, _ = anomalies("--no-incomplete")
        self.assertNotIn("R7", out)
        self.assertNotIn("incomplets", out)

    def test_no_incomplete_signale_dans_le_bilan(self) -> None:
        _, out, err = anomalies("--no-incomplete")
        self.assertNotIn("R7", out)
        self.assertIn("1 incomplet(s)", err)
        self.assertIn("(non affichés)", err)

    def test_details(self) -> None:
        _, out, _ = anomalies("--rule", "rafale-erreurs", "--details")
        self.assertIn("rafale.log:3 rafale.log:4 rafale.log:5 rafale.log:6 rafale.log:8", out)

    def test_choix_des_regles(self) -> None:
        code, out, err = anomalies("--rule", "requete-repondue", "--quiet")
        self.assertEqual(len(out.splitlines()), 3)
        self.assertNotIn("rafale", out)
        self.assertEqual(err, "")

    def test_count(self) -> None:
        _, out, _ = anomalies("--count", "--quiet")
        self.assertEqual(out.splitlines(), ["rafale-erreurs : 3", "requete-sans-reponse : 3", "requete-repondue : 3"])

    def test_csv(self) -> None:
        _, out, _ = anomalies("--format", "csv", "--rule", "requete-sans-reponse", "--quiet")
        lignes = out.splitlines()
        self.assertTrue(lignes[0].startswith("type,regle,debut,fin,duree_s,cle,"))
        self.assertEqual([l.split(",")[0] for l in lignes[1:]], ["manque", "manque", "manque", "incomplet"])

    def test_code_de_sortie_fail_on_detection(self) -> None:
        self.assertEqual(anomalies()[0], CODE_OK)
        self.assertEqual(anomalies("--fail-on-detection")[0], CODE_DETECTION)
        code, _, _ = anomalies("--fail-on-detection", fichiers=(SIMPLE,))
        self.assertEqual(code, CODE_OK)  # rien détecté
        code, _, _ = anomalies("--fail-on-detection", fichiers=(os.path.join(FIX, "vide.log"),))
        self.assertEqual(code, CODE_OK)

    def test_incomplets_ne_declenchent_pas_le_code_1(self) -> None:
        # seule la fin du lot (R7) est incomplète : avec la seule règle « suivi » ou en coupant avant, rien à signaler
        code, out, _ = anomalies(
            "--fail-on-detection", "--rule", "requete-sans-reponse", "--from", "2026-10-28 19:00:34"
        )
        self.assertEqual(code, CODE_OK)
        self.assertIn("R7", out)

    def test_to_rend_incomplet_ce_dont_le_delai_depasse(self) -> None:
        _, out, _ = anomalies("--rule", "requete-sans-reponse", "--to", "2026-10-28 19:00:20", "--quiet")
        avant, _, apres = out.partition("--- incomplets")
        self.assertEqual(avant, "")  # aucun manque : leur échéance dépasse --to
        self.assertIn("req_id=R3", apres)
        self.assertIn("req_id=R6", apres)

    def test_erreurs_de_criteres_code_2(self) -> None:
        cas = (
            (("--rule", "zzz"), "anomalies: --rule[0] : règle inconnue « zzz »"),
            (("--rule", "erreur-lente"), "--rule[0] : « erreur-lente » est une règle d'entrée"),
            (("--from", "28/10"), "anomalies: --from : date invalide"),
            (("--from", "2026-10-29", "--to", "2026-10-28"), "--from : doit être antérieure"),
        )
        for options, attendu in cas:
            code, out, err = anomalies(*options)
            self.assertEqual((code, out), (2, ""), options)
            self.assertIn(attendu, err)

    def test_profil_sans_regle_multi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "p.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                donnees = json.load(f)
            donnees["rules"] = [r for r in donnees["rules"] if r.get("kind", "entry") == "entry"]
            with open(profil, "w", encoding="utf-8") as f:
                json.dump(donnees, f)
            code, _, err = lancer(["anomalies", profil, SIMPLE, "--processes", "1"])
        self.assertEqual(code, 2)
        self.assertIn("aucune règle de fenêtre ni de séquence", err)

    def test_fichier_introuvable_code_4(self) -> None:
        code, _, err = anomalies(fichiers=(os.path.join(FIX, "absent.log"),))
        self.assertEqual(code, 4)

    def test_tube_ferme(self) -> None:
        with (
            mock.patch("analyseur_logs.cli.ecrire_csv_detections", side_effect=BrokenPipeError()),
            mock.patch("os.dup2"),
            mock.patch("os.open", return_value=3),
        ):
            code, _, _ = anomalies("--format", "csv")
        self.assertEqual(code, 0)

    def test_parallele_identique(self) -> None:
        un = lancer(["anomalies", EXEMPLE, RAFALE, SEQUENCE, "--processes", "1", "--quiet"])
        deux = lancer(["anomalies", EXEMPLE, RAFALE, SEQUENCE, "--processes", "2", "--quiet"])
        self.assertEqual(un, deux)

    def test_aide(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["anomalies", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        for option in ("--rule", "--fail-on-detection", "--details", "--no-incomplete", "--count", "--from"):
            self.assertIn(option, out.getvalue())


def stats(*options: str, fichiers: Tuple[str, ...] = (SIMPLE,)) -> Tuple[int, str, str]:
    return lancer(["stats", EXEMPLE] + list(fichiers) + ["--processes", "1"] + list(options))


class TestStats(unittest.TestCase):
    def test_comptages_resumes_serie(self) -> None:
        code, out, err = stats("--count-by", "level,host", "--summary", "duree")
        self.assertEqual(code, 0)
        self.assertIn("10 entrée(s) comptée(s)", out)
        self.assertIn("level : 10 valeur(s) comptée(s), 4 distincte(s)", out)
        self.assertIn("  4   40.0 %  ERROR", out)
        self.assertIn("duree : 4 valeur(s), 6 sans valeur", out)
        self.assertIn("min 499ms  max 900ms", out)
        self.assertIn("série par pas de 1h : 1 case(s)", out)
        self.assertIn("2026-10-28 10:00  10", out)
        self.assertIn("10 entrée(s) comptée(s) sur 10 lue(s), dans 1 fichier(s)", err)

    def test_plusieurs_fichiers_additionnes(self) -> None:
        _, out, _ = stats("--count-by", "host", "--quiet", fichiers=(SIMPLE, MULTI))
        self.assertIn("15 entrée(s) comptée(s)", out)
        self.assertIn("  6   40.0 %  web-01", out)

    def test_critere_comme_search(self) -> None:
        _, out, _ = stats("--regex", "ERROR", "--count-by", "host", "--quiet")
        self.assertIn("4 entrée(s) comptée(s)", out)
        _, out, _ = stats("--rule", "erreur-lente", "--count-by", "host", "--quiet")
        self.assertIn("2 entrée(s) comptée(s)", out)

    def test_periode(self) -> None:
        _, out, _ = stats("--from", "2026-10-28 10:00:02", "--to", "2026-10-28 10:00:05", "--quiet")
        self.assertIn("3 entrée(s) comptée(s)", out)

    def test_by_none_et_pas_personnalise(self) -> None:
        _, out, _ = stats("--by", "none", "--quiet")
        self.assertNotIn("série", out)
        _, out, _ = stats("--by", "5s", "--quiet")
        self.assertIn("série par pas de 5s : 2 case(s)", out)

    def test_top(self) -> None:
        _, out, _ = stats("--count-by", "level", "--top", "1", "--quiet")
        self.assertIn("… et 3 autre(s) valeur(s)", out)

    def test_approximation_signalee(self) -> None:
        code, out, err = stats("--count-by", "level", "--max-keys", "2", "--top", "2")
        self.assertEqual(code, 0)
        self.assertIn("comptes approchés", out)
        self.assertIn("comptes approchés (plus de valeurs distinctes que max_keys) : level", err)

    def test_csv(self) -> None:
        code, out, err = stats("--count-by", "level", "--summary", "duree", "--format", "csv", "--quiet")
        lignes = out.splitlines()
        self.assertEqual(lignes[0], "section,champ,cle,valeur,erreur_max")
        self.assertIn("total,,entrees,10,", lignes)
        self.assertIn("frequence,level,ERROR,4,0", lignes)
        self.assertIn("serie,,2026-10-28 10:00,10,", lignes)
        self.assertEqual(err, "")

    def test_profil_sans_parametres_donne_total_et_serie(self) -> None:
        _, out, _ = stats("--quiet")
        self.assertEqual(out.splitlines()[0], "10 entrée(s) comptée(s)")

    def test_sans_date_signale(self) -> None:
        _, out, err = stats("--quiet", fichiers=(DATES,))
        self.assertIn("dont 5 sans date valide (hors série)", out)
        _, _, err = stats(fichiers=(DATES,))
        self.assertIn("5 entrée(s) retenue(s) sans date valide : comptées, mais hors de la série", err)
        _, _, err = stats("--from", "2000-01-01", fichiers=(DATES,))
        self.assertIn("exclues de la période", err)

    def test_fichier_vide(self) -> None:
        code, out, _ = stats("--count-by", "level", "--quiet", fichiers=(os.path.join(FIX, "vide.log"),))
        self.assertEqual(code, 0)
        self.assertIn("0 entrée(s) comptée(s)", out)

    def test_erreurs_avec_nom_d_option_code_2(self) -> None:
        cas = (
            (("--count-by", "nope"), "stats: --count-by[0] : champ inconnu"),
            (("--count-by", "duree"), "--count-by[0] : champ « duree » de type duration"),
            (("--summary", "host"), "--summary[0] : champ « host » de type str"),
            (("--by", "1w"), "stats: --by : durée mal formée"),
            (("--max-keys", "2", "--top", "5"), "--max-keys : doit être supérieur ou égal à top (5)"),
            (("--regex", "("), "--regex : regex invalide"),
            (("--match", "[1]"), "--match : objet JSON attendu"),
            (("--rule", "rafale-erreurs"), "--rule[0]"),
            (("--from", "28/10"), "--from : date invalide"),
        )
        for options, attendu in cas:
            code, out, err = stats(*options)
            self.assertEqual((code, out), (2, ""), options)
            self.assertIn(attendu, err)
            self.assertNotIn("Traceback", err)

    def test_options_numeriques_refusees_par_argparse(self) -> None:
        for options in (["--top", "0"], ["--max-keys", "x"], ["--max-buckets", "-1"]):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    main(["stats", EXEMPLE, SIMPLE] + options)
            self.assertEqual(ctx.exception.code, 2, options)

    def test_fichier_introuvable_code_4_et_strict_code_3(self) -> None:
        self.assertEqual(stats(fichiers=(os.path.join(FIX, "absent.log"),))[0], 4)
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "strict.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                donnees = json.load(f)
            donnees["unmatched"] = "strict"
            with open(profil, "w", encoding="utf-8") as f:
                json.dump(donnees, f)
            code, _, _ = lancer(["stats", profil, os.path.join(FIX, "orphelines.log"), "--processes", "1"])
        self.assertEqual(code, 3)

    def test_preset_du_profil_et_options_prioritaires(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "p.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                donnees = json.load(f)
            donnees["stats"] = {"count_by": ["host"], "by": None, "top": 1}
            with open(profil, "w", encoding="utf-8") as f:
                json.dump(donnees, f)
            _, out, _ = lancer(["stats", profil, SIMPLE, "--processes", "1", "--quiet"])
            self.assertIn("host : 10 valeur(s)", out)
            self.assertNotIn("série", out)
            _, out, _ = lancer(
                ["stats", profil, SIMPLE, "--processes", "1", "--quiet", "--count-by", "level", "--by", "1h"]
            )
            self.assertIn("level :", out)
            self.assertNotIn("host :", out)
            self.assertIn("série", out)

    def test_parallele_identique(self) -> None:
        options = ["--count-by", "level,host", "--summary", "duree", "--quiet", "--max-keys", "3", "--top", "3"]
        un = lancer(["stats", EXEMPLE, SIMPLE, MULTI, RAFALE, "--processes", "1"] + options)
        deux = lancer(["stats", EXEMPLE, SIMPLE, MULTI, RAFALE, "--processes", "2"] + options)
        self.assertEqual(un, deux)

    def test_tube_ferme(self) -> None:
        with (
            mock.patch("analyseur_logs.cli.ecrire_csv_stats", side_effect=BrokenPipeError()),
            mock.patch("os.dup2"),
            mock.patch("os.open", return_value=3),
        ):
            code, _, _ = stats("--format", "csv")
        self.assertEqual(code, 0)

    def test_aide(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["stats", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        for option in ("--count-by", "--summary", "--by", "--top", "--max-keys", "--regex", "--from", "--format"):
            self.assertIn(option, out.getvalue())


def rapport(*options: str, fichiers: Tuple[str, ...] = (RAFALE, SEQUENCE, SIMPLE)) -> Tuple[int, str, str]:
    return lancer(["report", EXEMPLE] + list(fichiers) + ["--processes", "1"] + list(options))


class TestReport(unittest.TestCase):
    def test_regles_entree_dans_les_trois_formats(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            profil = json.load(f)
        entree = [r["name"] for r in profil["rules"] if r.get("kind", "entry") == "entry"]
        self.assertTrue(entree)
        code, out, _ = rapport()
        self.assertEqual(code, 0)
        self.assertIn("== Règles d'entrée : %d règle(s) ==" % len(entree), out)
        self.assertTrue(out.index("== Statistiques ==") < out.index("== Règles d'entrée") < out.index("== Anomalies"))
        for nom in entree:
            self.assertIn("%s : " % nom, out.split("== Règles d'entrée")[1].split("== Anomalies")[0])
        _, csv_out, _ = rapport("--format", "csv")
        for nom in entree:
            self.assertTrue(any(l.startswith("regle_entree,%s,selections," % nom) for l in csv_out.splitlines()), nom)
        _, page, _ = rapport("--format", "html")
        self.assertIn("Règles d'entrée — %d règle(s)" % len(entree), page)

    def test_texte_sections(self) -> None:
        code, out, err = rapport("--count-by", "level", "--summary", "duree")
        self.assertEqual(code, 0)
        i_bilan, i_stats, i_anomalies = (
            out.index("== Bilan =="),
            out.index("== Statistiques =="),
            out.index("== Anomalies"),
        )
        self.assertTrue(0 < i_bilan < i_stats < i_anomalies)
        self.assertIn("Rapport — profil « exemple-fictif » — 3 fichier(s) : rafale.log, sequence.log, simple.log", out)
        self.assertIn("50 entrée(s) comptée(s) sur 50 lue(s), dans 3 fichier(s)", out)
        self.assertIn("level : 50 valeur(s) comptée(s), 4 distincte(s)", out)
        self.assertIn("== Anomalies : 9 détection(s) ==", out)
        self.assertIn("rafale.log:3 … rafale.log:8", out)
        self.assertIn("req_id=R7  sans suite à ce jour", out)
        self.assertEqual(err.splitlines(), ["9 détection(s), 50 entrée(s) comptée(s), 3 fichier(s)"])

    def test_meme_resultat_que_stats_et_anomalies(self) -> None:
        _, out, _ = rapport("--count-by", "host", "--summary", "duree", "--quiet")
        _, st, _ = lancer(
            [
                "stats",
                EXEMPLE,
                RAFALE,
                SEQUENCE,
                SIMPLE,
                "--processes",
                "1",
                "--count-by",
                "host",
                "--summary",
                "duree",
                "--quiet",
            ]
        )
        _, an, _ = lancer(["anomalies", EXEMPLE, RAFALE, SEQUENCE, SIMPLE, "--processes", "1", "--quiet"])
        self.assertIn(st, out)  # même bloc de statistiques
        for ligne in an.splitlines():
            if "--- incomplets" not in ligne:
                self.assertIn(ligne, out)

    def test_max_detections_borne_la_liste_pas_le_total(self) -> None:
        _, out, _ = rapport("--max-detections", "1", "--quiet")
        self.assertIn("rafale-erreurs : 3 détection(s)", out)
        self.assertEqual(out.count("rafale-erreurs  host="), 1)
        self.assertIn(
            "… et 2 autre(s) (liste complète : analyseur_logs anomalies --rule rafale-erreurs --format csv)", out
        )

    def test_choix_des_regles_et_sans_incomplets(self) -> None:
        _, out, _ = rapport("--rule", "requete-repondue", "--no-incomplete", "--quiet")
        self.assertIn("== Anomalies : 3 détection(s) ==", out)
        self.assertNotIn("rafale-erreurs", out.split("== Anomalies")[1])
        self.assertNotIn("R7", out)

    def test_profil_sans_regle_multi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profil = os.path.join(tmp, "p.json")
            with open(EXEMPLE, encoding="utf-8") as f:
                donnees = json.load(f)
            donnees["rules"] = [r for r in donnees["rules"] if r.get("kind", "entry") == "entry"]
            with open(profil, "w", encoding="utf-8") as f:
                json.dump(donnees, f)
            code, out, _ = lancer(["report", profil, SIMPLE, "--processes", "1", "--quiet"])
            self.assertEqual(code, 0)
            self.assertIn("aucune règle de fenêtre ni de séquence dans ce profil", out)
            code, _, err = lancer(["report", profil, SIMPLE, "--processes", "1", "--rule", "x"])
            self.assertEqual(code, 2)
            self.assertIn("report: (profil) : aucune règle", err)

    def test_csv(self) -> None:
        code, out, _ = rapport("--format", "csv", "--count-by", "level", "--max-detections", "1", "--quiet")
        lignes = out.splitlines()
        self.assertEqual(lignes[0], "section,champ,cle,valeur,erreur_max")
        self.assertIn("total,,entrees,50,", lignes)
        self.assertIn("anomalie_total,rafale-erreurs,detections,3,", lignes)
        self.assertIn("anomalie_total,requete-sans-reponse,incomplets,1,", lignes)
        self.assertEqual(sum(1 for l in lignes if l.startswith("anomalie,rafale-erreurs")), 1)
        self.assertTrue(any(",rafale" in l and "rafale.log:3" in l for l in lignes if l.startswith("anomalie,")))

    def test_ecriture_dans_un_fichier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sortie = os.path.join(tmp, "rapport.txt")
            code, out, err = rapport("-o", sortie, "--count-by", "level")
            self.assertEqual((code, out), (0, ""))
            self.assertIn("rapport écrit dans %s" % sortie, err)
            with open(sortie, encoding="utf-8") as f:
                contenu = f.read()
            self.assertIn("== Statistiques ==", contenu)
            self.assertEqual(os.listdir(tmp), ["rapport.txt"])  # aucun temporaire

    def test_droits_d_un_fichier_ordinaire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sortie, ordinaire = os.path.join(tmp, "rapport.txt"), os.path.join(tmp, "ordinaire.txt")
            rapport("-o", sortie, "--quiet")
            open(ordinaire, "w").close()
            self.assertEqual(os.stat(sortie).st_mode & 0o777, os.stat(ordinaire).st_mode & 0o777)

    def test_remplacement_atomique_et_aucun_fichier_apres_une_erreur(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sortie = os.path.join(tmp, "rapport.txt")
            with open(sortie, "w", encoding="utf-8") as f:
                f.write("ancien")
            code, _, _ = rapport("-o", sortie, fichiers=(os.path.join(FIX, "absent.log"),))
            self.assertEqual(code, 4)
            with open(sortie, encoding="utf-8") as f:
                self.assertEqual(f.read(), "ancien")  # intact
            self.assertEqual(os.listdir(tmp), ["rapport.txt"])
            with mock.patch("analyseur_logs.cli.lignes_rapport", side_effect=RuntimeError("boum")):
                code, _, err = rapport("-o", sortie, "--quiet")
            self.assertEqual(code, CODE_INTERNE)  # le filet de main : message court, pas de trace
            self.assertNotIn("Traceback", err)
            self.assertEqual(os.listdir(tmp), ["rapport.txt"])  # le temporaire est supprimé
            with open(sortie, encoding="utf-8") as f:
                self.assertEqual(f.read(), "ancien")

    def test_dossier_de_sortie_inexistant_code_5(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = rapport("-o", os.path.join(tmp, "nope", "r.txt"), "--quiet")
        self.assertEqual(code, 5)
        self.assertIn("erreur de fichier", err)
        self.assertIn("dossier de sortie introuvable", err)
        self.assertIn("nope", err)
        self.assertNotIn(".rapport-", err)
        self.assertNotIn("Traceback", err)

    def test_message_cite_la_cible_pas_le_temporaire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cible = os.path.join(tmp, "r.txt")
            with mock.patch("tempfile.mkstemp", side_effect=PermissionError(13, "Permission denied")):
                code, _, err = rapport("-o", cible, "--quiet")
        self.assertEqual(code, 5)
        self.assertIn(cible, err)
        self.assertNotIn(".rapport-", err)

    def test_chmod_refuse_n_empeche_pas_le_rapport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cible = os.path.join(tmp, "r.txt")
            with mock.patch("os.chmod", side_effect=PermissionError(1, "Operation not permitted")):
                code, _, _ = rapport("-o", cible, "--quiet")
            self.assertEqual(code, 0)
            self.assertTrue(os.path.getsize(cible) > 0)

    def test_stdout_a_encodage_etroit_sans_trace(self) -> None:
        brut = io.BytesIO()
        etroit = io.TextIOWrapper(brut, encoding="ascii", errors="strict")
        erreur = io.StringIO()
        with contextlib.redirect_stdout(etroit), contextlib.redirect_stderr(erreur):
            code = main(["report", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"])
        etroit.flush()
        self.assertEqual(code, 0)
        self.assertIn(b"Rapport ? profil", brut.getvalue())  # « — » remplacé, pas d'UnicodeEncodeError

    def test_erreurs_code_2(self) -> None:
        cas = (
            (("--rule", "zzz"), "report: --rule[0] : règle inconnue"),
            (("--rule", "erreur-lente"), "--rule[0] : « erreur-lente » est une règle d'entrée"),
            (("--count-by", "nope"), "--count-by[0] : champ inconnu"),
            (("--by", "1w"), "--by : durée mal formée"),
            (("--from", "28/10"), "report: --from : date invalide"),
        )
        for options, attendu in cas:
            code, out, err = rapport(*options)
            self.assertEqual((code, out), (2, ""), options)
            self.assertIn(attendu, err)

    def test_periode_commune_aux_stats_et_aux_anomalies(self) -> None:
        _, out, _ = rapport(
            "--from", "2026-10-28 19:00:00", "--to", "2026-10-28 19:00:20", "--quiet", fichiers=(SEQUENCE,)
        )
        self.assertIn("10 entrée(s) comptée(s)", out)  # 19:00:00 à 19:00:09 ; la suite est après --to
        self.assertIn("req_id=R6  sans suite à ce jour", out)  # délai ouvert à la fin de la période : incomplet

    def test_parallele_identique(self) -> None:
        options = ["--count-by", "level,host", "--summary", "duree", "--quiet"]
        un = lancer(["report", EXEMPLE, RAFALE, SEQUENCE, SIMPLE, "--processes", "1"] + options)
        deux = lancer(["report", EXEMPLE, RAFALE, SEQUENCE, SIMPLE, "--processes", "2"] + options)
        sans_commande = lambda r: (
            r[0],
            [l for l in r[1].splitlines() if not l.startswith(("commande :", "généré le :"))],
            r[2],
        )  # noqa: E731
        self.assertEqual(sans_commande(un), sans_commande(deux))  # seules la commande et la date enregistrées diffèrent

    def test_fichier_vide_et_tube_ferme(self) -> None:
        code, out, _ = rapport("--quiet", fichiers=(os.path.join(FIX, "vide.log"),))
        self.assertEqual(code, 0)
        self.assertIn("0 détection(s)", out)
        with (
            mock.patch("analyseur_logs.cli.ecrire_csv_synthese", side_effect=BrokenPipeError()),
            mock.patch("os.dup2"),
            mock.patch("os.open", return_value=3),
        ):
            self.assertEqual(rapport("--format", "csv")[0], 0)

    def test_aide(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["report", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        for option in ("--format", "--output", "--rule", "--max-detections", "--count-by", "--no-incomplete"):
            self.assertIn(option, out.getvalue())


class FauxTerminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class TestProgression(unittest.TestCase):
    def test_seule_la_lecture_s_affiche(self) -> None:
        erreur = FauxTerminal()
        with mock.patch.object(sys, "stderr", erreur):
            afficher = _progression(False)
            self.assertIsNotNone(afficher)
            afficher(Progression("fusion", 1, 1, evenements=10, fusionnes=5))  # type: ignore[misc]
            self.assertEqual(erreur.getvalue(), "")
            afficher(Progression("lecture", 1, 2, octets_lus=3 << 20, octets_total=9 << 20))  # type: ignore[misc]
        self.assertIn("lecture : 1/2 fichier(s), 3,0 Mo/9,0 Mo (33 %)", erreur.getvalue())

    def test_aucune_progression_si_quiet_ou_pas_de_terminal(self) -> None:
        with mock.patch.object(sys, "stderr", FauxTerminal()):
            self.assertIsNone(_progression(True))
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertIsNone(_progression(False))

    def test_au_plus_une_ecriture_tous_les_quarts_de_seconde(self) -> None:
        erreur = FauxTerminal()
        horloge = iter([100.0, 100.1, 100.2, 100.4, 100.41, 100.5])
        with mock.patch.object(sys, "stderr", erreur), mock.patch("time.monotonic", lambda: next(horloge)):
            afficher = _progression(False)  # départ : 100.0
            for lus in (1, 2, 3, 4, 5):
                afficher(Progression("lecture", 0, 2, octets_lus=lus * 1000, octets_total=10000))  # type: ignore[misc]
        sortie = erreur.getvalue()
        self.assertEqual(sortie.count("\r"), 2)  # écrits à 100.1 et 100.4 ; 100.2, 100.41 et 100.5 ignorés
        self.assertIn("lecture : 0/2 fichier(s), 2,9 Ko/9,8 Ko", sortie)
        self.assertNotIn("3,9 Ko", sortie)

    def test_la_fin_est_toujours_ecrite(self) -> None:
        erreur = FauxTerminal()
        horloge = iter([100.0, 100.3, 100.31])
        with mock.patch.object(sys, "stderr", erreur), mock.patch("time.monotonic", lambda: next(horloge)):
            afficher = _progression(False)
            afficher(Progression("lecture", 1, 2, octets_lus=500, octets_total=1000))  # type: ignore[misc]
            afficher(Progression("lecture", 2, 2, octets_lus=1000, octets_total=1000))  # type: ignore[misc]
        self.assertEqual(erreur.getvalue().count("\r"), 2)
        self.assertIn("(100 %)", erreur.getvalue())


class TestDossiers(unittest.TestCase):
    def arbre(self, tmp: str) -> str:
        racine = os.path.join(tmp, "logs")
        os.makedirs(os.path.join(racine, "serveurA"))
        os.makedirs(os.path.join(racine, "serveurB"))
        for nom, source in (
            ("simple.log", SIMPLE),
            ("notes.txt", SIMPLE),
            (os.path.join("serveurA", "app.log"), MULTI),
            (os.path.join("serveurB", "app.log"), MULTI),
        ):
            with open(source, "rb") as f, open(os.path.join(racine, nom), "wb") as g:
                g.write(f.read())
        return racine

    def test_dossier_equivaut_aux_fichiers_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            racine = self.arbre(tmp)
            _, par_dossier, _ = lancer(["search", EXEMPLE, racine, "--processes", "1", "--quiet"])
            _, par_fichier, _ = lancer(
                ["search", EXEMPLE, os.path.join(racine, "simple.log"), "--processes", "1", "--quiet"]
            )
        self.assertEqual(par_dossier, par_fichier)  # ni notes.txt ni les sous-dossiers

    def test_recursive_et_noms_courts_distincts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            racine = self.arbre(tmp)
            code, out, err = lancer(
                ["search", EXEMPLE, racine, "--recursive", "--regex", "ValueError", "--processes", "1"]
            )
        self.assertEqual(code, 0)
        self.assertIn("serveurA/app.log:2", out)
        self.assertIn("serveurB/app.log:2", out)
        self.assertIn("3 fichier(s)", err)

    def test_include(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            racine = self.arbre(tmp)
            _, out, err = lancer(["stats", EXEMPLE, racine, "--include", "*.txt", "--by", "none", "--processes", "1"])
        self.assertIn("10 entrée(s) comptée(s)", out)
        self.assertIn("dans 1 fichier(s)", err)

    def test_dossier_sans_fichier_voulu_code_4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = lancer(["search", EXEMPLE, tmp, "--processes", "1"])
        self.assertEqual((code, out), (4, ""))
        self.assertIn("aucun fichier correspondant à *.log", err)
        self.assertIn("--include", err)
        self.assertNotIn("Traceback", err)

    def test_toutes_les_commandes_acceptent_un_dossier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            racine = self.arbre(tmp)
            for commande in ("search", "stats", "anomalies", "report"):
                code, _, err = lancer([commande, EXEMPLE, racine, "--processes", "1", "--quiet"])
                self.assertEqual(code, 0, (commande, err))

    def test_aide_mentionne_les_dossiers(self) -> None:
        texte = aide("search")
        self.assertIn("--include MOTIF", texte)
        self.assertIn("--recursive", texte)
        self.assertIn("ou dossiers", texte)


class TestConfirmation(unittest.TestCase):
    """Terminal simulé : entrée standard interactive, seuil abaissé à 5 résultats."""

    def lancer(self, argv: List[str], saisie: str, interactif: bool = True, seuil: int = 5) -> Tuple[int, str, str]:
        from analyseur_logs import interaction

        with (
            mock.patch.object(interaction, "est_interactif", return_value=interactif),
            mock.patch.object(interaction, "SEUIL_RESULTATS", seuil),
            mock.patch.object(interaction, "SEUIL_ENTREES_COMPLETES", seuil),
            mock.patch.object(interaction, "PREMIERS", 2),
            mock.patch.object(sys, "stdin", io.StringIO(saisie)),
        ):
            return lancer(argv)

    def test_annuler_n_affiche_rien(self) -> None:
        code, out, err = self.lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"], "\n")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("10 résultats vont être affichés dans le terminal.", err)
        self.assertIn("affichage annulé : 10 résultats trouvés", err)

    def test_tout_afficher(self) -> None:
        code, out, err = self.lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"], "t\n")
        self.assertEqual((code, len(out.splitlines())), (0, 10))

    def test_seulement_les_premiers(self) -> None:
        code, out, err = self.lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"], "p\n")
        self.assertEqual(len(out.splitlines()), 2)  # les plus anciens
        self.assertIn("simple.log:1", out.splitlines()[0])

    def test_pas_de_question_sous_le_seuil_avec_yes_limit_count_ou_sortie_redirigee(self) -> None:
        base = ["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"]
        for options, interactif in (
            ([], False),
            (["--yes"], True),
            (["-y"], True),
            (["--limit", "5"], True),
            (["--count"], True),
            (["--regex", "ERROR"], True),
        ):
            code, out, err = self.lancer(base + options, "", interactif)
            self.assertEqual(code, 0, options)
            self.assertNotIn("vont être affichés", err, options)
            self.assertTrue(out, options)

    def test_limit_au_dessus_du_seuil_demande_le_nombre_reel(self) -> None:
        _, _, err = self.lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet", "--limit", "8"], "a\n")
        self.assertIn("8 résultats vont être affichés", err)

    def test_full_a_son_propre_seuil(self) -> None:
        from analyseur_logs import interaction

        with (
            mock.patch.object(interaction, "SEUIL_ENTREES_COMPLETES", 3),
            mock.patch.object(interaction, "est_interactif", return_value=True),
            mock.patch.object(sys, "stdin", io.StringIO("a\n")),
        ):
            _, out, err = lancer(
                ["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet", "--regex", "ERROR", "--full"]
            )
        self.assertEqual(out, "")
        self.assertIn("4 résultats vont être affichés", err)

    def test_csv_aussi(self) -> None:
        _, out, err = self.lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet", "--format", "csv"], "a\n")
        self.assertEqual(out, "")
        self.assertIn("vont être affichés", err)

    def test_anomalies_demande_une_fois_apres_le_seuil(self) -> None:
        argv = ["anomalies", EXEMPLE, RAFALE, SEQUENCE, "--processes", "1", "--quiet"]
        _, tout, _ = lancer(argv)
        total = len(tout.splitlines())
        code, out, err = self.lancer(argv, "\n", seuil=3)  # arrêter à la question
        self.assertEqual(len(out.splitlines()), 3)
        self.assertIn("3 détections déjà affichées", err)
        self.assertIn("affichage arrêté à votre demande après 3 détections", err)
        code, out, err = self.lancer(argv, "t\n", seuil=3)
        self.assertEqual(len(out.splitlines()), total)
        self.assertEqual(err.count("déjà affichées"), 1)  # une seule question
        code, out, err = self.lancer(argv + ["--yes"], "", seuil=3)
        self.assertEqual((len(out.splitlines()), "déjà affichées" in err), (total, False))
        code, out, err = self.lancer(argv, "", interactif=False, seuil=3)
        self.assertEqual(len(out.splitlines()), total)

    def test_anomalies_sous_le_seuil_aucune_question(self) -> None:
        _, _, err = self.lancer(["anomalies", EXEMPLE, SEQUENCE, "--processes", "1", "--quiet"], "", seuil=1000)
        self.assertNotIn("déjà affichées", err)

    def test_ctrl_c_pendant_la_question_code_130(self) -> None:
        class Interrompu:
            def readline(self) -> str:
                raise KeyboardInterrupt()

        from analyseur_logs import interaction

        with (
            mock.patch.object(interaction, "est_interactif", return_value=True),
            mock.patch.object(interaction, "SEUIL_RESULTATS", 5),
            mock.patch.object(sys, "stdin", Interrompu()),
        ):
            code, out, err = lancer(["search", EXEMPLE, SIMPLE, "--processes", "1", "--quiet"])
        self.assertEqual((code, out), (130, ""))
        self.assertIn("analyse annulée", err)

    def test_aide_mentionne_yes(self) -> None:
        self.assertIn("--yes", aide("search"))
        self.assertIn("--yes", aide("anomalies"))


class TestOptions(unittest.TestCase):
    def test_lire_date(self) -> None:
        self.assertEqual(lire_date("2026-10-28", "--from"), lire_date("2026-10-28 00:00:00", "--from"))
        self.assertEqual(
            lire_date("2026-10-28 12:30", "--from") - lire_date("2026-10-28", "--from"), (12 * 60 + 30) * 60 * 10**6
        )
        for fraction, micro in (("5", 500000), ("25", 250000), ("250", 250000), ("000123", 123)):
            self.assertEqual(lire_date("2026-10-28T12:00:00." + fraction, "--to") % 10**6, micro, fraction)

    def test_lire_date_refus(self) -> None:
        for texte in (
            "",
            "28/10",
            "2026-13-01",
            "2026-10-28 24:00",
            "20261028",
            "2026-10-28Z",
            "2026-10-28 12:00+02:00",
            "2026-1-5",
            " 2026-10-28",
            "2026-10-28\n",
        ):
            with self.assertRaises(ErreurConfig, msg=texte):
                lire_date(texte, "--from")

    def test_lire_taille(self) -> None:
        self.assertEqual(lire_taille("512M"), 512 * 2**20)
        self.assertEqual(lire_taille("2g"), 2 * 2**30)
        self.assertEqual(lire_taille("64K"), 65536)
        self.assertEqual(lire_taille("1000"), 1000)
        for texte in ("", "0", "-1", "1.5G", "M", "10T"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=texte):
                lire_taille(texte)

    def test_options_numeriques_refusees_par_argparse(self) -> None:
        for options in (["--limit", "0"], ["--limit", "x"], ["--processes", "-1"], ["--memory", "0"]):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    main(["search", EXEMPLE, SIMPLE] + options)
            self.assertEqual(ctx.exception.code, 2, options)

    def test_construire_demande(self) -> None:
        args = construire_parseur().parse_args(
            [
                "search",
                "p.json",
                "a.log",
                "--regex",
                "x",
                "-i",
                "--match",
                '{"exists": true}',
                "--rule",
                "r1",
                "--rule",
                "r2",
                "--fields",
                "a, b,,c",
                "--from",
                "2026-10-28",
            ]
        )
        d = construire_demande(args)
        self.assertEqual(d.match, {"all": [{"regex": "x", "ignore_case": True}, {"exists": True}]})
        self.assertEqual((d.regles, d.champs), (("r1", "r2"), ("a", "b", "c")))
        self.assertEqual(d.depuis, lire_date("2026-10-28", "--from"))
        self.assertIsNone(d.jusqua)
        self.assertIsNone(d.limite)

    def test_limite_demandee_plus_un(self) -> None:
        args = construire_parseur().parse_args(["search", "p.json", "a.log", "--limit", "5"])
        self.assertEqual(construire_demande(args).limite, 6)

    def test_demande_vide(self) -> None:
        d = construire_demande(construire_parseur().parse_args(["search", "p.json", "a.log"]))
        self.assertEqual(d, construire_demande(construire_parseur().parse_args(["search", "p.json", "b.log"])))
        self.assertIsNone(d.match)


COMMANDES = ("check", "search", "stats", "anomalies", "report")


def aide(*args: str, colonnes: str = "100") -> str:
    sortie = io.StringIO()
    with mock.patch.dict(os.environ, {"COLUMNS": colonnes}), contextlib.redirect_stdout(sortie):
        with contextlib.suppress(SystemExit):
            main(list(args) + ["--help"])
    return sortie.getvalue()


class TestAide(unittest.TestCase):
    def test_aide_generale_explique_le_principe_et_les_premiers_pas(self) -> None:
        texte = aide()
        for attendu in (
            "utilisation : sentinelle [-h] [--version] COMMANDE ...",
            "PROFIL",
            "COMMANDE",
            "Premiers pas",
            "sentinelle COMMANDE --help",
            "Codes de sortie",
            "profiles/exemple.json",
        ):
            self.assertIn(attendu, texte)
        for commande in COMMANDES:
            self.assertIn(commande, texte)

    def test_chaque_commande_a_description_exemples_et_arguments(self) -> None:
        for commande in COMMANDES:
            texte = aide(commande)
            self.assertIn("utilisation : sentinelle %s" % commande, texte, commande)
            self.assertIn("Exemple", texte, commande)
            self.assertIn("sentinelle %s profil" % commande, texte, commande)  # un exemple copiable
            self.assertIn("arguments obligatoires:", texte, commande)
            self.assertIn("profil", texte)
            self.assertIn("affiche cette aide et quitte", texte, commande)

    def test_aucun_mot_anglais_de_argparse(self) -> None:
        for commande in ("",) + COMMANDES:
            texte = aide(*([commande] if commande else []))
            for interdit in ("usage:", "positional arguments", "show this help", "options:", "optional arguments"):
                self.assertNotIn(interdit, texte, commande)

    def test_options_regroupees_par_theme(self) -> None:
        texte = aide("search")
        titres = [
            "arguments obligatoires:",
            "critère de sélection",
            "résultat:",
            "période",
            "performance:",
            "affichage:",
        ]
        positions = [texte.index(t) for t in titres]
        self.assertEqual(positions, sorted(positions))  # le critère et le résultat avant les réglages
        self.assertIn("anomalies", aide("anomalies"))
        self.assertIn("rapport:", aide("report"))
        self.assertIn("statistiques (facultatif", aide("stats"))

    def test_toutes_les_options_sont_expliquees(self) -> None:
        for commande in COMMANDES:
            parseur = construire_parseur()
            sous = [a for a in parseur._actions if a.dest == "commande"][0].choices[commande]
            for action in sous._actions:
                if action.option_strings or action.dest in ("profil", "fichiers"):
                    self.assertTrue(action.help, (commande, action.option_strings))

    def test_largeur_etroite_sans_erreur(self) -> None:
        for commande in COMMANDES:
            self.assertIn("Exemple", aide(commande, colonnes="60"))

    def test_erreurs_courantes_en_francais(self) -> None:
        cas = (
            (["zzz"], "choix invalide"),
            (["search"], "arguments obligatoires manquants : profil, fichier"),
            (["search", EXEMPLE, SIMPLE, "--nope"], "arguments non reconnus : --nope"),
            (["search", EXEMPLE, SIMPLE, "--limit"], "une valeur est attendue"),
            (["search", EXEMPLE, SIMPLE, "--limit", "0"], "entier ≥ 1 attendu"),
        )
        for argv, attendu in cas:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    main(argv)
            self.assertEqual(ctx.exception.code, 2, argv)
            self.assertIn(attendu, err.getvalue(), argv)
            self.assertIn("utilisation :", err.getvalue())
            self.assertIn("erreur :", err.getvalue())

    def erreur(self, *argv: str) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                main(list(argv))
        self.assertEqual(ctx.exception.code, 2, argv)
        return err.getvalue()

    def test_tiret_en_trop_devant_la_commande(self) -> None:
        for argv, voulu in (("-search", "search"), ("--stats", "stats"), ("-anomalie", "anomalies")):
            texte = self.erreur(argv)
            self.assertIn("n'est pas une option : les commandes s'écrivent sans tiret", texte, argv)
            self.assertIn(
                "Vouliez-vous écrire « %s » ?" % voulu if argv != "-anomalie" else "Vouliez-vous dire « anomalies » ?",
                texte,
                argv,
            )

    def test_faute_de_frappe_dans_la_commande(self) -> None:
        texte = self.erreur("serach", "p.json", "a.log")
        self.assertIn("choix invalide : 'serach'", texte)
        self.assertIn("Vouliez-vous dire « search » ?", texte)
        self.assertNotIn("Commandes disponibles", texte)  # la liste n'est pas répétée
        self.assertNotIn("Vouliez-vous", self.erreur("xyz"))

    def test_commande_manquante_liste_les_commandes(self) -> None:
        texte = self.erreur()
        self.assertIn("arguments obligatoires manquants : COMMANDE", texte)
        self.assertIn(
            "Commandes disponibles : check, profils, run, search, stats, anomalies, pre-analyse, report", texte
        )
        self.assertIn("Aide : sentinelle -h", texte)

    def test_aide_indiquee_pour_la_sous_commande(self) -> None:
        self.assertIn("Aide : sentinelle search -h", self.erreur("search"))

    def test_faute_de_frappe_dans_une_option(self) -> None:
        texte = self.erreur("search", EXEMPLE, SIMPLE, "--limite", "3")
        self.assertIn("arguments non reconnus : --limite (Vouliez-vous dire « --limit » ?)", texte)
        self.assertIn("sentinelle search : erreur", texte)
        self.assertIn("arguments non reconnus : --zzzzzz", self.erreur("search", EXEMPLE, SIMPLE, "--zzzzzz"))

    def test_traduction_messages(self) -> None:
        from analyseur_logs.aide import traduire_erreur

        self.assertEqual(traduire_erreur("message déjà en français"), "message déjà en français")
        self.assertEqual(
            traduire_erreur("argument --top: expected one argument"), "argument --top : une valeur est attendue"
        )
        self.assertEqual(
            traduire_erreur("argument --format: invalid choice: 'x' (choose from 'texte', 'csv')"),
            "argument --format : choix invalide : 'x' (choix possibles : 'texte', 'csv')",
        )
        self.assertEqual(
            traduire_erreur("argument --top: invalid int value: 'x'"), "argument --top : valeur invalide : 'x'"
        )
        self.assertEqual(
            traduire_erreur("argument --color: not allowed with argument --no-color"),
            "argument --color : incompatible avec --no-color",
        )
        self.assertEqual(
            traduire_erreur("argument --limit: entier ≥ 1 attendu (reçu « 0 »)"),
            "argument --limit: entier ≥ 1 attendu (reçu « 0 »)",
        )  # déjà en français : inchangé


class TestModuleExecutable(unittest.TestCase):
    def executer(self, *args: str) -> "subprocess.CompletedProcess[str]":
        env = dict(os.environ)
        env["PYTHONPATH"] = os.path.join(RACINE, "src")
        return subprocess.run(
            [sys.executable, "-m", "analyseur_logs"] + list(args),
            cwd=RACINE,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
        )

    def test_valide_code_0(self) -> None:
        r = self.executer("check", EXEMPLE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("profil valide", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_invalide_code_2(self) -> None:
        r = self.executer("check", INVALIDE)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("version", r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_introuvable_code_2(self) -> None:
        r = self.executer("check", os.path.join(RACINE, "n_existe_pas.json"))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_sans_argument_code_2(self) -> None:
        r = self.executer()
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)


class TestLanceur(unittest.TestCase):
    LANCEUR = os.path.join(RACINE, "sentinelle")

    def lancer(self, *args: str, lanceur: str = "") -> "subprocess.CompletedProcess[str]":
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}  # le lanceur ne doit pas en dépendre
        return subprocess.run(
            [sys.executable, lanceur or self.LANCEUR] + list(args),
            cwd=tempfile.gettempdir(),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
        )

    def test_check_sans_pythonpath_depuis_un_autre_dossier(self) -> None:
        r = self.lancer("check", EXEMPLE)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("profil valide", r.stdout)

    def test_lecture_en_parallele_spawn(self) -> None:
        r = self.lancer("anomalies", EXEMPLE, RAFALE, SEQUENCE, "--processes", "2", "--quiet")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rafale-erreurs", r.stdout)

    def test_code_de_sortie_et_lien_symbolique(self) -> None:
        self.assertEqual(self.lancer("check", os.path.join(RACINE, "absent.json")).returncode, 2)
        with tempfile.TemporaryDirectory() as tmp:
            lien = os.path.join(tmp, "al")
            try:
                os.symlink(self.LANCEUR, lien)
            except (OSError, NotImplementedError):
                self.skipTest("liens symboliques indisponibles")
            self.assertEqual(self.lancer("check", EXEMPLE, lanceur=lien).returncode, 0)

    def test_sans_argument_code_2(self) -> None:
        r = self.lancer()
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)


class TestGardeMain(unittest.TestCase):
    def test_import_ne_lance_pas_la_cli(self) -> None:
        sys.modules.pop("analyseur_logs.__main__", None)
        try:
            with mock.patch.object(sys, "argv", ["x"]):
                module = importlib.import_module("analyseur_logs.__main__")
        finally:
            sys.modules.pop("analyseur_logs.__main__", None)
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()

"""Profil retrouvé par son nom : variable SENTINELLE_PROFILS, chemin inchangé, commande `profils`."""

import contextlib
import io
import os
import shutil
import tempfile
import unittest
from typing import Dict, Tuple
from unittest import mock

from analyseur_logs.cli import main
from analyseur_logs.config import ErreurConfig
from analyseur_logs.edition_profil import cible_modifiable
from analyseur_logs.profils import VARIABLE, dossiers_profils, lister_profils, resoudre_profil

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


def lancer(argv: list, environnement: Dict[str, str]) -> Tuple[int, str, str]:
    sortie, erreur = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, environnement, clear=False):
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
            code = main(argv)
    return code, sortie.getvalue(), erreur.getvalue()


class TestProfils(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.a = os.path.join(self.tmp, "a")
        self.b = os.path.join(self.tmp, "b")
        os.mkdir(self.a)
        os.mkdir(self.b)
        shutil.copy(EXEMPLE, os.path.join(self.a, "mon-app.json"))
        shutil.copy(EXEMPLE, os.path.join(self.b, "mon-app.json"))
        shutil.copy(EXEMPLE, os.path.join(self.b, "autre.json"))
        self.env = {VARIABLE: os.pathsep.join([self.a, self.b])}

    def test_dossiers(self) -> None:
        self.assertEqual(dossiers_profils({}), [])
        self.assertEqual(dossiers_profils({VARIABLE: ""}), [])
        self.assertEqual(dossiers_profils({VARIABLE: os.pathsep.join(["/x", "", " ", "/y"])}), ["/x", "/y"])

    def test_nom_trouve_dans_le_premier_dossier(self) -> None:
        self.assertEqual(resoudre_profil("mon-app", self.env), os.path.join(self.a, "mon-app.json"))
        self.assertEqual(resoudre_profil("autre", self.env), os.path.join(self.b, "autre.json"))

    def test_chemin_inchange(self) -> None:
        self.assertEqual(resoudre_profil(EXEMPLE, {}), EXEMPLE)
        self.assertEqual(resoudre_profil("inconnu.json", self.env), "inconnu.json")  # .json : un chemin
        self.assertEqual(resoudre_profil("sous/dossier", self.env), "sous/dossier")

    def test_nom_introuvable(self) -> None:
        with self.assertRaises(ErreurConfig) as c:
            resoudre_profil("absent", self.env)
        self.assertIn("introuvable", str(c.exception))
        self.assertIn(self.a, str(c.exception))
        with self.assertRaises(ErreurConfig) as c:
            resoudre_profil("absent", {})
        self.assertIn(VARIABLE, str(c.exception))

    def test_liste_et_masquage(self) -> None:
        profils = lister_profils(self.env)
        self.assertEqual([p[0] for p in profils], ["mon-app", "autre", "mon-app"])
        self.assertIsNone(profils[0][2])
        self.assertEqual(profils[2][2], os.path.join(self.a, "mon-app.json"))
        self.assertEqual(lister_profils({VARIABLE: os.path.join(self.tmp, "absent")}), [])

    def test_suffixe_en_majuscules(self) -> None:
        majuscules = os.path.join(self.b, "Maj.JSON")
        shutil.copy(EXEMPLE, majuscules)
        for nom, chemin, masque in lister_profils(self.env):
            if masque is None:
                self.assertEqual(resoudre_profil(nom, self.env), chemin)  # tout profil listé se retrouve
        self.assertEqual(resoudre_profil("Maj", self.env), majuscules)
        self.assertEqual(cible_modifiable("Maj", self.env), (majuscules, ""))

    def test_liste_dans_l_ordre_des_noms_de_fichier(self) -> None:
        for nom in ("a.json", "a-b.json"):
            shutil.copy(EXEMPLE, os.path.join(self.a, nom))
        env = {VARIABLE: self.a}
        self.assertEqual([n for n, _, _ in lister_profils(env)], ["a-b", "a", "mon-app"])

    def test_deux_casses_du_suffixe(self) -> None:
        for suffixe in (".JSON", ".json"):
            shutil.copy(EXEMPLE, os.path.join(self.b, "deux" + suffixe))
        if sum(n.startswith("deux") for n in os.listdir(self.b)) < 2:
            self.skipTest("système de fichiers insensible à la casse")
        minuscules = os.path.join(self.b, "deux.json")
        self.assertEqual(resoudre_profil("deux", self.env), minuscules)
        self.assertEqual([c for n, c, m in lister_profils(self.env) if n == "deux" and m is None], [minuscules])

    def test_cli_check_par_nom(self) -> None:
        code, out, err = lancer(["check", "autre"], self.env)
        self.assertEqual(code, 0, err)
        self.assertIn("profil valide", out)

    def test_cli_nom_inconnu(self) -> None:
        code, out, err = lancer(["check", "absent"], self.env)
        self.assertEqual(code, 2)
        self.assertIn("introuvable", err)

    def test_cli_commande_profils(self) -> None:
        code, out, err = lancer(["profils"], self.env)
        self.assertEqual(code, 0, err)
        self.assertIn("autre", out)
        self.assertIn("masqué par", out)
        code, out, err = lancer(["profils"], {VARIABLE: ""})
        self.assertEqual(code, 0)
        self.assertIn("aucun dossier de profils", out)


class TestAncienneVariable(unittest.TestCase):
    """`ANALYSEUR_LOGS_PROFILS`, nom d'avant le renommage en Sentinelle : lu si `SENTINELLE_PROFILS` manque."""

    def test_repli_et_priorite(self) -> None:
        from analyseur_logs.profils import ANCIENNE_VARIABLE

        self.assertEqual(dossiers_profils({ANCIENNE_VARIABLE: "/vieux"}), ["/vieux"])
        self.assertEqual(dossiers_profils({ANCIENNE_VARIABLE: "/vieux", VARIABLE: "/neuf"}), ["/neuf"])
        self.assertEqual(dossiers_profils({ANCIENNE_VARIABLE: "/vieux", VARIABLE: ""}), [])  # la nouvelle, même vide

    def test_avertissement(self) -> None:
        from analyseur_logs.profils import ANCIENNE_VARIABLE, avertissement_ancienne_variable

        message = avertissement_ancienne_variable({ANCIENNE_VARIABLE: "/vieux"}) or ""
        self.assertIn("renommez-la SENTINELLE_PROFILS", message)
        self.assertIsNone(avertissement_ancienne_variable({ANCIENNE_VARIABLE: "/vieux", VARIABLE: "/neuf"}))
        self.assertIsNone(avertissement_ancienne_variable({}))

    def test_cli_avertit_seulement_pour_un_nom(self) -> None:
        from analyseur_logs.profils import ANCIENNE_VARIABLE

        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "p.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            sans_neuve = {k: v for k, v in os.environ.items() if k != VARIABLE}
            sans_neuve[ANCIENNE_VARIABLE] = tmp
            with mock.patch.dict(os.environ, sans_neuve, clear=True):
                _, _, err = lancer(["check", "p"], {})
                self.assertIn("attention : %s est l'ancien nom" % ANCIENNE_VARIABLE, err)
                self.assertIn("p.json", err)  # le profil a bien été trouvé par l'ancien nom (JSON vide refusé)
                _, _, err = lancer(["check", os.path.join(tmp, "p.json")], {})
                self.assertNotIn("ancien nom", err)
                _, _, err = lancer(["profils"], {})
                self.assertIn("ancien nom", err)


class TestRaisonSansProfil(unittest.TestCase):
    def test_trois_cas_et_aucun(self) -> None:
        from analyseur_logs.profils import raison_sans_profil

        with tempfile.TemporaryDirectory() as tmp:
            for env, attendu in (
                ({}, "n'est pas définie"),
                ({"SENTINELLE_PROFILS": ""}, "n'est pas définie"),
                ({"SENTINELLE_PROFILS": os.path.join(tmp, "absent")}, "dossier introuvable"),
                ({"SENTINELLE_PROFILS": tmp}, "aucun profil (*.json)"),
            ):
                message = raison_sans_profil(env) or ""
                self.assertIn(attendu, message, env)
                self.assertIn("lecture seule dans l'onglet Règles", message)
            with open(os.path.join(tmp, "p.json"), "w") as f:
                f.write("{}")
            self.assertIsNone(raison_sans_profil({"SENTINELLE_PROFILS": tmp}))


if __name__ == "__main__":
    unittest.main()

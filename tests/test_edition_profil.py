"""Tests de analyseur_logs.edition_profil (texte recomposé, saisies typées, enregistrement sûr)."""

import datetime
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from analyseur_logs.config import charger_profil_texte
from analyseur_logs.edition_profil import (
    Conflit,
    ErreurEdition,
    cible_modifiable,
    depuis_editeur,
    enregistrer,
    nom_sauvegarde,
    portee_regles,
    recomposer,
    scalaire,
)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
QUAND = datetime.datetime(2026, 12, 22, 3, 4, 5)


def lire(chemin: str) -> str:
    with open(chemin, encoding="utf-8") as f:
        return f.read()


def sha(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


class TestRecomposer(unittest.TestCase):
    def setUp(self) -> None:
        self.texte = lire(EXEMPLE)
        self.regles = json.loads(self.texte)["rules"]

    def test_sans_changement_identique_octet_pour_octet(self) -> None:
        self.assertEqual(recomposer(self.texte, self.regles), self.texte)

    def test_regle_modifiee_seule_reecrite(self) -> None:
        regles = [dict(r) for r in self.regles]
        regles[2]["name"] = "erreur-tres-lente"
        nouveau = recomposer(self.texte, regles)
        self.assertEqual(json.loads(nouveau)["rules"], regles)
        # Les autres règles gardent leur texte exact (mise en forme d'origine sur plusieurs lignes).
        d, f, portees = portee_regles(self.texte)
        self.assertIn(self.texte[portees[0][0] : portees[0][1]], nouveau)
        self.assertIn(self.texte[portees[5][0] : portees[5][1]], nouveau)
        self.assertIn('    {\n      "name": "erreur-tres-lente",\n      "match": {"all": [', nouveau)
        self.assertEqual(nouveau[:d], self.texte[:d])  # tout ce qui précède « rules » est intact
        self.assertTrue(nouveau.endswith(self.texte[f:]))  # et tout ce qui suit
        charger_profil_texte(nouveau)

    def test_regle_modifiee_ecrite_comme_les_exemples(self) -> None:
        # Une valeur changée dans une condition imbriquée et des champs extraits renommés : seules ces lignes
        # changent, la règle garde sa mise en forme sur plusieurs lignes.
        regles = json.loads(self.texte)["rules"]
        regles[2]["match"]["all"][1]["gte"] = "2s"
        regles[1]["fields"]["code"]["type"] = "str"
        nouveau = recomposer(self.texte, regles)
        differences = [(a, b) for a, b in zip(self.texte.splitlines(), nouveau.splitlines()) if a != b]
        self.assertEqual(len(self.texte.splitlines()), len(nouveau.splitlines()))
        self.assertEqual(
            [b.strip() for _, b in differences],
            [
                r'"code": {"source": "message", "regex": "code=(?P<v>\\S+)", "type": "str"}',
                '{"field": "duree", "gte": "2s"},',
            ],
        )

    def test_ajout_suppression_ordre(self) -> None:
        nouvelle = {"name": "nouvelle", "match": {"contains": "é"}}
        regles = [self.regles[1], self.regles[0], nouvelle] + self.regles[3:]
        nouveau = recomposer(self.texte, regles)
        self.assertEqual(json.loads(nouveau)["rules"], regles)
        self.assertIn('"match": {"contains": "é"}', nouveau)  # pas d'échappement é
        charger_profil_texte(nouveau)

    def test_tableau_vide_puis_rempli(self) -> None:
        vide = recomposer(self.texte, [])
        self.assertIn('"rules": []', vide)
        self.assertEqual(json.loads(vide)["rules"], [])
        rempli = recomposer(vide, [{"name": "a", "match": {"contains": "x"}}])
        self.assertEqual(json.loads(rempli)["rules"], [{"name": "a", "match": {"contains": "x"}}])
        self.assertIn('\n    {\n      "name": "a",', rempli)

    def test_rules_en_derniere_cle_sur_une_ligne(self) -> None:
        texte = '{"version": 1, "name": "x", "start_line": "^", "rules": [{"name": "a", "match": {"contains": "x"}}]}'
        nouveau = recomposer(texte, [{"name": "b", "match": {"contains": "y"}}])
        self.assertEqual(json.loads(nouveau)["rules"], [{"name": "b", "match": {"contains": "y"}}])
        self.assertTrue(nouveau.startswith('{"version": 1, "name": "x", "start_line": "^", "rules": ['))

    def test_crlf_bom_et_fin_sans_saut(self) -> None:
        texte = "﻿" + self.texte.rstrip("\n").replace("\n", "\r\n")
        regles = self.regles[:2] + [{"name": "n", "match": {"contains": "z"}}]
        nouveau = recomposer(texte, regles)
        self.assertTrue(nouveau.startswith("﻿{"))
        self.assertFalse(nouveau.endswith("\n"))
        self.assertNotIn("\n", nouveau.replace("\r\n", ""))  # aucun \n isolé
        self.assertEqual(json.loads(nouveau[1:])["rules"], regles)

    def test_un_et_un_point_zero_distingues(self) -> None:
        texte = '{"rules": [{"name": "a", "match": {"field": "c", "equals": 1}}]}'
        nouveau = recomposer(texte, [{"name": "a", "match": {"field": "c", "equals": 1.0}}])
        self.assertIn('"equals": 1.0', nouveau)

    def test_textes_inutilisables(self) -> None:
        for texte in ("", "[1]", '{"name": "x"}', '{"rules": [1,', '{"rules": {"a": 1}}'):
            with self.assertRaises(ErreurEdition, msg=texte):
                recomposer(texte, [])


class TestSaisies(unittest.TestCase):
    def setUp(self) -> None:
        self.profil = charger_profil_texte(lire(EXEMPLE))

    def test_scalaire_selon_le_type(self) -> None:
        self.assertEqual(scalaire("500", "int"), 500)
        self.assertEqual(scalaire(" 500 ", "str"), " 500 ")
        self.assertEqual(scalaire("0,5", "float"), 0.5)
        self.assertEqual(scalaire("2s", "duration"), "2s")
        self.assertEqual(scalaire("2", "duration"), 2)
        self.assertEqual(scalaire("abc", "int"), "abc")  # refusé ensuite par la validation, avec son chemin
        self.assertEqual(scalaire("1.5", None), 1.5)
        self.assertEqual(scalaire("2026-12-22", "date"), "2026-12-22")
        # Jamais Infinity / NaN dans le JSON écrit, ni d'erreur sur un entier géant : la saisie reste un texte.
        self.assertEqual(scalaire("1e999", "float"), "1e999")
        self.assertEqual(scalaire("1e999", None), "1e999")
        self.assertEqual(scalaire("nan", "float"), "nan")
        geant = "9" * 5000
        self.assertEqual(scalaire(geant, "int"), geant)  # texte : limite de conversion des grands entiers (3.11+)

    def test_conditions_converties(self) -> None:
        regles = [
            {
                "name": "x",
                "match": {
                    "all": [
                        {"feuille": {"field": "code", "op": "gte", "valeur": "500"}},
                        {"feuille": {"field": "duree", "op": "gt", "valeur": "2s"}},
                        {
                            "not": {
                                "feuille": {
                                    "field": "message",
                                    "op": "contains",
                                    "valeur": "Timeout",
                                    "ignore_case": True,
                                }
                            }
                        },
                        {"feuille": {"field": "", "op": "regex", "valeur": "ERR"}},
                        {"feuille": {"field": "level", "op": "in", "valeur": "WARN\n\nERROR\n"}},
                        {"feuille": {"field": "req_id", "op": "exists", "valeur": "false"}},
                        {"any": [{"field": "host", "equals": "deja-dans-la-grammaire"}]},
                    ]
                },
            }
        ]
        attendu = [
            {
                "name": "x",
                "match": {
                    "all": [
                        {"field": "code", "gte": 500},
                        {"field": "duree", "gt": "2s"},
                        {"not": {"field": "message", "contains": "Timeout", "ignore_case": True}},
                        {"regex": "ERR"},
                        {"field": "level", "in": ["WARN", "ERROR"]},
                        {"field": "req_id", "exists": False},
                        {"any": [{"field": "host", "equals": "deja-dans-la-grammaire"}]},
                    ]
                },
            }
        ]
        self.assertEqual(depuis_editeur(regles, self.profil), attendu)

    def test_champ_extrait_par_une_regle_editee(self) -> None:
        regles = [
            {
                "name": "e",
                "match": {"contains": "n="},
                "action": "extract",
                "fields": {"n": {"source": "message", "regex": "n=(?P<v>\\d+)", "type": "int"}},
            },
            {
                "name": "s",
                "kind": "sequence",
                "mode": "missing",
                "within": "1s",
                "first": {"feuille": {"field": "n", "op": "equals", "valeur": "3"}},
                "then": {"feuille": {"field": "n", "op": "equals", "valeur": "4"}},
            },
        ]
        resultat = depuis_editeur(regles, self.profil)
        self.assertEqual(resultat[1]["first"], {"field": "n", "equals": 3})
        self.assertEqual(resultat[1]["then"], {"field": "n", "equals": 4})
        self.assertEqual(resultat[0], regles[0])  # sans condition à convertir : inchangée

    def test_groupes_de_l_editeur(self) -> None:
        f = lambda v: {"feuille": {"field": "level", "op": "equals", "valeur": v}}
        g = lambda op, *e: {"groupe": {"op": op, "enfants": list(e)}}
        cas = [
            (g("all", f("A")), {"field": "level", "equals": "A"}),  # une seule condition : sans groupe
            (g("all", f("A"), f("B")), {"all": [{"field": "level", "equals": "A"}, {"field": "level", "equals": "B"}]}),
            (g("not", f("A")), {"not": {"field": "level", "equals": "A"}}),
            (
                g("not", f("A"), f("B")),
                {"not": {"all": [{"field": "level", "equals": "A"}, {"field": "level", "equals": "B"}]}},
            ),
            (g("all", g("any", f("A"))), {"any": [{"field": "level", "equals": "A"}]}),  # seule la racine s'efface
            (g("any"), {"any": []}),  # groupe vide : refusé ensuite par la validation, avec son chemin
        ]
        for saisie, attendu in cas:
            self.assertEqual(depuis_editeur([{"name": "x", "match": saisie}], self.profil)[0]["match"], attendu)

    def test_action_posee_ou_retiree_selon_les_champs(self) -> None:
        champs = {"n": {"regex": "n=(?P<v>\\d+)", "type": "int"}}
        regle = lambda **k: dict({"_editeur": True, "name": "x", "match": {"contains": "a"}}, **k)
        self.assertEqual(
            depuis_editeur([regle(fields=champs)], self.profil)[0],
            {"name": "x", "match": {"contains": "a"}, "action": "extract", "fields": champs},
        )
        self.assertEqual(
            depuis_editeur([regle(action="extract", fields={})], self.profil)[0],
            {"name": "x", "match": {"contains": "a"}},
        )
        # Une autre action (inconnue ici) n'est jamais retirée en silence : la validation la jugera.
        self.assertEqual(
            depuis_editeur([regle(action="autre", fields={})], self.profil)[0],
            {"name": "x", "match": {"contains": "a"}, "action": "autre"},
        )
        # Sans marque de l'éditeur (règle en JSON), rien n'est touché.
        self.assertEqual(
            depuis_editeur([{"name": "x", "match": {"contains": "a"}, "fields": {}}], self.profil)[0],
            {"name": "x", "match": {"contains": "a"}, "fields": {}},
        )

    def test_formes_abimees_laissees_a_la_validation(self) -> None:
        regles = [3, {"name": "x", "match": {"feuille": {"op": 1}}}, {"name": "y", "match": {"feuille": "a"}}]
        self.assertEqual(
            depuis_editeur(regles, self.profil),
            [3, {"name": "x", "match": {"op": 1}}, {"name": "y", "match": {"feuille": "a"}}],
        )


class TestEnregistrement(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dossier = os.path.join(self.tmp.name, "profils")
        os.mkdir(self.dossier)
        self.chemin = os.path.join(self.dossier, "exemple.json")
        shutil.copy(EXEMPLE, self.chemin)
        with open(self.chemin, "rb") as f:
            self.origine = f.read()
        self.env = {"SENTINELLE_PROFILS": self.dossier}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cible_par_nom_ou_par_chemin_connu(self) -> None:
        self.assertEqual(cible_modifiable("exemple", self.env), (self.chemin, ""))
        # Le chemin d'un profil des dossiers, même écrit autrement : modifiable, chemin de la liste rendu.
        autrement = os.path.join(self.dossier, ".", "exemple.json")
        self.assertEqual(cible_modifiable(autrement, self.env), (self.chemin, ""))
        self.assertIn("lecture seule", cible_modifiable("absent", self.env)[1])
        self.assertIn("lecture seule", cible_modifiable("exemple", {})[1])
        self.assertIn("lecture seule", cible_modifiable(self.chemin, {})[1])

    def test_nom_avant_chemin(self) -> None:
        # Un fichier « exemple » dans le dossier courant du serveur ne fait pas passer le nom pour un chemin.
        courant = os.getcwd()
        os.chdir(self.tmp.name)
        try:
            open("exemple", "w").close()
            self.assertEqual(cible_modifiable("exemple", self.env), (self.chemin, ""))
        finally:
            os.chdir(courant)

    def test_chemin_hors_des_dossiers(self) -> None:
        ailleurs = os.path.join(self.tmp.name, "ailleurs.json")
        shutil.copy(self.chemin, ailleurs)
        chemin, raison = cible_modifiable(ailleurs, self.env)
        self.assertIsNone(chemin)
        self.assertIn("SENTINELLE_PROFILS=%s" % self.tmp.name, raison)
        self.assertIn("« ailleurs »", raison)

    def test_lien_vers_un_profil_des_dossiers(self) -> None:
        lien = os.path.join(self.tmp.name, "lien.json")
        os.symlink(self.chemin, lien)
        self.assertEqual(cible_modifiable(lien, self.env), (self.chemin, ""))  # écrit le fichier de la liste

    def test_raison_dit_comment_faire(self) -> None:
        self.assertIn("n'est pas défini", cible_modifiable("exemple", {})[1])
        self.assertIn("« absent » n'est dans aucun dossier", cible_modifiable("absent", self.env)[1])

    def test_profil_masque_refuse(self) -> None:
        autre = os.path.join(self.tmp.name, "premier")
        os.mkdir(autre)
        shutil.copy(EXEMPLE, os.path.join(autre, "exemple.json"))
        env = {"SENTINELLE_PROFILS": os.pathsep.join([autre, self.dossier])}
        self.assertEqual(cible_modifiable("exemple", env), (os.path.join(autre, "exemple.json"), ""))

    @unittest.skipIf(os.name != "posix", "liens symboliques")
    def test_lien_symbolique_refuse(self) -> None:
        os.symlink(self.chemin, os.path.join(self.dossier, "lien.json"))
        self.assertIn("lien symbolique", cible_modifiable("lien", self.env)[1])

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "droits POSIX (root écrit partout)")
    def test_lecture_seule(self) -> None:
        os.chmod(self.chemin, 0o444)
        self.assertIn("pas le droit", cible_modifiable("exemple", self.env)[1])

    def test_enregistre_avec_sauvegarde(self) -> None:
        nouveau = self.origine.decode("utf-8").replace("exemple-fictif", "exemple-modifie")
        empreinte, sauvegarde, avertissements = enregistrer(self.chemin, nouveau, sha(self.origine), QUAND)
        self.assertEqual(sauvegarde, self.chemin + ".2026-12-22-0304.bak")
        with open(sauvegarde, "rb") as f:
            self.assertEqual(f.read(), self.origine)
        self.assertEqual(lire(self.chemin), nouveau)
        self.assertEqual(empreinte, sha(nouveau.encode("utf-8")))
        self.assertEqual(sorted(os.listdir(self.dossier)), ["exemple.json", "exemple.json.2026-12-22-0304.bak"])
        # Même minute : deuxième sauvegarde distincte ; les .bak ne sont pas des profils listés.
        _, deuxieme, _ = enregistrer(self.chemin, nouveau + " ", empreinte, QUAND)
        self.assertEqual(deuxieme, self.chemin + ".2026-12-22-0304-2.bak")
        self.assertEqual(nom_sauvegarde(self.chemin, QUAND), self.chemin + ".2026-12-22-0304-3.bak")
        self.assertEqual(cible_modifiable("exemple", self.env), (self.chemin, ""))

    def test_conflit(self) -> None:
        with self.assertRaises(Conflit):
            enregistrer(self.chemin, "{}", sha(b"autre chose"), QUAND)
        with open(self.chemin, "rb") as f:
            self.assertEqual(f.read(), self.origine)
        self.assertEqual(os.listdir(self.dossier), ["exemple.json"])

    def test_echec_d_ecriture_laisse_l_original(self) -> None:
        with mock.patch("analyseur_logs.edition_profil.os.replace", side_effect=OSError(28, "No space left")):
            with self.assertRaises(ErreurEdition) as contexte:
                enregistrer(self.chemin, "{}", sha(self.origine), QUAND)
        self.assertIn("No space left", str(contexte.exception))
        with open(self.chemin, "rb") as f:
            self.assertEqual(f.read(), self.origine)
        self.assertEqual(os.listdir(self.dossier), ["exemple.json"])  # ni temporaire ni copie .bak

    def test_bom_d_origine_conserve(self) -> None:
        with open(self.chemin, "wb") as f:
            f.write(b"\xef\xbb\xbf" + self.origine)
        enregistrer(self.chemin, self.origine.decode("utf-8"), sha(b"\xef\xbb\xbf" + self.origine), QUAND)
        with open(self.chemin, "rb") as f:
            self.assertEqual(f.read(), b"\xef\xbb\xbf" + self.origine)

    def test_trop_gros(self) -> None:
        with self.assertRaises(ErreurEdition):
            enregistrer(self.chemin, "x" * (1024 * 1024 + 1), sha(self.origine), QUAND)


if __name__ == "__main__":
    unittest.main()

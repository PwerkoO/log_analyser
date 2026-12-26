"""Tests de analyseur_logs.travaux : travail en arrière-plan, un à la fois, et recherche rangée dans un cahier."""

import os
import tempfile
import threading
import unittest
from typing import Any, List
from unittest import mock

from analyseur_logs.config import ErreurConfig, ErreurValidation
from analyseur_logs.demandes import formulaire_preanalyse, formulaire_recherche
from analyseur_logs.ordre import Progression, Reglages
from analyseur_logs.pagination import Cahier
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurProcessus, ErreurTri
from analyseur_logs.relecture import RelectureAnnulee
from analyseur_logs.erreurs import (
    CODE_CONFIG_INVALIDE,
    CODE_ECRITURE,
    CODE_INTERNE,
    CODE_LECTURE,
    CODE_OK,
    classer_erreur,
)
from analyseur_logs.travaux import (
    ANNULE,
    ERREUR,
    MAX_AVERTISSEMENTS,
    TERMINE,
    Contexte,
    Occupe,
    ResultatFerme,
    Travaux,
    tache_preanalyse,
    tache_recherche,
)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFIL = os.path.join(RACINE, "profiles", "exemple.json")
SIMPLE = os.path.join(RACINE, "tests", "fixtures", "simple.log")
MULTI = os.path.join(RACINE, "tests", "fixtures", "multilignes.log")
UN_PROCESSUS = Reglages(processus=1)


def attendre(travail: Any) -> None:
    travail.join(10)
    assert not travail.is_alive(), "travail bloqué"


class TestClasserErreur(unittest.TestCase):
    def test_cas(self) -> None:
        cas = [
            (ErreurConfig("p.json", [ErreurValidation("rules[0]", "inconnue")]), CODE_CONFIG_INVALIDE, "rules[0]"),
            (ErreurLecture("a.log", "introuvable"), CODE_LECTURE, "lecture impossible"),
            (ErreurTri("plus de place"), CODE_ECRITURE, "disque des fichiers temporaires"),
            (ErreurProcessus("fils mort"), CODE_ECRITURE, "fils mort"),
            (PermissionError(13, "Permission denied"), CODE_ECRITURE, "erreur de fichier"),
            (KeyboardInterrupt(), 130, "annulée"),
        ]
        for erreur, code, extrait in cas:
            c = classer_erreur(erreur)
            self.assertIsNotNone(c, erreur)
            self.assertEqual(c.code, code, erreur)
            self.assertIn(extrait, " ".join(c.lignes))
        self.assertEqual(classer_erreur(ArretStrict("a.log", 3, "r", "détail", "x")).code, 3)

    def test_conseils_de_la_ligne_de_commande_seulement_pour_la_cli(self) -> None:
        for erreur, option in ((ErreurTri("plein"), "--tmp-dir"), (ErreurProcessus("mort"), "--processes 1")):
            self.assertNotIn("--", " ".join(classer_erreur(erreur).lignes))  # page : aucune option
            self.assertIn(option, " ".join(classer_erreur(erreur, conseils_cli=True).lignes))

    def test_inattendues(self) -> None:
        self.assertIsNone(classer_erreur(ValueError("bug")))
        self.assertIsNone(classer_erreur(BrokenPipeError()))


class Fermable:
    def __init__(self) -> None:
        self.fermetures = 0

    def fermer(self) -> str:
        self.fermetures += 1
        return ""


class TestTravaux(unittest.TestCase):
    def test_succes_et_etat(self) -> None:
        travaux = Travaux()

        def fonction(ctx: Contexte) -> str:
            ctx.progression(Progression("lecture", octets_lus=5, octets_total=10))
            ctx.avertir("attention")
            ctx.avertir("attention")  # doublon ignoré
            return "fait"

        travail = travaux.lancer("essai", fonction)
        attendre(travail)
        etat = travail.etat()
        self.assertEqual((etat["statut"], etat["code"], etat["nature"]), (TERMINE, CODE_OK, "essai"))
        self.assertEqual(etat["avertissements"], ["attention"])
        self.assertEqual(etat["progression"]["octets_lus"], 5)
        self.assertEqual(travail.resultat, "fait")
        self.assertGreaterEqual(etat["ecoule"], 0)

    def test_erreur_attendue(self) -> None:
        travail = Travaux().lancer("x", lambda ctx: (_ for _ in ()).throw(ErreurLecture("a.log", "introuvable")))
        attendre(travail)
        etat = travail.etat()
        self.assertEqual((etat["statut"], etat["code"]), (ERREUR, CODE_LECTURE))
        self.assertIn("a.log: introuvable", etat["messages"][0])

    def test_erreur_interne_journalisee(self) -> None:
        def panne(ctx: Contexte) -> None:
            raise ValueError("bug")

        with self.assertLogs("analyseur_logs", level="ERROR") as journal:
            travail = Travaux().lancer("x", panne)
            attendre(travail)
        self.assertEqual(travail.etat()["code"], CODE_INTERNE)
        self.assertIn("erreur interne inattendue", travail.etat()["messages"][0])
        self.assertTrue(any("Traceback" in ligne for ligne in journal.output))

    def test_annulation(self) -> None:
        demarre = threading.Event()

        def boucle(ctx: Contexte) -> str:
            demarre.set()
            while not ctx.arret():
                demarre.wait(0.01)
            return "partiel"

        travaux = Travaux()
        travail = travaux.lancer("long", boucle)
        demarre.wait(5)
        with self.assertRaises(Occupe):
            travaux.lancer("autre", lambda ctx: None)
        self.assertTrue(travaux.annuler())
        attendre(travail)
        self.assertEqual(travail.etat()["statut"], ANNULE)
        self.assertTrue(travail.etat()["annulation_demandee"])
        self.assertFalse(travaux.annuler())  # plus rien en cours

    def test_resultat_ferme_quand_remplace_ou_a_la_fermeture(self) -> None:
        travaux = Travaux()
        premier = Fermable()
        attendre(travaux.lancer("a", lambda ctx: premier))
        second = Fermable()
        attendre(travaux.lancer("b", lambda ctx: second))
        self.assertEqual((premier.fermetures, second.fermetures), (1, 0))
        self.assertTrue(travaux.fermer(5))
        self.assertEqual(second.fermetures, 1)

    def test_fermer_sans_travail(self) -> None:
        self.assertTrue(Travaux().fermer())
        self.assertIsNone(Travaux().courant)

    def test_avertissements_bornes(self) -> None:
        def bavard(ctx: Contexte) -> None:
            for i in range(MAX_AVERTISSEMENTS + 20):
                ctx.avertir("avertissement %d" % i)

        travail = Travaux().lancer("x", bavard)
        attendre(travail)
        self.assertEqual(len(travail.etat()["avertissements"]), MAX_AVERTISSEMENTS)


class TestRecherche(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.reglages = Reglages(processus=1, dossier=self.tmp.name)
        self.travaux = Travaux()

    def tearDown(self) -> None:
        self.assertTrue(self.travaux.fermer(10))
        self.assertEqual(os.listdir(self.tmp.name), [])  # cahier et dossier de session supprimés
        self.tmp.cleanup()

    def rechercher(self, **formulaire: Any) -> Any:
        f = formulaire_recherche(dict({"profile": PROFIL, "files": [SIMPLE]}, **formulaire))
        travail = self.travaux.lancer("recherche", lambda ctx: tache_recherche(f, self.reglages, ctx))
        attendre(travail)
        return travail

    def test_resultats_pagines(self) -> None:
        travail = self.rechercher(regex="ERROR")
        self.assertEqual(travail.etat()["statut"], TERMINE, travail.etat())
        r = travail.resultat
        self.assertEqual((r.total, r.publies(), r.limite_atteinte), (4, 4, False))
        page = r.page(1, 2)
        self.assertEqual([t.lineno for t in page], [5, 6])
        self.assertEqual(r.aller_a_date(page[1].t), 2)
        lignes, tronquee = r.entree_complete(page[0])
        self.assertIn("Timeout amont", lignes[0])
        self.assertFalse(tronquee)

    def test_avertissement_une_seule_fois(self) -> None:
        # fichier donné deux fois : l'avertissement est au bilan, il ne repasse pas par les avertissements du travail
        travail = self.rechercher(regex="ERROR", files=[SIMPLE, SIMPLE])
        etat = travail.etat()
        self.assertEqual(etat["statut"], TERMINE, etat)
        self.assertTrue(any("plusieurs fois" in a for a in travail.resultat.bilan.avertissements))
        self.assertFalse(any("plusieurs fois" in a for a in etat["avertissements"]))

    def test_fermeture_differee_pendant_une_lecture(self) -> None:
        r = self.rechercher(regex="ERROR").resultat
        with r.lecture():
            self.assertIsNone(r.fermer())
            self.assertTrue(os.path.exists(r.cahier.chemin))
            with self.assertRaises(ResultatFerme):  # plus de nouvelle lecture
                r.page(0, 1)
        self.assertFalse(os.path.exists(r.cahier.chemin))
        self.assertIsNone(r.fermer())  # deuxième fermeture : rien à faire

    def test_relecture_interrompue_par_la_fermeture(self) -> None:
        r = self.rechercher(regex="ERROR").resultat
        t = r.page(0, 1)[0]
        with r.lecture():  # la relecture commencée avant la fermeture voit l'arrêt
            r.fermer()
            with self.assertRaises(RelectureAnnulee):
                r._relecteur.entree(r.fichiers[t.fichier], t.lineno)

    def test_disque_plein_ne_laisse_pas_de_dossier_temporaire(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            travaux = Travaux()
            formulaire = formulaire_recherche({"profile": PROFIL, "files": [SIMPLE], "regex": "."})
            reglages = Reglages(processus=1, dossier=dossier)
            with (
                mock.patch.object(Cahier, "ecrire", side_effect=ErreurTri("plus de place")),
                mock.patch.object(Cahier, "supprimer", side_effect=ErreurTri("suppression refusée")),
            ):
                travail = travaux.lancer("recherche", lambda ctx: tache_recherche(formulaire, reglages, ctx))
                attendre(travail)
            self.assertEqual(travail.statut, ERREUR)
            self.assertIn("plus de place", " ".join(travail.lignes))  # l'erreur d'origine, pas celle du nettoyage
            self.assertEqual(os.listdir(dossier), [])
            travaux.fermer(5)

    def test_limite(self) -> None:
        r = self.rechercher(regex="ERROR", limit=2).resultat
        self.assertEqual((r.total, r.limite_atteinte), (2, True))

    def test_compter(self) -> None:
        r = self.rechercher(regex="ERROR", count=True).resultat
        self.assertEqual((r.total, r.publies(), r.cahier), (4, 0, None))

    def test_plusieurs_fichiers_et_motif(self) -> None:
        r = self.rechercher(files=[os.path.join(RACINE, "tests", "fixtures", "s*.log")], regex="ERROR").resultat
        self.assertGreaterEqual(len(r.fichiers), 2)

    def test_erreur_du_critere_nommee_par_le_formulaire(self) -> None:
        etat = self.rechercher(rules=["inconnue"]).etat()
        self.assertEqual((etat["statut"], etat["code"]), (ERREUR, CODE_CONFIG_INVALIDE))
        self.assertTrue(any("rules[0]" in m for m in etat["messages"]), etat["messages"])

    def test_fichier_introuvable(self) -> None:
        etat = self.rechercher(files=[os.path.join(self.tmp.name, "absent.log")]).etat()
        self.assertEqual(etat["code"], CODE_LECTURE)

    def test_annulee_avant_lecture(self) -> None:
        f = formulaire_recherche({"profile": PROFIL, "files": [SIMPLE, MULTI]})

        def tache(ctx: Contexte) -> Any:
            ctx._travail.annuler()  # annulée avant même de commencer
            return tache_recherche(f, self.reglages, ctx)

        travail = self.travaux.lancer("recherche", tache)
        attendre(travail)
        self.assertEqual(travail.etat()["statut"], ANNULE)
        self.assertEqual(travail.resultat.publies(), 0)


class TestPreanalyse(unittest.TestCase):
    def test_avertissements_de_la_lecture_transmis(self) -> None:
        # la page Pré-analyse ne montre pas le bilan : un avertissement né pendant la lecture (dossier abandonné
        # purgé) doit passer par les avertissements du travail
        with tempfile.TemporaryDirectory() as tmp:
            orphelin = os.path.join(tmp, "analyseur-logs-vieux")
            os.mkdir(orphelin)
            with open(os.path.join(orphelin, "pid"), "w", encoding="utf-8") as f:
                f.write("999999\n\n%s\n" % os.uname().nodename)
            profil = os.path.join(RACINE, "profiles", "controle-exemple.json")
            f = formulaire_preanalyse({"profile": profil, "files": [SIMPLE]})
            travaux = Travaux()
            travail = travaux.lancer(
                "preanalyse", lambda ctx: tache_preanalyse(f, Reglages(processus=1, dossier=tmp), ctx)
            )
            attendre(travail)
            self.assertTrue(travaux.fermer(10))
            etat = travail.etat()
        self.assertTrue(any("abandonné" in a for a in etat["avertissements"]), etat)


if __name__ == "__main__":
    unittest.main()

"""Tests de `controleur` : thread de travail, annulation, recherche paginée, aides d'affichage (sans écran)."""
import logging
import os
import tempfile
import threading
import unittest
from typing import Any, List

from analyseur_logs.config import ErreurConfig
from analyseur_logs.controleur import (Avertissement, BilanLu, Contexte, Fin, GestionnaireMessages, LigneJournal,
                                       ParametresRecherche, Travail, etat_pagination, pour_tk, tache_recherche,
                                       texte_progression)
from analyseur_logs.ordre import Progression, Reglages
from analyseur_logs.parser import ErreurLecture
from analyseur_logs.taches import CODE_INTERNE, CODE_LECTURE, CODE_OK, NomsOptions

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
RAFALE = os.path.join(RACINE, "tests", "fixtures", "rafale.log")
VIDE = os.path.join(RACINE, "tests", "fixtures", "vide.log")


def executer(fonction: Any) -> List[Any]:
    t = Travail(fonction)
    t.start()
    t.join(30)
    assert t.fini.is_set()
    return t.messages()


class TestTravail(unittest.TestCase):
    def test_succes(self) -> None:
        def f(ctx: Contexte) -> int:
            ctx.avertir("attention")
            return 42
        messages = executer(f)
        self.assertEqual(messages, [Avertissement("attention"), Fin(CODE_OK, (), 42)])

    def test_erreur_attendue_traduite(self) -> None:
        def f(ctx: Contexte) -> None:
            raise ErreurLecture("a.log", "droits refusés")
        fin = executer(f)[-1]
        self.assertEqual(fin.code, CODE_LECTURE)
        self.assertIn("a.log", fin.lignes[0])
        self.assertIsNone(fin.erreur)

    def test_erreur_interne_gardee_pour_le_detail(self) -> None:
        def f(ctx: Contexte) -> None:
            raise ValueError("boum")
        fin = executer(f)[-1]
        self.assertEqual(fin.code, CODE_INTERNE)
        self.assertIn("ValueError", fin.lignes[0])
        self.assertIsInstance(fin.erreur, ValueError)

    def test_un_seul_fin_et_thread_non_demon(self) -> None:
        t = Travail(lambda ctx: None)
        self.assertFalse(t.daemon)
        t.start()
        t.join(30)
        self.assertEqual(len([m for m in t.messages() if isinstance(m, Fin)]), 1)
        self.assertEqual(t.messages(), [])

    def test_annulation_vue_par_le_travail(self) -> None:
        vu = threading.Event()

        def f(ctx: Contexte) -> str:
            while not ctx.arret():
                vu.wait(0.005)
            return "arrêté"
        t = Travail(f)
        t.start()
        self.assertFalse(t.annule)
        t.annuler()
        t.join(30)
        self.assertTrue(t.annule)
        self.assertEqual(t.messages()[-1].resultat, "arrêté")  # type: ignore[union-attr]

    def test_progression_est_une_copie(self) -> None:
        p = Progression("lecture", octets_lus=10, octets_total=100)
        capture = []  # type: List[Any]

        def f(ctx: Contexte) -> None:
            ctx.progression(p)
        t = Travail(f)
        self.assertIsNone(t.progression())
        t.start()
        t.join(30)
        capture.append(t.progression())
        self.assertEqual(capture[0], p)
        self.assertIsNot(capture[0], p)

    def test_gestionnaire_du_journal(self) -> None:
        def f(ctx: Contexte) -> None:
            journal = logging.getLogger("test_controleur")
            journal.setLevel(logging.DEBUG)
            gestionnaire = GestionnaireMessages(ctx)
            journal.addHandler(gestionnaire)
            try:
                journal.info("lecture %s", "a.log")
                journal.debug("ignoré (niveau INFO)")
            finally:
                journal.removeHandler(gestionnaire)
        self.assertEqual(executer(f)[0], LigneJournal("INFO", "lecture a.log"))


class TestRechercheTache(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reglages = Reglages(processus=1, dossier=self.tmp.name)

    def lancer(self, **kw: Any) -> Any:
        p = ParametresRecherche(EXEMPLE, [RAFALE], reglages=self.reglages, **kw)
        messages = executer(lambda ctx: tache_recherche(p, ctx))
        return messages

    def test_recherche_pagination_et_nettoyage(self) -> None:
        messages = self.lancer(regex="erreur")
        fin = messages[-1]
        self.assertEqual(fin.code, CODE_OK, fin.lignes)
        self.assertTrue(any(isinstance(m, BilanLu) for m in messages))
        r = fin.resultat
        self.assertFalse(r.annule)
        self.assertEqual((r.total, r.publies()), (26, 26))
        premiere = r.page(0, 5)
        self.assertEqual(len(premiere), 5)
        self.assertEqual([t.lineno for t in premiere], [1, 2, 3, 4, 5])
        self.assertEqual(len(r.page(20, 50)), 6)
        self.assertEqual(r.page(26, 5), [])
        self.assertEqual(r.aller_a_date(premiere[3].t), 3)
        self.assertEqual(r.noms, ["rafale.log"])
        chemin = r.cahier.chemin
        self.assertTrue(os.path.exists(chemin))
        self.assertIsNone(r.fermer())
        self.assertFalse(os.path.exists(chemin))
        self.assertEqual(os.listdir(self.tmp.name), [])
        r.fermer()   # idempotent

    def test_limite(self) -> None:
        r = self.lancer(regex="erreur", limite=10)[-1].resultat
        self.assertEqual((r.total, r.limite_atteinte, r.publies()), (10, True, 10))
        r.fermer()

    def test_compter_sans_cahier(self) -> None:
        r = self.lancer(regex="erreur", compter=True)[-1].resultat
        self.assertEqual((r.total, r.publies(), r.page(0, 5)), (26, 0, []))
        self.assertEqual(os.listdir(self.tmp.name), [])
        r = self.lancer(regex="erreur", compter=True, limite=7)[-1].resultat
        self.assertEqual((r.total, r.limite_atteinte), (7, True))

    def test_plusieurs_processus_lances_depuis_un_thread(self) -> None:
        sequence = os.path.join(RACINE, "tests", "fixtures", "sequence.log")
        p = ParametresRecherche(EXEMPLE, [RAFALE, sequence], regex="a",
                                reglages=Reglages(processus=2, dossier=self.tmp.name))
        fin = executer(lambda ctx: tache_recherche(p, ctx))[-1]
        self.assertEqual(fin.code, CODE_OK, fin.lignes)
        r = fin.resultat
        seq = r.page(0, 1000)
        self.assertEqual(len(seq), r.total)
        self.assertEqual([t.t for t in seq], sorted(t.t for t in seq))   # flux trié sur les deux fichiers
        self.assertEqual({t.fichier for t in seq}, {0, 1})
        r.fermer()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_annulation_pendant_le_rangement(self) -> None:
        p = ParametresRecherche(EXEMPLE, [RAFALE], reglages=self.reglages, regex="erreur")
        t = Travail(lambda ctx: tache_recherche(p, ctx))
        original = t.file.put

        def annuler_apres_le_bilan(message: Any) -> None:
            original(message)
            if isinstance(message, BilanLu):
                t.annuler()   # la lecture est finie : l'annulation tombe pendant la fusion
        t.file.put = annuler_apres_le_bilan  # type: ignore[method-assign]
        t.start()
        t.join(30)
        fin = [m for m in t.messages() if isinstance(m, Fin)][0]
        self.assertEqual(fin.code, CODE_OK)
        self.assertLessEqual(fin.resultat.total, 26)
        fin.resultat.fermer()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_aucun_resultat_et_fichier_vide(self) -> None:
        r = self.lancer(regex="introuvable-xyz")[-1].resultat
        self.assertEqual((r.total, r.publies(), r.page(0, 5)), (0, 0, []))
        r.fermer()
        p = ParametresRecherche(EXEMPLE, [VIDE], reglages=self.reglages)
        r2 = executer(lambda ctx: tache_recherche(p, ctx))[-1].resultat
        self.assertEqual(r2.total, 0)
        r2.fermer()

    def test_annulation_avant_la_lecture(self) -> None:
        p = ParametresRecherche(EXEMPLE, [RAFALE], reglages=self.reglages, regex="erreur")
        t = Travail(lambda ctx: tache_recherche(p, ctx))
        t.annuler()
        t.start()
        t.join(30)
        fin = t.messages()[-1]
        self.assertEqual(fin.code, CODE_OK)
        self.assertTrue(fin.resultat.annule)
        self.assertEqual(fin.resultat.page(0, 5), [])
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_regex_invalide_avec_les_noms_du_formulaire(self) -> None:
        noms = NomsOptions("Expression", "Sans casse", "Champ", "Condition JSON", "Règles", "Colonnes", lambda c: c)
        fin = self.lancer(regex="(", noms=noms)[-1]
        self.assertEqual(fin.code, 2)
        self.assertIn("Expression", "\n".join(fin.lignes))
        self.assertNotIn("--regex", "\n".join(fin.lignes))

    def test_profil_ou_fichier_introuvable(self) -> None:
        p = ParametresRecherche(EXEMPLE, [os.path.join(self.tmp.name, "absent.log")], reglages=self.reglages)
        fin = executer(lambda ctx: tache_recherche(p, ctx))[-1]
        self.assertEqual(fin.code, CODE_LECTURE)
        p = ParametresRecherche(os.path.join(self.tmp.name, "absent.json"), [RAFALE], reglages=self.reglages)
        fin = executer(lambda ctx: tache_recherche(p, ctx))[-1]
        self.assertEqual(fin.code, 2)


class TestAidesAffichage(unittest.TestCase):
    def test_pour_tk(self) -> None:
        self.assertEqual(pour_tk("simple é"), "simple é")
        self.assertEqual(pour_tk("a\x00b\x1bc\n\td"), "a b c\n\td")
        self.assertEqual(pour_tk("ok 😀 fin"), "ok � fin")
        self.assertEqual(pour_tk(""), "")

    def test_texte_progression(self) -> None:
        self.assertEqual(texte_progression(None, 0), "Préparation…")
        p = Progression("lecture", fichiers_finis=2, fichiers_total=22, octets_lus=3 << 30, octets_total=6 << 30)
        self.assertEqual(texte_progression(p, 1), "Lecture : 3,0 Go / 6,0 Go (50 %) · fichier 3/22")
        self.assertIn("reste ≈ 1 min 40", texte_progression(p, 100))
        un = Progression("lecture", octets_lus=500, octets_total=0, fichiers_total=1)
        self.assertEqual(texte_progression(un, 5), "Lecture : 500 o")
        self.assertEqual(texte_progression(Progression("fusion", fusionnes=1234), 5), "Tri et rangement des résultats : 1234")
        self.assertEqual(texte_progression(Progression("fusion"), 5), "Tri des résultats…")

    def test_etat_pagination(self) -> None:
        e = etat_pagination(0, 200, 0, True)
        self.assertEqual((e.page, e.pages, e.premier, e.dernier, e.precedente, e.suivante), (1, 1, 0, 0, False, False))
        e = etat_pagination(0, 200, 450, True)
        self.assertEqual((e.page, e.pages, e.premier, e.dernier, e.precedente, e.suivante), (1, 3, 1, 200, False, True))
        e = etat_pagination(400, 200, 450, True)
        self.assertEqual((e.page, e.premier, e.dernier, e.suivante, e.precedente), (3, 401, 450, False, True))
        e = etat_pagination(400, 200, 450, False)   # l'analyse continue : d'autres pages peuvent venir
        self.assertTrue(e.suivante)
        e = etat_pagination(9999, 200, 450, True)   # au-delà de la fin : ramené à la dernière page
        self.assertEqual(e.page, 3)
        self.assertEqual(etat_pagination(0, 0, 5, True).dernier, 1)   # taille nulle ramenée à 1


if __name__ == "__main__":
    unittest.main()

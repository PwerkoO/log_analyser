"""Tests de analyseur_logs.anomalies : Detecteur sur les fixtures, ordre de constat, fin de flux."""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from analyseur_logs.anomalies import Detecteur, filtre_anomalies, regles_anomalies, regles_multi
from analyseur_logs.config import ErreurConfig
from analyseur_logs.config import charger_profil_texte, lire_texte_profil
from analyseur_logs.detection import INCOMPLET, MANQUE, RAFALE, SUIVI, Detection
from analyseur_logs.moteur import FiltreMulti, analyser_fichier, microsecondes
from analyseur_logs.ordre import Analyse, Reglages

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as _f:
    ATTENTES = json.load(_f)["logs"]


def detecter(
    chemins: List[str],
    regles: Optional[List[str]] = None,
    texte: Optional[str] = None,
    reglages: Reglages = Reglages(processus=1),
    filtre: Optional[FiltreMulti] = None,
    jusqua: Optional[int] = None,
) -> Tuple[List[Detection], List[Detection], Detecteur]:
    """(détections dans l'ordre de constat y compris les manques de fin de flux, incomplets, détecteur)."""
    texte = texte if texte is not None else lire_texte_profil(EXEMPLE)
    with Analyse(chemins, texte, "exemple", reglages, filtre=filtre) as a:
        a.lire()
        detecteur = Detecteur(a.profil, regles)
        tout = list(detecteur.flux(a, jusqua))
    return [d for d in tout if d.genre != INCOMPLET], [d for d in tout if d.genre == INCOMPLET], detecteur


def fixture(nom: str) -> str:
    return os.path.join(FIXTURES, nom)


class TestFixtures(unittest.TestCase):
    def test_rafale_conforme_aux_attentes(self) -> None:
        sorties, incomplets, detecteur = detecter([fixture("rafale.log")])
        attendu = ATTENTES["rafale.log"]
        self.assertEqual({r: n for r, n in detecteur.detections.items() if n}, attendu["detections"])
        self.assertEqual(incomplets, [])
        par_hote = {}  # type: Dict[str, int]
        for d in sorties:
            par_hote[d.cle[0]] = par_hote.get(d.cle[0], 0) + 1
        self.assertEqual(par_hote, attendu["detail_rafale"])
        self.assertTrue(all(d.genre == RAFALE and d.nb_entrees == 5 and len(d.entrees) == 2 for d in sorties))

    def test_sequence_conforme_aux_attentes(self) -> None:
        sorties, incomplets, detecteur = detecter([fixture("sequence.log")])
        attendu = ATTENTES["sequence.log"]
        self.assertEqual({r: n for r, n in detecteur.detections.items() if n}, attendu["detections"])
        suivis = sorted(d.cle[0] for d in sorties if d.genre == SUIVI)
        manques = sorted(d.cle[0] for d in sorties if d.genre == MANQUE)
        self.assertEqual(suivis, sorted(attendu["detail_sequences"]["requete-repondue"]))
        self.assertEqual(manques, sorted(attendu["detail_sequences"]["requete-sans-reponse"]))
        self.assertEqual([(d.genre, d.cle[0]) for d in incomplets], [(INCOMPLET, "R7")])
        self.assertEqual(detecteur.incomplets, attendu["incomplets"])

    def test_ordre_de_constat(self) -> None:
        sorties, _, _ = detecter([fixture("sequence.log")], ["requete-sans-reponse", "requete-repondue"])
        constat = [d.fin for d in sorties]
        self.assertEqual(constat, sorted(constat))  # croissant sur la date de constat

    def test_choix_des_regles(self) -> None:
        sorties, incomplets, detecteur = detecter([fixture("sequence.log")], ["requete-repondue"])
        self.assertEqual({d.genre for d in sorties}, {SUIVI})
        self.assertEqual(list(detecteur.detections), ["requete-repondue"])
        self.assertEqual(incomplets, [])

    def test_regles_multi(self) -> None:
        profil = charger_profil_texte(lire_texte_profil(EXEMPLE), "exemple")
        self.assertEqual(regles_multi(profil), ("rafale-erreurs", "requete-sans-reponse", "requete-repondue"))

    def test_fichier_vide(self) -> None:
        sorties, incomplets, detecteur = detecter([fixture("vide.log")])
        self.assertEqual((sorties, incomplets, sum(detecteur.detections.values())), ([], [], 0))


class TestFlux(unittest.TestCase):
    def test_to_ramene_la_fin_de_flux(self) -> None:
        # fin des fichiers = 19:00:40 ; avec --to 19:00:20 la période exclut R7 et la réponse de R2 (19:00:31),
        # et les délais encore ouverts à 19:00:19 sont des incomplets, pas des manques
        jusqua = microsecondes(datetime.datetime(2026, 10, 28, 19, 0, 20))
        manques, incomplets, _ = detecter(
            [fixture("sequence.log")],
            ["requete-sans-reponse"],
            jusqua=jusqua,
            filtre=FiltreMulti(regles=frozenset({4}), jusqua=jusqua),
        )
        self.assertEqual(manques, [])
        self.assertEqual(sorted(d.cle[0] for d in incomplets), ["R2", "R3", "R4", "R6"])

    def test_dates_de_fin_croissantes_sur_tout_le_flux(self) -> None:
        # Rafales, suivis, manques puis incomplets (triés par échéance) : la fin ne recule jamais, ce qui permet
        # de ranger les détections dans un cahier paginé et d'y sauter à une date (interface).
        jusqua = microsecondes(datetime.datetime(2026, 10, 28, 19, 0, 20))
        for chemins, fin in (
            ([fixture("sequence.log"), fixture("rafale.log")], None),
            ([fixture("sequence.log")], jusqua),
        ):
            manques, incomplets, _ = detecter(chemins, jusqua=fin)
            fins = [d.fin for d in manques + incomplets]
            self.assertEqual(fins, sorted(fins))
        self.assertGreater(len(incomplets), 1)

    def test_sans_incomplets(self) -> None:
        with Analyse([fixture("sequence.log")], lire_texte_profil(EXEMPLE), "exemple", Reglages(processus=1)) as a:
            a.lire()
            tout = list(Detecteur(a.profil).flux(a, sans_incomplets=True))
        self.assertNotIn(INCOMPLET, {d.genre for d in tout})

    def test_analyse_annulee_ni_manques_ni_incomplets_de_fin_de_flux(self) -> None:
        # sur le fichier complet, R6 est un manque et R7 un incomplet constatés seulement en fin de flux
        with Analyse([fixture("sequence.log")], lire_texte_profil(EXEMPLE), "exemple", Reglages(processus=1)) as a:
            a.lire()
            detecteur = Detecteur(a.profil)
            flux = detecteur.flux(a)
            sorties = [next(flux)]
            a.complet = False  # annulation demandée pendant le flux
            sorties.extend(flux)
        self.assertNotIn("R6", [d.cle[0] for d in sorties])
        self.assertNotIn(INCOMPLET, {d.genre for d in sorties})

    def test_flux_egale_traiter_puis_fin_de_flux(self) -> None:
        # non-régression du remaniement : `flux` = chaque événement dans `traiter`, puis `fin_de_flux`
        for nom in ("sequence.log", "rafale.log"):
            for sans_incomplets in (False, True):
                with self.subTest(log=nom, sans_incomplets=sans_incomplets):
                    texte = lire_texte_profil(EXEMPLE)
                    with Analyse([fixture(nom)], texte, "exemple", Reglages(processus=1)) as a:
                        a.lire()
                        attendu = list(Detecteur(a.profil).flux(a, sans_incomplets=sans_incomplets))
                    with Analyse([fixture(nom)], texte, "exemple", Reglages(processus=1)) as a:
                        a.lire()
                        detecteur = Detecteur(a.profil)
                        obtenu = []  # type: List[Detection]
                        for evenement in a.evenements():
                            obtenu.extend(detecteur.traiter(evenement))
                        obtenu.extend(detecteur.fin_de_flux(a, sans_incomplets=sans_incomplets))
                    self.assertEqual(obtenu, attendu)
                    self.assertTrue(attendu)

    def test_fin_de_flux_analyse_annulee(self) -> None:
        with Analyse([fixture("sequence.log")], lire_texte_profil(EXEMPLE), "exemple", Reglages(processus=1)) as a:
            a.lire()
            detecteur = Detecteur(a.profil)
            for evenement in a.evenements():
                detecteur.traiter(evenement)
            a.complet = False
            self.assertEqual(list(detecteur.fin_de_flux(a)), [])

    def test_terminer_une_seule_fois(self) -> None:
        profil = charger_profil_texte(lire_texte_profil(EXEMPLE), "exemple")
        detecteur = Detecteur(profil)
        detecteur.terminer(None)
        with self.assertRaises(RuntimeError):
            detecteur.terminer(None)


class TestFiltreMulti(unittest.TestCase):
    def evenements(self, chemin: str, filtre: Optional[FiltreMulti]) -> Tuple[List[Any], Any]:
        profil = charger_profil_texte(lire_texte_profil(EXEMPLE), "exemple")
        sorties = []  # type: List[Any]
        resultat = analyser_fichier(chemin, profil, sortie=sorties.append, filtre=filtre)
        return sorties, resultat.stats

    def test_regles_choisies_seulement(self) -> None:
        toutes, _ = self.evenements(fixture("sequence.log"), None)
        une, stats = self.evenements(fixture("sequence.log"), FiltreMulti(regles=frozenset({5})))  # requete-repondue
        self.assertEqual({e[3] for e in toutes}, {4, 5})
        self.assertEqual({e[3] for e in une}, {5})
        self.assertEqual(stats.evenements, len(une))

    def test_aucune_regle_aucun_evenement(self) -> None:
        sorties, stats = self.evenements(fixture("sequence.log"), FiltreMulti(regles=frozenset()))
        self.assertEqual((sorties, stats.evenements), ([], 0))

    def test_periode_depuis_inclus_jusqua_exclu(self) -> None:
        def t(h: int, m: int, s: int) -> int:
            return microsecondes(__import__("datetime").datetime(2026, 10, 28, h, m, s))

        sorties, _ = self.evenements(fixture("sequence.log"), FiltreMulti(depuis=t(19, 0, 1), jusqua=t(19, 0, 3)))
        self.assertEqual(
            sorted({e[2] for e in sorties}), [2, 3]
        )  # lignes 2 (19:00:01) et 3 (19:00:02) ; la 4 (19:00:03) est exclue

    def test_filtre_picklable(self) -> None:
        import pickle

        f = FiltreMulti(frozenset({1, 2}), 5, 9)
        self.assertEqual(pickle.loads(pickle.dumps(f)), f)

    def test_choix_equivaut_a_filtrer_apres(self) -> None:
        tout, _, _ = detecter([fixture("sequence.log")])
        choisies, _, _ = detecter(
            [fixture("sequence.log")], ["requete-repondue"], filtre=FiltreMulti(regles=frozenset({5}))
        )
        self.assertEqual(choisies, [d for d in tout if d.regle == "requete-repondue"])

    def test_sequentiel_et_parallele_avec_filtre(self) -> None:
        chemins = [fixture("rafale.log"), fixture("sequence.log")]
        filtre = FiltreMulti(regles=frozenset({3}))  # rafale-erreurs
        with tempfile.TemporaryDirectory() as tmp:
            un, _, _ = detecter(chemins, ["rafale-erreurs"], reglages=Reglages(processus=1, dossier=tmp), filtre=filtre)
            deux, _, _ = detecter(
                chemins, ["rafale-erreurs"], reglages=Reglages(processus=2, dossier=tmp), filtre=filtre
            )
        self.assertEqual(deux, un)
        self.assertTrue(all(d.regle == "rafale-erreurs" for d in un))


class TestPlusieursFichiers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ecrire(self, nom: str, lignes: List[str]) -> str:
        chemin = os.path.join(self.tmp.name, nom)
        with open(chemin, "w", encoding="utf-8", newline="") as f:
            f.writelines(lignes)
        return chemin

    def test_sequence_coupee_en_deux_rangee_a_l_envers(self) -> None:
        with open(fixture("sequence.log"), encoding="utf-8", newline="") as f:
            lignes = f.read().splitlines(True)
        seul, _, _ = detecter([fixture("sequence.log")])
        # a.log reçoit la fin, b.log le début : l'ordre des fichiers est l'inverse de l'ordre du temps
        a = self.ecrire("a.log", lignes[8:])
        b = self.ecrire("b.log", lignes[:8])
        coupe, incomplets, _ = detecter([a, b])
        cles = lambda ds: sorted((d.genre, d.regle, d.cle) for d in ds)  # noqa: E731
        self.assertEqual(cles(coupe), cles(seul))
        self.assertEqual([d.cle[0] for d in incomplets], ["R7"])

    def test_sequentiel_et_parallele_identiques(self) -> None:
        chemins = [fixture("rafale.log"), fixture("sequence.log"), fixture("simple.log")]
        un, inc_un, _ = detecter(chemins, reglages=Reglages(processus=1, dossier=self.tmp.name))
        deux, inc_deux, _ = detecter(chemins, reglages=Reglages(processus=2, dossier=self.tmp.name))
        self.assertTrue(un)
        self.assertEqual(deux, un)
        self.assertEqual(inc_deux, inc_un)


if __name__ == "__main__":
    unittest.main()


class TestReglesAnomalies(unittest.TestCase):
    def setUp(self) -> None:
        self.profil = charger_profil_texte(lire_texte_profil(EXEMPLE))

    def test_toutes_par_defaut_sans_doublon(self) -> None:
        self.assertEqual(regles_anomalies(self.profil, None, "<s>"), list(regles_multi(self.profil)))
        self.assertEqual(
            regles_anomalies(self.profil, ["requete-repondue", "requete-repondue"], "<s>"), ["requete-repondue"]
        )

    def test_erreurs_avec_le_nom_de_l_option(self) -> None:
        with self.assertRaises(ErreurConfig) as contexte:
            regles_anomalies(self.profil, ["rafale-erreurs", "inconnue", "erreur-lente"], "formulaire", "anomaly_rules")
        self.assertEqual([e.chemin for e in contexte.exception.erreurs], ["anomaly_rules[1]", "anomaly_rules[2]"])
        self.assertIn("règle d'entrée", contexte.exception.erreurs[1].message)

    def test_regle_proche_suggeree(self) -> None:
        with self.assertRaises(ErreurConfig) as contexte:
            regles_anomalies(self.profil, ["rafale-erreur"], "<s>")
        self.assertIn("(vouliez-vous dire « rafale-erreurs » ?)", contexte.exception.erreurs[0].message)

    def test_profil_sans_regle_multi(self) -> None:
        texte = json.dumps({"version": 1, "name": "x", "start_line": "^(?P<m>.*)$", "rules": []})
        profil = charger_profil_texte(texte)
        with self.assertRaises(ErreurConfig):
            regles_anomalies(profil, None, "<s>")
        self.assertEqual(regles_anomalies(profil, None, "<s>", exiger=False), [])

    def test_filtre(self) -> None:
        filtre = filtre_anomalies(self.profil, ["rafale-erreurs"], 1, 2)
        self.assertEqual((filtre.regles, filtre.depuis, filtre.jusqua), (frozenset({3}), 1, 2))

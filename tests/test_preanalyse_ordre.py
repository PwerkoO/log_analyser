"""Pré-analyse sur plusieurs fichiers : tri global, séquentiel et parallèle, exclusions entre demandes."""

import json
import os
import shutil
import tempfile
import unittest
from typing import Any, Dict, List

from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.preanalyse import KO, OK, DemandePreanalyse
from analyseur_logs.recherche import DemandeRecherche
from analyseur_logs.stats import DemandeStats
from analyseur_logs.verification import verifier
from tests.test_preanalyse import interdit, attendu, ligne, profil_json


class TestPreanalyseOrdre(unittest.TestCase):
    def setUp(self) -> None:
        self.dossier = tempfile.mkdtemp(prefix="test-preanalyse-")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, nom: str, lignes: List[str]) -> str:
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lignes) + "\n")
        return chemin

    def verdicts(
        self,
        chemins: List[str],
        controles: List[Dict[str, Any]],
        processus: int,
        demande: DemandePreanalyse = DemandePreanalyse(),
    ) -> Any:
        texte = json.dumps(profil_json(controles))
        with Analyse(chemins, texte, "p.json", Reglages(processus=processus), preanalyse=demande) as a:
            a.lire()
            return verifier(a)

    def resume(self, verdicts: List[Any]) -> List[Any]:
        return [(v.controle.name, v.statut, v.nombre, v.trous, len(v.detections), v.reste) for v in verdicts]

    def test_rafale_a_cheval_sur_deux_fichiers(self) -> None:
        a = self.ecrire("a.log", [ligne(30, 0, "ERROR"), ligne(30, 20, "ERROR")])
        b = self.ecrire("b.log", [ligne(30, 40, "ERROR")])
        for processus in (1, 2):
            with self.subTest(processus=processus):
                (v,) = self.verdicts([a, b], [interdit(rule="rafale")], processus)
                self.assertEqual((v.statut, v.nombre), (KO, 1))

    def test_silence_comble_par_l_autre_fichier(self) -> None:
        controle = attendu("activite", match={"field": "level", "equals": "INFO"}, max_gap="10min")
        a = self.ecrire("a.log", [ligne(0), ligne(5), ligne(20)])
        b = self.ecrire("b.log", [ligne(12)])
        for processus in (1, 2):
            with self.subTest(processus=processus):
                (seul,) = self.verdicts([a], [controle], processus)
                (ensemble,) = self.verdicts([a, b], [controle], processus)
                self.assertEqual((seul.statut, seul.trous), (KO, 1))
                self.assertEqual((ensemble.statut, ensemble.trous, ensemble.nombre), (OK, 0, 4))

    def test_sequentiel_egal_parallele(self) -> None:
        a = self.ecrire("a.log", [ligne(0, 0, "ERROR"), ligne(1, 0, message="REQ"), ligne(10)])
        b = self.ecrire(
            "b.log", [ligne(0, 5, "ERROR", host="h2"), ligne(1, 5, message="RESP"), ligne(40, niveau="ERROR")]
        )
        controles = [
            interdit("err", rule="erreurs"),
            interdit("raf", rule="rafale"),
            interdit("mq", rule="sans-reponse"),
            attendu("suivi", rule="repondu"),
            attendu("gap", match={"field": "level", "equals": "INFO"}, max_gap="15min"),
            interdit("exc", match={"field": "message", "contains": "REQ"}),
        ]
        sequentiel = self.verdicts([a, b], controles, 1)
        parallele = self.verdicts([a, b], controles, 2)
        self.assertEqual(self.resume(sequentiel), self.resume(parallele))
        self.assertEqual([v.statut for v in sequentiel], [v.statut for v in parallele])
        self.assertEqual([v.cas for v in sequentiel], [v.cas for v in parallele])
        self.assertEqual([v.plus_longs for v in sequentiel], [v.plus_longs for v in parallele])

    def test_cas_listes_les_plus_anciens_de_tous_les_fichiers(self) -> None:
        a = self.ecrire("a.log", [ligne(i, 0, "ERROR") for i in (9, 7, 5)])
        b = self.ecrire("b.log", [ligne(i, 0, "ERROR") for i in (8, 6, 4)])
        for processus in (1, 2):
            with self.subTest(processus=processus):
                (v,) = self.verdicts([a, b], [interdit(rule="erreurs")], processus, DemandePreanalyse(details=3))
                self.assertEqual([c[3][14:16] for c in v.cas], ["04", "05", "06"])
                self.assertEqual((v.nombre, v.reste), (6, 3))

    def test_deux_demandes_a_la_fois_refusees(self) -> None:
        a = self.ecrire("a.log", [ligne(0)])
        texte = json.dumps(profil_json([interdit(rule="erreurs")]))
        for autre in ({"recherche": DemandeRecherche()}, {"stats": DemandeStats()}):
            with self.subTest(autre=list(autre)), self.assertRaises(ValueError):
                Analyse([a], texte, "p.json", Reglages(processus=1), preanalyse=DemandePreanalyse(), **autre)

    def test_profil_sans_section_refuse(self) -> None:
        a = self.ecrire("a.log", [ligne(0)])
        d = profil_json([interdit(rule="erreurs")])
        del d["preanalyse"]
        with self.assertRaises(ValueError):
            Analyse([a], json.dumps(d), "p.json", Reglages(processus=1), preanalyse=DemandePreanalyse())

    def test_horodatage_min_agrege(self) -> None:
        a = self.ecrire("a.log", [ligne(20)])
        b = self.ecrire("b.log", [ligne(5), ligne(30)])
        texte = json.dumps(profil_json([interdit(rule="erreurs")]))
        with Analyse([a, b], texte, "p.json", Reglages(processus=1), preanalyse=DemandePreanalyse()) as an:
            bilan = an.lire()
            self.assertEqual(bilan.total.horodatage_min.minute, 5)

    def test_analyse_annulee(self) -> None:
        a = self.ecrire("a.log", [ligne(0, niveau="ERROR")] * 2)
        texte = json.dumps(profil_json([interdit(rule="erreurs")]))
        with Analyse(
            [a], texte, "p.json", Reglages(processus=1), preanalyse=DemandePreanalyse(), arret=lambda: True
        ) as an:
            an.lire()
            self.assertFalse(an.complet)


if __name__ == "__main__":
    unittest.main()

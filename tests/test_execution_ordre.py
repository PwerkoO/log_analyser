"""Exécution de règles sur plusieurs fichiers : compteurs fusionnés, séquentiel = parallèle, exclusions."""

import json
import os
import shutil
import tempfile
import unittest
from typing import Any, List

from analyseur_logs.execution import DemandeExecution
from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.preanalyse import DemandePreanalyse
from analyseur_logs.recherche import DemandeRecherche
from analyseur_logs.stats import DemandeStats
from tests.test_execution import instant, ligne, profil_json


class TestExecutionOrdre(unittest.TestCase):
    def setUp(self) -> None:
        self.dossier = tempfile.mkdtemp(prefix="test-execution-")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, nom: str, lignes: List[str]) -> str:
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lignes) + "\n")
        return chemin

    def lancer(self, chemins: List[str], demande: DemandeExecution, processus: int) -> Any:
        with Analyse(
            chemins, json.dumps(profil_json()), "p.json", Reglages(processus=processus), execution=demande
        ) as a:
            a.lire()
            return a.retenues, [e for e in a.evenements()]

    def fichiers(self) -> List[str]:
        a = self.ecrire("a.log", [ligne(0, "ERROR"), ligne(1), ligne(2, "ERROR")])
        b = self.ecrire("b.log", [ligne(0, "ERROR", host="h2"), ligne(3, "ERROR")])
        return [a, b]

    def test_retenues_fusionnees_et_flux_trie(self) -> None:
        for processus in (1, 2):
            with self.subTest(processus=processus):
                retenues, evenements = self.lancer(self.fichiers(), DemandeExecution(("erreurs", "tout")), processus)
                self.assertEqual(retenues.par_regle, {"erreurs": 4, "tout": 5})
                self.assertEqual(len(evenements), 9)
                cles = [(e[0], e[1], e[2], e[3]) for e in evenements]
                self.assertEqual(cles, sorted(cles))
                self.assertEqual(evenements[0][0], instant(0))

    def test_sequentiel_egal_parallele_avec_fenetre(self) -> None:
        demande = DemandeExecution(("erreurs", "rafale"), champs=("host",))
        seq = self.lancer(self.fichiers(), demande, 1)
        par = self.lancer(self.fichiers(), demande, 2)
        self.assertEqual(seq[0].par_regle, par[0].par_regle)
        self.assertEqual(seq[1], par[1])

    def test_compter_sans_regle_multi(self) -> None:
        for processus in (1, 2):
            with self.subTest(processus=processus):
                retenues, evenements = self.lancer(
                    self.fichiers(), DemandeExecution(("erreurs",), compter=True), processus
                )
                self.assertEqual(retenues.par_regle, {"erreurs": 4})
                self.assertEqual(evenements, [])

    def test_periode(self) -> None:
        demande = DemandeExecution(("tout",), depuis=instant(1), jusqua=instant(3))
        retenues, evenements = self.lancer(self.fichiers(), demande, 1)
        self.assertEqual(retenues.par_regle, {"tout": 2})
        self.assertEqual([e[0] for e in evenements], [instant(1), instant(2)])

    def test_exclusif_avec_les_autres_demandes(self) -> None:
        demande = DemandeExecution(("erreurs",))
        for autre in (
            {"recherche": DemandeRecherche()},
            {"stats": DemandeStats(DemandeRecherche(), None)},
            {"preanalyse": DemandePreanalyse()},
        ):
            with self.subTest(autre=list(autre)):
                with self.assertRaises(ValueError):
                    Analyse(
                        self.fichiers(),
                        json.dumps(profil_json()),
                        "p.json",
                        Reglages(processus=1),
                        execution=demande,
                        **autre,
                    )


if __name__ == "__main__":
    unittest.main()

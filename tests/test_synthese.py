"""Tests de analyseur_logs.synthese : bilan + statistiques + anomalies d'un rapport, en une seule lecture."""

import os
import unittest
from typing import Any, List, Optional, Tuple

from analyseur_logs.anomalies import Detecteur, regles_multi
from analyseur_logs.config import charger_profil_texte, lire_texte_profil
from analyseur_logs.detection import INCOMPLET, RAFALE
from analyseur_logs.moteur import FiltreMulti
from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.recherche import DemandeRecherche
from analyseur_logs.config import cles_des_regles
from analyseur_logs.ordre import noms_fichiers_courts
from analyseur_logs.stats import DemandeStats
from analyseur_logs.synthese import Synthese, construire_synthese

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


def synthese(
    fichiers: List[str],
    max_detections: int = 1000,
    regles: Optional[Tuple[str, ...]] = None,
    sans_incomplets: bool = False,
) -> Synthese:
    texte = lire_texte_profil(EXEMPLE)
    profil = charger_profil_texte(texte, "exemple")
    choisies = regles if regles is not None else regles_multi(profil)
    chemins = [os.path.join(FIXTURES, f) for f in fichiers]
    filtre = FiltreMulti(frozenset(r.index for r in profil.rules if r.name in choisies))
    with Analyse(
        chemins, texte, "exemple", Reglages(processus=1), filtre=filtre, stats=DemandeStats(DemandeRecherche(), {})
    ) as a:
        bilan = a.lire()
        calcul: Any = a.calcul_stats
        return construire_synthese(
            a,
            bilan,
            a.profil,
            calcul.params,
            calcul.types,
            Detecteur(a.profil, choisies),
            choisies,
            None,
            sans_incomplets,
            max_detections,
            noms_fichiers_courts(a.fichiers),
            False,
            False,
            cles_des_regles(a.profil),
        )


class TestSynthese(unittest.TestCase):
    def test_totaux_et_detections_gardees(self) -> None:
        s = synthese(["rafale.log", "sequence.log"])
        self.assertEqual(s.profil, "exemple-fictif")
        self.assertEqual(s.total_detections(), sum(s.totaux.values()))
        self.assertEqual(s.totaux["rafale-erreurs"], 3)
        self.assertEqual(len(s.detections["rafale-erreurs"]), 3)
        self.assertTrue(all(d.genre == RAFALE for d in s.detections["rafale-erreurs"]))
        self.assertEqual(s.tronquees("rafale-erreurs"), 0)
        self.assertEqual(s.regles_anomalies, tuple(s.detections))

    def test_max_detections_borne_la_liste_mais_pas_le_total(self) -> None:
        s = synthese(["rafale.log"], max_detections=1, regles=("rafale-erreurs",))
        self.assertEqual(s.totaux["rafale-erreurs"], 3)  # le total reste exact
        self.assertEqual(len(s.detections["rafale-erreurs"]), 1)
        self.assertEqual(s.tronquees("rafale-erreurs"), 2)
        self.assertEqual(s.max_detections, 1)

    def test_incomplets_separes_et_supprimables(self) -> None:
        avec = synthese(["sequence.log"])
        self.assertTrue(all(d.genre == INCOMPLET for liste in avec.incomplets.values() for d in liste))
        self.assertGreater(sum(avec.totaux_incomplets.values()), 0)
        sans = synthese(["sequence.log"], sans_incomplets=True)
        self.assertEqual([d for liste in sans.incomplets.values() for d in liste], [])  # non listés...
        self.assertEqual(sans.totaux_incomplets, avec.totaux_incomplets)  # ...mais toujours comptés
        self.assertEqual(sans.totaux, avec.totaux)  # les détections elles-mêmes ne changent pas

    def test_sans_detecteur_synthese_sans_anomalies(self) -> None:
        texte = lire_texte_profil(EXEMPLE)
        with Analyse(
            [os.path.join(FIXTURES, "simple.log")],
            texte,
            "exemple",
            Reglages(processus=1),
            stats=DemandeStats(DemandeRecherche(), {}),
        ) as a:
            bilan = a.lire()
            calcul: Any = a.calcul_stats
            s = construire_synthese(
                a,
                bilan,
                a.profil,
                calcul.params,
                calcul.types,
                None,
                (),
                None,
                False,
                10,
                noms_fichiers_courts(a.fichiers),
                False,
                False,
                cles_des_regles(a.profil),
            )
        self.assertEqual((s.totaux, s.detections, s.total_detections()), ({}, {}, 0))
        self.assertEqual(s.agregat.entrees, bilan.total.entrees)

    def test_fichier_vide(self) -> None:
        s = synthese(["vide.log"])
        self.assertEqual((s.total_detections(), s.agregat.entrees), (0, 0))

    def test_provenance_absente_par_defaut(self) -> None:
        self.assertIsNone(synthese(["simple.log"]).provenance)

    def test_statistiques_et_bilan_coherents(self) -> None:
        s = synthese(["rafale.log", "simple.log"])
        self.assertEqual(len(s.fichiers_courts), 2)
        self.assertEqual(len(s.bilan.fichiers), 2)
        self.assertLessEqual(s.agregat.entrees, s.bilan.total.entrees)

    def test_agregat_absent_refuse(self) -> None:
        texte = lire_texte_profil(EXEMPLE)
        with Analyse([os.path.join(FIXTURES, "simple.log")], texte, "exemple", Reglages(processus=1)) as a:
            bilan = a.lire()
            with self.assertRaises(ValueError):
                construire_synthese(
                    a, bilan, a.profil, None, {}, None, (), None, False, 10, ("simple.log",), False, False, {}
                )  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

"""Tests de analyseur_logs.windows : fenêtres de temps, bornes, groupes, éviction."""

import datetime
import unittest
from typing import Any, List, Optional, Tuple

from analyseur_logs.config import Profil, RegleFenetre, valider_profil
from analyseur_logs.detection import RAFALE, Detection
from analyseur_logs.windows import GARDER_EXTREMITES, GARDER_TOUT, Fenetre

SEC = 10**6
DEBUT = r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<host>\S+) (?P<message>.*)$"


def regle(count: int = 3, within: str = "10s", group_by: Any = ("host",), max_groups: int = 10000) -> RegleFenetre:
    profil = valider_profil(
        {
            "version": 1,
            "name": "t",
            "start_line": DEBUT,
            "fields": {"date": {"type": "date"}},
            "date_format": "%Y-%m-%d %H:%M:%S",
            "rules": [
                {
                    "name": "r",
                    "kind": "window",
                    "match": {"field": "level", "equals": "ERROR"},
                    "count": count,
                    "within": within,
                    "group_by": list(group_by),
                    "max_groups": max_groups,
                }
            ],
        },
        "t",
    )  # type: Profil
    r = profil.rules[0]
    assert isinstance(r, RegleFenetre)
    return r


def alimenter(f: Fenetre, evenements: List[Tuple[int, str]]) -> List[Optional[Detection]]:
    """Un événement par couple (secondes, hôte) ; le numéro de ligne est le rang."""
    return [f.ajouter(t * SEC, 0, i + 1, (cle,)) for i, (t, cle) in enumerate(evenements)]


class TestFenetre(unittest.TestCase):
    def test_detection_ne_garde_que_les_extremites(self) -> None:
        d = alimenter(Fenetre(regle(5)), [(i, "a") for i in range(5)])[4]
        assert d is not None
        self.assertEqual(d.entrees, ((0, 0, 1), (4 * SEC, 0, 5)))
        self.assertEqual((d.nombre, d.nb_entrees), (5, 5))

    def test_garder_partiel_premieres_et_derniere(self) -> None:
        d = alimenter(Fenetre(regle(5), garder=3), [(i, "a") for i in range(5)])[4]
        assert d is not None
        self.assertEqual(d.entrees, ((0, 0, 1), (SEC, 0, 2), (4 * SEC, 0, 5)))
        self.assertEqual(d.nb_entrees, 5)

    def test_garder_tout_ou_assez_ne_coupe_rien(self) -> None:
        for garder in (GARDER_TOUT, 5, 99):
            d = alimenter(Fenetre(regle(5), garder=garder), [(i, "a") for i in range(5)])[4]
            assert d is not None
            self.assertEqual(len(d.entrees), 5)
            self.assertEqual((d.nombre, d.nb_entrees), (0, 5))

    def test_count_deux_garde_les_deux(self) -> None:
        d = alimenter(Fenetre(regle(2), garder=GARDER_EXTREMITES), [(0, "a"), (1, "a")])[1]
        assert d is not None
        self.assertEqual((len(d.entrees), d.nb_entrees), (2, 2))

    def test_detection_a_count_entrees(self) -> None:
        sorties = alimenter(Fenetre(regle(3), garder=GARDER_TOUT), [(0, "a"), (1, "a"), (2, "a")])
        self.assertEqual(sorties[:2], [None, None])
        d = sorties[2]
        assert d is not None
        self.assertEqual((d.regle, d.index, d.genre, d.debut, d.fin, d.cle), ("r", 0, RAFALE, 0, 2 * SEC, ("a",)))
        self.assertEqual(d.entrees, ((0, 0, 1), (SEC, 0, 2), (2 * SEC, 0, 3)))

    def test_borne_incluse_a_within_exactement(self) -> None:
        sorties = alimenter(Fenetre(regle(3, "10s")), [(0, "a"), (5, "a"), (10, "a")])
        self.assertIsNotNone(sorties[2])

    def test_hors_fenetre_d_une_microseconde(self) -> None:
        f = Fenetre(regle(3, "10s"))
        self.assertIsNone(f.ajouter(0, 0, 1, ("a",)))
        self.assertIsNone(f.ajouter(5 * SEC, 0, 2, ("a",)))
        self.assertIsNone(f.ajouter(10 * SEC + 1, 0, 3, ("a",)))  # la première entrée sort de la fenêtre

    def test_pas_de_recouvrement(self) -> None:
        sorties = alimenter(Fenetre(regle(5)), [(i, "a") for i in range(12)])
        self.assertEqual([i for i, d in enumerate(sorties) if d is not None], [4, 9])

    def test_groupes_independants(self) -> None:
        sorties = alimenter(Fenetre(regle(2)), [(0, "a"), (1, "b"), (2, "a"), (3, "b")])
        self.assertEqual([d is not None for d in sorties], [False, False, True, True])
        self.assertEqual([d.cle for d in sorties if d is not None], [("a",), ("b",)])

    def test_group_by_vide_un_seul_groupe(self) -> None:
        f = Fenetre(regle(2, group_by=()))
        self.assertIsNone(f.ajouter(0, 0, 1, ()))
        self.assertIsNotNone(f.ajouter(SEC, 1, 5, ()))

    def test_cle_de_type_date_en_microsecondes(self) -> None:
        f = Fenetre(regle(2))
        f.ajouter(0, 0, 1, (123456789,))
        d = f.ajouter(SEC, 0, 2, (123456789,))
        assert d is not None
        self.assertEqual(d.cle, (123456789,))

    def test_meme_instant_compte_plusieurs_fois(self) -> None:
        sorties = alimenter(Fenetre(regle(3)), [(7, "a"), (7, "a"), (7, "a")])
        self.assertIsNotNone(sorties[2])

    def test_apres_detection_le_comptage_repart(self) -> None:
        f = Fenetre(regle(2))
        alimenter(f, [(0, "a"), (1, "a")])
        self.assertIsNone(f.ajouter(2 * SEC, 0, 3, ("a",)))
        self.assertIsNotNone(f.ajouter(3 * SEC, 0, 4, ("a",)))


class TestEtatBorne(unittest.TestCase):
    def test_eviction_du_groupe_le_plus_ancien(self) -> None:
        f = Fenetre(regle(2, max_groups=2))
        alimenter(f, [(0, "a"), (1, "b"), (2, "c")])
        self.assertEqual((len(f), f.evictions), (2, 1))
        # « a » a perdu son comptage partiel : sa deuxième entrée ne déclenche rien
        self.assertIsNone(f.ajouter(3 * SEC, 0, 9, ("a",)))
        self.assertEqual(f.evictions, 2)

    def test_activite_recente_protege_de_l_eviction(self) -> None:
        f = Fenetre(regle(3, max_groups=2))
        alimenter(f, [(0, "a"), (1, "b"), (2, "a"), (3, "c")])  # « b » est le moins actif
        self.assertIsNotNone(f.ajouter(4 * SEC, 0, 9, ("a",)))  # « a » a gardé ses 3 entrées

    def test_expiration_silencieuse_pas_une_eviction(self) -> None:
        f = Fenetre(regle(2, "10s", max_groups=2))
        alimenter(f, [(0, "a"), (1, "b"), (100, "c"), (101, "d")])
        self.assertEqual((f.evictions, len(f)), (0, 2))

    def test_memoire_bornee_sur_beaucoup_de_cles(self) -> None:
        f = Fenetre(regle(5, max_groups=50))
        for i in range(10000):
            f.ajouter(i * SEC // 100, 0, i, ("h%d" % i,))
        self.assertLessEqual(len(f), 50)
        self.assertGreater(f.evictions, 0)


if __name__ == "__main__":
    unittest.main()

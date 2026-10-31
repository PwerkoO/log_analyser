"""Tests de analyseur_logs.stats : fréquences bornées, résumés, séries, fusion, pickle."""
import math
import pickle
import random
import unittest
from typing import Any, Dict, List

from analyseur_logs import stats
from analyseur_logs.stats import Agregat, Frequences, Resume, Serie


def frequences(valeurs: List[Any], max_keys: int = 100) -> Frequences:
    f = Frequences(max_keys)
    for v in valeurs:
        f.ajouter(v)
    return f


class TestFrequences(unittest.TestCase):
    def test_exact_sous_le_plafond(self) -> None:
        f = frequences(["a", "b", "a", "c", "a", "b"])
        self.assertEqual(f.top(10), [("a", 3), ("b", 2), ("c", 1)])
        self.assertEqual((f.total, f.sans_valeur, f.erreur_max, f.approx, f.distinctes()), (6, 0, 0, False, 3))

    def test_none_a_part(self) -> None:
        f = frequences(["a", None, None, "a"])
        self.assertEqual((f.sans_valeur, f.total, f.top(5)), (2, 2, [("a", 2)]))

    def test_egalites_departagees_par_la_valeur(self) -> None:
        self.assertEqual(frequences(["b", "a", "c"]).top(3), [("a", 1), ("b", 1), ("c", 1)])
        self.assertEqual(frequences([10, 9, 100]).top(3), [(9, 1), (10, 1), (100, 1)])   # ordre numérique

    def test_top_plus_grand_que_le_nombre_de_valeurs(self) -> None:
        self.assertEqual(len(frequences(["a"]).top(50)), 1)

    def test_pile_au_plafond_reste_exact(self) -> None:
        f = frequences(["a", "b", "c"] * 3, max_keys=3)
        self.assertEqual((f.approx, f.top(3)), (False, [("a", 3), ("b", 3), ("c", 3)]))

    def test_depassement_bascule_en_approx(self) -> None:
        f = frequences(["a", "b", "c", "d"], max_keys=3)   # « d » arrive table pleine
        self.assertTrue(f.approx)
        self.assertEqual((f.erreur_max, f.compteurs), (1, {}))

    def test_valeur_frequente_toujours_presente_et_borne_vraie(self) -> None:
        hasard = random.Random(7)
        valeurs = ["chaud"] * 3000 + ["h%d" % hasard.randrange(5000) for _ in range(12000)]
        hasard.shuffle(valeurs)
        f = frequences(valeurs, max_keys=50)
        self.assertTrue(f.approx)
        n = f.compteurs["chaud"]
        self.assertLessEqual(n, 3000)
        self.assertGreaterEqual(n + f.erreur_max, 3000)          # le compte réel est dans [n, n + erreur_max]
        self.assertLessEqual(len(f.compteurs), 50)
        self.assertLessEqual(f.erreur_max, len(valeurs) // 51)   # borne théorique n / (k + 1)

    def test_borne_pour_toutes_les_valeurs(self) -> None:
        hasard = random.Random(3)
        valeurs = [hasard.choice("abcdefghij") if hasard.random() < 0.5 else "x%d" % hasard.randrange(300)
                   for _ in range(5000)]
        f = frequences(valeurs, max_keys=20)
        vrais = {}  # type: Dict[str, int]
        for v in valeurs:
            vrais[v] = vrais.get(v, 0) + 1
        for v, vrai in vrais.items():
            estime = f.compteurs.get(v, 0)
            self.assertLessEqual(estime, vrai)
            self.assertGreaterEqual(estime + f.erreur_max, vrai)

    def test_toutes_distinctes_temps_lineaire(self) -> None:
        f = Frequences(100)
        for i in range(50000):
            f.ajouter("v%d" % i)
        self.assertLessEqual(len(f.compteurs), 100)
        self.assertLessEqual(f.erreur_max, 50000 // 101)   # n / (k + 1) tours de décrément au plus

    def test_fusion_exacte_si_ca_tient(self) -> None:
        a, b = frequences(["x", "y", "x"]), frequences(["y", "z", None])
        a.fusionner(b)
        self.assertEqual((a.top(5), a.sans_valeur, a.total, a.approx), ([("x", 2), ("y", 2), ("z", 1)], 1, 5, False))

    def test_fusion_depasse_le_plafond(self) -> None:
        a = frequences(["a"] * 5 + ["b"] * 4, max_keys=3)
        b = frequences(["c"] * 3 + ["d"] * 2, max_keys=3)
        a.fusionner(b)   # 4 valeurs > 3 : on retire le 4e compte (2)
        self.assertTrue(a.approx)
        self.assertEqual((a.compteurs, a.erreur_max), ({"a": 3, "b": 2, "c": 1}, 2))

    def test_fusion_borne_vraie(self) -> None:
        hasard = random.Random(11)
        morceaux = [["chaud"] * 800 + ["v%d" % hasard.randrange(2000) for _ in range(3000)] for _ in range(3)]
        total = []  # type: List[str]
        agrege = Frequences(40)
        for m in morceaux:
            hasard.shuffle(m)
            total.extend(m)
            agrege.fusionner(frequences(m, max_keys=40))
        n = agrege.compteurs.get("chaud", 0)
        self.assertTrue(n <= 2400 <= n + agrege.erreur_max)
        self.assertLessEqual(len(agrege.compteurs), 40)

    def test_fusion_ordre_des_fichiers_deterministe(self) -> None:
        def construire() -> Frequences:
            parts = [frequences(["a%d" % (i % 7) for i in range(100)], 5), frequences(["b%d" % (i % 9) for i in range(100)], 5)]
            parts[0].fusionner(parts[1])
            return parts[0]
        self.assertEqual(construire().compteurs, construire().compteurs)


class TestResume(unittest.TestCase):
    def resume(self, valeurs: List[Any]) -> Resume:
        r = Resume()
        for v in valeurs:
            r.ajouter(v)
        return r

    def test_exact(self) -> None:
        r = self.resume([3, 1, 2, 10])
        self.assertEqual((r.n, r.minimum, r.maximum, r.somme, r.moyenne()), (4, 1, 10, 16, 4.0))
        self.assertIsInstance(r.somme, int)

    def test_vide(self) -> None:
        r = Resume()
        self.assertEqual((r.n, r.moyenne(), r.percentile(50), r.minimum), (0, None, None, None))

    def test_none_et_non_fini_comptes_a_part(self) -> None:
        r = self.resume([1.5, None, float("nan"), float("inf")])
        self.assertEqual((r.n, r.sans_valeur), (1, 3))

    def test_valeur_unique(self) -> None:
        r = self.resume([0.512])
        self.assertTrue(all(r.percentile(q) == 0.512 for q in stats.PERCENTILES))

    def test_zero_et_negatifs(self) -> None:
        r = self.resume([-100, -10, 0, 0, 5, 50])
        self.assertEqual((r.minimum, r.maximum, r.zeros), (-100, 50, 2))
        self.assertEqual(r.percentile(1), -100)           # borné par le minimum exact
        self.assertEqual(r.percentile(50), 0.0)
        self.assertEqual(r.percentile(100), 50)           # borné par le maximum exact
        self.assertLess(r.percentile(20), -9.0)

    def test_percentiles_a_un_pour_cent(self) -> None:
        r = self.resume(list(range(1, 10001)))
        for q in (50, 90, 95, 99):
            attendu = q * 100
            self.assertLessEqual(abs(r.percentile(q) - attendu) / attendu, 0.011, q)

    def test_percentiles_sur_des_durees(self) -> None:
        hasard = random.Random(5)
        valeurs = sorted(hasard.lognormvariate(-2, 1.5) for _ in range(20000))
        r = self.resume(valeurs)
        for q in (50, 90, 99):
            exact = valeurs[math.ceil(q / 100 * len(valeurs)) - 1]
            self.assertLessEqual(abs(r.percentile(q) - exact) / exact, 0.011, q)

    def test_fusion_egale_une_passe(self) -> None:
        hasard = random.Random(9)
        valeurs = [hasard.randint(-500, 5000) for _ in range(3000)]
        entier = self.resume(valeurs)
        a, b = self.resume(valeurs[:1000]), self.resume(valeurs[1000:])
        a.fusionner(b)
        self.assertEqual((a.n, a.somme, a.minimum, a.maximum, a.zeros), (entier.n, entier.somme, entier.minimum, entier.maximum, entier.zeros))
        self.assertEqual([a.percentile(q) for q in stats.PERCENTILES], [entier.percentile(q) for q in stats.PERCENTILES])

    def test_fusion_avec_vide(self) -> None:
        a = self.resume([4, 5])
        a.fusionner(Resume())
        vide = Resume()
        vide.fusionner(a)
        self.assertEqual((a.n, vide.n, vide.minimum, vide.maximum), (2, 2, 4, 5))

    def test_memoire_bornee(self) -> None:
        r = self.resume([1.0001 ** i for i in range(1, 20000)])
        self.assertLess(len(r._positifs), 2500)


class TestSerie(unittest.TestCase):
    H = 3600 * 10 ** 6

    def test_alignement_sur_les_heures(self) -> None:
        s = Serie(self.H, 100)
        for t in (10 * self.H, 10 * self.H + 1, 11 * self.H - 1, 11 * self.H):
            s.ajouter(t)
        self.assertEqual(s.cases, {10 * self.H: 3, 11 * self.H: 1})   # 10:00:00 pile appartient à la case 10:00

    def test_plafond(self) -> None:
        s = Serie(self.H, 2)
        for h in (1, 2, 3, 3, 1):
            s.ajouter(h * self.H)
        self.assertEqual((sorted(s.cases), s.hors_plafond, s.cases[1 * self.H]), ([self.H, 2 * self.H], 2, 2))

    def test_lignes_remplies(self) -> None:
        s = Serie(self.H, 100)
        s.ajouter(1 * self.H)
        s.ajouter(4 * self.H)
        lignes, complete = s.lignes()
        self.assertEqual((lignes, complete), ([(self.H, 1), (2 * self.H, 0), (3 * self.H, 0), (4 * self.H, 1)], True))

    def test_date_aberrante_serie_creuse(self) -> None:
        s = Serie(self.H, 100)
        s.ajouter(0)
        s.ajouter(self.H * 24 * 365 * 100)
        lignes, complete = s.lignes()
        self.assertFalse(complete)
        self.assertEqual(len(lignes), 2)

    def test_vide(self) -> None:
        self.assertEqual(Serie(self.H, 10).lignes(), ([], True))

    def test_fusion_et_plafond(self) -> None:
        a, b = Serie(self.H, 2), Serie(self.H, 2)
        a.ajouter(1 * self.H)
        b.ajouter(1 * self.H)
        b.ajouter(2 * self.H)
        a.fusionner(b)
        self.assertEqual(a.cases, {self.H: 2, 2 * self.H: 1})
        c = Serie(self.H, 2)
        c.ajouter(3 * self.H)
        c.hors_plafond = 4
        a.fusionner(c)
        self.assertEqual((len(a.cases), a.hors_plafond), (2, 5))

    def test_date_avant_1970_alignee(self) -> None:
        s = Serie(self.H, 10)
        s.ajouter(-1)
        self.assertEqual(list(s.cases), [-self.H])


class TestAgregat(unittest.TestCase):
    def agregat(self) -> Agregat:
        return Agregat(("host",), ("duree",), 3600 * 10 ** 6, 10, 10)

    def test_fusion(self) -> None:
        a, b = self.agregat(), self.agregat()
        a.entrees, b.entrees, b.sans_date = 3, 4, 2
        a.frequences["host"].ajouter("x")
        b.frequences["host"].ajouter("x")
        b.resumes["duree"].ajouter(2.0)
        assert a.serie is not None and b.serie is not None
        b.serie.ajouter(0)
        a.fusionner(b)
        self.assertEqual((a.entrees, a.sans_date, a.frequences["host"].top(1), a.resumes["duree"].n, a.serie.cases),
                         (7, 2, [("x", 2)], 1, {0: 1}))

    def test_sans_serie(self) -> None:
        a = Agregat((), (), None, 10, 10)
        a.fusionner(Agregat((), (), None, 10, 10))
        self.assertIsNone(a.serie)

    def test_picklable(self) -> None:
        a = self.agregat()
        a.frequences["host"].ajouter("h")
        a.resumes["duree"].ajouter(1.0)
        copie = pickle.loads(pickle.dumps(a))
        self.assertEqual(copie.frequences["host"].top(1), [("h", 1)])
        self.assertEqual(copie.resumes["duree"].n, 1)


if __name__ == "__main__":
    unittest.main()

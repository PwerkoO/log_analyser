"""Tests de `pagination` : cahier de résultats écrit en flux, lu par pages."""
import os
import tempfile
import threading
import unittest
from typing import Any, List
from unittest import mock

from analyseur_logs.pagination import Cahier
from analyseur_logs.suites import ErreurTri


def enr(i: int) -> Any:
    return (i * 10, 0, i, "règle", None, "clé %d" % i)   # (t, fichier, lineno, ...) comme un événement


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chemin = os.path.join(self.tmp.name, "cahier")

    def cahier(self, n: int, **kw: Any) -> Cahier:
        c = Cahier(self.chemin, **kw)
        for i in range(n):
            c.ecrire(enr(i))
        c.terminer()
        return c


class TestPages(Base):
    def test_vide(self) -> None:
        c = self.cahier(0)
        self.assertEqual((c.publies(), c.page(0, 10), c.aller_a_date(5)), (0, [], 0))

    def test_un_seul_enregistrement(self) -> None:
        c = self.cahier(1)
        self.assertEqual(c.page(0, 10), [enr(0)])
        self.assertEqual(c.page(1, 10), [])

    def test_pages_a_travers_les_blocs(self) -> None:
        c = self.cahier(95, pas=10, lot=7)
        self.assertEqual(c.publies(), 95)
        self.assertEqual(c.page(0, 95), [enr(i) for i in range(95)])
        for debut in (0, 9, 10, 11, 19, 20, 94):   # avant, sur et après chaque frontière de bloc
            self.assertEqual(c.page(debut, 4), [enr(i) for i in range(debut, min(debut + 4, 95))], debut)

    def test_hors_limites(self) -> None:
        c = self.cahier(5, pas=2)
        self.assertEqual((c.page(5, 3), c.page(99, 3), c.page(-1, 3), c.page(0, 0), c.page(0, -2)), ([], [], [], [], []))
        self.assertEqual(c.page(3, 100), [enr(3), enr(4)])

    def test_cle_personnalisee(self) -> None:
        c = Cahier(self.chemin, cle=lambda r: r["t"], pas=2)
        for t in (3, 7, 7, 12):
            c.ecrire({"t": t})
        c.terminer()
        self.assertEqual(c.page(1, 2), [{"t": 7}, {"t": 7}])
        self.assertEqual(c.aller_a_date(8), 3)

    def test_valeur_non_serialisable(self) -> None:
        c = Cahier(self.chemin)
        with self.assertRaises(ErreurTri):
            c.ecrire((1, object()))
        c.supprimer()


class TestAllerADate(Base):
    def test_avant_pendant_apres(self) -> None:
        c = self.cahier(95, pas=10)   # dates 0, 10, ..., 940
        self.assertEqual(c.aller_a_date(-5), 0)
        self.assertEqual(c.aller_a_date(0), 0)
        self.assertEqual(c.aller_a_date(10), 1)
        self.assertEqual(c.aller_a_date(11), 2)      # entre deux enregistrements : le suivant
        self.assertEqual(c.aller_a_date(100), 10)    # exactement le début d'un bloc
        self.assertEqual(c.aller_a_date(99), 10)     # juste avant le début d'un bloc
        self.assertEqual(c.aller_a_date(940), 94)
        self.assertEqual(c.aller_a_date(941), 95)    # après le dernier : publies()
        self.assertEqual(c.aller_a_date(10 ** 12), 95)

    def test_dates_egales_a_cheval_sur_deux_blocs(self) -> None:
        c = Cahier(self.chemin, pas=3, lot=2)
        for i, t in enumerate([1, 5, 5, 5, 5, 5, 5, 9]):
            c.ecrire((t, i))
        c.terminer()
        self.assertEqual(c.aller_a_date(5), 1)   # le premier des cinq, même si le bloc suivant commence aussi à 5
        self.assertEqual(c.aller_a_date(6), 7)

    def test_chaque_rang_est_retrouve(self) -> None:
        c = self.cahier(57, pas=4, lot=5)
        for i in range(57):
            self.assertEqual(c.aller_a_date(i * 10), i)


class TestEcritureEnCours(Base):
    def test_publication_par_lots(self) -> None:
        c = Cahier(self.chemin, pas=10, lot=4)
        for i in range(6):
            c.ecrire(enr(i))
        self.assertEqual(c.publies(), 4)          # 5e et 6e pas encore vidés sur disque
        self.assertEqual(c.page(0, 10), [enr(i) for i in range(4)])
        self.assertFalse(c.termine)
        c.terminer()
        self.assertEqual((c.publies(), c.termine), (6, True))
        self.assertEqual(c.page(4, 10), [enr(4), enr(5)])

    def test_lecteur_pendant_l_ecriture(self) -> None:
        c = Cahier(self.chemin, pas=50, lot=10)
        erreurs = []  # type: List[BaseException]
        fini = threading.Event()

        def lire() -> None:
            try:
                while not fini.is_set():
                    n = c.publies()
                    if n:
                        page = c.page(max(n - 7, 0), 7)
                        self.assertEqual(page, [enr(i) for i in range(max(n - 7, 0), n)][:len(page)])
                        self.assertEqual(c.aller_a_date((n - 1) * 10), n - 1)
            except BaseException as e:   # noqa: BLE001 - remonté dans le thread principal
                erreurs.append(e)

        t = threading.Thread(target=lire)
        t.start()
        for i in range(3000):
            c.ecrire(enr(i))
        c.terminer()
        fini.set()
        t.join()
        self.assertEqual(erreurs, [])
        self.assertEqual(c.publies(), 3000)

    def test_ecrire_apres_terminer(self) -> None:
        c = self.cahier(1)
        with self.assertRaises(RuntimeError):
            c.ecrire(enr(2))
        c.terminer()   # idempotent


class TestErreurs(Base):
    def test_dossier_introuvable(self) -> None:
        with self.assertRaises(ErreurTri):
            Cahier(os.path.join(self.tmp.name, "absent", "c"))

    def test_disque_plein_a_l_ecriture(self) -> None:
        c = Cahier(self.chemin)
        with mock.patch("analyseur_logs.pagination.marshal.dump", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(ErreurTri):
                c.ecrire(enr(0))
        c.supprimer()

    def test_fichier_tronque_ou_abime(self) -> None:
        c = self.cahier(20, pas=5)
        with open(self.chemin, "r+b") as f:
            f.truncate(30)
        with self.assertRaises(ErreurTri):
            c.page(0, 20)
        with self.assertRaises(ErreurTri):
            c.aller_a_date(190)

    def test_supprimer_est_idempotent(self) -> None:
        c = self.cahier(3)
        c.supprimer()
        self.assertFalse(os.path.exists(self.chemin))
        c.supprimer()
        self.assertRaises(ValueError, Cahier, self.chemin, pas=0)


if __name__ == "__main__":
    unittest.main()

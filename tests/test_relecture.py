"""Tests de analyseur_logs.relecture : entrée complète à partir de fichier:ligne."""

import os
import tempfile
import unittest
from typing import Any, Dict, List
from unittest import mock

from analyseur_logs import relecture
from analyseur_logs.config import valider_profil
from analyseur_logs.parser import ErreurLecture, Statistiques, lire_entrees
from analyseur_logs.relecture import RelectureAnnulee, Relecteur

DEBUT = r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<message>.*)$"


def profil(**extra: Any) -> Any:
    d = {
        "version": 1,
        "name": "t",
        "start_line": DEBUT,
        "fields": {"date": {"type": "date"}},
        "date_format": "%Y-%m-%d %H:%M:%S",
        "unmatched": "ignore",
        "rules": [],
    }  # type: Dict[str, Any]
    d.update(extra)
    return valider_profil(d, "t")


def entete(i: int, niveau: str = "INFO") -> str:
    return "2026-10-28 10:%02d:%02d [%s] message %d" % (i // 60 % 60, i % 60, niveau, i)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ecrire(self, contenu: bytes, nom: str = "a.log") -> str:
        chemin = os.path.join(self.tmp.name, nom)
        with open(chemin, "wb") as f:
            f.write(contenu)
        return chemin


class TestEntree(Base):
    def test_entree_simple_et_multilignes(self) -> None:
        chemin = self.ecrire(
            (
                "\n".join(
                    [
                        entete(1),
                        entete(2, "ERROR"),
                        "java.lang.Boom",
                        "\tat a.B.c(B.java:3)",
                        "Caused by: x",
                        "\t... 12 more",
                        entete(3),
                    ]
                )
                + "\n"
            ).encode()
        )
        r = Relecteur(profil())
        self.assertEqual(r.entree(chemin, 1), ([entete(1)], False))
        lignes, tronquee = r.entree(chemin, 2)
        self.assertEqual(
            (lignes, tronquee),
            ([entete(2, "ERROR"), "java.lang.Boom", "\tat a.B.c(B.java:3)", "Caused by: x", "\t... 12 more"], False),
        )
        self.assertEqual(r.entree(chemin, 7), ([entete(3)], False))

    def test_derniere_entree_sans_fin_de_ligne(self) -> None:
        chemin = self.ecrire((entete(1) + "\n" + entete(2) + "\n\tsuite sans saut").encode())
        self.assertEqual(Relecteur(profil()).entree(chemin, 2), ([entete(2), "\tsuite sans saut"], False))

    def test_crlf_et_ligne_vide_de_suite(self) -> None:
        chemin = self.ecrire((entete(1) + "\r\n\r\ndétail\r\n" + entete(2) + "\r\n").encode())
        self.assertEqual(Relecteur(profil()).entree(chemin, 1), ([entete(1), "", "détail"], False))

    def test_bom_et_encodage_du_profil(self) -> None:
        chemin = self.ecrire(b"\xef\xbb\xbf" + (entete(1) + "\n" + entete(2) + " é\n").encode("utf-8"))
        r = Relecteur(profil())
        self.assertEqual(r.entree(chemin, 1)[0], [entete(1)])
        self.assertEqual(r.entree(chemin, 2)[0], [entete(2) + " é"])
        chemin = self.ecrire((entete(1) + " é\n" + entete(2) + "\n").encode("cp1252"), "c.log")
        self.assertEqual(Relecteur(profil(encoding="cp1252")).entree(chemin, 1)[0], [entete(1) + " é"])

    def test_octets_invalides_remplaces(self) -> None:
        chemin = self.ecrire(entete(1).encode() + b" \xff\xfe\n")
        self.assertIn("�", Relecteur(profil()).entree(chemin, 1)[0][0])

    def test_tronquee_a_max_entry_lines(self) -> None:
        chemin = self.ecrire(("\n".join([entete(1)] + ["suite %d" % i for i in range(10)] + [entete(2)])).encode())
        lignes, tronquee = Relecteur(profil(max_entry_lines=3)).entree(chemin, 1)
        self.assertEqual((len(lignes), tronquee), (3, True))
        lignes, tronquee = Relecteur(profil(max_entry_lines=11)).entree(chemin, 1)
        self.assertEqual((len(lignes), tronquee), (11, False))  # exactement la limite : pas tronquée

    def test_utf16_relu_depuis_le_debut(self) -> None:
        contenu = (entete(1) + "\n" + entete(2) + "\n\tsuite\n").encode("utf-16-le")
        chemin = self.ecrire(contenu)
        r = Relecteur(profil(encoding="utf-16-le"))
        self.assertFalse(r._indexable)
        self.assertEqual(r.entree(chemin, 2)[0], [entete(2), "\tsuite"])


class TestAnnulation(Base):
    def test_index_interrompu_leve_et_n_est_pas_garde(self) -> None:
        chemin = self.ecrire(("\n".join(entete(i) for i in range(50)) + "\n").encode())
        annule = [True]
        r = Relecteur(profil(), arret=lambda: annule[0])
        with self.assertRaises(RelectureAnnulee):
            r.entree(chemin, 5)
        annule[0] = False  # le même relecteur sert ensuite : l'index n'a pas été gardé à moitié
        self.assertEqual(r.entree(chemin, 5)[0], [entete(4)])

    def test_sans_arret_rien_ne_change(self) -> None:
        chemin = self.ecrire((entete(1) + "\n").encode())
        self.assertEqual(Relecteur(profil(), arret=lambda: False).entree(chemin, 1), ([entete(1)], False))

    def test_utf16_relecture_interrompue(self) -> None:
        lignes = [entete(i) for i in range(relecture.LIGNES_ENTRE_ARRETS * 2)]
        chemin = self.ecrire(("\n".join(lignes) + "\n").encode("utf-16-le"))
        r = Relecteur(profil(encoding="utf-16-le"), arret=lambda: True)
        with self.assertRaises(RelectureAnnulee):
            r.entree(chemin, relecture.LIGNES_ENTRE_ARRETS + 5)


class TestMemesCoupesQueLeParser(Base):
    """`--full` doit montrer la même entrée que la recherche : mêmes coupes de ligne et d'entrée."""

    def comparer(self, contenu: str, **extra: Any) -> None:
        chemin = self.ecrire(contenu.encode("utf-8"))
        p = profil(**extra)
        stats = Statistiques(chemin)
        with open(chemin, encoding="utf-8", newline="\n") as f:
            entrees = list(lire_entrees(p, f, stats))
        relecteur = Relecteur(p)
        for e in entrees:
            self.assertEqual(relecteur.entree(chemin, e.lineno), (e.lignes, e.tronquee), "ligne %d" % e.lineno)

    def test_ligne_geante_dans_une_entree(self) -> None:
        self.comparer(
            "\n".join([entete(1), "x" * 5000, "\tsuite", entete(2), "y" * 5000 + " fin"]) + "\n", max_line_length=100
        )

    def test_ligne_de_debut_geante_et_derniere_sans_fin_de_ligne(self) -> None:
        self.comparer(entete(1) + "z" * 3000 + "\n" + entete(2) + "\n" + "w" * 3000, max_line_length=100)

    def test_max_entry_length(self) -> None:
        corps = "".join("detail %02d........\n" % i for i in range(30))
        self.comparer(entete(1) + "\n" + corps + entete(2) + "\n", max_line_length=60, max_entry_length=120)

    def test_grosse_ligne_puis_ligne_courte(self) -> None:
        self.comparer(
            "\n".join([entete(1), "g" * 90, "courte", entete(2)]) + "\n", max_line_length=40, max_entry_length=50
        )

    def test_ligne_coupee_conservee_et_marquee(self) -> None:
        chemin = self.ecrire((entete(1) + "\n" + "q" * 4000 + "\n" + entete(2) + "\n").encode())
        lignes, tronquee = Relecteur(profil(max_line_length=100)).entree(chemin, 1)
        self.assertEqual((lignes[1], tronquee), ("q" * 100, True))


class TestChangements(Base):
    def test_fichier_modifie(self) -> None:
        chemin = self.ecrire((entete(1) + "\nplus un début\n" + entete(2) + "\n").encode())
        with self.assertRaises(ErreurLecture) as ctx:
            Relecteur(profil()).entree(chemin, 2)
        self.assertIn("le fichier a changé", str(ctx.exception))
        self.assertIn(chemin, str(ctx.exception))

    def test_fichier_raccourci(self) -> None:
        chemin = self.ecrire((entete(1) + "\n").encode())
        with self.assertRaises(ErreurLecture) as ctx:
            Relecteur(profil()).entree(chemin, 5)
        self.assertIn("n'existe plus", str(ctx.exception))

    def test_fichier_supprime(self) -> None:
        chemin = self.ecrire((entete(1) + "\n").encode())
        r = Relecteur(profil())
        r.entree(chemin, 1)
        os.unlink(chemin)
        with self.assertRaises(ErreurLecture):
            r.entree(chemin, 1)
        with self.assertRaises(ErreurLecture):
            Relecteur(profil()).entree(chemin, 1)


class TestIndex(Base):
    def contenu(self, n: int) -> List[str]:
        lignes = []  # type: List[str]
        for i in range(n):
            lignes.append(entete(i, "ERROR" if i % 7 == 0 else "INFO"))
            if i % 7 == 0:
                lignes.extend(["Exception %d" % i, "\tat x.Y(Y.java:%d)" % i, "Caused by: z"])
        return lignes

    def test_identique_au_parser_avec_beaucoup_de_points_de_reprise(self) -> None:
        lignes = self.contenu(300)
        chemin = self.ecrire(("\n".join(lignes) + "\n").encode())
        p = profil()
        attendu = {e.lineno: e.lignes for e in lire_entrees(p, [l + "\n" for l in lignes], Statistiques("t"))}
        with mock.patch.object(relecture, "TAILLE_BLOC", 97):  # un point de reprise toutes les quelques lignes
            r = Relecteur(p)
            for lineno, lignes_attendues in attendu.items():
                self.assertEqual(r.entree(chemin, lineno)[0], lignes_attendues, lineno)
            lignes_index, octets = r._indexes[chemin]
            self.assertGreater(len(lignes_index), 20)
            self.assertEqual(lignes_index, sorted(lignes_index))

    def test_index_construit_une_fois_par_fichier(self) -> None:
        chemin = self.ecrire(("\n".join(self.contenu(30)) + "\n").encode())
        r = Relecteur(profil())
        with mock.patch.object(Relecteur, "_construire_index", wraps=Relecteur._construire_index) as construire:
            for lineno in (1, 5, 6, 7):
                r.entree(chemin, lineno)
            self.assertEqual(construire.call_count, 1)

    def test_ligne_plus_longue_qu_un_bloc(self) -> None:
        longue = entete(1) + " " + "x" * 5000
        chemin = self.ecrire((longue + "\n" + entete(2) + "\n").encode())
        with mock.patch.object(relecture, "TAILLE_BLOC", 100):
            r = Relecteur(profil())
            self.assertEqual(r.entree(chemin, 1)[0], [longue])
            self.assertEqual(r.entree(chemin, 2)[0], [entete(2)])

    def test_ligne_geante_ne_charge_pas_le_fichier_en_memoire(self) -> None:
        import tracemalloc

        chemin = self.ecrire(b"x" * (8 * 1024 * 1024))  # 8 Mo sans un seul saut de ligne
        with mock.patch.object(relecture, "TAILLE_BLOC", 64 * 1024):
            tracemalloc.start()
            try:
                lignes, octets = Relecteur._construire_index(chemin)
                _, pic = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        self.assertEqual((lignes, octets), ([1], [0]))
        self.assertLess(pic, 1024 * 1024)  # quelques blocs de 64 Ko, pas 8 Mo

    def test_index_apres_une_ligne_geante(self) -> None:
        geante = entete(1) + " " + "x" * 300000
        chemin = self.ecrire((geante + "\n" + entete(2) + "\n\tsuite\n" + entete(3) + "\n").encode())
        with mock.patch.object(relecture, "TAILLE_BLOC", 4096):
            r = Relecteur(profil())
            self.assertEqual(r.entree(chemin, 2)[0], [entete(2), "\tsuite"])
            self.assertEqual(r.entree(chemin, 4)[0], [entete(3)])

    def test_fichier_vide(self) -> None:
        chemin = self.ecrire(b"")
        with self.assertRaises(ErreurLecture):
            Relecteur(profil()).entree(chemin, 1)


if __name__ == "__main__":
    unittest.main()

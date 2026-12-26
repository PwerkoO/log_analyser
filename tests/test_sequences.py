"""Tests de analyseur_logs.sequences : A suivi de B, A sans B, FIFO, bornes, débordement."""

import unittest
from typing import Any, List, Tuple

from analyseur_logs.config import RegleSequence, valider_profil
from analyseur_logs.detection import INCOMPLET, MANQUE, SUIVI, Detection
from analyseur_logs.sequences import ROLE_FIRST, ROLE_THEN, Sequence

SEC = 10**6
A, B, AB = ROLE_FIRST, ROLE_THEN, ROLE_FIRST | ROLE_THEN
DEBUT = r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<host>\S+) (?P<message>.*)$"


def regle(mode: str = "missing", within: str = "30s", max_pending: int = 10000) -> RegleSequence:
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
                    "kind": "entry",
                    "match": {"field": "message", "starts_with": "REQ"},
                    "action": "extract",
                    "fields": {"id": {"source": "message", "regex": "id=(?P<v>\\w+)", "type": "str"}},
                },
                {
                    "name": "s",
                    "kind": "sequence",
                    "mode": mode,
                    "correlate": ["id"],
                    "within": within,
                    "max_pending": max_pending,
                    "first": {"field": "message", "starts_with": "REQ"},
                    "then": {"field": "message", "starts_with": "RESP"},
                },
            ],
        },
        "t",
    )
    r = profil.rules[1]
    assert isinstance(r, RegleSequence)
    return r


class Banc:
    """Joue des événements (secondes, rôle, identifiant) comme le Detecteur : expirations d'abord."""

    def __init__(self, **kw: Any) -> None:
        self.seq = Sequence(regle(**kw))
        self.sorties = []  # type: List[Detection]

    def evt(self, t: float, role: int, cle: str, ligne: int = 0) -> None:
        tu = int(t * SEC)
        while True:
            echeance = self.seq.echeance()
            if echeance is None or echeance >= tu:
                break
            d = self.seq.expirer_un()
            if d is not None:
                self.sorties.append(d)
        d = self.seq.ajouter(tu, 0, ligne or int(t), role, (cle,))
        if d is not None:
            self.sorties.append(d)

    def genres(self) -> List[Tuple[str, str]]:
        return [(d.genre, d.cle[0]) for d in self.sorties]


class TestFollowedBy(unittest.TestCase):
    def test_b_dans_le_delai(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(0, A, "R1")
        b.evt(5, B, "R1")
        self.assertEqual(b.genres(), [(SUIVI, "R1")])
        d = b.sorties[0]
        self.assertEqual((d.debut, d.fin), (0, 5 * SEC))
        self.assertEqual(len(d.entrees), 2)
        self.assertEqual(len(b.seq), 0)

    def test_b_a_within_exactement_solde(self) -> None:
        b = Banc(mode="followed_by", within="30s")
        b.evt(1, A, "R2")
        b.evt(31, B, "R2")
        self.assertEqual(b.genres(), [(SUIVI, "R2")])

    def test_b_apres_le_delai_ne_solde_pas(self) -> None:
        b = Banc(mode="followed_by", within="30s")
        b.evt(2, A, "R3")
        b.evt(33, B, "R3")
        self.assertEqual(b.sorties, [])
        self.assertEqual(b.seq.then_seuls, 1)

    def test_sans_suite_rien_n_est_signale(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(0, A, "R1")
        b.evt(100, A, "R2")
        self.assertEqual(b.sorties, [])
        self.assertEqual(list(b.seq.incomplets()), [])

    def test_fifo_meme_cle_deux_fois(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(3, A, "R4", ligne=4)
        b.evt(4, A, "R4", ligne=5)
        b.evt(6, B, "R4", ligne=7)
        self.assertEqual(b.genres(), [(SUIVI, "R4")])
        self.assertEqual(b.sorties[0].entrees[0], (3 * SEC, 0, 4))  # le plus ancien A est soldé
        self.assertEqual(len(b.seq), 1)

    def test_cles_independantes(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(0, A, "x")
        b.evt(1, B, "y")
        self.assertEqual((b.sorties, b.seq.then_seuls), ([], 1))

    def test_role_3_b_puis_a(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(0, A, "k")
        b.evt(1, AB, "k")  # solde le A précédent, puis devient un A
        self.assertEqual(b.genres(), [(SUIVI, "k")])
        self.assertEqual(len(b.seq), 1)
        b.evt(2, B, "k")
        self.assertEqual(len(b.genres()), 2)

    def test_role_3_sans_a_precedent_devient_un_a(self) -> None:
        b = Banc(mode="followed_by")
        b.evt(0, AB, "k")
        self.assertEqual((b.sorties, len(b.seq), b.seq.then_seuls), ([], 1, 1))


class TestMissing(unittest.TestCase):
    def test_manque_a_l_expiration(self) -> None:
        b = Banc(mode="missing", within="30s")
        b.evt(2, A, "R3")
        b.evt(33, B, "R3")  # trop tard : R3 est déjà expiré
        d = b.sorties[0]
        self.assertEqual((d.genre, d.cle, d.debut, d.fin), (MANQUE, ("R3",), 2 * SEC, 32 * SEC))

    def test_b_a_temps_ne_signale_rien(self) -> None:
        b = Banc(mode="missing")
        b.evt(0, A, "R1")
        b.evt(5, B, "R1")
        self.assertEqual((b.sorties, len(b.seq)), ([], 0))

    def test_pas_d_expiration_a_l_echeance_exacte(self) -> None:
        b = Banc(mode="missing", within="30s")
        b.evt(0, A, "k")
        b.evt(30, A, "autre")
        self.assertEqual(b.sorties, [])
        b.evt(30.000001, A, "encore")
        self.assertEqual(b.genres(), [(MANQUE, "k")])

    def test_manques_dans_l_ordre_des_echeances(self) -> None:
        b = Banc(mode="missing", within="10s")
        for t, cle in ((0, "a"), (1, "b"), (2, "c")):
            b.evt(t, A, cle)
        b.evt(100, A, "z")
        self.assertEqual([c for _, c in b.genres()], ["a", "b", "c"])

    def test_incomplets_en_fin_de_flux(self) -> None:
        b = Banc(mode="missing", within="30s")
        b.evt(35, A, "R7")
        restants = list(b.seq.incomplets())
        self.assertEqual([(d.genre, d.cle, d.fin) for d in restants], [(INCOMPLET, ("R7",), 65 * SEC)])
        self.assertEqual(len(b.seq), 1)  # incomplets() ne vide pas l'état


class TestEtatBorne(unittest.TestCase):
    def test_debordement_retire_le_plus_ancien(self) -> None:
        b = Banc(mode="missing", max_pending=2)
        b.evt(0, A, "a")
        b.evt(1, A, "b")
        b.evt(2, A, "c")
        self.assertEqual((len(b.seq), b.seq.debordements), (2, 1))
        b.evt(3, B, "a")  # « a » a été retiré : ce B est seul
        self.assertEqual(b.seq.then_seuls, 1)
        self.assertEqual(b.sorties, [])  # un débordement n'est pas un manque

    def test_memoire_bornee(self) -> None:
        b = Banc(mode="missing", within="1h", max_pending=100)
        for i in range(5000):
            b.evt(i * 0.001, A, "k%d" % i)
        self.assertEqual(len(b.seq), 100)
        self.assertEqual(b.seq.debordements, 4900)
        self.assertEqual(len(b.seq._par_cle), 100)

    def test_files_vides_supprimees(self) -> None:
        b = Banc(mode="followed_by")
        for i in range(10):
            b.evt(i, A, "k%d" % i)
            b.evt(i + 0.5, B, "k%d" % i)
        self.assertEqual((len(b.seq), len(b.seq._par_cle)), (0, 0))

    def test_cle_vide_une_seule_file(self) -> None:
        seq = Sequence(regle("followed_by"))
        seq.ajouter(0, 0, 1, A, ())
        d = seq.ajouter(SEC, 0, 2, B, ())
        assert d is not None
        self.assertEqual(d.cle, ())


if __name__ == "__main__":
    unittest.main()

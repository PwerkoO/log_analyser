"""Tests de analyseur_logs.moteur : banc sur les fixtures, événements, ordre des règles, annulation."""

import calendar
import copy
import datetime
import gc
import json
import os
import shutil
import tempfile
import time
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

from analyseur_logs import moteur as moteur_module
from analyseur_logs import parser as parser_module
from analyseur_logs.config import Profil, charger_profil, valider_profil
from analyseur_logs.matchers import Predicats, compiler_profil
from analyseur_logs.moteur import (
    CLE,
    FICHIER,
    LIGNE,
    REGLE,
    ROLE,
    T,
    Moteur,
    analyser_fichier,
    horodatage_de,
    microsecondes,
)
from analyseur_logs.parser import ArretStrict, ErreurLecture, Statistiques, lire_entrees

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")

DEBUT = (
    r"^(?P<date>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(?P<level>\w+)\] (?P<host>\S+)"
    r"(?: n=(?P<n>\w+))? (?P<message>.*)$"
)
DATE = "%Y-%m-%d %H:%M:%S"
TOUT = {"field": "message", "exists": True}


def ligne(
    s: int, niveau: str = "INFO", host: str = "h1", message: str = "m", n: Optional[str] = None, minute: int = 0
) -> str:
    suite = "" if n is None else " n=%s" % n
    return "2026-10-28 10:%02d:%02d [%s] %s%s %s" % (minute, s, niveau, host, suite, message)


def profil_de(regles: List[Dict[str, Any]], **extra: Any) -> Profil:
    """Profil de test : date, level, host, n (int, groupe optionnel) et message."""
    donnees = {
        "version": 1,
        "name": "t",
        "start_line": DEBUT,
        "fields": {"date": {"type": "date"}, "n": {"type": "int"}},
        "timestamp_field": "date",
        "date_format": DATE,
        "rules": regles,
    }  # type: Dict[str, Any]
    donnees.update(extra)
    return valider_profil(donnees, "t")


def profil_exemple(regles: Optional[List[Dict[str, Any]]] = None, **extra: Any) -> Profil:
    with open(EXEMPLE, encoding="utf-8") as f:
        d = json.load(f)
    if regles is not None:
        d["rules"] = regles
    d.update(extra)
    return valider_profil(d, "exemple")


def fenetre(nom: str = "fen", match: Any = None, group_by: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        "name": nom,
        "kind": "window",
        "match": match or TOUT,
        "count": 2,
        "within": "1min",
        "group_by": ["host"] if group_by is None else group_by,
    }


def sequence(
    nom: str = "seq", first: Any = None, then: Any = None, correlate: Optional[List[str]] = None
) -> Dict[str, Any]:
    return {
        "name": nom,
        "kind": "sequence",
        "mode": "missing",
        "first": first or {"field": "message", "starts_with": "REQ"},
        "then": then or {"field": "message", "starts_with": "RESP"},
        "correlate": ["host"] if correlate is None else correlate,
        "within": "30s",
    }


def entree_seule(nom: str = "r", match: Any = None, **extra: Any) -> Dict[str, Any]:
    d = {"name": nom, "match": match or TOUT}  # type: Dict[str, Any]
    d.update(extra)
    return d


def extraire(nom: str, champ: str, regex: str, type_: str = "str") -> Dict[str, Any]:
    return entree_seule(
        nom, TOUT, action="extract", fields={champ: {"source": "message", "regex": regex, "type": type_}}
    )


def lancer(profil: Profil, lignes: List[str], fichier: int = 0, predicats: Optional[Predicats] = None) -> Any:
    """(stats, événements, moteur) pour des lignes en mémoire."""
    stats = Statistiques("mem")
    evenements = []  # type: List[Any]
    m = Moteur(profil, stats, evenements.append, fichier=fichier, predicats=predicats)
    m.consommer(lire_entrees(profil, lignes, stats))
    return stats, evenements, m


def nb_fd() -> int:
    gc.collect()  # un descripteur laissé ouvert par un test plus ancien ne doit pas se fermer pendant la mesure
    return len(os.listdir("/proc/self/fd"))


class Base(unittest.TestCase):
    def ecrire(self, texte: str) -> str:
        rep = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, rep, True)
        chemin = os.path.join(rep, "t.log")
        with open(chemin, "w", encoding="utf-8", newline="\n") as f:
            f.write(texte)
        return chemin


def lire_attentes() -> Dict[str, Any]:
    with open(os.path.join(FIXTURES, "attentes.json"), encoding="utf-8") as f:
        return json.load(f)["logs"]


# ------------------------------------------------------------------ (A) banc


class TestBancFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.attentes = lire_attentes()
        cls.profil = charger_profil(EXEMPLE)
        cls.preds = compiler_profil(cls.profil)

    def chemin(self, nom: str) -> str:
        return os.path.join(FIXTURES, nom)

    def analyse(self, nom: str) -> Any:
        evenements = []  # type: List[Any]
        res = analyser_fichier(self.chemin(nom), self.profil, sortie=evenements.append, predicats=self.preds)
        return res, evenements

    def test_quatorze_logs(self) -> None:
        self.assertEqual(len(self.attentes), 14)

    def test_compteurs_attendus(self) -> None:
        for nom, att in sorted(self.attentes.items()):
            with self.subTest(log=nom):
                res, evenements = self.analyse(nom)
                stats = res.stats
                self.assertTrue(res.complet)
                self.assertEqual({k: v for k, v in stats.selections.items() if v}, att["selections"])
                self.assertEqual(stats.invalides, att["invalides"])
                self.assertEqual({k: v for k, v in stats.sans_cle.items() if v}, att["sans_cle"])
                self.assertEqual(stats.evenements, len(evenements))
                self.assertEqual(stats.lignes, att["lignes"])
                self.assertEqual(stats.entrees, att["entrees"])

    def test_toutes_les_regles_ont_un_compteur(self) -> None:
        res, _ = self.analyse("vide.log")
        self.assertEqual(res.stats.selections, {"extraire-requete": 0, "extraire-mesures": 0, "erreur-lente": 0})
        self.assertEqual(res.stats.sans_cle, {"rafale-erreurs": 0, "requete-sans-reponse": 0, "requete-repondue": 0})

    def test_erreur_lente_entree_geante_tronquee(self) -> None:
        res, _ = self.analyse("entree_geante.log")
        self.assertEqual(res.stats.selections["erreur-lente"], 1)
        self.assertGreaterEqual(res.stats.tronquees, 1)

    def test_cle_de_tri_unique_sur_tous_les_logs(self) -> None:
        tous = []  # type: List[Any]
        for i, nom in enumerate(sorted(self.attentes)):
            evenements = []  # type: List[Any]
            analyser_fichier(self.chemin(nom), self.profil, fichier=i, sortie=evenements.append, predicats=self.preds)
            tous.extend(evenements)
        self.assertGreater(len(tous), 50)
        cles = [(e[T], e[FICHIER], e[LIGNE], e[REGLE]) for e in tous]
        self.assertEqual(len(set(cles)), len(cles))
        self.assertEqual(sorted(tous), sorted(tous, key=lambda e: (e[T], e[FICHIER], e[LIGNE], e[REGLE])))


# ------------------------------------------------------------------ (B) événements


class TestEvenementsFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profil = charger_profil(EXEMPLE)

    def analyse(self, nom: str, profil: Optional[Profil] = None) -> Any:
        evenements = []  # type: List[Any]
        res = analyser_fichier(os.path.join(FIXTURES, nom), profil or self.profil, sortie=evenements.append)
        return res.stats, evenements

    def index(self, nom: str) -> int:
        return [r.name for r in self.profil.rules].index(nom)

    def test_rafale_un_evenement_par_erreur(self) -> None:
        stats, evenements = self.analyse("rafale.log")
        with open(os.path.join(FIXTURES, "rafale.log"), encoding="utf-8") as f:
            lignes = f.read().split("\n")
        erreurs = [(i, l) for i, l in enumerate(lignes, 1) if "[ERROR]" in l]
        self.assertEqual(len(erreurs), 25)
        self.assertEqual(len(evenements), 25)
        self.assertEqual(stats.evenements, 25)
        regle = self.index("rafale-erreurs")
        for ev, (no, texte) in zip(evenements, erreurs):
            champs = texte.split(" ")
            with self.subTest(ligne=no):
                horo = datetime.datetime.strptime(champs[0] + " " + champs[1], "%Y-%m-%d %H:%M:%S")
                self.assertEqual(ev, (microsecondes(horo), 0, no, regle, 0, (champs[3],)))

    def test_cles_longues_coupees_et_comptees(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            donnees = json.load(f)
        donnees["max_key_length"] = 2
        court = valider_profil(donnees, "t")
        stats, evenements = self.analyse("rafale.log", court)
        regle = [r.name for r in court.rules].index("rafale-erreurs")
        cles = [e[CLE] for e in evenements if e[REGLE] == regle]
        self.assertEqual(len(cles), 25)
        self.assertTrue(all(len(c[0]) == 2 for c in cles), cles)
        self.assertEqual(stats.cles_coupees, 25)
        stats, _ = self.analyse("rafale.log")  # limite par défaut : rien n'est coupé
        self.assertEqual(stats.cles_coupees, 0)

    def test_lecteur_de_cle_ne_coupe_que_les_textes(self) -> None:
        from types import SimpleNamespace

        champs = {n: SimpleNamespace(type=SimpleNamespace(nom=t)) for n, t in (("h", "str"), ("n", "int"))}
        stats = Statistiques("t")
        lire = moteur_module._lecteur_cle(champs, ("h", "n"), 3, stats)
        e = SimpleNamespace(champs={"h": "abcdef", "n": 123456789})
        self.assertEqual(lire(e), ("abc", 123456789))
        self.assertEqual(stats.cles_coupees, 1)
        e = SimpleNamespace(champs={"h": "ab", "n": 1})
        self.assertEqual(lire(e), ("ab", 1))
        self.assertEqual(stats.cles_coupees, 1)
        seul = moteur_module._lecteur_cle(champs, ("h",), 3, stats)
        self.assertEqual(seul(SimpleNamespace(champs={"h": "abcdef"})), ("abc",))
        self.assertIsNone(seul(SimpleNamespace(champs={})))

    def test_sequence_roles_et_cles(self) -> None:
        stats, evenements = self.analyse("sequence.log")
        for nom in ("requete-sans-reponse", "requete-repondue"):
            with self.subTest(sequence=nom):
                i = self.index(nom)
                evs = [e for e in evenements if e[REGLE] == i]
                self.assertEqual(len(evs), 12)
                self.assertEqual(stats.sans_cle[nom], 1)
                roles = sorted(e[ROLE] for e in evs)
                self.assertEqual(roles, [1] * 7 + [2] * 5)
                self.assertEqual(
                    [e[CLE] for e in evs if e[ROLE] == 1],
                    [("R1",), ("R2",), ("R3",), ("R4",), ("R4",), ("R6",), ("R7",)],
                )
                self.assertEqual([e[CLE] for e in evs if e[ROLE] == 2], [("R1",), ("R4",), ("R5",), ("R2",), ("R3",)])
                # la ligne 10 (« REQ sans identifiant ») n'émet rien
                self.assertNotIn(10, [e[LIGNE] for e in evs])
        self.assertEqual(stats.evenements, 24)

    def test_dates_invalides_comptees_mais_sans_evenement(self) -> None:
        profil = profil_exemple(
            [entree_seule("toutes", TOUT), fenetre("fen", {"field": "message", "exists": True}, ["host"])]
        )
        stats, evenements = self.analyse("dates_invalides.log", profil)
        self.assertEqual(stats.selections["toutes"], 9)
        self.assertEqual(stats.non_reconnus["date"], 5)
        self.assertEqual(len(evenements), 4)
        self.assertEqual({e[LIGNE] for e in evenements}, {1, 7, 8, 9})

    def test_une_seule_entree_valide_error(self) -> None:
        profil = profil_exemple([fenetre("fen", {"field": "level", "equals": "ERROR"}, ["host"])])
        _, evenements = self.analyse("dates_invalides.log", profil)
        self.assertEqual([e[LIGNE] for e in evenements], [8])
        self.assertEqual(evenements[0][CLE], ("app-01",))

    def test_niveaux_invalides_comptes_mais_sans_evenement(self) -> None:
        profil = profil_exemple(
            [
                entree_seule("toutes", TOUT),
                fenetre("fen", TOUT, ["host"]),
                sequence("seq", {"field": "message", "exists": True}),
            ]
        )
        stats, evenements = self.analyse("niveaux.log", profil)
        self.assertEqual(stats.selections["toutes"], 6)
        self.assertEqual(stats.non_reconnus["niveau"], 3)
        valides = [1, 5, 7]
        self.assertEqual([e[LIGNE] for e in evenements if e[REGLE] == 1], valides)
        self.assertEqual([e[LIGNE] for e in evenements if e[REGLE] == 2], valides)
        self.assertEqual(len(evenements), 6)


class TestEvenementsMemoire(unittest.TestCase):
    def test_first_et_then_donnent_un_evenement_de_role_3(self) -> None:
        p = profil_de(
            [sequence("seq", {"field": "message", "starts_with": "X"}, {"field": "message", "starts_with": "X"})]
        )
        stats, evs, _ = lancer(p, [ligne(0, message="X a"), ligne(1, message="Y b")])
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][ROLE], 3)
        self.assertEqual(stats.evenements, 1)

    def test_first_seul_then_seul(self) -> None:
        p = profil_de([sequence("seq")])
        _, evs, _ = lancer(p, [ligne(0, message="REQ"), ligne(1, message="RESP"), ligne(2, message="autre")])
        self.assertEqual([(e[LIGNE], e[ROLE]) for e in evs], [(1, 1), (2, 2)])

    def test_fichier_donne_dans_les_evenements(self) -> None:
        p = profil_de([fenetre()])
        _, evs, _ = lancer(p, [ligne(0), ligne(1)], fichier=3)
        self.assertEqual([e[FICHIER] for e in evs], [3, 3])

    def test_cle_vide(self) -> None:
        p = profil_de([fenetre(group_by=[]), sequence(correlate=[])])
        _, evs, _ = lancer(p, [ligne(0, message="REQ")])
        self.assertEqual([e[CLE] for e in evs], [(), ()])

    def test_cle_plusieurs_champs(self) -> None:
        p = profil_de([fenetre(group_by=["host", "n", "level"])])
        _, evs, _ = lancer(p, [ligne(0, host="a", n="7")])
        self.assertEqual(evs[0][CLE], ("a", 7, "INFO"))

    def test_cle_avec_date_normalisee_en_entier(self) -> None:
        horo = datetime.datetime(2026, 10, 28, 10, 5, 3)
        attendu = microsecondes(horo)
        for group_by, cle in (
            (["date"], (attendu,)),
            (["host", "date"], ("h1", attendu)),
            (["date", "host"], (attendu, "h1")),
        ):
            with self.subTest(group_by=group_by):
                p = profil_de([fenetre(group_by=group_by), sequence(correlate=group_by)])
                _, evs, _ = lancer(p, [ligne(3, message="REQ", minute=5)])
                self.assertEqual([e[CLE] for e in evs], [cle, cle])
                for e in evs:
                    self.assertTrue(all(type(v) in (str, int) for v in e[CLE]))

    def test_groupe_optionnel_absent_ou_invalide_exclu_et_compte(self) -> None:
        p = profil_de(
            [fenetre(group_by=["n"]), sequence(correlate=["n"], first=TOUT, then={"field": "message", "equals": "zz"})]
        )
        stats, evs, _ = lancer(p, [ligne(0, n="5"), ligne(1), ligne(2, n="abc"), ligne(3, n="6")])
        self.assertEqual([(e[LIGNE], e[CLE]) for e in evs if e[REGLE] == 0], [(1, (5,)), (4, (6,))])
        self.assertEqual([e[LIGNE] for e in evs if e[REGLE] == 1], [1, 4])
        self.assertEqual(stats.sans_cle, {"fen": 2, "seq": 2})
        self.assertEqual(stats.evenements, 4)
        self.assertEqual(stats.invalides, {"n": 1})

    def test_cles_de_types_meles_se_trient(self) -> None:
        regles = [
            extraire("ex", "f", r"f=(?P<v>\S+)", "float"),
            extraire("ex2", "k", r"k=(?P<v>\d+)", "int"),
            fenetre("a", group_by=["host"]),
            fenetre("b", group_by=["k"]),
            fenetre("c", group_by=["f"]),
        ]
        p = profil_de(regles)
        _, evs, _ = lancer(p, [ligne(0, message="f=1.5 k=3"), ligne(1, message="f=2.5 k=4")])
        self.assertEqual(len(evs), 6)
        types = {e[REGLE]: type(e[CLE][0]) for e in evs}
        self.assertEqual(types, {2: str, 3: int, 4: float})
        self.assertEqual(sorted(evs), sorted(evs, key=lambda e: e[:4]))
        melange = evs + [(0, 0, 1, 9, 0, ("x",)), (0, 0, 1, 10, 0, (1,)), (0, 0, 1, 11, 0, (1.5,))]
        self.assertEqual(len(sorted(melange)), 9)

    def test_entree_multi_lignes_et_derniere_sans_fin(self) -> None:
        p = profil_de([fenetre()])
        _, evs, _ = lancer(p, [ligne(0), "suite", ligne(5)])
        self.assertEqual([e[LIGNE] for e in evs], [1, 3])

    def test_entrees_sans_sortie_ne_sont_pas_des_evenements_invalides(self) -> None:
        p = profil_de([fenetre()])
        stats, evs, _ = lancer(p, ["orpheline", ligne(0)])
        self.assertEqual(len(evs), 1)
        self.assertEqual(stats.non_reconnus["orpheline"], 1)


# ------------------------------------------------------------------ t


class TestTemps(unittest.TestCase):
    def test_microsecondes_exact(self) -> None:
        h = datetime.datetime(2026, 10, 28, 10, 0, 0, 123456)
        attendu = calendar.timegm((2026, 10, 28, 10, 0, 0)) * 10**6 + 123456
        self.assertEqual(microsecondes(h), attendu)
        self.assertIs(type(microsecondes(h)), int)

    def test_epoch_et_avant(self) -> None:
        self.assertEqual(microsecondes(datetime.datetime(1970, 1, 1)), 0)
        self.assertEqual(microsecondes(datetime.datetime(1970, 1, 1, 0, 0, 0, 1)), 1)
        self.assertEqual(microsecondes(datetime.datetime(1969, 12, 31, 23, 59, 59, 999999)), -1)
        m = microsecondes(datetime.datetime(1900, 1, 1))
        self.assertLess(m, 0)
        self.assertEqual(m, -2208988800 * 10**6)

    def test_extremes(self) -> None:
        for h in (datetime.datetime(1, 1, 1), datetime.datetime(9999, 12, 31, 23, 59, 59, 999999)):
            self.assertEqual(horodatage_de(microsecondes(h)), h)

    def test_aller_retour(self) -> None:
        for h in (
            datetime.datetime(2026, 10, 28, 10, 0, 0, 123456),
            datetime.datetime(1900, 1, 1),
            datetime.datetime(1970, 1, 1),
            datetime.datetime(2028, 2, 29, 23, 59, 59, 999999),
        ):
            self.assertEqual(horodatage_de(microsecondes(h)), h)

    @unittest.skipUnless(hasattr(time, "tzset"), "nécessite time.tzset")
    def test_independant_du_fuseau(self) -> None:
        ancien = os.environ.get("TZ")

        def restaurer() -> None:
            if ancien is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = ancien
            time.tzset()

        self.addCleanup(restaurer)
        h = datetime.datetime(2026, 3, 29, 2, 30, 0, 5)  # heure inexistante en Europe/Paris
        p = profil_de([fenetre()])
        resultats = set()
        for tz in ("UTC", "Europe/Paris", "America/New_York", "Asia/Kolkata"):
            os.environ["TZ"] = tz
            time.tzset()
            _, evs, _ = lancer(p, ["2026-03-29 02:30:00 [INFO] h1 m"])
            resultats.add((microsecondes(h), evs[0][T], microsecondes(datetime.datetime(1900, 1, 1))))
        self.assertEqual(len(resultats), 1)
        self.assertEqual(resultats.pop()[1], microsecondes(datetime.datetime(2026, 3, 29, 2, 30)))

    def test_t_d_un_evenement_est_celui_de_l_entree(self) -> None:
        p = profil_de([fenetre()])
        _, evs, _ = lancer(p, [ligne(7, minute=3), ligne(7, minute=3)])
        self.assertEqual(evs[0][T], evs[1][T])
        self.assertEqual(evs[0][T], microsecondes(datetime.datetime(2026, 10, 28, 10, 3, 7)))
        self.assertEqual(len({e[:4] for e in evs}), 2)

    def test_entrees_de_dates_differentes_t_differents(self) -> None:
        p = profil_de([fenetre()])
        _, evs, _ = lancer(p, [ligne(1), ligne(2), ligne(2), ligne(1)])
        self.assertEqual([e[T] - evs[0][T] for e in evs], [0, 10**6, 10**6, 0])


# ------------------------------------------------------------------ sortie None


class Espion:
    def __init__(self, predicat: Any) -> None:
        self.predicat = predicat
        self.appels = 0

    def __call__(self, e: Any) -> bool:
        self.appels += 1
        return self.predicat(e)


class TestSansSortie(unittest.TestCase):
    def espions(self, profil: Profil) -> Any:
        reel = compiler_profil(profil)
        fen = tuple(Espion(p) for p in reel.fenetres)
        seq = tuple((Espion(a), Espion(b)) for a, b in reel.sequences)
        return Predicats(reel.entree, fen, seq), fen, seq  # type: ignore[arg-type]

    def test_aucun_predicat_de_fenetre_ou_sequence_appele(self) -> None:
        profil = charger_profil(EXEMPLE)
        preds, fen, seq = self.espions(profil)
        res = analyser_fichier(os.path.join(FIXTURES, "sequence.log"), profil, predicats=preds)
        self.assertEqual(sum(f.appels for f in fen), 0)
        self.assertEqual(sum(a.appels + b.appels for a, b in seq), 0)
        self.assertEqual(res.stats.selections["extraire-requete"], 13)
        self.assertEqual(res.stats.evenements, 0)
        self.assertEqual(res.stats.sans_cle["requete-repondue"], 0)

    def test_temoin_avec_sortie_les_predicats_sont_appeles(self) -> None:
        profil = charger_profil(EXEMPLE)
        preds, fen, seq = self.espions(profil)
        analyser_fichier(os.path.join(FIXTURES, "sequence.log"), profil, sortie=lambda e: None, predicats=preds)
        self.assertEqual(fen[0].appels, 14)
        self.assertEqual(seq[0][0].appels, 14)
        self.assertEqual(seq[0][1].appels, 14)

    def test_compteurs_de_selection_identiques_avec_et_sans_sortie(self) -> None:
        profil = charger_profil(EXEMPLE)
        for nom in ("simple.log", "valeurs_invalides.log", "sequence.log", "rafale.log"):
            with self.subTest(log=nom):
                chemin = os.path.join(FIXTURES, nom)
                a = analyser_fichier(chemin, profil).stats
                b = analyser_fichier(chemin, profil, sortie=lambda e: None).stats
                self.assertEqual(a.selections, b.selections)
                self.assertEqual(a.invalides, b.invalides)

    def test_traiter_sans_sortie_seulement_regles_d_entree(self) -> None:
        p = profil_de([fenetre(), entree_seule("r")])
        stats, _, m = lancer(p, [ligne(0)])
        self.assertEqual(stats.selections, {"r": 1})


# ------------------------------------------------------------------ (C) ordre des règles


class TestOrdreDesRegles(unittest.TestCase):
    def test_fenetre_apres_extraction_voit_le_champ(self) -> None:
        p = profil_de([extraire("ex", "tag", r"tag=(?P<v>\w+)"), fenetre("fen", group_by=["tag"])])
        _, evs, _ = lancer(p, [ligne(0, message="tag=a"), ligne(1, message="rien")])
        self.assertEqual([(e[LIGNE], e[CLE]) for e in evs], [(1, ("a",))])

    def test_reextraction_apres_fenetre_ne_change_pas_la_cle(self) -> None:
        regles = [
            extraire("ex1", "tag", r"tag=(?P<v>\w+)"),
            entree_seule("voit-a", {"field": "tag", "equals": "a"}),
            fenetre("fen", group_by=["tag"]),
            sequence("seq", correlate=["tag"]),
            extraire("ex2", "tag", r"retag=(?P<v>\w+)"),
            entree_seule("voit-b", {"field": "tag", "equals": "b"}),
        ]
        p = profil_de(regles)
        for avec_sortie in (True, False):
            with self.subTest(avec_sortie=avec_sortie):
                stats = Statistiques("m")
                evs = []  # type: List[Any]
                m = Moteur(p, stats, evs.append if avec_sortie else None)
                m.consommer(lire_entrees(p, [ligne(0, message="REQ tag=a retag=b")], stats))
                self.assertEqual(stats.selections["voit-a"], 1)
                self.assertEqual(stats.selections["voit-b"], 1)
                if avec_sortie:
                    self.assertEqual([(e[REGLE], e[ROLE], e[CLE]) for e in evs], [(2, 0, ("a",)), (3, 1, ("a",))])

    def test_profil_sans_regle(self) -> None:
        for p in (charger_profil(os.path.join(FIXTURES, "profils", "valide_sans_regle.json")), profil_de([])):
            with self.subTest(profil=p.name):
                stats, evs, m = lancer(p, ["2026-10-28 10:00:00 [INFO] h1 m"] if p.name == "t" else [])
                self.assertEqual(stats.selections, {})
                self.assertEqual(stats.sans_cle, {})
                self.assertEqual(evs, [])
                self.assertEqual(stats.evenements, 0)

    def test_traiter_renvoie_false_sans_regle(self) -> None:
        p = profil_de([])
        stats, _, m = lancer(p, [ligne(0)])
        e = next(lire_entrees(p, [ligne(0)], Statistiques("x")))
        self.assertIs(m.traiter(e), False)

    def test_fenetre_seule(self) -> None:
        p = profil_de([fenetre()])
        stats, evs, m = lancer(p, [ligne(0), ligne(1)])
        self.assertEqual(len(evs), 2)
        self.assertEqual(stats.selections, {})
        e = next(lire_entrees(p, [ligne(0)], Statistiques("x")))
        self.assertIs(m.traiter(e), False)

    def test_traiter_vrai_seulement_si_une_regle_d_entree_selectionne(self) -> None:
        p = profil_de([entree_seule("lourd", {"field": "message", "equals": "oui"}), fenetre(), sequence()])
        stats = Statistiques("x")
        m = Moteur(p, stats, lambda ev: None)
        e1, e2, e3 = lire_entrees(p, [ligne(0, message="oui"), ligne(1, message="non"), ligne(2, message="REQ")], stats)
        self.assertIs(m.traiter(e1), True)
        self.assertIs(m.traiter(e2), False)
        self.assertIs(m.traiter(e3), False)
        self.assertEqual(stats.selections, {"lourd": 1})
        self.assertEqual(stats.evenements, 4)  # fenêtre x3 + séquence x1

    def test_traiter_vrai_aussi_sans_sortie(self) -> None:
        p = profil_de([fenetre(), entree_seule("r")])
        stats = Statistiques("x")
        m = Moteur(p, stats)
        e = next(lire_entrees(p, [ligne(0)], stats))
        self.assertIs(m.traiter(e), True)

    def test_toutes_les_regles_d_entree_evaluees(self) -> None:
        p = profil_de([entree_seule("a"), entree_seule("b"), entree_seule("c", {"field": "message", "equals": "z"})])
        stats, _, _ = lancer(p, [ligne(0), ligne(1)])
        self.assertEqual(stats.selections, {"a": 2, "b": 2, "c": 0})

    def test_mesures_et_erreur_lente_sur_la_meme_entree(self) -> None:
        profil = charger_profil(EXEMPLE)
        stats = Statistiques("m")
        evs = []  # type: List[Any]
        m = Moteur(profil, stats, evs.append)
        lignes = ["2026-10-28 10:00:00 [ERROR] h1 duree=800ms cpu=1,5"]
        m.consommer(lire_entrees(profil, lignes, stats))
        self.assertEqual(stats.selections, {"extraire-requete": 0, "extraire-mesures": 1, "erreur-lente": 1})

    def test_regle_sans_action_compte_sans_toucher_aux_champs(self) -> None:
        p = profil_de([entree_seule("r")])
        stats = Statistiques("x")
        m = Moteur(p, stats)
        e = next(lire_entrees(p, [ligne(0, n="5")], stats))
        avant = dict(e.champs)
        m.traiter(e)
        self.assertEqual(e.champs, avant)
        self.assertEqual(stats.selections, {"r": 1})
        self.assertEqual(stats.invalides, {})

    def test_action_extract_ajoute_les_champs_visibles_ensuite(self) -> None:
        p = profil_de([extraire("ex", "k", r"k=(?P<v>\d+)", "int"), entree_seule("grand", {"field": "k", "gt": 5})])
        stats, _, _ = lancer(p, [ligne(0, message="k=9"), ligne(1, message="k=2"), ligne(2)])
        self.assertEqual(stats.selections, {"ex": 3, "grand": 1})

    def test_extract_invalide_compte_dans_invalides(self) -> None:
        p = profil_de([extraire("ex", "k", r"k=(?P<v>\w+)", "int")])
        stats, _, _ = lancer(p, [ligne(0, message="k=x")])
        self.assertEqual(stats.invalides, {"k": 1})
        self.assertEqual(stats.selections, {"ex": 1})

    def test_entrees_invalides_passent_par_les_regles_d_entree(self) -> None:
        p = profil_de([entree_seule("r"), fenetre()], levels=["INFO"])
        stats, evs, _ = lancer(
            p, [ligne(0, niveau="INFO"), ligne(1, niveau="DEBUG"), "9999-99-99 00:00:00 [INFO] h1 m"]
        )
        self.assertEqual(stats.selections, {"r": 3})
        self.assertEqual([e[LIGNE] for e in evs], [1])

    def test_fichier_vide_en_memoire(self) -> None:
        p = profil_de([entree_seule("r"), fenetre()])
        stats, evs, m = lancer(p, [])
        self.assertEqual(stats.selections, {"r": 0})
        self.assertEqual(stats.sans_cle, {"fen": 0})
        self.assertEqual(evs, [])

    def test_ligne_vide_est_une_suite_ou_orpheline(self) -> None:
        p = profil_de([entree_seule("r")])
        stats, _, _ = lancer(p, ["", ligne(0), "", ligne(1)])
        self.assertEqual(stats.selections, {"r": 2})
        self.assertEqual(stats.non_reconnus["orpheline"], 1)


# ------------------------------------------------------------------ (D) analyser_fichier


class TestAnalyserFichier(Base):
    def setUp(self) -> None:
        self.profil = profil_de([entree_seule("r"), fenetre()])

    def test_fichier_vide(self) -> None:
        res = analyser_fichier(self.ecrire(""), self.profil, sortie=lambda e: None)
        self.assertTrue(res.complet)
        s = res.stats
        self.assertEqual((s.lignes, s.entrees, s.evenements), (0, 0, 0))
        self.assertEqual(s.selections, {"r": 0})
        self.assertEqual(s.sans_cle, {"fen": 0})

    def test_derniere_entree_sans_saut_de_ligne(self) -> None:
        res = analyser_fichier(self.ecrire(ligne(0) + "\n" + ligne(1)), self.profil)
        self.assertEqual(res.stats.selections, {"r": 2})

    def test_chemin_inexistant(self) -> None:
        with self.assertRaises(ErreurLecture) as cm:
            analyser_fichier(os.path.join(FIXTURES, "nexiste-pas.log"), self.profil)
        self.assertIn("nexiste-pas.log", str(cm.exception))

    def test_dossier(self) -> None:
        with self.assertRaises(ErreurLecture):
            analyser_fichier(FIXTURES, self.profil)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_arret_strict_propage_compteurs_partiels_fichier_referme(self) -> None:
        profil = profil_de([entree_seule("r")], unmatched="strict")
        chemin = self.ecrire("pas une entree\n")
        chemin2 = self.ecrire(ligne(0) + "\n9999-99-99 00:00:00 [INFO] h1 m\n")
        captures = [Statistiques(chemin), Statistiques(chemin2)]
        avant = nb_fd()
        with self.assertRaises(ArretStrict):
            analyser_fichier(chemin, profil, stats=captures[0])
        with self.assertRaises(ArretStrict) as cm:
            analyser_fichier(chemin2, profil, stats=captures[1])
        self.assertEqual(nb_fd(), avant)
        self.assertEqual(cm.exception.ligne, 2)
        self.assertEqual(cm.exception.raison, "date")
        self.assertEqual(captures[0].selections, {"r": 0})
        self.assertEqual(captures[1].selections, {"r": 1})  # l'entrée valide a été traitée
        self.assertEqual(captures[1].lignes, 2)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_annulation_apres_la_premiere_entree(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        avant = nb_fd()
        appels = []  # type: List[int]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 1):
            res = analyser_fichier(chemin, self.profil, arret=lambda: appels.append(1) or True)
        self.assertFalse(res.complet)
        self.assertEqual(appels, [1])
        self.assertEqual(res.stats.selections, {"r": 1})
        self.assertLess(res.stats.entrees, 10)
        self.assertEqual(nb_fd(), avant)

    def test_arret_jamais_vrai(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        appels = []  # type: List[int]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 1):
            res = analyser_fichier(chemin, self.profil, arret=lambda: appels.append(1) or False)
        self.assertTrue(res.complet)
        self.assertEqual(len(appels), 10)
        self.assertEqual(res.stats.selections, {"r": 10})

    def test_arret_a_la_cadence(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        appels = []  # type: List[int]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 4):
            res = analyser_fichier(chemin, self.profil, arret=lambda: appels.append(1) or len(appels) == 2)
        self.assertFalse(res.complet)
        self.assertEqual(res.stats.selections, {"r": 8})

    def test_progression_a_chaque_cadence(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        vus = []  # type: List[Any]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 4):
            res = analyser_fichier(chemin, self.profil, progression=lambda s: vus.append((s, s.selections["r"])))
        self.assertTrue(res.complet)
        self.assertEqual([n for _, n in vus], [4, 8])
        self.assertTrue(all(s is res.stats for s, _ in vus))

    def test_cadence_qui_n_est_pas_une_puissance_de_2(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        vus = []  # type: List[int]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 3):
            analyser_fichier(chemin, self.profil, progression=lambda s: vus.append(s.selections["r"]))
        self.assertEqual(vus, [3, 6, 9])

    def test_progression_pas_appelee_sous_la_cadence(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        vus = []  # type: List[Any]
        analyser_fichier(chemin, self.profil, progression=vus.append)
        self.assertEqual(vus, [])

    def test_progression_et_arret_ensemble(self) -> None:
        chemin = self.ecrire("".join(ligne(i) + "\n" for i in range(10)))
        ordre = []  # type: List[str]
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 2):
            res = analyser_fichier(
                chemin,
                self.profil,
                progression=lambda s: ordre.append("p"),
                arret=lambda: ordre.append("a") or len(ordre) >= 4,
            )
        self.assertEqual(ordre, ["p", "a", "p", "a"])
        self.assertFalse(res.complet)

    def suivre_chaque(self, lignes: int) -> Any:
        return mock.patch.object(parser_module, "CADENCE_SUIVI", lignes)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_annulation_sans_aucune_entree_reconnue(self) -> None:
        """Mauvais profil pour ce log : aucune entrée n'est rendue, l'annulation doit agir quand même."""
        chemin = self.ecrire("rien de reconnu\n" * 100)
        avant, appels = nb_fd(), []  # type: Any
        with self.suivre_chaque(4):
            res = analyser_fichier(chemin, self.profil, arret=lambda: appels.append(1) or len(appels) == 2)
        self.assertFalse(res.complet)
        self.assertEqual((len(appels), res.stats.entrees), (2, 0))
        self.assertLess(res.stats.lignes, 100)
        self.assertEqual(nb_fd(), avant)

    def test_annulation_dans_une_entree_geante(self) -> None:
        chemin = self.ecrire(ligne(0) + "\n" + "suite\n" * 100)
        with self.suivre_chaque(4):
            res = analyser_fichier(chemin, self.profil, arret=lambda: True)
        self.assertFalse(res.complet)
        self.assertLess(res.stats.lignes, 100)

    def test_progression_sans_aucune_entree_reconnue(self) -> None:
        chemin = self.ecrire("rien de reconnu\n" * 100)
        vus = []  # type: List[Any]
        with self.suivre_chaque(32):
            res = analyser_fichier(chemin, self.profil, progression=lambda s: vus.append((s.entrees, s.octets_lus)))
        self.assertTrue(res.complet)
        self.assertEqual(len(vus), 3)
        self.assertTrue(all(entrees == 0 and lus > 0 for entrees, lus in vus), vus)

    def test_fichier_vide_annulable(self) -> None:
        res = analyser_fichier(self.ecrire(""), self.profil, arret=lambda: True)
        self.assertTrue(res.complet)  # rien à lire : jamais consulté

    def test_predicats_partages_entre_deux_fichiers(self) -> None:
        profil = charger_profil(EXEMPLE)
        preds = compiler_profil(profil)
        a = analyser_fichier(os.path.join(FIXTURES, "simple.log"), profil, predicats=preds)
        b = analyser_fichier(os.path.join(FIXTURES, "valeurs_invalides.log"), profil, predicats=preds)
        seul = analyser_fichier(os.path.join(FIXTURES, "valeurs_invalides.log"), profil)
        self.assertIsNot(a.stats, b.stats)
        self.assertEqual(a.stats.selections["extraire-mesures"], 5)
        self.assertEqual(b.stats.selections["extraire-mesures"], 11)
        self.assertEqual(b.stats.selections, seul.stats.selections)
        self.assertEqual(b.stats.invalides, seul.stats.invalides)
        self.assertEqual(a.stats.invalides, {})

    def test_fichier_donne_aux_evenements(self) -> None:
        evs = []  # type: List[Any]
        analyser_fichier(self.ecrire(ligne(0) + "\n"), self.profil, fichier=2, sortie=evs.append)
        self.assertEqual([e[FICHIER] for e in evs], [2])

    def test_source_des_stats(self) -> None:
        chemin = self.ecrire(ligne(0) + "\n")
        self.assertEqual(analyser_fichier(chemin, self.profil).stats.source, chemin)


class TestConsommer(unittest.TestCase):
    def entrees(self, profil: Profil, n: int, stats: Statistiques) -> List[Any]:
        return list(lire_entrees(profil, [ligne(i) for i in range(n)], stats))

    def test_liste_d_entrees_sans_arret_ni_progression(self) -> None:
        p = profil_de([entree_seule("r")])
        stats = Statistiques("x")
        m = Moteur(p, stats)
        self.assertIs(m.consommer(self.entrees(p, 5, stats)), True)
        self.assertEqual(stats.selections, {"r": 5})

    def test_liste_vide(self) -> None:
        p = profil_de([entree_seule("r")])
        m = Moteur(p, Statistiques("x"))
        self.assertIs(m.consommer([]), True)
        self.assertIs(m.consommer([], arret=lambda: True), True)

    def test_arret_seul_et_progression_seule(self) -> None:
        p = profil_de([entree_seule("r")])
        stats = Statistiques("x")
        m = Moteur(p, stats)
        entrees = self.entrees(p, 6, stats)
        with mock.patch.object(moteur_module, "CADENCE_ARRET", 2):
            self.assertIs(m.consommer(entrees, arret=lambda: False), True)
            vus = []  # type: List[Any]
            self.assertIs(m.consommer(entrees, progression=vus.append), True)
            self.assertEqual(len(vus), 3)
            self.assertIs(m.consommer(entrees, arret=lambda: True), False)

    def test_predicats_fournis_utilises(self) -> None:
        p = profil_de([entree_seule("r", {"field": "message", "equals": "jamais"})])
        faux = compiler_profil(profil_de([entree_seule("r")]))
        stats = Statistiques("x")
        m = Moteur(p, stats, predicats=faux)
        m.consommer(self.entrees(p, 3, stats))
        self.assertEqual(stats.selections, {"r": 3})


class TestObservateurs(unittest.TestCase):
    """Observateurs de règles d'entrée (pré-analyse) : appelés là où `selections` compte."""

    def lancer(self, p: Profil, lignes: List[str], observateurs: Any) -> Any:
        stats = Statistiques("mem")
        m = Moteur(p, stats, observateurs=observateurs)
        m.consommer(lire_entrees(p, lignes, stats))
        return stats

    def test_appele_exactement_quand_la_regle_selectionne(self) -> None:
        p = profil_de([entree_seule("err", {"field": "level", "equals": "ERROR"}), entree_seule("tout")])
        vus = []  # type: List[int]
        lignes = [ligne(0), ligne(1, "ERROR"), ligne(2), ligne(3, "ERROR")]
        stats = self.lancer(p, lignes, {"err": lambda e: vus.append(e.lineno)})
        self.assertEqual(vus, [2, 4])
        self.assertEqual(stats.selections["err"], len(vus))

    def test_voit_les_champs_extraits_par_la_regle(self) -> None:
        p = profil_de([extraire("ex", "tag", r"tag=(?P<v>\w+)")])
        vus = []  # type: List[Any]
        self.lancer(
            p, [ligne(0, message="tag=a"), ligne(1, message="rien")], {"ex": lambda e: vus.append(e.champs.get("tag"))}
        )
        self.assertEqual(vus, ["a", None])

    def test_plusieurs_blocs_separes_par_une_fenetre(self) -> None:
        p = profil_de([entree_seule("a"), fenetre("fen"), entree_seule("b")])
        vus = {"a": 0, "b": 0}
        stats = Statistiques("mem")
        m = Moteur(
            p,
            stats,
            lambda ev: None,
            observateurs={
                "a": lambda e: vus.__setitem__("a", vus["a"] + 1),
                "b": lambda e: vus.__setitem__("b", vus["b"] + 1),
            },
        )
        m.consommer(lire_entrees(p, [ligne(0), ligne(1)], stats))
        self.assertEqual(vus, {"a": 2, "b": 2})

    def test_sans_observateur_meme_resultat(self) -> None:
        p = profil_de(
            [entree_seule("a", {"field": "level", "equals": "ERROR"}), extraire("ex", "tag", r"tag=(?P<v>\w+)")]
        )
        lignes = [ligne(0, "ERROR", message="tag=a"), ligne(1)]
        sans = self.lancer(p, lignes, None)
        avec = self.lancer(p, lignes, {"a": lambda e: None})
        self.assertEqual((sans.selections, sans.entrees), (avec.selections, avec.entrees))

    def test_observateurs_vides_equivalent_a_aucun(self) -> None:
        p = profil_de([entree_seule("a")])
        self.assertEqual(self.lancer(p, [ligne(0)], {}).selections, {"a": 1})

    def test_regle_inconnue_ou_non_entree_refusee(self) -> None:
        p = profil_de([entree_seule("a"), fenetre("fen")])
        for nom in ("zzz", "fen"):
            with self.subTest(nom=nom), self.assertRaises(ValueError):
                Moteur(p, Statistiques("mem"), observateurs={nom: lambda e: None})

    def test_via_analyser_fichier(self) -> None:
        profil = charger_profil(EXEMPLE)
        vus = []  # type: List[int]
        res = analyser_fichier(
            os.path.join(FIXTURES, "sequence.log"), profil, observateurs={"extraire-requete": lambda e: vus.append(1)}
        )
        self.assertEqual(len(vus), res.stats.selections["extraire-requete"])


if __name__ == "__main__":
    unittest.main()

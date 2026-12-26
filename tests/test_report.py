"""Tests de analyseur_logs.report : valeurs, noms courts, ligne condensée, CSV, couleurs, bilan."""

import datetime
import io
import json
import os
import unittest
from typing import Any, Dict, List, Tuple

from analyseur_logs.config import valider_profil
from analyseur_logs.ordre import Bilan
from analyseur_logs.parser import NonReconnu, Statistiques
from analyseur_logs.recherche import Trouvaille
from analyseur_logs.moteur import microsecondes
from analyseur_logs.config import ParamStats, RegleFenetre, cles_des_regles, date_a_millisecondes
from analyseur_logs.stats import Agregat
from analyseur_logs.detection import INCOMPLET, MANQUE, RAFALE, SUIVI, Detection
from analyseur_logs.report import (
    attenuer,
    couleur_active,
    ecrire_csv,
    ecrire_csv_detections,
    formater_date,
    formater_duree,
    formater_valeur,
    ligne_condensee,
    ligne_detection,
    lignes_bilan,
    lignes_bilan_anomalies,
    lignes_bilan_stats,
    lignes_diagnostic,
    lignes_entree_complete,
    lignes_stats,
    ecrire_csv_stats,
    formater_octets,
    formater_reste,
    texte_progression,
)
from analyseur_logs.ordre import Progression, noms_fichiers_courts

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
D = datetime.datetime(2026, 10, 28, 12, 0, 1, 250000)


def trouvaille(valeurs: Any, lineno: int = 1234, fichier: int = 0, date: datetime.datetime = D) -> Trouvaille:
    return Trouvaille(microsecondes(date), fichier, lineno, tuple(valeurs))


class FauxFlux(io.StringIO):
    def __init__(self, terminal: bool) -> None:
        io.StringIO.__init__(self)
        self.terminal = terminal

    def isatty(self) -> bool:
        return self.terminal


class TestValeurs(unittest.TestCase):
    def test_date(self) -> None:
        self.assertEqual(formater_date(D), "2026-10-28 12:00:01")
        self.assertEqual(formater_date(D, True), "2026-10-28 12:00:01.250")
        self.assertEqual(formater_date(datetime.datetime(2026, 1, 2, 3, 4, 5), True), "2026-01-02 03:04:05.000")

    def test_duree(self) -> None:
        for secondes, attendu in (
            (0.512, "512ms"),
            (0.0, "0ms"),
            (1.5, "1.5s"),
            (2.0, "2s"),
            (90.0, "1.5min"),
            (7200.0, "2h"),
            (0.0005, "0.5ms"),
            (59.9996, "60s"),
        ):
            self.assertEqual(formater_duree(secondes), attendu, secondes)

    def test_valeur_absente_et_types(self) -> None:
        self.assertEqual(formater_valeur("int", None), "?")
        self.assertEqual(formater_valeur("int", 500), "500")
        self.assertEqual(formater_valeur("float", 0.75), "0.75")
        self.assertEqual(formater_valeur("str", "web-01"), "web-01")
        self.assertEqual(formater_valeur("duration", 0.512), "512ms")
        self.assertEqual(formater_valeur("date", D, True), "2026-10-28 12:00:01.250")

    def test_millisecondes_selon_le_format_du_profil(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            d = json.load(f)  # type: Dict[str, Any]
        self.assertFalse(date_a_millisecondes(valider_profil(d, "e")))
        d["date_format"] = "%Y-%m-%d %H:%M:%S.%f"
        self.assertTrue(date_a_millisecondes(valider_profil(d, "e")))


class TestNomsCourts(unittest.TestCase):
    def test_noms_distincts(self) -> None:
        self.assertEqual(noms_fichiers_courts(["/p/a/app.log", "/p/a/db.log"]), ["app.log", "db.log"])

    def test_doublon_distingue_par_le_dossier(self) -> None:
        self.assertEqual(
            noms_fichiers_courts(["/p/serveurA/app.log", "/p/serveurB/app.log", "/p/db.log"]),
            ["serveurA/app.log", "serveurB/app.log", "db.log"],
        )

    def test_doublon_profond(self) -> None:
        self.assertEqual(noms_fichiers_courts(["/x/a/s/app.log", "/y/a/s/app.log"]), ["x/a/s/app.log", "y/a/s/app.log"])

    def test_chemin_identique_ne_boucle_pas(self) -> None:
        self.assertEqual(noms_fichiers_courts(["/a/app.log", "/a/app.log"]), ["a/app.log", "a/app.log"])

    def test_liste_vide_et_windows(self) -> None:
        self.assertEqual(noms_fichiers_courts([]), [])
        self.assertEqual(
            noms_fichiers_courts(["E:\\logs\\a\\app.log", "E:\\logs\\b\\app.log"]), ["a/app.log", "b/app.log"]
        )


class TestLigneCondensee(unittest.TestCase):
    def test_premiere_ligne_par_defaut(self) -> None:
        t = trouvaille(["2026-10-28 12:00:01 [ERROR] web-1 REQ id=42"])
        self.assertEqual(
            ligne_condensee(t, ("_line",), ("str",), "app.log"),
            "2026-10-28 12:00:01  app.log:1234  2026-10-28 12:00:01 [ERROR] web-1 REQ id=42",
        )

    def test_champs_choisis(self) -> None:
        t = trouvaille(["ERROR", 0.512, None, 500])
        self.assertEqual(
            ligne_condensee(t, ("level", "duree", "cpu", "code"), ("str", "duration", "float", "int"), "app.log", True),
            "2026-10-28 12:00:01.250  app.log:1234  level=ERROR  duree=512ms  cpu=?  code=500",
        )

    def test_caracteres_de_controle_remplaces(self) -> None:
        t = trouvaille(["a\tb\rc"])
        self.assertEqual(ligne_condensee(t, ("_line",), ("str",), "f").split("  ", 2)[2], "a b c")

    def test_nom_de_fichier_nettoye(self) -> None:
        t = trouvaille(["x"])
        self.assertNotIn("\x1b", ligne_condensee(t, ("_line",), ("str",), "a\x1b[31m.log"))
        self.assertNotIn(
            "\x1b", "\n".join(lignes_entree_complete(t, ("_line",), ("str",), "a\x1b[31m.log", ["x"], False))
        )

    def test_couleur_seulement_sur_la_localisation(self) -> None:
        t = trouvaille(["x"])
        ligne = ligne_condensee(t, ("_line",), ("str",), "f", couleur=True)
        self.assertTrue(ligne.startswith("\x1b[2m2026-10-28 12:00:01  f:1234\x1b[0m"))
        self.assertTrue(ligne.endswith("  x"))


class TestEntreeComplete(unittest.TestCase):
    T = trouvaille(["ERROR", "web-1"])

    def test_defaut_sans_valeurs_dans_l_entete(self) -> None:
        lignes = lignes_entree_complete(trouvaille(["x"]), ("_line",), ("str",), "app.log", ["a", "\tb"], False)
        self.assertEqual(lignes, ["2026-10-28 12:00:01  app.log:1234", "  a", "      b"])  # tabulation = 4 espaces

    def test_champs_demandes_dans_l_entete(self) -> None:
        lignes = lignes_entree_complete(self.T, ("level", "host"), ("str", "str"), "a.log", ["x"], False, avec_ms=True)
        self.assertEqual(lignes[0], "2026-10-28 12:00:01.250  a.log:1234  level=ERROR  host=web-1")

    def test_tronquee_signalee(self) -> None:
        lignes = lignes_entree_complete(trouvaille(["x"]), ("_line",), ("str",), "a.log", ["a"], True, maximum=1000)
        self.assertEqual(lignes[-1], "  … (entrée tronquée à 1000 lignes)")

    def test_caracteres_de_controle_remplaces_et_couleur_sur_l_entete(self) -> None:
        lignes = lignes_entree_complete(
            trouvaille(["x"]), ("_line",), ("str",), "a.log", ["\x1b[31mrouge\x1b[0m\u202e"], False, couleur=True
        )
        self.assertTrue(lignes[0].startswith("\x1b[2m") and lignes[0].endswith("\x1b[0m"))
        self.assertNotIn("\x1b", lignes[1])
        self.assertNotIn("\u202e", lignes[1])


class TestCsv(unittest.TestCase):
    def ecrire(self, trouvailles: List[Trouvaille], champs: Any, types: Any) -> str:
        sortie = io.StringIO()
        n = ecrire_csv(iter(trouvailles), sortie, ["a.log", "b.log"], champs, types)
        self.assertEqual(n, len(trouvailles))
        return sortie.getvalue()

    def test_entete_et_valeurs(self) -> None:
        texte = self.ecrire(
            [trouvaille(["ERROR", 0.5, None, D], 7, 1)],
            ("level", "duree", "cpu", "date"),
            ("str", "duration", "float", "date"),
        )
        self.assertEqual(
            texte.splitlines(),
            ["date,fichier,ligne,level,duree,cpu,date", "2026-10-28 12:00:01,b.log,7,ERROR,0.5,,2026-10-28 12:00:01"],
        )

    def test_virgules_guillemets_et_retour_chariot(self) -> None:
        texte = self.ecrire([trouvaille(['a,b "c"\rd'])], ("_line",), ("str",))
        self.assertIn('"a,b ""c""\rd"', texte)

    def test_nom_de_fichier_protege(self) -> None:
        sortie = io.StringIO()
        ecrire_csv(iter([trouvaille(["x"])]), sortie, ["=evil.log"], ("_line",), ("str",))
        self.assertIn("'=evil.log", sortie.getvalue().splitlines()[1])

    def test_protection_des_formules(self) -> None:
        texte = self.ecrire([trouvaille(["=CMD()"]), trouvaille(["-1x"]), trouvaille(["ok"])], ("_line",), ("str",))
        self.assertEqual([l.split(",")[-1] for l in texte.splitlines()[1:]], ["'=CMD()", "'-1x", "ok"])

    def test_colonne_entree(self) -> None:
        sortie = io.StringIO()
        ecrire_csv(
            [trouvaille(["x"]), trouvaille(["y"])],
            sortie,
            ["a.log"],
            ("level",),
            ("str",),
            entree=lambda t: "=ligne 1\nsuite",
        )
        lignes = sortie.getvalue().split("\n")
        self.assertEqual(lignes[0], "date,fichier,ligne,level,entree")
        self.assertTrue(lignes[1].endswith(",x,\"'=ligne 1"))  # formule de tableur neutralisée, saut de ligne conservé
        self.assertEqual(lignes[2], 'suite"')

    def test_nombre_negatif_non_modifie(self) -> None:
        texte = self.ecrire([trouvaille([-5])], ("code",), ("int",))
        self.assertTrue(texte.splitlines()[1].endswith(",-5"))

    def test_sans_resultat_et_sans_entete(self) -> None:
        self.assertEqual(self.ecrire([], ("_line",), ("str",)), "date,fichier,ligne,_line\n")
        sortie = io.StringIO()
        ecrire_csv([], sortie, [], ("_line",), ("str",), entete=False)
        self.assertEqual(sortie.getvalue(), "")


class TestCouleur(unittest.TestCase):
    def test_option_explicite_l_emporte(self) -> None:
        self.assertTrue(couleur_active(True, FauxFlux(False), {"NO_COLOR": "1"}))
        self.assertFalse(couleur_active(False, FauxFlux(True), {}))

    def test_terminal_sans_variables(self) -> None:
        self.assertTrue(couleur_active(None, FauxFlux(True), {"TERM": "xterm"}))

    def test_pas_de_terminal_no_color_et_dumb(self) -> None:
        self.assertFalse(couleur_active(None, FauxFlux(False), {}))
        self.assertFalse(couleur_active(None, FauxFlux(True), {"NO_COLOR": "1"}))
        self.assertFalse(couleur_active(None, FauxFlux(True), {"TERM": "dumb"}))

    def test_flux_sans_isatty(self) -> None:
        self.assertFalse(couleur_active(None, object(), {}))  # type: ignore[arg-type]

    def test_attenuer(self) -> None:
        self.assertEqual(attenuer("x", False), "x")
        self.assertEqual(attenuer("x", True), "\x1b[2mx\x1b[0m")


class TestBilan(unittest.TestCase):
    def bilan(self, **kw: Any) -> Bilan:
        total = Statistiques("(2 fichiers)", entrees=40)
        for nom, valeur in kw.items():
            setattr(total, nom, valeur)
        return Bilan(("a", "b"), [], total, [], 0, [], kw.get("complet", True), [])

    def test_bilan_simple(self) -> None:
        self.assertEqual(lignes_bilan(self.bilan(), 3), ["3 résultat(s) dans 2 fichier(s) — 40 entrée(s) lue(s)"])

    def test_bilan_complet(self) -> None:
        b = self.bilan(sans_date=3, desordre=2)
        b.total.non_reconnus["orpheline"] = 1
        b.avertissements.append("fichier donné plusieurs fois")
        b.complet = False
        lignes = lignes_bilan(b, 0, True)
        self.assertIn("0 résultat(s) (limite atteinte)", lignes[0])
        self.assertEqual(
            lignes[1:],
            [
                "3 résultat(s) sans date valide, non affiché(s)",
                "1 élément(s) non reconnu(s) (1 orpheline)",
                "2 entrée(s) plus ancienne(s) que la précédente (fichier dans le désordre)",
                "analyse incomplète (annulée)",
                "fichier donné plusieurs fois",
            ],
        )


def us(h: int, m: int, sec: int, jour: int = 28) -> int:
    return microsecondes(datetime.datetime(2026, 10, jour, h, m, sec))


def profil_exemple() -> Any:
    with open(EXEMPLE, encoding="utf-8") as f:
        return valider_profil(json.load(f), "exemple")


FICHIERS = ["rafale.log", "sequence.log"]


def rafale(details: bool = False) -> Detection:
    entrees = tuple((us(18, 0, i), 0, 3 + i) for i in range(5))
    return Detection("rafale-erreurs", 3, RAFALE, us(18, 0, 0), us(18, 0, 4), ("c-01",), entrees)


class TestDetections(unittest.TestCase):
    def setUp(self) -> None:
        self.cles = cles_des_regles(profil_exemple())

    def test_cles_des_regles(self) -> None:
        self.assertEqual(self.cles[3], (("host",), ("str",)))
        self.assertEqual(self.cles[4], (("req_id",), ("str",)))
        self.assertNotIn(0, self.cles)  # règle d'entrée

    def test_rafale_premiere_et_derniere(self) -> None:
        self.assertEqual(
            ligne_detection(rafale(), self.cles, FICHIERS),
            "2026-10-28 18:00:00 → 18:00:04  rafale-erreurs  host=c-01  5 entrées en 4s  rafale.log:3 … rafale.log:7",
        )

    def test_rafale_details(self) -> None:
        ligne = ligne_detection(rafale(), self.cles, FICHIERS, details=True)
        self.assertTrue(ligne.endswith("rafale.log:3 rafale.log:4 rafale.log:5 rafale.log:6 rafale.log:7"))

    def test_rafale_partielle_description_et_details(self) -> None:
        # 50 entrées, dont on n'a gardé que les 3 premières et la dernière (report --details)
        gardees = tuple((us(18, 0, i), 0, 3 + i) for i in (0, 1, 2, 49))
        d = Detection("rafale-erreurs", 3, RAFALE, us(18, 0, 0), us(18, 0, 49), ("c-01",), gardees, 50)
        court = ligne_detection(d, self.cles, FICHIERS)
        self.assertIn("50 entrées en", court)
        self.assertTrue(court.endswith("rafale.log:3 … rafale.log:52"))
        detail = ligne_detection(d, self.cles, FICHIERS, details=True)
        self.assertTrue(detail.endswith("rafale.log:3 rafale.log:4 rafale.log:5 … et 46 autres rafale.log:52"))

    def test_csv_rafale_partielle_nb_entrees_exact(self) -> None:
        gardees = ((us(18, 0, 0), 0, 3), (us(18, 0, 49), 0, 52))
        d = Detection("r", 3, RAFALE, us(18, 0, 0), us(18, 0, 49), ("c-01",), gardees, 50)
        sortie = io.StringIO()
        ecrire_csv_detections([d], sortie, self.cles, FICHIERS)
        self.assertEqual(sortie.getvalue().splitlines()[1].split(",")[6], "50")

    def test_suivi_manque_et_incomplet(self) -> None:
        a, b = (us(19, 0, 1), 1, 2), (us(19, 0, 31), 1, 11)
        suivi = Detection("requete-repondue", 5, SUIVI, a[0], b[0], ("R2",), (a, b))
        self.assertEqual(
            ligne_detection(suivi, self.cles, FICHIERS),
            "2026-10-28 19:00:01 → 19:00:31  requete-repondue  req_id=R2  suivi en 30s  "
            "sequence.log:2 → sequence.log:11",
        )
        manque = Detection(
            "requete-sans-reponse", 4, MANQUE, us(19, 0, 2), us(19, 0, 32), ("R3",), ((us(19, 0, 2), 1, 3),)
        )
        self.assertIn("req_id=R3  sans suite en 30s  sequence.log:3", ligne_detection(manque, self.cles, FICHIERS))
        inc = Detection(
            "requete-sans-reponse", 4, INCOMPLET, us(19, 0, 35), us(19, 1, 5), ("R7",), ((us(19, 0, 35), 1, 13),)
        )
        self.assertIn("sans suite à ce jour (délai de 30s en cours", ligne_detection(inc, self.cles, FICHIERS))

    def test_fin_avec_date_complete_si_autre_jour(self) -> None:
        d = Detection(
            "rafale-erreurs", 3, RAFALE, us(23, 59, 58), us(0, 0, 2, 29), ("h",), ((us(23, 59, 58), 0, 1),) * 5
        )
        self.assertIn("2026-10-28 23:59:58 → 2026-10-29 00:00:02  ", ligne_detection(d, self.cles, FICHIERS))

    def test_couleur_seulement_sur_les_dates(self) -> None:
        ligne = ligne_detection(rafale(), self.cles, FICHIERS, couleur=True)
        self.assertTrue(ligne.startswith("\x1b[2m2026-10-28 18:00:00 → 18:00:04\x1b[0m  rafale-erreurs"))

    def test_caracteres_de_controle_dans_la_cle(self) -> None:
        d = Detection("rafale-erreurs", 3, RAFALE, us(18, 0, 0), us(18, 0, 1), ("a\x1b[31mb",), ((0, 0, 1),) * 5)
        self.assertNotIn("\x1b", ligne_detection(d, self.cles, FICHIERS))

    def test_csv(self) -> None:
        sortie = io.StringIO()
        n = ecrire_csv_detections([rafale()], sortie, self.cles, FICHIERS)
        self.assertEqual(n, 1)
        self.assertEqual(
            sortie.getvalue().splitlines(),
            [
                "type,regle,debut,fin,duree_s,cle,nb_entrees,fichier_debut,ligne_debut,fichier_fin,ligne_fin",
                "rafale,rafale-erreurs,2026-10-28 18:00:00,2026-10-28 18:00:04,4.000,host=c-01,5,rafale.log,3,rafale.log,7",
            ],
        )

    def test_csv_details_et_protection_des_formules(self) -> None:
        d = Detection(
            "=cmd", 3, RAFALE, us(18, 0, 0), us(18, 0, 4), ("c-01",), tuple((us(18, 0, i), 0, 3 + i) for i in range(2))
        )
        sortie = io.StringIO()
        ecrire_csv_detections([d], sortie, self.cles, FICHIERS, details=True)
        lignes = sortie.getvalue().splitlines()
        self.assertTrue(lignes[0].endswith(",entrees"))
        self.assertIn(",'=cmd,", lignes[1])
        self.assertTrue(lignes[1].endswith(",rafale.log:3 rafale.log:4"))

    def test_csv_vide(self) -> None:
        sortie = io.StringIO()
        self.assertEqual(ecrire_csv_detections([], sortie, self.cles, FICHIERS), 0)
        self.assertEqual(len(sortie.getvalue().splitlines()), 1)


class TestBilanAnomalies(unittest.TestCase):
    def bilan(self) -> Bilan:
        total = Statistiques("(2 fichiers)", entrees=40)
        total.sans_cle["requete-sans-reponse"] = 2
        return Bilan(("a", "b"), [], total, [], 0, [], True, [])

    def test_simple(self) -> None:
        lignes = lignes_bilan_anomalies(self.bilan(), {"rafale-erreurs": 0, "autre": 0}, {})
        self.assertEqual(lignes[0], "0 détection(s) dans 2 fichier(s) — 40 entrée(s) lue(s)")
        self.assertEqual(lignes[1], "2 entrée(s) sans clé, ignorée(s) par la règle : requete-sans-reponse : 2")

    def test_complet(self) -> None:
        lignes = lignes_bilan_anomalies(self.bilan(), {"rafale-erreurs": 3, "x": 1}, {"x": 1}, 4, 5, 6)
        self.assertEqual(
            lignes[0], "4 détection(s) (rafale-erreurs : 3, x : 1) dans 2 fichier(s) — 40 entrée(s) lue(s)"
        )
        self.assertIn("1 incomplet(s)", lignes[1])
        self.assertIn("non comptés comme détections", lignes[1])
        self.assertTrue(any("4 groupe(s) de fenêtre évincé(s)" in l and "max_groups" in l for l in lignes))
        self.assertTrue(any("5 séquence(s) en attente abandonnée(s)" in l and "max_pending" in l for l in lignes))
        self.assertIn("6 B sans A en attente", lignes)

    def test_incomplets_non_affiches_signales(self) -> None:
        lignes = lignes_bilan_anomalies(self.bilan(), {"x": 0}, {"x": 2}, afficher_incomplets=False)
        self.assertTrue(lignes[1].endswith("(non affichés)"))
        self.assertFalse(lignes_bilan_anomalies(self.bilan(), {"x": 0}, {"x": 2})[1].endswith("(non affichés)"))

    def test_nom_de_fichier_nettoye(self) -> None:
        d = Detection("r", 3, RAFALE, us(18, 0, 0), us(18, 0, 1), ("h",), ((0, 0, 1),) * 5)
        self.assertNotIn("\x1b", ligne_detection(d, cles_des_regles(profil_exemple()), ["a\x1b[31m.log"]))

    def test_diagnostic_lignes_coupees(self) -> None:
        b = self.bilan()
        self.assertFalse([l for l in lignes_diagnostic(b) if "coupée" in l])
        b.total.lignes_coupees = 3
        coupees = [l for l in lignes_diagnostic(b) if "coupée" in l]
        self.assertEqual(len(coupees), 1)
        self.assertIn("3 ligne(s) coupée(s)", coupees[0])
        self.assertIn("max_line_length", coupees[0])

    def test_diagnostic_partage_avec_search(self) -> None:
        b = self.bilan()
        b.total.desordre = 2
        b.complet = False
        b.avertissements.append("avertissement")
        diagnostic = lignes_diagnostic(b)
        self.assertEqual(diagnostic[-1], "avertissement")
        self.assertEqual(lignes_bilan(b, 0)[-len(diagnostic) :], diagnostic)


H = 3600 * 10**6


def agregat_exemple() -> Tuple[Agregat, ParamStats, Dict[str, str]]:
    params = ParamStats(("level", "code"), ("duree", "nb"), datetime.timedelta(hours=1), 2, 10, 100)
    a = Agregat(params.count_by, params.summary, H, 10, 100)
    a.entrees, a.sans_date = 10, 2
    for v in ["ERROR"] * 4 + ["INFO"] * 3 + ["WARN"] * 2 + [None]:
        a.frequences["level"].ajouter(v)
    for v in [500, 500, 200]:
        a.frequences["code"].ajouter(v)
    for v in (0.5, 0.75, 0.9, None):
        a.resumes["duree"].ajouter(v)
    for v in (1, 2, 3):
        a.resumes["nb"].ajouter(v)
    assert a.serie is not None
    for t in (10 * H, 10 * H + 5, 12 * H):
        a.serie.ajouter(t)
    return a, params, {"level": "str", "code": "int", "duree": "duration", "nb": "int"}


class TestStatsRendu(unittest.TestCase):
    def test_texte(self) -> None:
        a, params, types = agregat_exemple()
        texte = "\n".join(lignes_stats(a, params, types))
        self.assertIn("10 entrée(s) comptée(s), dont 2 sans date valide (hors série)", texte)
        self.assertIn("level : 9 valeur(s) comptée(s), 3 distincte(s)", texte)
        self.assertIn("  4   44.4 %  ERROR", texte)
        self.assertIn("  … et 1 autre(s) valeur(s)", texte)  # top 2 sur 3 valeurs
        self.assertIn("(sans valeur) : 1", texte)
        self.assertIn("duree : 3 valeur(s), 1 sans valeur", texte)
        self.assertIn("min 500ms  max 900ms  moyenne 716.667ms", texte)
        self.assertIn("p50 ≈ 748.219ms", texte)  # 750 ms à 1 % près
        self.assertIn("nb : 3 valeur(s)", texte)
        self.assertIn("min 1  max 3  moyenne 2", texte)

    def test_serie_avec_trous_remplis(self) -> None:
        a, params, types = agregat_exemple()
        texte = lignes_stats(a, params, types)
        i = texte.index("série par pas de 1h : 3 case(s)")
        self.assertEqual(
            [l.split()[:3] for l in texte[i + 1 : i + 4]],
            [["1970-01-01", "10:00", "2"], ["1970-01-01", "11:00", "0"], ["1970-01-01", "12:00", "1"]],
        )
        self.assertTrue(texte[i + 1].endswith("#" * 40))
        self.assertFalse(texte[i + 2].endswith("#"))

    def test_approximation_visible(self) -> None:
        a, params, types = agregat_exemple()
        f = a.frequences["level"]
        for i in range(30):
            f.ajouter("v%d" % i)
        f.max_keys = 3
        for i in range(30, 40):
            f.ajouter("w%d" % i)
        self.assertTrue(f.approx)
        texte = "\n".join(lignes_stats(a, params, types))
        self.assertIn("comptes approchés", texte)
        self.assertIn("≈ ", texte)
        self.assertIn("(± %d)" % f.erreur_max, texte)

    def test_agregat_vide(self) -> None:
        params = ParamStats(("level",), ("duree",), datetime.timedelta(hours=1), 5, 10, 100)
        a = Agregat(("level",), ("duree",), H, 10, 100)
        texte = lignes_stats(a, params, {"level": "str", "duree": "duration"})
        self.assertEqual(texte[0], "0 entrée(s) comptée(s)")
        self.assertIn("duree : 0 valeur(s)", texte)
        self.assertIn("série par pas de 1h : 0 case(s)", texte)

    def test_valeur_hostile_nettoyee(self) -> None:
        params = ParamStats(("level",), (), None, 5, 10, 100)
        a = Agregat(("level",), (), None, 10, 100)
        a.frequences["level"].ajouter("\x1b[31mrouge\x1b[0m")
        self.assertNotIn("\x1b", "\n".join(lignes_stats(a, params, {"level": "str"})))

    def test_serie_plafond_et_creuse(self) -> None:
        a, params, types = agregat_exemple()
        assert a.serie is not None
        a.serie.ajouter(H * 24 * 365 * 100)
        a.serie.hors_plafond = 3
        texte = "\n".join(lignes_stats(a, params, types))
        self.assertIn("série creuse", texte)
        self.assertIn("3 entrée(s) dans des cases au-delà du plafond", texte)

    def test_csv_long(self) -> None:
        a, params, types = agregat_exemple()
        sortie = io.StringIO()
        n = ecrire_csv_stats(a, params, types, sortie)
        lignes = sortie.getvalue().splitlines()
        self.assertEqual(n, len(lignes) - 1)
        self.assertEqual(lignes[0], "section,champ,cle,valeur,erreur_max")
        self.assertIn("total,,entrees,10,", lignes)
        self.assertIn("total,,sans_date,2,", lignes)
        self.assertIn("frequence,level,ERROR,4,0", lignes)
        self.assertIn("frequence,code,500,2,0", lignes)
        self.assertIn("sans_valeur,level,,1,", lignes)
        self.assertIn("resume,duree,n,3,", lignes)
        self.assertIn("resume,duree,max,0.9,", lignes)
        self.assertTrue(any(l.startswith("resume,duree,p99,") for l in lignes))
        self.assertIn("serie,,1970-01-01 10:00,2,", lignes)
        self.assertIn("serie,,1970-01-01 11:00,0,", lignes)

    def test_csv_protege_les_formules_et_montre_l_erreur(self) -> None:
        params = ParamStats(("level",), (), None, 5, 2, 100)
        a = Agregat(("level",), (), None, 2, 100)
        for v in ["=cmd", "=cmd", "b", "c", "d"]:
            a.frequences["level"].ajouter(v)
        sortie = io.StringIO()
        ecrire_csv_stats(a, params, {"level": "str"}, sortie)
        lignes = sortie.getvalue().splitlines()
        self.assertTrue(all(not l.split(",")[2].startswith("=") for l in lignes))
        approches = [l for l in lignes if l.startswith("frequence")]
        self.assertTrue(all(int(l.split(",")[4]) > 0 for l in approches))

    def test_cases_sous_la_seconde_distinctes(self) -> None:
        params = ParamStats((), (), datetime.timedelta(milliseconds=500), 5, 10, 100)
        a = Agregat((), (), 500 * 1000, 10, 100)
        assert a.serie is not None
        base = microsecondes(datetime.datetime(2023, 11, 14, 22, 13, 20))
        a.serie.ajouter(base)
        a.serie.ajouter(base + 500000)
        texte = "\n".join(lignes_stats(a, params, {}))
        self.assertIn("2023-11-14 22:13:20.000", texte)
        self.assertIn("2023-11-14 22:13:20.500", texte)
        sortie = io.StringIO()
        ecrire_csv_stats(a, params, {}, sortie)
        cles = [l.split(",")[2] for l in sortie.getvalue().splitlines() if l.startswith("serie")]
        self.assertEqual(len(cles), len(set(cles)))

    def test_case_avant_la_date_minimale(self) -> None:
        params = ParamStats((), (), datetime.timedelta(days=366), 5, 10, 100)
        a = Agregat((), (), 366 * 86400 * 10**6, 10, 100)
        assert a.serie is not None
        a.serie.ajouter(microsecondes(datetime.datetime(1, 1, 2)))
        self.assertIn("(date hors plage)", "\n".join(lignes_stats(a, params, {})))

    def test_bilan_stats(self) -> None:
        a, _, _ = agregat_exemple()
        total = Statistiques("(2 fichiers)", entrees=40)
        total.invalides["code"] = 3
        bilan = Bilan(("a", "b"), [], total, [], 0, [], True, [])
        lignes = lignes_bilan_stats(bilan, a)
        self.assertEqual(lignes[0], "10 entrée(s) comptée(s) sur 40 lue(s), dans 2 fichier(s)")
        self.assertIn("2 entrée(s) retenue(s) sans date valide : comptées, mais hors de la série", lignes)
        self.assertIn("valeurs invalides (devenues « sans valeur », sur toutes les entrées lues) : code : 3", lignes)
        self.assertIn("exclues de la période", lignes_bilan_stats(bilan, a, periode=True)[1])


class TestExemplesBilan(unittest.TestCase):
    def bilan(
        self, exemples: List[Dict[str, NonReconnu]], fichiers: Tuple[str, ...] = ("/x/a.log", "/x/b.log")
    ) -> Bilan:
        par_fichier = []
        for nom, ex in zip(fichiers, exemples):
            st = Statistiques(nom)
            st.exemples = dict(ex)
            for raison in ex:
                st.non_reconnus[raison] += 1
            par_fichier.append(st)
        total = Statistiques("(total)")
        for st in par_fichier:
            for raison, n in st.non_reconnus.items():
                total.non_reconnus[raison] += n
        return Bilan(fichiers, par_fichier, total, [], 0, [], True, [])

    def test_aucun_exemple_sans_non_reconnu(self) -> None:
        b = self.bilan([{}, {}])
        self.assertEqual(lignes_diagnostic(b), [])

    def test_orpheline_ligne_vide(self) -> None:
        b = self.bilan([{"orpheline": NonReconnu(1, "orpheline", "avant toute entrée", "  \n")}])
        lignes = lignes_diagnostic(b)
        self.assertEqual(lignes[0], "1 élément(s) non reconnu(s) (1 orpheline)")
        self.assertEqual(lignes[1], "  orpheline : a.log:1 (ligne vide) (avant toute entrée)")

    def test_date_et_deux_fichiers(self) -> None:
        ex_a = {"date": NonReconnu(7, "date", "horodatage invalide", "2026-13-01 [INFO] x")}
        ex_b = {"date": NonReconnu(2, "date", "autre", "2026-13-02 [INFO] y")}
        lignes = lignes_diagnostic(self.bilan([ex_a, ex_b]))
        self.assertEqual(len(lignes), 2)
        self.assertIn("a.log:7 « 2026-13-01 [INFO] x »", lignes[1])
        self.assertNotIn("2026-13-02", lignes[1])
        self.assertTrue(lignes[1].endswith(" — aussi dans 1 autre(s) fichier(s)"))

    def test_exemple_du_premier_fichier_qui_en_a_un(self) -> None:
        ex_b = {"niveau": NonReconnu(4, "niveau", "d", "ligne b")}
        lignes = lignes_diagnostic(self.bilan([{}, ex_b]))
        self.assertIn("b.log:4", lignes[1])
        self.assertNotIn("aussi dans", lignes[1])

    def test_ordre_des_raisons(self) -> None:
        ex = {"niveau": NonReconnu(1, "niveau", "d", "n"), "orpheline": NonReconnu(2, "orpheline", "d", "o")}
        lignes = lignes_diagnostic(self.bilan([ex]))
        self.assertTrue(lignes[1].startswith("  orpheline"))
        self.assertTrue(lignes[2].startswith("  niveau"))

    def test_sequence_ansi_nettoyee(self) -> None:
        ex = {"orpheline": NonReconnu(3, "orpheline", "d", "\x1b[31mrouge\x1b[0m")}
        lignes = lignes_diagnostic(self.bilan([ex]))
        self.assertNotIn("\x1b", lignes[1])
        self.assertIn("rouge", lignes[1])

    def test_extrait_long_coupe_a_120(self) -> None:
        ex = {"orpheline": NonReconnu(1, "orpheline", "d", "z" * 200)}
        ligne = lignes_diagnostic(self.bilan([ex]))[1]
        self.assertIn("« " + "z" * 120 + "… »", ligne)
        self.assertNotIn("z" * 121, ligne)

    def test_extrait_de_120_exactement_non_coupe(self) -> None:
        ex = {"orpheline": NonReconnu(1, "orpheline", "d", "z" * 120)}
        self.assertNotIn("…", lignes_diagnostic(self.bilan([ex]))[1])


def prog(finis: int, total: int, lus: int, taille: int) -> Progression:
    return Progression("lecture", finis, total, octets_lus=lus, octets_total=taille)


class TestFormatsProgression(unittest.TestCase):
    def test_octets(self) -> None:
        self.assertEqual(formater_octets(0), "0 o")
        self.assertEqual(formater_octets(1023), "1023 o")
        self.assertEqual(formater_octets(1024), "1,0 Ko")
        self.assertEqual(formater_octets(1536), "1,5 Ko")
        self.assertEqual(formater_octets(3 << 20), "3,0 Mo")
        self.assertEqual(formater_octets(5 * 2**30 + 2**29), "5,5 Go")

    def test_reste(self) -> None:
        self.assertEqual(formater_reste(0), "0 s")
        self.assertEqual(formater_reste(44.6), "45 s")
        self.assertEqual(formater_reste(59), "59 s")
        self.assertEqual(formater_reste(60), "1 min 00")
        self.assertEqual(formater_reste(160), "2 min 40")
        self.assertEqual(formater_reste(3599), "59 min 59")
        self.assertEqual(formater_reste(3600), "1 h 00")
        self.assertEqual(formater_reste(3900), "1 h 05")


class TestTexteProgression(unittest.TestCase):
    def test_fichier_vide_sans_division_par_zero(self) -> None:
        self.assertEqual(texte_progression(prog(1, 1, 0, 0), 5.0), "lecture : 1/1 fichier(s), 0 o")

    def test_temps_ecoule_nul(self) -> None:
        texte = texte_progression(prog(0, 2, 1 << 20, 10 << 20), 0.0)
        self.assertEqual(texte, "lecture : 0/2 fichier(s), 1,0 Mo/10,0 Mo (10 %)")

    def test_pas_de_debit_avant_le_seuil(self) -> None:
        self.assertNotIn("/s", texte_progression(prog(0, 1, 1 << 20, 10 << 20), 0.49))
        self.assertIn(", 2,0 Mo/s", texte_progression(prog(0, 1, 1 << 20, 10 << 20), 0.5))

    def test_pas_de_debit_si_rien_lu(self) -> None:
        self.assertNotIn("/s", texte_progression(prog(0, 1, 0, 10), 10.0))

    def test_pas_de_reste_avant_2_secondes(self) -> None:
        self.assertNotIn("reste", texte_progression(prog(0, 1, 5 << 20, 10 << 20), 1.99))
        self.assertIn(", reste ≈ 2 s", texte_progression(prog(0, 1, 5 << 20, 10 << 20), 2.0))

    def test_pas_de_reste_sous_1_pourcent(self) -> None:
        self.assertNotIn("reste", texte_progression(prog(0, 1, 9, 1000), 10.0))
        self.assertIn("reste ≈ 16 min 30", texte_progression(prog(0, 1, 10, 1000), 10.0))

    def test_reste_en_heures(self) -> None:
        self.assertIn("reste ≈ 2 h 45", texte_progression(prog(0, 1, 1, 100), 100.0))

    def test_pourcentage_plafonne_a_99_tant_que_pas_fini(self) -> None:
        self.assertIn("(99 %)", texte_progression(prog(0, 2, 999, 1000), 1.0))
        self.assertIn("(99 %)", texte_progression(prog(1, 2, 1000, 1000), 1.0))

    def test_octets_lus_au_dela_du_total(self) -> None:
        texte = texte_progression(prog(0, 1, 2000, 1000), 1.0)
        self.assertIn("2,0 Ko/2,0 Ko (99 %)", texte)  # un fichier a grossi : le total suit le lu
        self.assertIn("reste ≈ 0 s", texte_progression(prog(0, 1, 2000, 1000), 3.0))

    def test_cent_pourcent_quand_tout_est_fini_sans_reste(self) -> None:
        texte = texte_progression(prog(2, 2, 1000, 1000), 10.0)
        self.assertIn("(100 %)", texte)
        self.assertNotIn("reste", texte)

    def test_fini_avec_octets_lus_superieurs(self) -> None:
        self.assertIn("(100 %)", texte_progression(prog(1, 1, 1500, 1000), 1.0))


if __name__ == "__main__":
    unittest.main()

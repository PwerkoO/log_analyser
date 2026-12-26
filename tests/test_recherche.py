"""Tests de analyseur_logs.recherche : critère, étape de collecte du moteur, décodage."""

import datetime
import json
import os
import pickle
import unittest
from typing import Any, List, Optional, Tuple

from analyseur_logs.config import ErreurConfig, Profil, valider_profil
from analyseur_logs.moteur import Evenement, analyser_fichier, microsecondes
from analyseur_logs.parser import LONGUEUR_EXTRAIT, Statistiques
from analyseur_logs.recherche import DemandeRecherche, Recherche, Trouvaille

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


def profil(**extra: Any) -> Profil:
    with open(EXEMPLE, encoding="utf-8") as f:
        d = json.load(f)
    d.update(extra)
    return valider_profil(d, "exemple")


def chercher(
    log: str, demande: DemandeRecherche, p: Optional[Profil] = None, multi: bool = False, fichier: int = 0
) -> Tuple[List[Trouvaille], Statistiques]:
    """Événements de recherche d'un fichier de fixtures, déjà triés par le test (ordre du fichier)."""
    p = p or profil()
    recherche = Recherche(p, demande)
    evenements = []  # type: List[Evenement]
    resultat = analyser_fichier(
        os.path.join(FIXTURES, log), p, fichier=fichier, sortie=evenements.append, collecte=recherche.etape, multi=multi
    )
    reservees = [e for e in evenements if e[3] == len(p.rules)]
    return [recherche.decoder(e) for e in reservees], resultat.stats


def lignes(trouvailles: List[Trouvaille]) -> List[int]:
    return [t.lineno for t in trouvailles]


class TestCritere(unittest.TestCase):
    def test_sans_critere_toutes_les_entrees(self) -> None:
        trouvees, stats = chercher("simple.log", DemandeRecherche())
        self.assertEqual(len(trouvees), stats.entrees)
        self.assertEqual(stats.evenements, stats.entrees)
        self.assertEqual(trouvees[0].valeurs, ("2026-10-28 10:00:00 [INFO] web-01 démarrage du service",))

    def test_regex_sur_tout_l_entree(self) -> None:
        trouvees, _ = chercher("multilignes.log", DemandeRecherche(match={"regex": "ValueError: échec"}))
        self.assertEqual(lignes(trouvees), [2])  # trouvée dans une ligne de suite, affichée à la première

    def test_regex_sur_un_champ(self) -> None:
        trouvees, _ = chercher(
            "simple.log", DemandeRecherche(match={"field": "host", "equals": "web-02"}, champs=("host",))
        )
        self.assertTrue(trouvees)
        self.assertEqual({t.valeurs for t in trouvees}, {("web-02",)})

    def test_et_entre_match_et_regle(self) -> None:
        # erreur-lente : ERROR, duree >= 500ms, sans « timeout »
        seule, _ = chercher("simple.log", DemandeRecherche(regles=("erreur-lente",)))
        avec_match, _ = chercher(
            "simple.log", DemandeRecherche(regles=("erreur-lente",), match={"field": "host", "equals": "inexistant"})
        )
        self.assertTrue(seule)
        self.assertEqual(avec_match, [])

    def test_regles_en_ou(self) -> None:
        a, _ = chercher("simple.log", DemandeRecherche(regles=("erreur-lente",)))
        b, _ = chercher("simple.log", DemandeRecherche(regles=("extraire-mesures",)))
        ab, _ = chercher("simple.log", DemandeRecherche(regles=("erreur-lente", "extraire-mesures")))
        self.assertEqual(sorted(lignes(ab)), sorted(set(lignes(a)) | set(lignes(b))))

    def test_champ_extrait_visible_apres_toutes_les_regles(self) -> None:
        trouvees, _ = chercher(
            "sans_fin_ligne.log", DemandeRecherche(match={"field": "duree", "gte": "500ms"}, champs=("duree", "level"))
        )
        self.assertEqual([t.valeurs for t in trouvees], [(0.6, "ERROR")])

    def test_erreur_de_critere_levee_a_la_construction(self) -> None:
        with self.assertRaises(ErreurConfig):
            Recherche(profil(), DemandeRecherche(match={"regex": "("}))

    def test_profil_sans_horodatage_refuse(self) -> None:
        with open(EXEMPLE, encoding="utf-8") as f:
            d = json.load(f)
        for cle in ("timestamp_field", "date_format"):
            del d[cle]
        d["fields"] = {}
        d["rules"] = d["rules"][:1]
        with self.assertRaises(ErreurConfig) as ctx:
            Recherche(valider_profil(d, "sans-date"), DemandeRecherche())
        self.assertIn("timestamp_field", ctx.exception.lignes()[0])

    def test_max_entry_lines_limite_la_recherche(self) -> None:
        p = profil(max_entry_lines=2)
        trouvees, _ = chercher("multilignes.log", DemandeRecherche(match={"regex": "ValueError: échec"}), p)
        self.assertEqual(trouvees, [])  # la 6e ligne n'est pas gardée

    def test_derniere_entree_sans_fin_de_ligne(self) -> None:
        trouvees, _ = chercher("sans_fin_ligne.log", DemandeRecherche(match={"regex": "détail sans saut"}))
        self.assertEqual(lignes(trouvees), [2])

    def test_fichier_vide(self) -> None:
        trouvees, stats = chercher("vide.log", DemandeRecherche())
        self.assertEqual((trouvees, stats.evenements, stats.sans_date), ([], 0, 0))


class TestDates(unittest.TestCase):
    def test_sans_date_exclue_et_comptee(self) -> None:
        trouvees, stats = chercher("dates_invalides.log", DemandeRecherche(match={"regex": "ERROR"}))
        self.assertEqual(lignes(trouvees), [8])  # les lignes 2 à 6 ont une date impossible
        self.assertEqual(stats.sans_date, 5)

    def test_sans_date_non_comptee_si_elle_ne_correspond_pas(self) -> None:
        _, stats = chercher("dates_invalides.log", DemandeRecherche(match={"regex": "^date valide$"}))
        self.assertEqual(stats.sans_date, 0)

    def test_niveau_invalide_a_date_valide_retenue(self) -> None:
        trouvees, stats = chercher("niveaux.log", DemandeRecherche(match={"regex": "niveau hors liste"}))
        self.assertEqual(lignes(trouvees), [2, 4])
        self.assertEqual(stats.sans_date, 0)

    def test_bornes_depuis_inclus_jusqua_exclu(self) -> None:
        def t(h: int, m: int, s: int) -> int:
            return microsecondes(datetime.datetime(2026, 10, 28, h, m, s))

        trouvees, _ = chercher("simple.log", DemandeRecherche(depuis=t(10, 0, 1), jusqua=t(10, 0, 3)))
        self.assertEqual(lignes(trouvees), [2, 3])
        self.assertEqual(trouvees[0].horodatage, datetime.datetime(2026, 10, 28, 10, 0, 1))

    def test_entree_sans_date_avec_bornes_comptee(self) -> None:
        _, stats = chercher("dates_invalides.log", DemandeRecherche(depuis=0, match={"regex": "mois"}))
        self.assertEqual(stats.sans_date, 1)


class TestValeurs(unittest.TestCase):
    def test_date_duree_flottant_et_absent(self) -> None:
        trouvees, _ = chercher(
            "simple.log",
            DemandeRecherche(
                match={"field": "code", "exists": True}, champs=("date", "duree", "cpu", "code", "req_id")
            ),
        )
        premiere = trouvees[0]
        self.assertIsInstance(premiere.valeurs[0], datetime.datetime)
        self.assertEqual(premiere.valeurs[1], 0.75)
        self.assertEqual(premiere.valeurs[3], 500)
        self.assertIsNone(premiere.valeurs[4])

    def test_champ_invalide_est_none(self) -> None:
        trouvees, _ = chercher("valeurs_invalides.log", DemandeRecherche(champs=("duree", "code")))
        self.assertTrue(any(None in t.valeurs for t in trouvees))

    def test_lineno_et_line(self) -> None:
        trouvees, _ = chercher("simple.log", DemandeRecherche(champs=("_lineno", "_line")))
        self.assertEqual(trouvees[2].valeurs[0], 3)
        self.assertTrue(trouvees[2].valeurs[1].endswith("disque à 85 %"))

    def test_texte_tronque(self) -> None:
        trouvees, _ = chercher("entree_geante.log", DemandeRecherche(champs=("message", "_line")))
        for t in trouvees:
            self.assertTrue(all(len(v) <= LONGUEUR_EXTRAIT for v in t.valeurs))

    def test_preset_du_profil_puis_demande(self) -> None:
        p = profil(search={"fields": ["host"]})
        par_defaut, _ = chercher("simple.log", DemandeRecherche(), p)
        self.assertEqual(len(par_defaut[0].valeurs), 1)
        self.assertEqual(par_defaut[0].valeurs, ("web-01",))
        explicite, _ = chercher("simple.log", DemandeRecherche(champs=("level",)), p)
        self.assertEqual(explicite[0].valeurs, ("INFO",))

    def test_evenements_picklables_et_demande_picklable(self) -> None:
        demande = DemandeRecherche(match={"regex": "x"}, regles=("erreur-lente",), champs=("host",), depuis=1)
        self.assertEqual(pickle.loads(pickle.dumps(demande)), demande)


class TestMoteur(unittest.TestCase):
    def test_multi_faux_sans_fenetres_ni_sequences(self) -> None:
        p = profil()
        evenements = []  # type: List[Evenement]
        analyser_fichier(
            os.path.join(FIXTURES, "rafale.log"),
            p,
            sortie=evenements.append,
            collecte=Recherche(p, DemandeRecherche()).etape,
            multi=False,
        )
        self.assertEqual({e[3] for e in evenements}, {len(p.rules)})

    def test_multi_vrai_garde_les_autres_evenements(self) -> None:
        p = profil()
        evenements = []  # type: List[Evenement]
        analyser_fichier(
            os.path.join(FIXTURES, "rafale.log"),
            p,
            sortie=evenements.append,
            collecte=Recherche(p, DemandeRecherche()).etape,
            multi=True,
        )
        self.assertGreater(len({e[3] for e in evenements}), 1)

    def test_collecte_exige_une_sortie(self) -> None:
        p = profil()
        with self.assertRaises(ValueError):
            analyser_fichier(os.path.join(FIXTURES, "simple.log"), p, collecte=Recherche(p, DemandeRecherche()).etape)

    def test_sans_collecte_rien_ne_change(self) -> None:
        p = profil()
        evenements = []  # type: List[Evenement]
        analyser_fichier(os.path.join(FIXTURES, "rafale.log"), p, sortie=evenements.append)
        self.assertTrue(all(e[3] < len(p.rules) for e in evenements))

    def test_une_recherche_ne_compte_pas_comme_selection(self) -> None:
        _, stats = chercher("simple.log", DemandeRecherche(regles=("erreur-lente",)))
        _, sans = chercher("simple.log", DemandeRecherche(regles=("erreur-lente",)), multi=True)
        self.assertEqual(stats.selections, sans.selections)


if __name__ == "__main__":
    unittest.main()

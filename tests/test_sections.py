"""Tests de analyseur_logs.sections : répartition par règle, équivalence avec le Detecteur global et avec search."""
import os
import unittest
from typing import Any, List, Tuple
from unittest import mock

from analyseur_logs import sections as modsections
from analyseur_logs.anomalies import Detecteur
from analyseur_logs.execution import DemandeExecution
from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.recherche import DemandeRecherche
from analyseur_logs.sections import Repartition, Section, compter, sections

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
RAFALE = os.path.join(FIXTURES, "rafale.log")
SEQUENCE = os.path.join(FIXTURES, "sequence.log")
SIMPLE = os.path.join(FIXTURES, "simple.log")
TOUS = [RAFALE, SEQUENCE, SIMPLE]


def texte_profil() -> str:
    with open(EXEMPLE, encoding="utf-8") as f:
        return f.read()


def lire(demande: DemandeExecution, fichiers: List[str] = TOUS, processus: int = 1,
         **options: Any) -> Tuple[List[Section], List[List[Any]], Any]:
    """Sections avec leurs éléments déjà consommés."""
    with Analyse(fichiers, texte_profil(), EXEMPLE, Reglages(processus=processus), execution=demande) as a:
        a.lire()
        resultat, elements = [], []
        for s in sections(a, a.calcul_execution, **options):
            elements.append(list(s.elements))
            resultat.append(s)
        return resultat, elements, a.profil


def detections_globales(regles: List[str], fichiers: List[str] = TOUS) -> Any:
    with Analyse(fichiers, texte_profil(), EXEMPLE, Reglages(processus=1)) as a:
        a.lire()
        d = Detecteur(a.profil, regles)
        return list(d.flux(a)), dict(d.detections), dict(d.incomplets)


def trouvailles_search(regle: str, fichiers: List[str] = TOUS) -> List[Tuple[int, int, int]]:
    with Analyse(fichiers, texte_profil(), EXEMPLE, Reglages(processus=1),
                 recherche=DemandeRecherche(regles=(regle,))) as a:
        a.lire()
        return [(t.t, t.fichier, t.lineno) for t in a.trouvailles()]


class TestEquivalence(unittest.TestCase):
    def test_detections_par_regle_egales_au_detecteur_global(self) -> None:
        regles = ["rafale-erreurs", "requete-sans-reponse", "requete-repondue"]
        for processus in (1, 2):
            with self.subTest(processus=processus):
                secs, elements, _ = lire(DemandeExecution(tuple(regles)), processus=processus)
                globales, totaux, incomplets = detections_globales(regles)
                for s, liste in zip(secs, elements):
                    attendu = [d for d in globales if d.regle == s.regle]
                    self.assertEqual(liste, attendu, s.regle)
                    self.assertEqual(s.total, totaux[s.regle] , s.regle)
                    self.assertEqual(s.incomplets, incomplets.get(s.regle, 0), s.regle)

    def test_meme_resultat_avec_repartition_sur_disque(self) -> None:
        regles = ("rafale-erreurs", "requete-sans-reponse", "erreur-lente", "extraire-requete")
        _, normal, _ = lire(DemandeExecution(regles))
        with mock.patch.object(modsections, "BLOC_REPARTITION", 1):
            _, disque, _ = lire(DemandeExecution(regles))
        self.assertEqual(normal, disque)
        self.assertTrue(any(normal))

    def test_entrees_egales_a_search_rule(self) -> None:
        secs, elements, _ = lire(DemandeExecution(("erreur-lente", "extraire-requete")))
        for s, liste in zip(secs, elements):
            attendu = trouvailles_search(s.regle)
            self.assertEqual([(t.t, t.fichier, t.lineno) for t in liste], attendu, s.regle)
            self.assertEqual(s.total, len(attendu))

    def test_ordre_des_sections_est_celui_de_la_demande(self) -> None:
        secs, _, _ = lire(DemandeExecution(("rafale-erreurs", "erreur-lente")))
        self.assertEqual([s.regle for s in secs], ["rafale-erreurs", "erreur-lente"])
        self.assertEqual([s.genre for s in secs], ["window", "entry"])


class TestLimiteEtCompte(unittest.TestCase):
    def test_limite_par_section_et_totaux_exacts(self) -> None:
        demande = DemandeExecution(("extraire-requete", "rafale-erreurs"))
        sans, _, _ = lire(demande)
        secs, elements, _ = lire(demande, limite=1)
        for s, complet, liste in zip(secs, sans, elements):
            self.assertEqual(s.total, complet.total)
            self.assertLessEqual(len(liste), 1)
            self.assertEqual(s.limite_atteinte, complet.total > 1)

    def test_limite_dans_la_lecture_donne_les_memes_premiers_resultats(self) -> None:
        regles = ("extraire-requete", "extraire-mesures", "erreur-lente")
        _, sans, _ = lire(DemandeExecution(regles), limite=2)
        for processus in (1, 2):
            with self.subTest(processus=processus):
                secs, avec, _ = lire(DemandeExecution(regles, limite=2), processus=processus, limite=2)
                self.assertEqual(avec, sans)
                self.assertEqual([s.total for s in secs], [13, 5, 2])

    def test_compter_sans_liste(self) -> None:
        demande = DemandeExecution(("erreur-lente", "rafale-erreurs", "requete-sans-reponse"), compter=True)
        with Analyse(TOUS, texte_profil(), EXEMPLE, Reglages(processus=1), execution=demande) as a:
            a.lire()
            secs = compter(a, a.calcul_execution)
        _, totaux, incomplets = detections_globales(["rafale-erreurs", "requete-sans-reponse"])
        self.assertEqual([s.regle for s in secs], ["erreur-lente", "rafale-erreurs", "requete-sans-reponse"])
        self.assertEqual(secs[0].total, len(trouvailles_search("erreur-lente")))
        self.assertEqual(secs[1].total, totaux["rafale-erreurs"])
        self.assertEqual(secs[2].incomplets, incomplets.get("requete-sans-reponse", 0))


class TestUneSeuleRegle(unittest.TestCase):
    def test_pas_de_repartition(self) -> None:
        with mock.patch.object(modsections, "Repartition", side_effect=AssertionError("répartition inutile")):
            secs, elements, _ = lire(DemandeExecution(("rafale-erreurs",)))
        self.assertEqual(len(secs), 1)
        attendu, _, _ = detections_globales(["rafale-erreurs"])
        self.assertEqual(elements[0], attendu)


class TestRepartition(unittest.TestCase):
    def test_debordement_sur_disque_et_nettoyage(self) -> None:
        with Analyse([SIMPLE], texte_profil(), EXEMPLE, Reglages(processus=1)) as a:
            r = Repartition(a.session, [3, 4])
            evenements = [(i, 0, i, 3 + i % 2, 0, ()) for i in range(10)]
            with mock.patch.object(modsections, "BLOC_REPARTITION", 2):
                for e in evenements:
                    r.ajouter(e)
            r.ajouter((99, 0, 99, 7, 0, ()))   # règle non demandée : ignorée
            r.terminer()
            self.assertEqual(list(r.lire(3)), [e for e in evenements if e[3] == 3])
            self.assertEqual(list(r.lire(4)), [e for e in evenements if e[3] == 4])
            chemins = [s.chemin for s in r._suites.values()]
            self.assertTrue(chemins and all(os.path.exists(c) for c in chemins))
            r.oublier(3)
            r.oublier(4)
            self.assertFalse(any(os.path.exists(c) for c in chemins))
            self.assertEqual(list(r.lire(3)), [])


if __name__ == "__main__":
    unittest.main()

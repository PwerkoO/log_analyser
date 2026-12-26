"""Tests de analyseur_logs.parallele : lecture en processus, identique au mode séquentiel (peu de tests : spawn est lent)."""

import glob
import json
import multiprocessing
import os
import queue
import shutil
import tempfile
import unittest
import threading
import time
import types
from typing import Any, List, Optional, Tuple
from unittest import mock

from analyseur_logs import parallele
from analyseur_logs.config import lire_texte_profil
from analyseur_logs.ordre import Analyse, Reglages
from analyseur_logs.parser import ArretStrict
from analyseur_logs.recherche import DemandeRecherche
from analyseur_logs.stats import DemandeStats
from analyseur_logs.suites import ErreurProcessus, ErreurTri

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")


def parallele_utilisable() -> bool:
    try:
        ctx = multiprocessing.get_context("spawn")
        ctx.Event()
        ctx.Queue().close()
        ctx.Value("i", 0)
    except (ImportError, OSError, ValueError):
        return False
    return True


def temporaires() -> List[str]:
    return sorted(glob.glob(os.path.join(tempfile.gettempdir(), "analyseur-logs-*")))


@unittest.skipUnless(parallele_utilisable(), "multiprocessing indisponible")
class TestParallele(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        avant = set(temporaires())
        self.addCleanup(self.verifier_rien_laisse, avant)
        self.texte = lire_texte_profil(EXEMPLE)

    def verifier_rien_laisse(self, avant: Any) -> None:
        self.assertEqual(set(temporaires()) - avant, set())
        restes = [n for n in os.listdir(self.tmp.name) if not n.endswith(".log")]
        self.assertEqual(restes, [])

    def copie(self, nom: str, source: str) -> str:
        chemin = os.path.join(self.tmp.name, nom)
        shutil.copyfile(os.path.join(FIXTURES, source), chemin)
        return chemin

    def lancer(self, chemins: List[str], reglages: Reglages, texte: Optional[str] = None) -> Tuple[Any, List[Any], Any]:
        """(bilan, événements, analyse) ; les fichiers temporaires vont dans un dossier jetable."""
        dossier = tempfile.mkdtemp(dir=self.tmp.name)
        self.addCleanup(shutil.rmtree, dossier, True)
        reglages = Reglages(reglages.processus, reglages.memoire, dossier, reglages.fusion_max)
        with Analyse(chemins, texte or self.texte, "exemple", reglages) as a:
            bilan = a.lire()
            return bilan, list(a.evenements()), a

    def trois(self) -> List[str]:
        return [
            self.copie("a.log", "rafale.log"),
            self.copie("b.log", "sequence.log"),
            self.copie("c.log", "simple.log"),
            self.copie("d.log", "multilignes.log"),
        ]

    def test_identique_au_mode_sequentiel(self) -> None:
        chemins = self.trois()
        bilan_s, flux_s, _ = self.lancer(chemins, Reglages(processus=1))
        bilan_p, flux_p, _ = self.lancer(chemins, Reglages(processus=2))
        self.assertTrue(bilan_p.complet)
        self.assertTrue(flux_s)
        self.assertEqual(flux_p, flux_s)
        self.assertEqual(bilan_p.fichiers, bilan_s.fichiers)
        self.assertEqual(bilan_p.par_fichier, bilan_s.par_fichier)
        self.assertEqual(bilan_p.total, bilan_s.total)
        self.assertEqual(bilan_p.intervalles, bilan_s.intervalles)
        self.assertEqual(bilan_p.elements, bilan_s.elements)

    def test_recherche_identique_au_mode_sequentiel(self) -> None:
        chemins = self.trois()
        demande = DemandeRecherche(
            match={"field": "level", "equals": "ERROR"}, champs=("level", "host", "date"), limite=3
        )
        resultats = []  # type: List[Any]
        for processus in (1, 2):
            dossier = tempfile.mkdtemp(dir=self.tmp.name)
            self.addCleanup(shutil.rmtree, dossier, True)
            with Analyse(
                chemins, self.texte, "exemple", Reglages(processus=processus, dossier=dossier), recherche=demande
            ) as a:
                bilan = a.lire()
                resultats.append((list(a.trouvailles()), bilan.total))
        (flux_s, total_s), (flux_p, total_p) = resultats
        self.assertTrue(flux_s)
        self.assertEqual(flux_p, flux_s)
        self.assertEqual(total_p, total_s)

    def test_stats_identiques_au_mode_sequentiel(self) -> None:
        chemins = self.trois()
        demande = DemandeStats(
            DemandeRecherche(),
            {"count_by": ["level", "host"], "summary": ["duree"], "by": "1h", "max_keys": 3, "top": 3},
        )  # petit plafond : fusion Misra-Gries
        resultats = []  # type: List[Any]
        for processus in (1, 2):
            dossier = tempfile.mkdtemp(dir=self.tmp.name)
            self.addCleanup(shutil.rmtree, dossier, True)
            with Analyse(
                chemins, self.texte, "exemple", Reglages(processus=processus, dossier=dossier), stats=demande
            ) as a:
                bilan = a.lire()
                g = bilan.agregat
                resultats.append(
                    (
                        g.entrees,
                        g.sans_date,
                        g.frequences["host"].compteurs,
                        g.frequences["host"].erreur_max,
                        g.frequences["level"].compteurs,
                        g.resumes["duree"].n,
                        g.resumes["duree"].somme,
                        g.serie.cases,
                        bilan.total.entrees,
                    )
                )
            self.assertEqual(os.listdir(dossier), [])  # rien écrit sur disque, dossier de session supprimé
        self.assertEqual(resultats[0], resultats[1])
        self.assertGreater(resultats[0][0], 0)

    def test_memoire_minimale_meme_resultat(self) -> None:
        # capacite_tampon a un minimum : rien ne déborde, mais le résultat doit être le même
        chemins = self.trois()[:2]
        bilan_s, flux_s, _ = self.lancer(chemins, Reglages(processus=1))
        bilan_p, flux_p, _ = self.lancer(chemins, Reglages(processus=2, memoire=1))
        self.assertEqual(flux_p, flux_s)
        self.assertEqual(bilan_p.total, bilan_s.total)

    def test_erreur_du_plus_petit_numero(self) -> None:
        chemins = [
            self.copie("a.log", "simple.log"),
            self.copie("b.log", "orphelines.log"),
            self.copie("c.log", "orphelines.log"),
        ]
        strict = json.dumps(dict(json.loads(self.texte), unmatched="strict"))
        erreurs = []  # type: List[ArretStrict]
        for processus in (1, 2):
            with Analyse(chemins, strict, "strict", Reglages(processus=processus, dossier=self.tmp.name)) as a:
                with self.assertRaises(ArretStrict) as ctx:
                    a.lire()
                erreurs.append(ctx.exception)
                self.assertTrue(a.resultats[0].complet)
                self.assertIs(a.resultats[1].erreur, ctx.exception)
        sequentiel, en_parallele = erreurs
        self.assertEqual(sequentiel.source, chemins[1])
        self.assertEqual(str(en_parallele), str(sequentiel))
        self.assertEqual((en_parallele.ligne, en_parallele.raison), (sequentiel.ligne, sequentiel.raison))

    def test_annulation_avant_demarrage(self) -> None:
        chemins = self.trois()
        with mock.patch.object(parallele, "_lancer", side_effect=AssertionError("processus lancé")):
            with Analyse(
                chemins, self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name), arret=lambda: True
            ) as a:
                bilan = a.lire()
                self.assertFalse(bilan.complet)
                self.assertEqual(a.resultats, [])
                with self.assertRaises(RuntimeError):
                    list(a.evenements())

    def test_repli_sequentiel(self) -> None:
        chemins = self.trois()
        _, attendu, _ = self.lancer(chemins, Reglages(processus=1))
        with mock.patch.object(multiprocessing, "get_context", side_effect=OSError("x")):
            bilan, flux, _ = self.lancer(chemins, Reglages(processus=2))
        self.assertEqual(flux, attendu)
        self.assertTrue(bilan.complet)
        self.assertTrue(any("parallèle indisponible" in a for a in bilan.avertissements), bilan.avertissements)

    def test_processus_tue_message_clair(self) -> None:
        tues = []  # type: List[int]

        def progression(_: Any) -> None:
            for ouvrier in multiprocessing.active_children():
                if ouvrier.pid not in tues:
                    tues.append(ouvrier.pid)
                    ouvrier.kill()  # comme l'OOM-killer

        chemins = self.trois()
        with Analyse(
            chemins, self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name), progression=progression
        ) as a:
            with self.assertRaises(ErreurProcessus) as ctx:
                a.lire()
        self.assertIn("démarrage", str(ctx.exception))
        self.assertIn("mémoire", str(ctx.exception))
        self.assertEqual(multiprocessing.active_children(), [])

    def test_total_de_progression_connu_des_la_premiere_notification(self) -> None:
        chemins = self.trois()[:3]
        attendu = sum(os.path.getsize(c) for c in chemins)
        recues = []  # type: List[Any]
        dossier = tempfile.mkdtemp(dir=self.tmp.name)
        self.addCleanup(shutil.rmtree, dossier, True)
        with Analyse(
            chemins, self.texte, "exemple", Reglages(processus=2, dossier=dossier), progression=recues.append
        ) as a:
            a.lire()
        lectures = [p for p in recues if p.phase == "lecture"]
        self.assertTrue(lectures)
        self.assertTrue(all(p.octets_total >= attendu for p in lectures), [p.octets_total for p in lectures])
        self.assertEqual(lectures[0].octets_total, attendu)
        self.assertEqual(lectures[0].fichiers_total, 3)

    def test_notifier_utilise_la_taille_de_tous_les_fichiers(self) -> None:
        recues = []  # type: List[Any]
        faux = types.SimpleNamespace(
            suit_la_progression=True, fichiers=["a", "b", "c"], octets_total=lambda: 300, notifier=recues.append
        )
        parallele._notifier(faux, {0: (10, 100, 1, 2)}, 0)  # type: ignore[arg-type]
        self.assertEqual((recues[0].octets_lus, recues[0].octets_total, recues[0].fichiers_total), (10, 300, 3))
        parallele._notifier(faux, {0: (400, 400, 1, 2)}, 1)  # type: ignore[arg-type]
        self.assertEqual(
            recues[1].octets_total, 300
        )  # total figé au départ : le texte le corrige si un fichier a grossi

    def test_echec_au_demarrage_lu_hors_de_la_boucle(self) -> None:
        """L'erreur de démarrage des fils peut arriver entre deux lectures : elle est relevée, jamais attendue."""
        file_res = mock.Mock()
        file_res.get.side_effect = [queue.Empty] * 50 + [AssertionError("boucle sans fin")]
        file_res.get_nowait.side_effect = [("init", -1, MemoryError("profil"))] + [queue.Empty] * 200
        file_prog = mock.Mock()
        file_prog.get_nowait.side_effect = queue.Empty
        fils = mock.Mock(exitcode=0)
        fils.is_alive.return_value = False
        ctx = mock.Mock()
        ctx.Queue.side_effect = [file_prog, file_res]
        ctx.Process.return_value = fils
        analyse = mock.MagicMock(fichiers=["a.log", "b.log"], avertissements=[])
        analyse.annulee.return_value = False
        with (
            mock.patch.object(parallele.multiprocessing, "get_context", return_value=ctx),
            mock.patch.object(parallele, "capacite_tampon", return_value=1),
            self.assertRaises(MemoryError),
        ):
            parallele.executer(analyse, 2)

    def test_notifier_sans_suivi_ne_calcule_rien(self) -> None:
        def interdit() -> int:
            raise AssertionError("octets_total ne doit pas être appelé")

        faux = types.SimpleNamespace(suit_la_progression=False, fichiers=[], octets_total=interdit)
        parallele._notifier(faux, {}, 0)  # type: ignore[arg-type]

    def test_compter_en_parallele_sans_dossier_temporaire(self) -> None:
        chemins = self.trois()[:2]
        dossier = tempfile.mkdtemp()  # hors de self.tmp, que verifier_rien_laisse inspecte
        self.addCleanup(shutil.rmtree, dossier, True)
        with Analyse(
            chemins,
            self.texte,
            "exemple",
            Reglages(processus=2, memoire=1, dossier=dossier),
            recherche=DemandeRecherche(),
        ) as a:
            attendu = a.lire().evenements
        with Analyse(
            chemins,
            self.texte,
            "exemple",
            Reglages(processus=2, memoire=1, dossier=dossier),
            recherche=DemandeRecherche(compter=True),
        ) as a:
            bilan = a.lire()
            self.assertEqual(bilan.evenements, attendu)
            self.assertFalse(a.session.cree)
            self.assertEqual(os.listdir(dossier), [])

    def test_echec_d_initialisation_du_fils_message_exact(self) -> None:
        # un profil que le fils ne peut pas recharger : l'erreur vient du fils, pas d'un « arrêt brutal »
        chemins = self.trois()[:2]
        a = Analyse(chemins, self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name))
        self.addCleanup(a.session.fermer)
        a._texte_profil = "{ pas du json"
        with self.assertRaises(Exception) as ctx:
            parallele.executer(a, 2, delai_grace=1.0, delai_kill=1.0)
        self.assertNotIn("brutalement", str(ctx.exception))
        self.assertEqual(multiprocessing.active_children(), [])

    def test_echec_de_lancement_arrete_les_fils_deja_partis(self) -> None:
        compteur = {"n": 0}

        class Contexte:
            def __init__(self, ctx: Any) -> None:
                self.ctx = ctx

            def Process(self, *args: Any, **kw: Any) -> Any:
                compteur["n"] += 1
                if compteur["n"] == 2:
                    raise OSError("trop de processus")
                return self.ctx.Process(*args, **kw)

            def __getattr__(self, nom: str) -> Any:
                return getattr(self.ctx, nom)

        vrai_ctx = multiprocessing.get_context("spawn")
        with mock.patch.object(multiprocessing, "get_context", return_value=Contexte(vrai_ctx)):
            a = Analyse(self.trois(), self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name))
            self.addCleanup(a.session.fermer)
            with self.assertRaises(ErreurTri) as ctx:
                parallele.executer(a, 2, delai_grace=1.0, delai_kill=1.0)
        self.assertIn("--processes 1", str(ctx.exception))
        self.assertEqual(multiprocessing.active_children(), [])

    def test_erreur_non_transportable_remplacee(self) -> None:
        class Illisible(Exception):
            def __init__(self, a: int, b: int) -> None:
                super().__init__("seul message")  # args != (a, b) : pickle.loads échoue

        transporte = parallele._transportable(Illisible(1, 2))
        self.assertIsInstance(transporte, ErreurTri)
        self.assertIn("Illisible", str(transporte))
        simple = ValueError("x")
        self.assertIs(parallele._transportable(simple), simple)

    def test_fils_bloques_rendent_la_main(self) -> None:
        # deux tubes sans fin : les fils restent bloqués en lecture, sans jamais consulter l'arrêt
        chemins, fds = [], []
        for nom in ("a.log", "b.log"):
            chemin = os.path.join(self.tmp.name, nom)
            os.mkfifo(chemin)
            fds.append(os.open(chemin, os.O_RDWR))  # un écrivain existe : pas de fin de fichier
            chemins.append(chemin)
        self.addCleanup(lambda: [os.close(fd) for fd in fds])
        appels = {"n": 0}

        def arret() -> bool:
            appels["n"] += 1
            return appels["n"] > 8  # laisse les fils démarrer et se bloquer

        debut = time.monotonic()
        with Analyse(chemins, self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name), arret=arret) as a:
            resultats = parallele.executer(a, 2, delai_grace=0.5, delai_kill=1.0)
        self.assertLess(time.monotonic() - debut, 15)
        self.assertEqual(resultats, [])
        self.assertEqual(multiprocessing.active_children(), [])

    def test_annulation_en_cours_de_lecture(self) -> None:
        lignes = "".join(
            "2026-10-28 10:%02d:%02d [INFO] web-01 message %d\n" % (i // 60 % 60, i % 60, i) for i in range(20000)
        )
        chemins = []
        for nom in ("a.log", "b.log"):
            chemin = os.path.join(self.tmp.name, nom)
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(lignes)
            chemins.append(chemin)
        appels = {"n": 0}

        def arret() -> bool:
            appels["n"] += 1
            return appels["n"] > 1  # vrai dès le premier test de la boucle d'attente du parent

        with Analyse(chemins, self.texte, "exemple", Reglages(processus=2, dossier=self.tmp.name), arret=arret) as a:
            bilan = a.lire()
            self.assertFalse(bilan.complet)
            self.assertFalse(a.complet)
            with self.assertRaises(RuntimeError):
                list(a.evenements())


class FauxProcessus:
    def __init__(self, pid: int, mort_a: str) -> None:
        self.pid = pid
        self._mort_a = mort_a  # "terminate", "kill" ou "jamais"
        self.vivant = True
        self.appels = []  # type: List[str]

    def is_alive(self) -> bool:
        return self.vivant

    def join(self, delai: float = 0) -> None:
        pass

    def terminate(self) -> None:
        self.appels.append("terminate")
        if self._mort_a == "terminate":
            self.vivant = False

    def kill(self) -> None:
        self.appels.append("kill")
        if self._mort_a in ("terminate", "kill"):
            self.vivant = False


class TestArreter(unittest.TestCase):
    def arreter(self, ouvriers: List[FauxProcessus]) -> Tuple[List[int], int]:
        temps = [0.0]
        vidages = [0]

        def horloge() -> float:
            temps[0] += 0.1
            return temps[0]

        def vider() -> None:
            vidages[0] += 1

        return parallele._arreter(ouvriers, vider, 1.0, 1.0, horloge), vidages[0]

    def test_sains_pas_de_signal(self) -> None:
        o = FauxProcessus(1, "jamais")
        o.vivant = False
        self.assertEqual(self.arreter([o])[0], [])
        self.assertEqual(o.appels, [])

    def test_terminate_suffit(self) -> None:
        o = FauxProcessus(1, "terminate")
        survivants, vidages = self.arreter([o])
        self.assertEqual((survivants, o.appels), ([], ["terminate"]))
        self.assertGreater(vidages, 1)  # les files sont lues pendant l'attente

    def test_escalade_vers_kill(self) -> None:
        o = FauxProcessus(2, "kill")
        self.assertEqual(self.arreter([o])[0], [])
        self.assertEqual(o.appels, ["terminate", "kill"])

    def test_apres_terminate_seule_la_file_de_progression_est_lue(self) -> None:
        o = FauxProcessus(1, "terminate")
        avant, apres = [0], [0]
        temps = [0.0]

        def horloge() -> float:
            temps[0] += 0.1
            return temps[0]

        parallele._arreter(
            [o],
            lambda: avant.__setitem__(0, avant[0] + 1),
            1.0,
            1.0,
            horloge,
            lambda: apres.__setitem__(0, apres[0] + 1),
        )
        self.assertGreater(avant[0], 0)
        o.appels.clear()
        # `vider` (file des résultats) n'est jamais rappelée une fois terminate() envoyé
        vues = []  # type: List[str]
        o2 = FauxProcessus(2, "kill")
        parallele._arreter(
            [o2],
            lambda: vues.append("vider:" + ",".join(o2.appels)),
            0.3,
            0.3,
            horloge,
            lambda: vues.append("apres:" + ",".join(o2.appels)),
        )
        self.assertTrue(all(v == "vider:" for v in vues if v.startswith("vider")), vues)
        self.assertTrue(any(v.startswith("apres:terminate") for v in vues), vues)

    def test_survivant_signale(self) -> None:
        sain, bloque = FauxProcessus(1, "terminate"), FauxProcessus(7, "jamais")
        self.assertEqual(self.arreter([sain, bloque])[0], [7])


if __name__ == "__main__":
    unittest.main()

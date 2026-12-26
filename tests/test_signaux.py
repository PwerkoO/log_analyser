"""Tests de analyseur_logs.signaux : arrêt propre sur SIGTERM et SIGHUP (dans le processus et en sous-processus)."""

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import List, Optional
from unittest import mock

from analyseur_logs import parallele
from analyseur_logs.signaux import ArretSignal, arret_sur_signal, signaux_differes

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
ENTREES = 12000  # plus que ordre.CAPACITE_MIN : le tri déborde sur disque, donc crée le dossier temporaire


def envoyer(numero: int) -> None:
    os.kill(os.getpid(), numero)
    time.sleep(1)  # le gestionnaire s'exécute dès le retour dans l'interpréteur ; la pause ne dure que si rien ne vient


class TestArretSignal(unittest.TestCase):
    def test_sigterm_leve_arretsignal(self) -> None:
        with self.assertRaises(ArretSignal) as ctx:
            with arret_sur_signal():
                envoyer(signal.SIGTERM)
        self.assertEqual(ctx.exception.numero, signal.SIGTERM)
        self.assertEqual(ctx.exception.code, 143)
        self.assertEqual(ctx.exception.nom, "SIGTERM")

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "pas de SIGHUP")
    def test_sighup_code_129(self) -> None:
        with self.assertRaises(ArretSignal) as ctx:
            with arret_sur_signal():
                envoyer(signal.SIGHUP)
        self.assertEqual(ctx.exception.code, 129)

    def test_gestionnaires_restaures(self) -> None:
        avant = signal.getsignal(signal.SIGTERM)
        with arret_sur_signal():
            self.assertNotEqual(signal.getsignal(signal.SIGTERM), avant)
        self.assertEqual(signal.getsignal(signal.SIGTERM), avant)
        with self.assertRaises(ArretSignal):
            with arret_sur_signal():
                envoyer(signal.SIGTERM)
        self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_second_signal_ignore(self) -> None:
        avant = signal.getsignal(signal.SIGTERM)
        try:
            with arret_sur_signal():
                try:
                    envoyer(signal.SIGTERM)
                except ArretSignal:
                    envoyer(signal.SIGTERM)  # pendant le nettoyage : sans effet
                    self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
                    raise
        except ArretSignal:
            pass
        self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_signal_deja_ignore_reste_ignore(self) -> None:
        avant = signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            with arret_sur_signal():
                self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
                envoyer(signal.SIGTERM)  # nohup : l'ancien comportement est conservé
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
        finally:
            signal.signal(signal.SIGTERM, avant)

    def test_gestionnaire_pose_hors_python_restaure_par_defaut(self) -> None:
        with (
            mock.patch("analyseur_logs.signaux.signal.getsignal", return_value=None),
            mock.patch("analyseur_logs.signaux.signal.signal") as pose,
        ):
            with arret_sur_signal([signal.SIGTERM]):
                pass
        self.assertEqual(pose.call_args_list[-1], mock.call(signal.SIGTERM, signal.SIG_DFL))

    def test_thread_secondaire_rien_installe(self) -> None:
        avant = signal.getsignal(signal.SIGTERM)
        vu = []  # type: List[object]

        def travail() -> None:
            with arret_sur_signal():
                vu.append(signal.getsignal(signal.SIGTERM))

        t = threading.Thread(target=travail)
        t.start()
        t.join()
        self.assertEqual(vu, [avant])

    def test_pas_une_exception(self) -> None:
        self.assertFalse(issubclass(ArretSignal, Exception))  # le filet `except Exception` ne l'avale pas
        self.assertTrue(issubclass(ArretSignal, BaseException))


class TestSignauxDifferes(unittest.TestCase):
    def test_leve_a_la_sortie_du_bloc(self) -> None:
        etapes = []  # type: List[str]
        with self.assertRaises(ArretSignal) as ctx:
            with arret_sur_signal():
                with signaux_differes():
                    os.kill(os.getpid(), signal.SIGTERM)
                    etapes.append("bloc terminé")
                etapes.append("jamais atteint")
        self.assertEqual(etapes, ["bloc terminé"])
        self.assertEqual(ctx.exception.numero, signal.SIGTERM)

    def test_sans_signal_puis_signal_normal(self) -> None:
        with self.assertRaises(ArretSignal):
            with arret_sur_signal():
                with signaux_differes():
                    pass
                envoyer(signal.SIGTERM)  # le report ne dure que le bloc

    def test_erreur_du_bloc_et_signal(self) -> None:
        with self.assertRaises(ArretSignal) as ctx:
            with arret_sur_signal():
                with signaux_differes():
                    os.kill(os.getpid(), signal.SIGTERM)
                    raise OSError("lancement impossible")
        self.assertIsInstance(ctx.exception.__context__, OSError)

    def test_sans_arret_sur_signal_ne_fait_rien(self) -> None:
        avant = signal.getsignal(signal.SIGTERM)
        with signaux_differes():
            self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_thread_secondaire_ne_reporte_pas_ceux_du_principal(self) -> None:
        entre, sortir = threading.Event(), threading.Event()

        def travail() -> None:
            with signaux_differes():
                entre.set()
                sortir.wait(10)

        t = threading.Thread(target=travail)
        with self.assertRaises(ArretSignal):
            with arret_sur_signal():
                t.start()
                entre.wait(10)
                try:
                    envoyer(signal.SIGTERM)
                finally:
                    sortir.set()
                    t.join()

    def test_fils_lance_toujours_connu_du_parent(self) -> None:
        """Signal pendant le lancement d'un fils : il est dans la liste des fils à arrêter avant l'exception."""

        class Fils:
            def start(self) -> None:
                os.kill(os.getpid(), signal.SIGTERM)

        ctx = mock.Mock(Process=lambda **_: Fils())
        ouvriers = []  # type: List[object]
        with self.assertRaises(ArretSignal):
            with arret_sur_signal():
                parallele._lancer(ctx, 3, (), [], None, None, ouvriers)
        self.assertEqual(len(ouvriers), 1)  # et les suivants ne sont pas lancés


def lignes(n: int) -> bytes:
    sortie = []
    for i in range(n):
        sortie.append("2026-10-28 %02d:%02d:%02d [INFO] web-01 message %d\n" % (i // 3600, i // 60 % 60, i % 60, i))
    return "".join(sortie).encode("utf-8")


@unittest.skipUnless(hasattr(os, "mkfifo") and os.path.isdir("/proc/self"), "FIFO ou /proc indisponible")
class TestSousProcessus(unittest.TestCase):
    """Un vrai processus lit un tube qui ne finit jamais ; on lui envoie le signal pendant qu'il a un dossier temporaire."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()  # dossier Linux : jamais sous /mnt (drvfs)
        self.addCleanup(self.tmp.cleanup)
        self.temporaires = os.path.join(self.tmp.name, "tmp")
        os.mkdir(self.temporaires)
        self.processus = None  # type: Optional[subprocess.Popen]  # type: ignore[type-arg]
        self.fifos = []  # type: List[int]
        self.addCleanup(self.nettoyer)

    def nettoyer(self) -> None:
        if self.processus is not None and self.processus.poll() is None:
            self.processus.kill()
            self.processus.wait()
        if self.processus is not None and self.processus.stderr is not None:
            self.processus.stderr.close()
        for fd in self.fifos:
            os.close(fd)

    def fifo(self, nom: str) -> str:
        chemin = os.path.join(self.tmp.name, nom)
        os.mkfifo(chemin)
        fd = os.open(chemin, os.O_RDWR)  # un écrivain existe toujours : le lecteur n'atteint jamais la fin du fichier
        self.fifos.append(fd)
        donnees = lignes(ENTREES)
        threading.Thread(target=lambda: os.write(fd, donnees) and None, daemon=True).start()
        return chemin

    def lancer(self, fichiers: List[str], *options: str) -> None:
        env = dict(os.environ, PYTHONPATH=os.path.join(RACINE, "src"))
        self.processus = subprocess.Popen(
            [sys.executable, "-m", "analyseur_logs", "search", EXEMPLE]
            + fichiers
            + ["--regex", ".", "--memory", "1K", "--tmp-dir", self.temporaires, "--quiet"]
            + list(options),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=env,
            cwd=self.tmp.name,
        )

    def attendre_dossier(self) -> None:
        fin = time.monotonic() + 20
        while time.monotonic() < fin:
            if any(n.startswith("analyseur-logs-") for n in os.listdir(self.temporaires)):
                return
            self.assertIsNone(self.processus.poll(), "le processus s'est arrêté avant d'écrire sur disque")  # type: ignore[union-attr]
            time.sleep(0.05)
        self.fail("aucun dossier temporaire créé")

    def arreter_par(self, numero: int) -> str:
        assert self.processus is not None
        self.processus.send_signal(numero)
        try:
            _, erreur = self.processus.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("le processus ne s'est pas arrêté")
        return erreur.decode("utf-8", "replace")

    def test_sigterm_sequentiel(self) -> None:
        self.lancer([self.fifo("a.log")], "--processes", "1")
        self.attendre_dossier()
        erreur = self.arreter_par(signal.SIGTERM)
        self.assertEqual(self.processus.returncode, 143)  # type: ignore[union-attr]
        self.assertNotIn("Traceback", erreur)
        self.assertIn("SIGTERM", erreur)
        self.assertEqual(os.listdir(self.temporaires), [])

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "pas de SIGHUP")
    def test_sighup_sequentiel(self) -> None:
        self.lancer([self.fifo("a.log")], "--processes", "1")
        self.attendre_dossier()
        erreur = self.arreter_par(signal.SIGHUP)
        self.assertEqual(self.processus.returncode, 129)  # type: ignore[union-attr]
        self.assertNotIn("Traceback", erreur)
        self.assertEqual(os.listdir(self.temporaires), [])

    def fils(self) -> List[int]:
        assert self.processus is not None
        try:
            with open("/proc/%d/task/%d/children" % (self.processus.pid, self.processus.pid), encoding="ascii") as f:
                return [int(n) for n in f.read().split()]
        except (OSError, ValueError):
            return []

    def vivant(self, pid: int) -> bool:
        try:
            with open("/proc/%d/stat" % pid, encoding="ascii") as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False

    def test_sigterm_parallele_arrete_aussi_les_fils(self) -> None:
        self.lancer([self.fifo("a.log"), self.fifo("b.log")], "--processes", "2")
        self.attendre_dossier()
        fin = time.monotonic() + 20
        while len(self.fils()) < 2 and time.monotonic() < fin:
            time.sleep(0.05)
        fils = self.fils()
        if len(fils) < 2:
            self.skipTest("/proc/<pid>/task/<pid>/children indisponible")
        erreur = self.arreter_par(signal.SIGTERM)
        self.assertEqual(self.processus.returncode, 143)  # type: ignore[union-attr]
        self.assertNotIn("Traceback", erreur)
        fin = time.monotonic() + 10
        while any(self.vivant(p) for p in fils) and time.monotonic() < fin:
            time.sleep(0.05)
        self.assertEqual([p for p in fils if self.vivant(p)], [])
        self.assertEqual(os.listdir(self.temporaires), [])

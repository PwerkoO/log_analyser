"""Tests de `gui` sans écran : import sans tkinter, messages d'échec, et la fenêtre avec des doublures de tkinter."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from typing import Any, List
from unittest import mock

from analyseur_logs import gui
from analyseur_logs.controleur import Fin, Travail
from analyseur_logs.signaux import SignalRecu
from analyseur_logs.taches import CODE_CONFIG_INVALIDE, CODE_OK

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
INVALIDE = os.path.join(RACINE, "tests", "fixtures", "profils", "version_2.json")


class TestImportEtEchecs(unittest.TestCase):
    def test_importer_gui_ne_charge_pas_tkinter(self) -> None:
        code = ("import sys; sys.path.insert(0, %r); import analyseur_logs.gui, analyseur_logs.cli; "
                "print('tkinter' in sys.modules)" % os.path.join(RACINE, "src"))
        sortie = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(sortie, "False")

    def test_tkinter_absent(self) -> None:
        with mock.patch.dict(sys.modules, {"tkinter": None}):
            with mock.patch("sys.stderr") as erreur:
                code = gui.lancer()
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        ecrit = "".join(str(c.args[0]) for c in erreur.write.call_args_list)
        self.assertIn("tkinter manque", ecrit)
        self.assertIn("python3-tk", ecrit)

    def test_pas_d_affichage(self) -> None:
        class TclErreur(Exception):
            pass

        def tk_sans_affichage() -> None:
            raise TclErreur("no display name and no $DISPLAY environment variable")
        faux = types.ModuleType("tkinter")
        faux.TclError = TclErreur  # type: ignore[attr-defined]
        faux.Tk = tk_sans_affichage  # type: ignore[attr-defined]
        for nom in ("filedialog", "messagebox", "ttk"):
            sous = types.ModuleType("tkinter." + nom)
            setattr(faux, nom, sous)
        modules = {"tkinter": faux, "tkinter.filedialog": faux.filedialog, "tkinter.messagebox": faux.messagebox,  # type: ignore[attr-defined]
                   "tkinter.ttk": faux.ttk}  # type: ignore[attr-defined]
        with mock.patch.dict(sys.modules, modules):
            with mock.patch("sys.stderr") as erreur:
                code = gui.lancer()
        self.assertEqual(code, CODE_CONFIG_INVALIDE)
        ecrit = "".join(str(c.args[0]) for c in erreur.write.call_args_list)
        self.assertIn("aucun affichage", ecrit)
        self.assertIn("DISPLAY", ecrit)

    def test_sous_commande_gui_branchee(self) -> None:
        from analyseur_logs.cli import main
        with mock.patch("analyseur_logs.gui.lancer", return_value=0) as lancer:
            self.assertEqual(main(["gui", "p.json", "a.log", "b.log"]), 0)
        lancer.assert_called_once_with("p.json", ["a.log", "b.log"])
        with mock.patch("analyseur_logs.gui.lancer", return_value=0) as lancer:
            main(["gui"])
        lancer.assert_called_once_with(None, [])


# ---------------------------------------------------------------- doublures de tkinter

class FauxVar:
    def __init__(self, value: str = "") -> None:
        self.valeur = value

    def get(self) -> str:
        return self.valeur

    def set(self, valeur: str) -> None:
        self.valeur = valeur


class FauxListbox(mock.MagicMock):
    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__()   # les arguments de tkinter.Listbox(...) ne sont pas des paramètres de MagicMock
        self.elements = []  # type: List[str]

    def insert(self, _fin: str, texte: str) -> None:
        self.elements.append(texte)

    def get(self, _a: int, _b: str) -> List[str]:
        return list(self.elements)


class FauxTexte(mock.MagicMock):
    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__()
        self.lignes = []  # type: List[str]

    def insert(self, _fin: str, texte: str) -> None:
        self.lignes.append(texte.rstrip("\n"))

    def index(self, _repere: str) -> str:
        return "%d.0" % (len(self.lignes) + 1)


def faux_tk() -> Any:
    tk = mock.MagicMock()
    tk.StringVar = FauxVar
    tk.Listbox = FauxListbox
    tk.Text = FauxTexte
    tk.TclError = type("TclError", (Exception,), {})
    return tk


class TestFenetre(unittest.TestCase):
    def creer(self, profil: str = "", fichiers: Any = ()) -> Any:
        self.racine = mock.MagicMock()
        self.messagebox = mock.MagicMock()
        self.evenement = threading.Event()
        self.recu = SignalRecu()
        app = gui.Application(self.racine, faux_tk(), mock.MagicMock(), mock.MagicMock(), self.messagebox, profil,
                              list(fichiers), self.evenement, self.recu)
        self.addCleanup(app.attendre_fin_travail)
        return app

    def tourner(self, app: Any, jusqu_a: Any, limite: float = 20.0) -> None:
        fin = time.monotonic() + limite
        while not jusqu_a():
            app.tic()
            self.assertLess(time.monotonic(), fin, "délai dépassé")
            time.sleep(0.01)

    def test_preremplissage(self) -> None:
        app = self.creer(EXEMPLE, ["/logs/a.log", "/logs/b.log"])
        self.assertEqual(app.var_profil.get(), EXEMPLE)
        self.assertEqual(app.fichiers_choisis(), ["/logs/a.log", "/logs/b.log"])
        self.assertEqual(app.var_nombre_fichiers.get(), "2 fichier(s) ou dossier(s)")
        self.racine.protocol.assert_called_once_with("WM_DELETE_WINDOW", app.demander_fermeture)

    def test_sans_fichier(self) -> None:
        self.assertEqual(self.creer().var_nombre_fichiers.get(), "Aucun fichier choisi")

    def test_verifier_sans_profil_demande_d_en_choisir_un(self) -> None:
        app = self.creer()
        app.verifier()
        self.messagebox.showinfo.assert_called_once()
        self.assertFalse(app.occupe)

    def test_verifier_profil_valide(self) -> None:
        app = self.creer(EXEMPLE)
        app.verifier()
        self.tourner(app, lambda: not app.occupe and app.var_verification.get().startswith("✓"))
        self.assertIn("profil valide", app.var_verification.get())
        self.assertTrue(any("empreinte SHA-256" in ligne for ligne in app.journal.lignes))
        self.assertEqual(app.var_statut.get(), "Prêt.")
        self.messagebox.showerror.assert_not_called()

    def test_verifier_profil_invalide(self) -> None:
        app = self.creer(INVALIDE)
        app.verifier()
        self.tourner(app, lambda: not app.occupe and app.var_verification.get().startswith("✗"))
        self.messagebox.showerror.assert_called_once()
        self.assertIn("version", self.messagebox.showerror.call_args[0][1])

    def test_verifier_profil_introuvable(self) -> None:
        app = self.creer(os.path.join(tempfile.gettempdir(), "absent-xyz.json"))
        app.verifier()
        self.tourner(app, lambda: not app.occupe and app.var_verification.get().startswith("✗"))
        self.messagebox.showerror.assert_called_once()

    def test_un_seul_travail_a_la_fois(self) -> None:
        app = self.creer()
        arret = threading.Event()
        premier = Travail(lambda ctx: arret.wait(10), "premier")
        app.demarrer(premier, lambda fin: None)
        second = Travail(lambda ctx: None, "second")
        app.demarrer(second, lambda fin: None)
        self.assertIs(app.travail, premier)
        self.assertFalse(second.is_alive())
        arret.set()
        self.tourner(app, lambda: not app.occupe)

    def test_annuler(self) -> None:
        app = self.creer()
        vu = []  # type: List[bool]

        def attendre(ctx: Any) -> str:
            while not ctx.arret():
                time.sleep(0.005)
            vu.append(True)
            return "ok"
        app.demarrer(Travail(attendre), lambda fin: None)
        app.annuler()
        self.assertEqual(app.var_statut.get(), "Annulation en cours…")
        self.tourner(app, lambda: not app.occupe)
        self.assertEqual(vu, [True])

    def test_fermeture_pendant_un_travail_attend_sa_fin(self) -> None:
        app = self.creer()
        appels = []  # type: List[Fin]

        def attendre(ctx: Any) -> None:
            while not ctx.arret():
                time.sleep(0.005)
        app.demarrer(Travail(attendre), appels.append)
        app.demander_fermeture()
        self.assertEqual(app.var_statut.get(), "Arrêt en cours…")
        self.tourner(app, lambda: self.racine.destroy.called)
        self.assertEqual(appels, [])   # la fenêtre se ferme : plus de réaction à la fin du travail
        self.assertFalse(app.occupe)

    def test_fermeture_sans_travail_est_immediate(self) -> None:
        app = self.creer()
        app.demander_fermeture()
        self.racine.destroy.assert_called_once()   # tout de suite, sans attendre le prochain tic
        app.tic()
        self.racine.destroy.assert_called_once()   # jamais deux fois

    def test_fermeture_apres_delai_si_le_travail_ne_repond_pas(self) -> None:
        app = self.creer()
        bloque = threading.Event()
        app.demarrer(Travail(lambda ctx: bloque.wait(10)), lambda fin: None)
        self.addCleanup(bloque.set)
        with mock.patch.object(gui, "DELAI_FERMETURE_S", 0.05):
            app.demander_fermeture()
            self.tourner(app, lambda: self.racine.destroy.called, 5)

    def test_signal_ferme_la_fenetre(self) -> None:
        app = self.creer()
        self.recu.numero = 15
        self.evenement.set()
        app.tic()
        self.assertTrue(any("signal reçu (SIGTERM)" in ligne for ligne in app.journal.lignes))
        self.racine.destroy.assert_called_once()   # rien ne tournait : fermeture dans le même tic

    def test_tic_replanifie_tant_que_la_fenetre_vit(self) -> None:
        app = self.creer()
        self.racine.after.reset_mock()
        app.tic()
        self.racine.after.assert_called_once_with(gui.INTERVALLE_TIC_MS, app.tic)

    def test_journal_borne(self) -> None:
        app = self.creer()
        for i in range(5):
            app.ecrire_journal("ligne %d\x00" % i)
        self.assertEqual(app.journal.lignes[0], "ligne 0 ")   # caractère de contrôle remplacé


if __name__ == "__main__":
    unittest.main()

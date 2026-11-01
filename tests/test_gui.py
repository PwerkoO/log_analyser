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

from analyseur_logs import gui, gui_recherche
from analyseur_logs.controleur import Fin, Travail
from analyseur_logs.ordre import Reglages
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


class FauxTableau(mock.MagicMock):
    """Treeview : garde les lignes insérées (identifiant -> valeurs) et une sélection programmable."""

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__()
        self.lignes = {}  # type: Any
        self.choix = ()  # type: Any

    def insert(self, _parent: str, _fin: str, iid: str = "", values: Any = (), tags: Any = ()) -> str:
        self.lignes[iid] = tuple(values)
        return iid

    def get_children(self) -> List[str]:
        return list(self.lignes)

    def delete(self, *ids: str) -> None:
        for i in ids:
            self.lignes.pop(i, None)

    def selection(self) -> Any:
        return self.choix


def faux_ttk() -> Any:
    ttk = mock.MagicMock()
    ttk.Treeview = FauxTableau
    return ttk


def faux_tk() -> Any:
    tk = mock.MagicMock()
    tk.StringVar = FauxVar
    tk.BooleanVar = FauxVar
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
        self.filedialog = mock.MagicMock()
        app = gui.Application(self.racine, faux_tk(), faux_ttk(), self.filedialog, self.messagebox, profil,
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


RAFALE = os.path.join(RACINE, "tests", "fixtures", "rafale.log")


class TestOngletRecherche(unittest.TestCase):
    """L'onglet Recherche piloté comme par un utilisateur, avec des doublures de widgets."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = mock.MagicMock()
        self.messagebox = mock.MagicMock()
        self.filedialog = mock.MagicMock()
        self.app = gui.Application(self.racine, faux_tk(), faux_ttk(), self.filedialog, self.messagebox, EXEMPLE,
                                   [RAFALE], threading.Event(), SignalRecu())
        self.app.reglages = Reglages(processus=1, dossier=self.tmp.name)
        self.addCleanup(self.app.attendre_fin_travail)
        self.onglet = self.app.recherche

    def tourner(self, jusqu_a: Any, limite: float = 20.0) -> None:
        fin = time.monotonic() + limite
        while not jusqu_a():
            self.app.tic()
            self.assertLess(time.monotonic(), fin, "délai dépassé")
            time.sleep(0.01)

    def chercher(self, regex: str = "erreur") -> None:
        self.onglet.var_regex.set(regex)
        self.onglet.rechercher()
        self.tourner(lambda: not self.app.occupe)
        self.app.tic()

    def test_recherche_remplit_le_tableau_et_les_pages(self) -> None:
        self.chercher()
        self.assertEqual(len(self.onglet.tableau.lignes), 26)
        premiere = self.onglet.tableau.lignes["0"]
        self.assertEqual(premiere[:2], ("2026-10-28 18:00:00", "rafale.log:1"))
        self.assertEqual(self.onglet.var_bilan.get(), "26 résultat(s) dans 1 fichier(s) — 26 entrée(s) lue(s)")
        self.assertEqual(self.onglet.var_pages.get(), "page 1 / 1 — résultats 1 à 26 sur 26")
        self.onglet.bouton_suivante.configure.assert_called_with(state="disabled")

    def test_pages_precedente_suivante(self) -> None:
        with mock.patch.object(gui_recherche, "TAILLE_PAGE", 10):
            self.chercher()
            self.assertEqual(len(self.onglet.tableau.lignes), 10)
            self.assertIn("page 1 / 3", self.onglet.var_pages.get())
            self.onglet.page_suivante()
            self.assertEqual(self.onglet.tableau.lignes["0"][1], "rafale.log:11")
            self.onglet.page_suivante()
            self.assertEqual(len(self.onglet.tableau.lignes), 6)
            self.assertIn("résultats 21 à 26 sur 26", self.onglet.var_pages.get())
            self.onglet.page_precedente()
            self.assertEqual(self.onglet.tableau.lignes["0"][1], "rafale.log:11")

    def test_aller_a_la_date(self) -> None:
        self.chercher()
        self.onglet.var_date.set("2026-10-28 18:00:01")
        self.onglet.aller_a_date()
        self.assertEqual(self.onglet.tableau.lignes["0"][1], "rafale.log:4")   # les 3 premières lignes sont à 18:00:00
        self.onglet.var_date.set("hier")
        self.onglet.aller_a_date()
        self.messagebox.showinfo.assert_called_once()
        self.assertEqual(self.onglet.tableau.lignes["0"][1], "rafale.log:4")   # inchangé

    def test_clic_sur_un_resultat_montre_l_entree_complete(self) -> None:
        self.chercher()
        self.onglet.tableau.choix = ("2",)
        self.onglet.selection()
        self.tourner(lambda: any("erreur 3" in ligne for ligne in self.onglet.detail.lignes))
        self.assertIn("rafale.log:3", self.onglet.detail.lignes[-1])

    def test_formulaire_incomplet(self) -> None:
        self.app.var_profil.set("")
        self.onglet.rechercher()
        self.messagebox.showinfo.assert_called_once()
        self.assertIn("Profil", self.messagebox.showinfo.call_args[0][1])
        self.assertFalse(self.app.occupe)

    def test_limite_invalide(self) -> None:
        self.onglet.var_limite.set("beaucoup")
        self.onglet.rechercher()
        self.assertIn("Limite", self.messagebox.showinfo.call_args[0][1])

    def test_compter(self) -> None:
        self.onglet.var_regex.set("erreur")
        self.onglet.compter()
        self.tourner(lambda: not self.app.occupe)
        self.app.tic()   # traite le message de fin
        self.assertEqual(self.onglet.var_bilan.get(), "26 résultat(s) dans 1 fichier(s) — 26 entrée(s) lue(s)")
        self.assertEqual(self.onglet.tableau.lignes, {})

    def test_recherche_en_erreur(self) -> None:
        self.app.var_profil.set(INVALIDE)
        self.onglet.rechercher()
        self.tourner(lambda: not self.app.occupe)
        self.app.tic()
        self.messagebox.showerror.assert_called_once()
        self.assertEqual(self.onglet.tableau.lignes, {})
        self.assertIsNone(self.onglet.resultat)

    def test_export_csv(self) -> None:
        sortie = os.path.join(self.tmp.name, "r.csv")
        self.filedialog.asksaveasfilename.return_value = sortie
        self.chercher()
        self.onglet.exporter()
        self.tourner(lambda: not self.app.occupe)
        self.app.tic()
        with open(sortie, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 27)
        self.assertIn("26 ligne(s) écrite(s)", self.messagebox.showinfo.call_args[0][1])

    def test_export_sans_resultat_ou_annule(self) -> None:
        self.onglet.exporter()
        self.assertIn("Aucun résultat", self.messagebox.showinfo.call_args[0][1])
        self.chercher()
        self.filedialog.asksaveasfilename.return_value = ""   # boîte fermée sans choisir de fichier
        self.messagebox.showinfo.reset_mock()
        self.onglet.exporter()
        self.messagebox.showinfo.assert_not_called()
        self.assertFalse(self.app.occupe)

    def test_nouvelle_recherche_et_fermeture_suppriment_le_cahier(self) -> None:
        self.chercher()
        premier = self.onglet.resultat.cahier.chemin
        self.assertTrue(os.path.exists(premier))
        self.chercher("erreur 1")
        self.assertFalse(os.path.exists(premier))   # l'ancien cahier a été supprimé
        self.app.attendre_fin_travail()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_fermeture_pendant_la_recherche_ne_laisse_rien(self) -> None:
        self.onglet.var_regex.set("erreur")
        self.onglet.rechercher()
        self.app.demander_fermeture()
        self.tourner(lambda: self.racine.destroy.called)
        self.app.attendre_fin_travail()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_filtres_avances(self) -> None:
        self.onglet.basculer_avance()
        self.onglet.bouton_avance.configure.assert_called_with(text="Filtres avancés ▾")
        self.onglet.basculer_avance()
        self.onglet.bouton_avance.configure.assert_called_with(text="Filtres avancés ▸")


if __name__ == "__main__":
    unittest.main()

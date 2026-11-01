"""Interface graphique (tkinter) : fenêtre fine au-dessus de `controleur` et `taches`.

Aucune logique métier ici : la fenêtre affiche, lance un `Travail` (thread) et sonde ses messages avec
`after`. Le thread de travail ne touche jamais un objet Tk. Ce module peut être importé sans tkinter :
`lancer` l'importe au dernier moment et explique clairement ce qui manque (module absent, pas d'affichage).

L'annulation d'un travail et la fermeture de la fenêtre sont coopératives (`Travail.annuler`) ; un signal
(SIGTERM, SIGHUP, SIGINT) pose seulement un `Event` que le tic de la fenêtre voit, puis la fenêtre se ferme
comme si l'utilisateur l'avait fermée (`signaux.drapeau_sur_signal`).
"""
import sys
import threading
import time
from typing import Any, Callable, List, Optional, Sequence, Tuple

from analyseur_logs import __version__
from analyseur_logs.controleur import (Avertissement, BilanLu, Fin, LigneJournal, ResultatOuvert, ResultatRecherche,
                                       Travail, pour_tk, texte_progression)
from analyseur_logs.gui_recherche import OngletRecherche
from analyseur_logs.ordre import Reglages
from analyseur_logs.signaux import SignalRecu, drapeau_sur_signal
from analyseur_logs.taches import CODE_CONFIG_INVALIDE, CODE_OK, verifier_profil

INTERVALLE_TIC_MS = 150        # sondage des messages du thread (pas de mise à jour à chaque entrée lue)
DELAI_FERMETURE_S = 6.0        # attente maximale de l'arrêt d'un travail avant de fermer la fenêtre
LIGNES_JOURNAL_MAX = 2000
LARGEUR, HAUTEUR = 1000, 680


class ErreurInterface(Exception):
    """tkinter ou l'affichage manque : le message dit quoi faire (la ligne de commande reste utilisable)."""


def importer_tkinter() -> Tuple[Any, Any, Any, Any]:
    """(tkinter, ttk, filedialog, messagebox) ; `ErreurInterface` si le module manque."""
    try:
        import tkinter
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        raise ErreurInterface("interface graphique indisponible : le module tkinter manque sur ce Python "
                              "(paquet système python3-tk) ; la ligne de commande reste utilisable")
    return tkinter, ttk, filedialog, messagebox


def lancer(profil: Optional[str] = None, fichiers: Sequence[str] = ()) -> int:
    """Ouvre la fenêtre et rend le code de sortie (0, 2 si tkinter ou l'affichage manque, 128 + n sur signal)."""
    try:
        tk, ttk, filedialog, messagebox = importer_tkinter()
        try:
            racine = tk.Tk()
        except tk.TclError as erreur:
            raise ErreurInterface("aucun affichage graphique (%s) : sous MobaXterm, activez le X11-forwarding et "
                                  "vérifiez que DISPLAY n'est pas vide ; la ligne de commande reste utilisable" % erreur)
    except ErreurInterface as erreur:
        print(erreur, file=sys.stderr)
        return CODE_CONFIG_INVALIDE
    evenement = threading.Event()
    with drapeau_sur_signal(evenement) as recu:
        application = Application(racine, tk, ttk, filedialog, messagebox, profil or "", list(fichiers),
                                  evenement, recu)
        try:
            racine.mainloop()
        finally:
            application.attendre_fin_travail()
    return 128 + recu.numero if recu.numero is not None else CODE_OK


class Application:
    """La fenêtre. Les modules tkinter sont injectés (`tk`, `ttk`…), ce qui permet de la tester avec des doublures."""

    def __init__(self, racine: Any, tk: Any, ttk: Any, filedialog: Any, messagebox: Any, profil: str,
                 fichiers: List[str], signal_pose: threading.Event, signal_recu: SignalRecu) -> None:
        self.racine, self.tk, self.ttk = racine, tk, ttk
        self.filedialog, self.messagebox = filedialog, messagebox
        self._signal_pose, self._signal_recu = signal_pose, signal_recu
        self.travail = None  # type: Optional[Travail]
        self._a_la_fin = None  # type: Optional[Callable[[Fin], None]]
        self._fermeture_demandee = None  # type: Optional[float]
        self._barre_indeterminee = False
        self._detruite = False
        self.reglages = Reglages()   # processus, mémoire et dossier temporaire : valeurs par défaut de la CLI
        racine.title("analyseur-logs %s" % __version__)
        racine.geometry("%dx%d" % (LARGEUR, HAUTEUR))
        racine.minsize(760, 520)
        self._style()
        self.var_profil = tk.StringVar(value=profil)
        self.var_depuis = tk.StringVar(value="")
        self.var_jusqua = tk.StringVar(value="")
        self.var_verification = tk.StringVar(value="")
        self.var_statut = tk.StringVar(value="Prêt.")
        self.var_nombre_fichiers = tk.StringVar(value="")
        self._construire()
        for chemin in fichiers:
            self.liste_fichiers.insert("end", pour_tk(chemin))
        self._maj_nombre_fichiers()
        racine.protocol("WM_DELETE_WINDOW", self.demander_fermeture)
        racine.after(INTERVALLE_TIC_MS, self.tic)

    # ---------------------------------------------------------------- construction

    def _style(self) -> None:
        try:
            style = self.ttk.Style(self.racine)
            style.theme_use("clam")   # plus plat que le thème par défaut de Tk sous Linux
            style.configure("Principal.TButton", background="#3d5a73", foreground="#ffffff", padding=(12, 3))
            style.map("Principal.TButton", background=[("active", "#4d7090"), ("disabled", "#9aa7b3")],
                      foreground=[("disabled", "#e8e8e8")])
        except self.tk.TclError:
            pass   # thème absent : l'aspect par défaut reste utilisable

    def _construire(self) -> None:
        ttk, tk = self.ttk, self.tk
        cadre = ttk.Frame(self.racine, padding=10)
        cadre.pack(fill="both", expand=True)

        groupe = ttk.LabelFrame(cadre, text="Jeu de fichiers", padding=8)
        groupe.pack(fill="x")
        groupe.columnconfigure(1, weight=1)

        ttk.Label(groupe, text="Profil").grid(row=0, column=0, sticky="w")
        ttk.Entry(groupe, textvariable=self.var_profil).grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(groupe, text="Parcourir…", command=self.choisir_profil).grid(row=0, column=2, padx=2)
        self.bouton_verifier = ttk.Button(groupe, text="Vérifier", command=self.verifier)
        self.bouton_verifier.grid(row=0, column=3, padx=2)
        self.etiquette_verification = ttk.Label(groupe, textvariable=self.var_verification)
        self.etiquette_verification.grid(row=1, column=1, columnspan=3, sticky="w", padx=6)

        ttk.Label(groupe, text="Fichiers").grid(row=2, column=0, sticky="nw", pady=(6, 0))
        liste = ttk.Frame(groupe)
        liste.grid(row=2, column=1, sticky="nsew", padx=6, pady=(6, 0))
        liste.columnconfigure(0, weight=1)
        self.liste_fichiers = tk.Listbox(liste, height=5, selectmode="extended", exportselection=False)
        self.liste_fichiers.grid(row=0, column=0, sticky="nsew")
        defilement = ttk.Scrollbar(liste, orient="vertical", command=self.liste_fichiers.yview)
        defilement.grid(row=0, column=1, sticky="ns")
        self.liste_fichiers.configure(yscrollcommand=defilement.set)
        boutons = ttk.Frame(groupe)
        boutons.grid(row=2, column=2, columnspan=2, sticky="n", pady=(6, 0))
        ttk.Button(boutons, text="Ajouter des fichiers…", command=self.ajouter_fichiers).pack(fill="x", pady=1)
        ttk.Button(boutons, text="Ajouter un dossier…", command=self.ajouter_dossier).pack(fill="x", pady=1)
        ttk.Button(boutons, text="Retirer", command=self.retirer_fichiers).pack(fill="x", pady=1)
        ttk.Label(groupe, textvariable=self.var_nombre_fichiers).grid(row=3, column=1, sticky="w", padx=6)

        periode = ttk.Frame(groupe)
        periode.grid(row=4, column=1, columnspan=3, sticky="w", padx=6, pady=(6, 0))
        ttk.Label(periode, text="Du").pack(side="left")
        ttk.Entry(periode, textvariable=self.var_depuis, width=20).pack(side="left", padx=4)
        ttk.Label(periode, text="au").pack(side="left")
        ttk.Entry(periode, textvariable=self.var_jusqua, width=20).pack(side="left", padx=4)
        ttk.Label(periode, text="(AAAA-MM-JJ[ HH:MM[:SS]], heure du log ; vide = tout)").pack(side="left", padx=6)

        self.onglets = ttk.Notebook(cadre)
        self.onglets.pack(fill="both", expand=True, pady=(10, 0))
        self.onglet_recherche = ttk.Frame(self.onglets, padding=8)
        self.onglets.add(self.onglet_recherche, text="Recherche")
        self.recherche = OngletRecherche(self, self.onglet_recherche)
        onglet_journal = ttk.Frame(self.onglets, padding=4)
        self.onglets.add(onglet_journal, text="Journal")
        self.journal = tk.Text(onglet_journal, height=8, wrap="word", state="disabled")
        defilement_j = ttk.Scrollbar(onglet_journal, orient="vertical", command=self.journal.yview)
        self.journal.configure(yscrollcommand=defilement_j.set)
        defilement_j.pack(side="right", fill="y")
        self.journal.pack(side="left", fill="both", expand=True)

        barre = ttk.Frame(cadre)
        barre.pack(fill="x", pady=(8, 0))
        ttk.Label(barre, textvariable=self.var_statut).pack(side="left")
        self.bouton_annuler = ttk.Button(barre, text="Annuler", command=self.annuler, state="disabled")
        self.bouton_annuler.pack(side="right")
        self.barre_progression = ttk.Progressbar(barre, mode="determinate", maximum=100, length=220)
        self.barre_progression.pack(side="right", padx=8)

    # ---------------------------------------------------------------- formulaire

    def choisir_profil(self) -> None:
        chemin = self.filedialog.askopenfilename(
            title="Choisir un profil", filetypes=[("Profils JSON", "*.json"), ("Tous les fichiers", "*")])
        if chemin:
            self.var_profil.set(chemin)
            self.var_verification.set("")

    def ajouter_fichiers(self) -> None:
        for chemin in self.filedialog.askopenfilenames(
                title="Ajouter des fichiers de log", filetypes=[("Logs", "*.log*"), ("Tous les fichiers", "*")]) or ():
            self.liste_fichiers.insert("end", pour_tk(chemin))
        self._maj_nombre_fichiers()

    def ajouter_dossier(self) -> None:
        chemin = self.filedialog.askdirectory(title="Ajouter un dossier (tous ses *.log)")
        if chemin:
            self.liste_fichiers.insert("end", pour_tk(chemin))
        self._maj_nombre_fichiers()

    def retirer_fichiers(self) -> None:
        for rang in reversed(self.liste_fichiers.curselection()):
            self.liste_fichiers.delete(rang)
        self._maj_nombre_fichiers()

    def fichiers_choisis(self) -> List[str]:
        return list(self.liste_fichiers.get(0, "end"))

    def _maj_nombre_fichiers(self) -> None:
        n = len(self.fichiers_choisis())
        self.var_nombre_fichiers.set("%d fichier(s) ou dossier(s)" % n if n else "Aucun fichier choisi")

    # ---------------------------------------------------------------- travaux

    @property
    def occupe(self) -> bool:
        return self.travail is not None and not self.travail.fini.is_set()

    def verifier(self) -> None:
        chemin = self.var_profil.get().strip()
        if not chemin:
            self.messagebox.showinfo("analyseur-logs", "Choisissez d'abord un profil JSON.")
            return
        self.var_verification.set("Vérification…")
        self.demarrer(Travail(lambda ctx: verifier_profil(chemin), "vérification"), self._fin_verification)

    def demarrer(self, travail: Travail, a_la_fin: Callable[[Fin], None]) -> None:
        """Lance un travail ; un seul à la fois (les boutons qui en lancent sont ignorés pendant ce temps)."""
        if self.occupe:
            return
        self.travail, self._a_la_fin = travail, a_la_fin
        self.bouton_annuler.configure(state="normal")
        self.bouton_verifier.configure(state="disabled")
        self.var_statut.set("Préparation…")
        travail.start()

    def annuler(self) -> None:
        if self.occupe and self.travail is not None:
            self.travail.annuler()
            self.var_statut.set("Annulation en cours…")
            self.bouton_annuler.configure(state="disabled")

    def _fin_verification(self, fin: Fin) -> None:
        if fin.code == CODE_OK:
            r = fin.resultat
            suffixe = " — %d avertissement(s), voir le journal" % len(r.avertissements) if r.avertissements else ""
            self.var_verification.set(pour_tk("✓ profil valide (« %s », %d règle(s))%s" % (r.nom, r.regles, suffixe)))
            for ligne in r.lignes():
                self.ecrire_journal(ligne)
        else:
            self.var_verification.set("✗ profil refusé, voir le journal")
            self.montrer_erreur(fin)

    def montrer_erreur(self, fin: Fin) -> None:
        texte = "\n".join(fin.lignes) or "erreur (code %d)" % fin.code
        self.ecrire_journal(texte)
        self.messagebox.showerror("analyseur-logs", pour_tk(texte))

    # ---------------------------------------------------------------- tic, fermeture

    def tic(self) -> None:
        """Appelé toutes les 150 ms par Tk : messages du thread, progression, signaux, fermeture demandée."""
        if self._signal_pose.is_set() and self._fermeture_demandee is None:
            self.ecrire_journal("signal reçu (%s) : fermeture" % self._signal_recu.nom)
            self.demander_fermeture()
        if self._detruite:
            return
        travail = self.travail
        if travail is not None:
            for message in travail.messages():
                self._traiter(message)
        self.recherche.tic()
        if travail is not None:
            if not travail.fini.is_set():
                self.var_statut.set(pour_tk(texte_progression(travail.progression(), time.monotonic() - travail.debut)))
                self._barre(travail.progression())
        if self._fermeture_demandee is not None and (
                not self.occupe or time.monotonic() - self._fermeture_demandee > DELAI_FERMETURE_S):
            self._detruire()
            return
        if self._detruite:
            return
        self.racine.after(INTERVALLE_TIC_MS, self.tic)

    def _traiter(self, message: Any) -> None:
        if isinstance(message, Avertissement):
            self.ecrire_journal("attention : " + message.texte)
        elif isinstance(message, LigneJournal):
            self.ecrire_journal("%s %s" % (message.niveau, message.texte))
        elif isinstance(message, BilanLu):
            pass
        elif isinstance(message, ResultatOuvert):
            self.recherche.resultat_ouvert(message)
        elif isinstance(message, Fin):
            self.bouton_annuler.configure(state="disabled")
            self.bouton_verifier.configure(state="normal")
            self._barre(None)
            self.var_statut.set("Prêt." if message.code == CODE_OK else "Terminé avec une erreur.")
            if self._fermeture_demandee is None and self._a_la_fin is not None:
                self._a_la_fin(message)

    def _barre(self, p: Any) -> None:
        """Barre déterminée quand le volume total est connu, sinon animée sans valeur."""
        barre = self.barre_progression
        if p is not None and p.phase == "lecture" and p.octets_total > 0:
            if self._barre_indeterminee:
                barre.stop()
                barre.configure(mode="determinate")
                self._barre_indeterminee = False
            barre["value"] = min(100.0, p.octets_lus * 100.0 / p.octets_total)
        elif p is None:
            if self._barre_indeterminee:
                barre.stop()
                barre.configure(mode="determinate")
                self._barre_indeterminee = False
            barre["value"] = 0
        elif not self._barre_indeterminee:
            barre.configure(mode="indeterminate")
            barre.start(60)
            self._barre_indeterminee = True

    def demander_fermeture(self) -> None:
        """Croix de la fenêtre : annule le travail en cours puis ferme dès qu'il a fini (ou après un délai)."""
        if self._fermeture_demandee is not None:
            return
        self._fermeture_demandee = time.monotonic()
        if self.occupe:
            self.var_statut.set("Arrêt en cours…")
            if self.travail is not None:
                self.travail.annuler()
        else:
            self._detruire()   # rien ne tourne : pas besoin d'attendre le prochain tic

    def _detruire(self) -> None:
        if not self._detruite:   # un second `destroy` sur une fenêtre détruite lève une erreur Tcl
            self._detruite = True
            self.racine.destroy()

    def attendre_fin_travail(self) -> None:
        """Après la fermeture : le thread (non démon) termine son nettoyage ; on l'attend un peu, puis on
        supprime les cahiers de résultats (celui affiché, et ceux que la fenêtre n'a pas eu le temps de voir)."""
        if self.travail is not None and self.travail.is_alive():
            self.travail.annuler()
            self.travail.join(DELAI_FERMETURE_S * 2)
        self.recherche.fermer_resultat()
        if self.travail is not None:
            for message in self.travail.messages():
                objet = message.resultat if isinstance(message, (Fin, ResultatOuvert)) else None
                if isinstance(objet, ResultatRecherche):
                    objet.fermer()

    # ---------------------------------------------------------------- journal

    def ecrire_journal(self, texte: str) -> None:
        journal = self.journal
        journal.configure(state="normal")
        journal.insert("end", pour_tk(texte) + "\n")
        lignes = int(float(journal.index("end-1c").split(".")[0]))
        if lignes > LIGNES_JOURNAL_MAX:
            journal.delete("1.0", "%d.0" % (lignes - LIGNES_JOURNAL_MAX))
        journal.see("end")
        journal.configure(state="disabled")

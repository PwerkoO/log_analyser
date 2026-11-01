"""Onglet « Recherche » de la fenêtre : formulaire, tableau paginé, détail d'une entrée, export CSV.

Comme `gui.py`, ce module n'importe pas tkinter (les modules sont injectés par `Application`) et ne contient
aucune logique métier : il lit le formulaire (`controleur.parametres_recherche`), lance des `Travail` et affiche
des pages du cahier de résultats (`ResultatRecherche.page`). Le thread de travail ne touche jamais un objet Tk.
"""
from typing import Any, List, Optional

from analyseur_logs.config import ErreurConfig
from analyseur_logs.controleur import (CODE_OK, TAILLE_PAGE, ErreurFormulaire, Fin, ResultatOuvert, ResultatRecherche,
                                       Travail, etat_pagination, parametres_recherche, pour_tk, tache_detail,
                                       tache_export_csv, tache_recherche)
from analyseur_logs.recherche import Trouvaille
from analyseur_logs.suites import ErreurTri
from analyseur_logs.taches import lire_date

LARGEURS = {"date": 150, "fichier:ligne": 170}
LARGEUR_CHAMP = 170
TEXTE_DETAIL_VIDE = "Cliquez sur un résultat pour voir l'entrée complète (pile d'appels comprise)."


class OngletRecherche:
    def __init__(self, app: Any, parent: Any) -> None:
        self.app = app
        tk, ttk = app.tk, app.ttk
        self.resultat = None  # type: Optional[ResultatRecherche]
        self.debut = 0
        self._page = []  # type: List[Trouvaille]
        self._publies_affiches = -1
        self._travail_detail = None  # type: Optional[Travail]
        self._avance_visible = False
        self.var_regex = tk.StringVar(value="")
        self.var_casse = tk.BooleanVar(value=False)
        self.var_dans = tk.StringVar(value="")
        self.var_regles = tk.StringVar(value="")
        self.var_match = tk.StringVar(value="")
        self.var_champs = tk.StringVar(value="")
        self.var_limite = tk.StringVar(value="")
        self.var_date = tk.StringVar(value="")
        self.var_entree_export = tk.BooleanVar(value=False)
        self.var_pages = tk.StringVar(value="")
        self.var_bilan = tk.StringVar(value="")
        self._construire(parent, ttk, tk)

    # ---------------------------------------------------------------- construction

    def _construire(self, parent: Any, ttk: Any, tk: Any) -> None:
        haut = ttk.Frame(parent)
        haut.pack(fill="x")
        haut.columnconfigure(1, weight=1)
        ttk.Label(haut, text="Expression").grid(row=0, column=0, sticky="w")
        entree = ttk.Entry(haut, textvariable=self.var_regex)
        entree.grid(row=0, column=1, sticky="ew", padx=6)
        entree.bind("<Return>", lambda _e: self.rechercher())
        ttk.Checkbutton(haut, text="sans casse", variable=self.var_casse).grid(row=0, column=2, padx=4)
        self.bouton_rechercher = ttk.Button(haut, text="Rechercher", style="Principal.TButton", command=self.rechercher)
        self.bouton_rechercher.grid(row=0, column=3, padx=2)
        self.bouton_compter = ttk.Button(haut, text="Compter", command=self.compter)
        self.bouton_compter.grid(row=0, column=4, padx=2)
        self.bouton_avance = ttk.Button(haut, text="Filtres avancés ▸", command=self.basculer_avance)
        self.bouton_avance.grid(row=1, column=1, sticky="w", padx=6, pady=(4, 0))
        ttk.Button(haut, text="Exporter CSV…", command=self.exporter).grid(row=1, column=3, columnspan=2, sticky="e",
                                                                              pady=(4, 0))
        ttk.Checkbutton(haut, text="avec l'entrée complète", variable=self.var_entree_export).grid(
            row=1, column=2, sticky="e", pady=(4, 0))

        self.cadre_avance = ttk.Frame(parent, padding=(0, 6, 0, 0))   # affiché par « Filtres avancés »
        avances = (("Champ", self.var_dans, "limite l'expression à ce champ du profil (exemple : message)"),
                   ("Règles", self.var_regles, "noms de règles du profil, séparés par des virgules"),
                   ("Condition JSON", self.var_match, "même syntaxe que « match » dans le profil"),
                   ("Colonnes", self.var_champs, "champs à afficher, séparés par des virgules"),
                   ("Limite", self.var_limite, "nombre maximal de résultats (les plus anciens)"))
        self.cadre_avance.columnconfigure(1, weight=1)
        for rang, (libelle, variable, aide) in enumerate(avances):
            ttk.Label(self.cadre_avance, text=libelle).grid(row=rang, column=0, sticky="w")
            ttk.Entry(self.cadre_avance, textvariable=variable).grid(row=rang, column=1, sticky="ew", padx=6, pady=1)
            ttk.Label(self.cadre_avance, text=aide, foreground="#5b6168").grid(row=rang, column=2, sticky="w")

        ttk.Label(parent, textvariable=self.var_bilan).pack(anchor="w", pady=(6, 0))
        panneau = ttk.PanedWindow(parent, orient="vertical")
        panneau.pack(fill="both", expand=True, pady=(2, 0))
        cadre_tableau = ttk.Frame(panneau)
        self.tableau = ttk.Treeview(cadre_tableau, columns=("date", "fichier:ligne"), show="headings",
                                    selectmode="browse", height=10)
        defilement = ttk.Scrollbar(cadre_tableau, orient="vertical", command=self.tableau.yview)
        self.tableau.configure(yscrollcommand=defilement.set)
        defilement.pack(side="right", fill="y")
        self.tableau.pack(side="left", fill="both", expand=True)
        self.tableau.tag_configure("alterne", background="#eeede9")
        self.tableau.bind("<<TreeviewSelect>>", lambda _e: self.selection())
        panneau.add(cadre_tableau, weight=3)
        cadre_detail = ttk.Frame(panneau)
        self.detail = tk.Text(cadre_detail, height=7, wrap="none", state="disabled")
        defilement_d = ttk.Scrollbar(cadre_detail, orient="vertical", command=self.detail.yview)
        self.detail.configure(yscrollcommand=defilement_d.set)
        defilement_d.pack(side="right", fill="y")
        self.detail.pack(side="left", fill="both", expand=True)
        panneau.add(cadre_detail, weight=1)
        self._ecrire_detail(TEXTE_DETAIL_VIDE)

        pages = ttk.Frame(parent)
        pages.pack(fill="x", pady=(4, 0))
        self.bouton_precedente = ttk.Button(pages, text="◀ Précédente", command=self.page_precedente, state="disabled")
        self.bouton_precedente.pack(side="left")
        ttk.Label(pages, textvariable=self.var_pages).pack(side="left", padx=10)
        self.bouton_suivante = ttk.Button(pages, text="Suivante ▶", command=self.page_suivante, state="disabled")
        self.bouton_suivante.pack(side="left")
        ttk.Button(pages, text="Aller", command=self.aller_a_date).pack(side="right")
        ttk.Entry(pages, textvariable=self.var_date, width=20).pack(side="right", padx=4)
        ttk.Label(pages, text="Aller à la date").pack(side="right")

    def basculer_avance(self) -> None:
        self._avance_visible = not self._avance_visible
        if self._avance_visible:
            self.cadre_avance.pack(fill="x", after=self.bouton_rechercher.master)
        else:
            self.cadre_avance.pack_forget()
        self.bouton_avance.configure(text="Filtres avancés ▾" if self._avance_visible else "Filtres avancés ▸")

    # ---------------------------------------------------------------- lancement

    def rechercher(self) -> None:
        self._lancer(False)

    def compter(self) -> None:
        self._lancer(True)

    def _lancer(self, compter: bool) -> None:
        app = self.app
        if app.occupe:
            return
        try:
            p = parametres_recherche(
                app.var_profil.get(), app.fichiers_choisis(), app.var_depuis.get(), app.var_jusqua.get(),
                self.var_regex.get(), bool(self.var_casse.get()), self.var_dans.get(), self.var_regles.get(),
                self.var_match.get(), self.var_champs.get(), self.var_limite.get(), compter, app.reglages)
        except ErreurFormulaire as erreur:
            app.messagebox.showinfo("analyseur-logs", str(erreur))
            return
        self.fermer_resultat()
        self._vider()
        self.var_bilan.set("")
        app.demarrer(Travail(lambda ctx: tache_recherche(p, ctx), "recherche"), self._fin_recherche)

    def resultat_ouvert(self, message: ResultatOuvert) -> None:
        """Le cahier existe : colonnes et première page, pendant que le rangement continue."""
        self.resultat = message.resultat
        self.debut = 0
        self._configurer_colonnes(message.resultat)
        self._afficher_page()

    def _fin_recherche(self, fin: Fin) -> None:
        if fin.code != CODE_OK:
            self.fermer_resultat()
            self._vider()
            self.app.montrer_erreur(fin)
            return
        resultat = fin.resultat
        if self.resultat is None:   # recherche annulée avant le cahier, ou simple comptage
            self.resultat = resultat
        texte = resultat.bilan_texte() + (" — recherche annulée, résultats partiels" if resultat.annule else "")
        self.var_bilan.set(pour_tk(texte))
        for ligne in (texte,):
            self.app.ecrire_journal(ligne)
        self._afficher_page()

    # ---------------------------------------------------------------- tableau et pages

    def _configurer_colonnes(self, resultat: ResultatRecherche) -> None:
        colonnes = resultat.colonnes()
        self.tableau.configure(columns=colonnes)
        for nom in colonnes:
            self.tableau.heading(nom, text=nom)
            self.tableau.column(nom, width=LARGEURS.get(nom, LARGEUR_CHAMP), anchor="w", stretch=nom == colonnes[-1])

    def _vider(self) -> None:
        self.tableau.delete(*self.tableau.get_children())
        self._page = []
        self._publies_affiches = -1
        self.debut = 0
        self.var_pages.set("")
        self.bouton_precedente.configure(state="disabled")
        self.bouton_suivante.configure(state="disabled")
        self._ecrire_detail(TEXTE_DETAIL_VIDE)

    def _afficher_page(self) -> None:
        resultat = self.resultat
        if resultat is None or resultat.cahier is None:
            self.var_pages.set("")
            return
        publies = resultat.publies()
        if self.debut >= publies > 0:
            self.debut = (publies - 1) // TAILLE_PAGE * TAILLE_PAGE
        try:
            self._page = resultat.page(self.debut, TAILLE_PAGE)
        except ErreurTri as erreur:
            self.var_pages.set(pour_tk(str(erreur)))
            return
        self.tableau.delete(*self.tableau.get_children())
        for rang, t in enumerate(self._page):
            self.tableau.insert("", "end", iid=str(rang), values=resultat.cellules(t),
                                tags=("alterne",) if rang % 2 else ())
        self._publies_affiches = publies
        self._maj_pages(publies, resultat.termine)

    def _maj_pages(self, publies: int, termine: bool) -> None:
        etat = etat_pagination(self.debut, TAILLE_PAGE, publies, termine)
        if publies:
            texte = "page %d / %d%s — résultats %s à %s sur %s%s" % (
                etat.page, etat.pages, "+" if not termine else "", _espaces(etat.premier),
                _espaces(self.debut + len(self._page)), _espaces(publies), "+" if not termine else "")
        else:
            texte = "aucun résultat" if termine else "recherche en cours…"
        self.var_pages.set(texte)
        self.bouton_precedente.configure(state="normal" if etat.precedente else "disabled")
        self.bouton_suivante.configure(state="normal" if etat.suivante and len(self._page) == TAILLE_PAGE else "disabled")

    def page_precedente(self) -> None:
        self.debut = max(0, self.debut - TAILLE_PAGE)
        self._afficher_page()

    def page_suivante(self) -> None:
        self.debut += TAILLE_PAGE
        self._afficher_page()

    def aller_a_date(self) -> None:
        resultat = self.resultat
        if resultat is None or resultat.cahier is None:
            return
        try:
            t = lire_date(self.var_date.get().strip(), "Aller à la date")
        except ErreurConfig as erreur:
            self.app.messagebox.showinfo("analyseur-logs", "\n".join(erreur.lignes()))
            return
        try:
            self.debut = resultat.aller_a_date(t)
        except ErreurTri as erreur:
            self.var_pages.set(pour_tk(str(erreur)))
            return
        self._afficher_page()

    # ---------------------------------------------------------------- détail

    def selection(self) -> None:
        resultat = self.resultat
        choix = self.tableau.selection()
        if resultat is None or not choix:
            return
        try:
            t = self._page[int(choix[0])]
        except (ValueError, IndexError):
            return
        self._annuler_detail()
        self._ecrire_detail("Lecture de l'entrée…")
        self._travail_detail = Travail(lambda ctx: tache_detail(resultat, t, ctx), "détail")
        self._travail_detail.start()

    def _annuler_detail(self) -> None:
        if self._travail_detail is not None:
            self._travail_detail.annuler()
            self._travail_detail = None

    def _ecrire_detail(self, texte: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", pour_tk(texte))
        self.detail.configure(state="disabled")

    # ---------------------------------------------------------------- export

    def exporter(self) -> None:
        app, resultat = self.app, self.resultat
        if resultat is None or resultat.cahier is None or resultat.total == 0:
            app.messagebox.showinfo("analyseur-logs", "Aucun résultat à exporter : lancez d'abord une recherche.")
            return
        if app.occupe:
            app.messagebox.showinfo("analyseur-logs", "Attendez la fin de la recherche en cours.")
            return
        chemin = app.filedialog.asksaveasfilename(
            title="Exporter les résultats", defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Tous les fichiers", "*")])
        if not chemin:
            return
        avec_entree = bool(self.var_entree_export.get())
        app.demarrer(Travail(lambda ctx: tache_export_csv(resultat, chemin, avec_entree, ctx), "export"), self._fin_export)

    def _fin_export(self, fin: Fin) -> None:
        if fin.code != CODE_OK:
            self.app.montrer_erreur(fin)
            return
        export = fin.resultat
        if export.annule:
            texte = "Export annulé : %s n'a pas été modifié." % export.chemin
        else:
            texte = "%s ligne(s) écrite(s) dans %s" % (_espaces(export.lignes), export.chemin)
        self.app.ecrire_journal(texte)
        self.app.messagebox.showinfo("analyseur-logs", pour_tk(texte))

    # ---------------------------------------------------------------- tic, fin de vie

    def tic(self) -> None:
        """Appelé par la fenêtre à chaque tic : pages qui se remplissent, détail relu en arrière-plan."""
        resultat = self.resultat
        if resultat is not None and resultat.cahier is not None and not resultat.termine:
            publies = resultat.publies()
            if publies != self._publies_affiches:
                if len(self._page) < TAILLE_PAGE:   # la page courante n'est pas pleine : elle peut grossir
                    self._afficher_page()
                else:
                    self._publies_affiches = publies
                    self._maj_pages(publies, False)
        travail = self._travail_detail
        if travail is not None and travail.fini.is_set():
            self._travail_detail = None
            for message in travail.messages():
                if isinstance(message, Fin):
                    if message.code == CODE_OK:
                        if message.resultat:
                            self._ecrire_detail(message.resultat)
                    else:
                        self._ecrire_detail("\n".join(message.lignes))

    def fermer_resultat(self) -> None:
        """Supprime le cahier de la recherche en cours d'affichage (remplacée ou fenêtre fermée)."""
        self._annuler_detail()
        if self.resultat is not None:
            message = self.resultat.fermer()
            if message:
                self.app.ecrire_journal("attention : " + message)
            self.resultat = None


def _espaces(n: int) -> str:
    """12345 -> « 12 345 »."""
    return "{:,}".format(n).replace(",", " ")

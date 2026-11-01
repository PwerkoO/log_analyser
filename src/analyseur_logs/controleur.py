"""Contrôleur de l'interface graphique : travail en arrière-plan, annulation, progression, résultats paginés.

Aucun import de `tkinter` : tout ce module se teste sans écran. La fenêtre (`gui`) ne fait que :
lancer un `Travail`, appeler `messages()` à intervalle régulier (`after`), lire `progression()` et
`Resultat.page(...)`, et afficher.

- `Travail` est un `threading.Thread` **non démon** : si la fenêtre se ferme pendant l'analyse, le
  nettoyage (`with Analyse`, dossiers temporaires) se termine quand même. Il se termine toujours par
  un message `Fin` (succès, erreur traduite par `taches.classer_erreur`, ou erreur interne).
- L'annulation passe par un `threading.Event` (`annuler()`), consulté par l'analyse (`arret`).
- La progression ne passe pas par la file : un emplacement « dernière valeur » protégé par un verrou,
  que la fenêtre lit à chaque tic (elle ne reçoit jamais un millier de mises à jour par seconde).
- Le thread de travail ne touche jamais un objet Tk.
"""
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from analyseur_logs.config import ErreurConfig, Profil, lire_texte_profil
from analyseur_logs.ordre import Analyse, Bilan, Progression, Reglages, elargir_dossiers
from analyseur_logs.pagination import Cahier
from analyseur_logs.recherche import Recherche, Trouvaille
from analyseur_logs.relecture import RelectureAnnulee, Relecteur
from analyseur_logs.report import (date_a_millisecondes, ecrire_csv, formater_date, formater_valeur,
                                   lignes_bilan, lignes_entree_complete, noms_fichiers_courts)
from analyseur_logs.suites import DossierSession
from analyseur_logs.taches import (CODE_INTERNE, CODE_OK, NOMS_CLI, SOURCE_RECHERCHE, NomsOptions, classer_erreur,
                                   demande_recherche, ecrire_atomique, traduire_chemins, traduire_options_cli)

TAILLE_PAGE = 200            # lignes du tableau de résultats
LOT_EXPORT = 1000            # enregistrements lus du cahier à la fois pendant un export
NOMS_FORMULAIRE = NomsOptions("Expression régulière", "Sans casse", "Champ", "Condition JSON", "Règles", "Colonnes",
                              lambda cle: cle, "Du", "Au")


# ---------------------------------------------------------------- messages du thread vers la fenêtre

@dataclass(frozen=True)
class Avertissement:
    texte: str


@dataclass(frozen=True)
class BilanLu:
    """La lecture des fichiers est finie (avant l'affichage des résultats)."""
    bilan: Bilan


@dataclass(frozen=True)
class ResultatOuvert:
    """Le cahier de résultats existe et se remplit : la fenêtre peut déjà montrer la première page."""
    resultat: "ResultatRecherche"


@dataclass(frozen=True)
class LigneJournal:
    niveau: str
    texte: str


@dataclass(frozen=True)
class Fin:
    """Dernier message d'un travail, toujours envoyé une fois."""
    code: int
    lignes: Tuple[str, ...] = ()       # message d'erreur à montrer ; vide si tout va bien
    resultat: Any = None
    erreur: Optional[BaseException] = None   # seulement pour une erreur interne (détail pour --debug / le journal)


Message = Union[Avertissement, BilanLu, ResultatOuvert, LigneJournal, Fin]


class Contexte:
    """Ce que reçoit la fonction exécutée par un `Travail`."""

    def __init__(self, travail: "Travail") -> None:
        self._travail = travail

    def arret(self) -> bool:
        return self._travail.annulation.is_set()

    def progression(self, p: Progression) -> None:
        self._travail._poser_progression(p)

    def avertir(self, texte: str) -> None:
        self._travail.file.put(Avertissement(texte))

    def publier(self, message: Message) -> None:
        self._travail.file.put(message)


class Travail(threading.Thread):
    """Exécute `fonction(contexte)` dans un thread ; `messages()` rend ce qu'il a publié depuis le dernier appel."""

    def __init__(self, fonction: Callable[[Contexte], Any], nom: str = "analyse") -> None:
        super().__init__(name=nom, daemon=False)
        self._fonction = fonction
        self.annulation = threading.Event()
        self.file = queue.Queue()  # type: queue.Queue[Message]
        self.fini = threading.Event()   # posé juste après l'envoi de `Fin`
        self.debut = time.monotonic()
        self._verrou = threading.Lock()
        self._progression = None  # type: Optional[Progression]

    def annuler(self) -> None:
        self.annulation.set()

    @property
    def annule(self) -> bool:
        return self.annulation.is_set()

    def _poser_progression(self, p: Progression) -> None:
        with self._verrou:
            self._progression = p

    def progression(self) -> Optional[Progression]:
        """Dernière progression connue (une copie : le thread de travail continue de la mettre à jour)."""
        with self._verrou:
            p = self._progression
            return None if p is None else Progression(**vars(p))

    def messages(self) -> List[Message]:
        """Les messages arrivés depuis le dernier appel, dans l'ordre (ne bloque jamais)."""
        recus = []  # type: List[Message]
        while True:
            try:
                recus.append(self.file.get_nowait())
            except queue.Empty:
                return recus

    def run(self) -> None:
        try:
            fin = Fin(CODE_OK, (), self._fonction(Contexte(self)))
        except BaseException as erreur:   # un thread ne doit rien laisser filer : la fenêtre attend `Fin`
            classement = classer_erreur(erreur)
            if classement is not None:
                fin = Fin(classement.code, classement.lignes)
            else:
                nature = "mémoire insuffisante : essayez une mémoire plus petite ou un seul processus" \
                    if isinstance(erreur, MemoryError) else \
                    "erreur interne inattendue (%s : %s)" % (type(erreur).__name__, erreur)
                fin = Fin(CODE_INTERNE, (nature,), None, erreur)
        self.file.put(fin)
        self.fini.set()


class GestionnaireMessages(logging.Handler):
    """Envoie les messages du journal (`--debug`) à la fenêtre, pour un onglet « Journal »."""

    def __init__(self, contexte: Contexte, niveau: int = logging.INFO) -> None:
        super().__init__(niveau)
        self._contexte = contexte

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._contexte.publier(LigneJournal(record.levelname, record.getMessage()))
        except Exception:   # noqa: BLE001 - un journal ne doit jamais faire échouer l'analyse
            self.handleError(record)


# ---------------------------------------------------------------- recherche

@dataclass(frozen=True)
class ParametresRecherche:
    """Tout ce que le formulaire fournit pour une recherche (valeurs brutes, comme sur la ligne de commande)."""
    profil: str
    fichiers: Sequence[str]
    include: Optional[Sequence[str]] = None
    recursif: bool = False
    depuis: Optional[str] = None
    jusqua: Optional[str] = None
    regex: Optional[str] = None
    ignorer_casse: bool = False
    dans: Optional[str] = None
    match_json: Optional[str] = None
    regles: Sequence[str] = ()
    champs: Sequence[str] = ()
    limite: Optional[int] = None
    compter: bool = False
    reglages: Reglages = Reglages()
    noms: NomsOptions = NOMS_CLI    # noms des champs dans les messages d'erreur (ceux du formulaire)


class ResultatRecherche:
    """Résultat d'une recherche : le cahier sur disque et de quoi décoder ses pages.

    Il est publié (`ResultatOuvert`) dès que le cahier existe, puis complété par `terminer` : `termine` dit
    si le rangement est fini. `fermer()` supprime le cahier : à appeler quand la recherche est remplacée ou
    la fenêtre fermée.
    """

    def __init__(self, fichiers: Tuple[str, ...], profil: Profil, bilan: Bilan, recherche: Optional[Recherche],
                 cahier: Optional[Cahier], session: Optional[DossierSession]) -> None:
        self.fichiers = fichiers
        self.noms = noms_fichiers_courts(fichiers)
        self.profil = profil
        self.avec_ms = date_a_millisecondes(profil)
        self.bilan = bilan
        self.champs = recherche.champs if recherche is not None else ()
        self.types = recherche.types if recherche is not None else ()
        self.total = 0                        # résultats retenus (rangés dans le cahier, ou comptés seulement)
        self.limite_atteinte = False
        self.annule = False
        self.termine = False
        self.cahier = cahier
        self._recherche = recherche
        self._session = session
        self._indexes = {}  # type: Dict[str, Tuple[List[int], List[int]]]   # index de relecture, gardés d'un clic à l'autre

    def terminer(self, total: int, limite_atteinte: bool, annule: bool) -> None:
        self.total, self.limite_atteinte, self.annule, self.termine = total, limite_atteinte, annule, True

    def publies(self) -> int:
        return self.cahier.publies() if self.cahier is not None else 0

    def page(self, debut: int, n: int) -> List[Trouvaille]:
        if self.cahier is None or self._recherche is None:
            return []
        decoder = self._recherche.decoder
        return [decoder(e) for e in self.cahier.page(debut, n)]

    def aller_a_date(self, t: int) -> int:
        return self.cahier.aller_a_date(t) if self.cahier is not None else 0

    def colonnes(self) -> Tuple[str, ...]:
        return ("date", "fichier:ligne") + tuple(self.champs)

    def cellules(self, t: Trouvaille) -> Tuple[str, ...]:
        """Une ligne du tableau, en texte sûr pour Tk."""
        return (formater_date(t.horodatage, self.avec_ms), pour_tk("%s:%d" % (self.noms[t.fichier], t.lineno))
                ) + tuple(pour_tk(formater_valeur(type_, v, self.avec_ms)) for type_, v in zip(self.types, t.valeurs))

    def entree_complete(self, t: Trouvaille, arret: Optional[Callable[[], bool]] = None) -> Tuple[List[str], bool]:
        """Lignes de l'entrée complète (relues dans le log) ; `RelectureAnnulee` si `arret()` devient vrai.
        À appeler dans un thread de travail : l'index d'un gros fichier peut prendre du temps."""
        return Relecteur(self.profil, arret, self._indexes).entree(self.fichiers[t.fichier], t.lineno)

    def bilan_texte(self) -> str:
        """Première phrase du bilan (barre d'état) : « N résultat(s) dans F fichier(s) — E entrée(s) lue(s) »."""
        return lignes_bilan(self.bilan, self.total, self.limite_atteinte)[0]

    def fermer(self) -> Optional[str]:
        """Supprime le cahier et son dossier ; rend un message si le dossier existe encore."""
        if self.cahier is not None:
            self.cahier.supprimer()
        return self._session.fermer() if self._session is not None else None


class ErreurFormulaire(Exception):
    """Une valeur du formulaire est inutilisable : `champ` (libellé) et `message`."""

    def __init__(self, champ: str, message: str) -> None:
        super().__init__("%s : %s" % (champ, message))
        self.champ = champ
        self.message = message


def _liste(texte: str) -> Tuple[str, ...]:
    return tuple(m.strip() for m in texte.split(",") if m.strip())


def parametres_recherche(profil: str, fichiers: Sequence[str], depuis: str = "", jusqua: str = "", regex: str = "",
                         ignorer_casse: bool = False, dans: str = "", regles: str = "", match_json: str = "",
                         champs: str = "", limite: str = "", compter: bool = False,
                         reglages: Reglages = Reglages()) -> ParametresRecherche:
    """Valeurs du formulaire (texte brut, vide = non donné) -> `ParametresRecherche` ; `ErreurFormulaire` sinon."""
    if not profil.strip():
        raise ErreurFormulaire("Profil", "choisissez un profil JSON")
    if not fichiers:
        raise ErreurFormulaire("Fichiers", "ajoutez au moins un fichier ou un dossier")
    maximum = None  # type: Optional[int]
    if limite.strip():
        try:
            maximum = int(limite.strip())
        except ValueError:
            maximum = 0
        if maximum < 1:
            raise ErreurFormulaire("Limite", "entier ≥ 1 attendu (reçu « %s »)" % limite.strip())
    return ParametresRecherche(
        profil.strip(), list(fichiers), None, False, depuis.strip() or None, jusqua.strip() or None,
        regex or None, ignorer_casse, dans.strip() or None, match_json.strip() or None, _liste(regles),
        _liste(champs), maximum, compter, reglages, NOMS_FORMULAIRE)


def tache_recherche(p: ParametresRecherche, ctx: Contexte) -> ResultatRecherche:
    """Recherche complète : lit les fichiers, range les résultats triés dans un cahier, ou les compte seulement.

    Le résultat est publié (`ResultatOuvert`) dès que le cahier existe : la première page est visible pendant
    que le rangement continue. Une annulation donne un résultat marqué `annule` (les résultats déjà rangés
    restent lisibles). `ErreurConfig` : les chemins sont traduits avec `p.noms`.
    """
    texte = lire_texte_profil(p.profil)
    try:
        demande = demande_recherche(p.regex, p.ignorer_casse, p.dans, p.match_json, p.regles, p.champs,
                                    p.depuis, p.jusqua, p.limite, p.compter)
    except ErreurConfig as erreur:
        raise traduire_options_cli(erreur, p.noms)
    fichiers = elargir_dossiers(p.fichiers, p.include, p.recursif)
    try:
        analyse = Analyse(fichiers, texte, p.profil, p.reglages, arret=ctx.arret, progression=ctx.progression,
                          avertir=ctx.avertir, recherche=demande)
    except ErreurConfig as erreur:
        raise traduire_chemins(erreur, p.noms, p.match_json is not None, p.regex is not None) \
            if erreur.source == SOURCE_RECHERCHE else erreur
    for avertissement in analyse.avertissements:
        ctx.avertir(avertissement)
    with analyse as a:
        bilan = a.lire()
        ctx.publier(BilanLu(bilan))
        recherche = a.recherche
        resultat = ResultatRecherche(a.fichiers, a.profil, bilan, recherche, None, None)
        if not bilan.complet:
            resultat.terminer(0, False, True)
            return resultat
        if p.compter:
            resultat.terminer(bilan.evenements if p.limite is None else min(bilan.evenements, p.limite),
                              p.limite is not None and bilan.evenements > p.limite, False)
            return resultat
        session = DossierSession(p.reglages.dossier)
        cahier = None  # type: Optional[Cahier]
        try:
            cahier = Cahier(session.nouveau("cahier"))
            for avertissement in session.avertissements:
                ctx.avertir(avertissement)
            resultat = ResultatRecherche(a.fichiers, a.profil, bilan, recherche, cahier, session)
            ctx.publier(ResultatOuvert(resultat))
            n, atteinte = 0, False
            for evenement in a.evenements():
                if p.limite is not None and n >= p.limite:
                    atteinte = True
                    break
                cahier.ecrire(evenement)
                n += 1
            cahier.terminer()
        except BaseException:
            if cahier is not None:
                cahier.supprimer()
            session.fermer()
            raise
        resultat.terminer(n, atteinte, not a.complet)
        return resultat


def tache_detail(resultat: ResultatRecherche, t: Trouvaille, ctx: Contexte) -> str:
    """Texte de l'entrée complète d'un résultat (en-tête, puis les lignes du log indentées), prêt pour Tk."""
    try:
        lignes, tronquee = resultat.entree_complete(t, ctx.arret)
    except RelectureAnnulee:
        return ""   # l'utilisateur a cliqué ailleurs : plus rien à montrer
    texte = "\n".join(lignes_entree_complete(t, resultat.champs, resultat.types, resultat.noms[t.fichier], lignes,
                                             tronquee, resultat.avec_ms, False, resultat.profil.max_entry_lines))
    return pour_tk(texte)


@dataclass(frozen=True)
class ResultatExport:
    chemin: str
    lignes: int
    annule: bool


class _ExportAnnule(Exception):
    pass


def tache_export_csv(resultat: ResultatRecherche, chemin: str, avec_entree: bool, ctx: Contexte) -> ResultatExport:
    """Écrit tous les résultats rangés en CSV (même format que `search --format csv`), de façon atomique : une
    annulation ou une erreur laisse le fichier précédent intact. `avec_entree` ajoute l'entrée complète."""
    def flux() -> Iterator[Trouvaille]:
        rang = 0
        while True:
            if ctx.arret():
                raise _ExportAnnule()
            lot = resultat.page(rang, LOT_EXPORT)
            if not lot:
                return
            yield from lot
            rang += len(lot)

    entree = None  # type: Optional[Callable[[Trouvaille], str]]
    if avec_entree:
        entree = lambda t: "\n".join(resultat.entree_complete(t, ctx.arret)[0])   # noqa: E731
    try:
        with ecrire_atomique(chemin) as f:
            n = ecrire_csv(flux(), f, resultat.noms, resultat.champs, resultat.types, resultat.avec_ms,  # type: ignore[arg-type]
                           entree=entree)
    except (_ExportAnnule, RelectureAnnulee):
        return ResultatExport(chemin, 0, True)
    return ResultatExport(chemin, n, False)


# ---------------------------------------------------------------- aides à l'affichage (pures)

def pour_tk(texte: str) -> str:
    """Texte sûr pour Tk : les caractères hors du plan de base (au-delà de U+FFFF, qui font planter Tcl 8.6 sous
    certains Python) et les caractères de contrôle (hors saut de ligne et tabulation) sont remplacés."""
    if texte.isascii() and texte.isprintable():
        return texte
    return "".join([c if (c in "\n\t" or c.isprintable()) and ord(c) <= 0xFFFF else
                    "�" if ord(c) > 0xFFFF else " " for c in texte])


def _taille(octets: int) -> str:
    for seuil, unite in ((1 << 30, "Go"), (1 << 20, "Mo"), (1 << 10, "Ko")):
        if octets >= seuil:
            return ("%.1f %s" % (octets / seuil, unite)).replace(".", ",")
    return "%d o" % octets


def _duree(secondes: float) -> str:
    s = int(round(secondes))
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min %02d" % (s // 60, s % 60)
    return "%d h %02d" % (s // 3600, s % 3600 // 60)


def texte_progression(p: Optional[Progression], ecoule: float) -> str:
    """Phrase de la barre d'état (phase, volume lu, pourcentage, temps restant estimé)."""
    if p is None:
        return "Préparation…"
    if p.phase == "lecture":
        morceaux = ["Lecture : %s" % _taille(p.octets_lus)]
        if p.octets_total > 0:
            morceaux[0] += " / %s (%d %%)" % (_taille(p.octets_total), min(100, p.octets_lus * 100 // p.octets_total))
        if p.fichiers_total > 1:
            morceaux.append("fichier %d/%d" % (min(p.fichiers_finis + 1, p.fichiers_total), p.fichiers_total))
        if p.octets_total > p.octets_lus > 0 and ecoule >= 2:
            morceaux.append("reste ≈ %s" % _duree(ecoule * (p.octets_total - p.octets_lus) / p.octets_lus))
        return " · ".join(morceaux)
    return "Tri et rangement des résultats : %d" % p.fusionnes if p.fusionnes else "Tri des résultats…"


@dataclass(frozen=True)
class EtatPagination:
    page: int            # numéro de la page courante, à partir de 1
    pages: int           # nombre de pages connues
    premier: int         # rang (à partir de 1) du premier résultat affiché, 0 s'il n'y en a pas
    dernier: int
    precedente: bool
    suivante: bool       # une page suivante existe déjà (ou peut encore venir tant que `termine` est faux)


def etat_pagination(debut: int, taille: int, publies: int, termine: bool) -> EtatPagination:
    """Boutons et libellés de la barre de pages pour la page qui commence au rang `debut` (0 = le premier)."""
    taille = max(taille, 1)
    debut = max(0, min(debut, max(publies - 1, 0) // taille * taille))
    pages = max((publies + taille - 1) // taille, 1)
    dernier = min(debut + taille, publies)
    return EtatPagination(debut // taille + 1, pages, debut + 1 if publies else 0, dernier, debut > 0,
                          dernier < publies or not termine)

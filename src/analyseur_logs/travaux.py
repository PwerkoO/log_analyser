"""Travaux en arrière-plan de l'interface : un travail à la fois, progression, annulation, résultat paginé.

Aucun réseau ni affichage : `api` lance un travail, puis la page interroge son état (`Travail.etat()`) à
intervalle régulier. Le serveur répond pendant que l'analyse tourne.

- `Travail` est un `threading.Thread` **non démon** : à l'arrêt du serveur, `Travaux.fermer` annule puis
  attend la fin, pour que le nettoyage (`with Analyse`, dossiers temporaires) se termine.
- L'annulation passe par un `threading.Event`, consulté par l'analyse (`arret`).
- La progression est une « dernière valeur » protégée par un verrou : la page la lit à chaque tic.
- Une erreur attendue devient un message français et un code (`classer_erreur`, partagé avec la CLI) ;
  une erreur inattendue est journalisée avec sa trace, et la page reçoit un message court.
"""
import contextlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from analyseur_logs.anomalies import Detecteur, filtre_anomalies, regles_anomalies
from analyseur_logs.config import ErreurConfig, Profil, charger_profil_texte, lire_profil, lire_texte_profil
from analyseur_logs.demandes import (NOMS_FORMULAIRE, SOURCE_FORMULAIRE, SOURCE_RECHERCHE, FormulaireAnomalies,
                                     FormulaireFichiers, FormulairePreanalyse, FormulaireRecherche, traduire_chemins)
from analyseur_logs.detection import Detection, decoder_detection, encoder_detection
from analyseur_logs.journal import journal as _journal
from analyseur_logs.ordre import Analyse, Bilan, Progression, Reglages, elargir_dossiers
from analyseur_logs.pagination import Cahier
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.recherche import Recherche, Trouvaille
from analyseur_logs.relecture import Relecteur
from analyseur_logs.suites import DossierSession, ErreurProcessus, ErreurTri
from analyseur_logs.preanalyse import DemandePreanalyse, SynthesePreanalyse, controles_voulus
from analyseur_logs.provenance import construire_provenance, date_generation
from analyseur_logs.report import cles_des_regles, date_a_millisecondes, noms_fichiers_courts
from analyseur_logs.verification import bornes_periode, verifier
from analyseur_logs.windows import GARDER_DETAILS, GARDER_EXTREMITES

journal = _journal()

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2
CODE_ARRET_STRICT = 3
CODE_LECTURE = 4
CODE_ECRITURE = 5
CODE_INTERROMPU = 130
CODE_INTERNE = 70
MAX_AVERTISSEMENTS = 100   # gardés par travail (la page n'en montre pas davantage)

EN_COURS = "en_cours"
TERMINE = "termine"
ANNULE = "annule"
ERREUR = "erreur"


# ------------------------------------------------------------------ erreurs

@dataclass(frozen=True)
class Classement:
    """Une erreur d'analyse traduite : code de sortie, lignes à montrer, lignes pour le journal."""
    code: int
    lignes: Tuple[str, ...]
    journal: Tuple[str, ...]


def classer_erreur(erreur: BaseException, conseils_cli: bool = False) -> Optional[Classement]:
    """Erreur attendue d'une analyse -> message français et code ; None si elle est inattendue (bug) ou si
    c'est un tube fermé (`| head`, que la CLI traite à part). `conseils_cli` : ajoute l'option de la ligne de
    commande qui aide (`--processes 1`, `--tmp-dir`) ; l'interface n'a pas ces options, ses messages restent neutres."""
    if isinstance(erreur, ErreurConfig):
        lignes = tuple(erreur.lignes())
        return Classement(CODE_CONFIG_INVALIDE, lignes, lignes)
    if isinstance(erreur, ArretStrict):
        texte = "arrêt (mode strict) : %s" % erreur
        return Classement(CODE_ARRET_STRICT, (texte,), (texte,))
    if isinstance(erreur, ErreurLecture):
        texte = "lecture impossible : %s" % erreur
        return Classement(CODE_LECTURE, (texte,), (texte,))
    if isinstance(erreur, ErreurProcessus):
        conseil = " (essayez --processes 1)" if conseils_cli else ""
        return Classement(CODE_ECRITURE, ("erreur de processus de lecture : %s%s" % (erreur, conseil),),
                          ("processus de lecture : %s" % erreur,))
    if isinstance(erreur, ErreurTri):
        conseil = (" (essayez --tmp-dir sur un disque avec plus de place)" if conseils_cli
                   else " (place insuffisante sur le disque des fichiers temporaires ?)")
        return Classement(CODE_ECRITURE, ("erreur de fichier temporaire : %s%s" % (erreur, conseil),),
                          ("fichier temporaire : %s" % erreur,))
    if isinstance(erreur, KeyboardInterrupt):
        return Classement(CODE_INTERROMPU, ("analyse annulée",), ("interrompu (Ctrl+C)",))
    if isinstance(erreur, BrokenPipeError):
        return None
    if isinstance(erreur, OSError):   # écriture impossible (dossier, droits, disque plein)
        return Classement(CODE_ECRITURE, ("erreur de fichier : %s" % erreur,), ("fichier : %s" % erreur,))
    return None


# ------------------------------------------------------------------ travail

class Contexte:
    """Ce que reçoit la fonction exécutée par un `Travail`."""

    def __init__(self, travail: "Travail") -> None:
        self._travail = travail

    def arret(self) -> bool:
        return self._travail.annulation.is_set()

    def progression(self, p: Progression) -> None:
        self._travail.poser_progression(p)

    def avertir(self, texte: str) -> None:
        self._travail.ajouter_avertissement(texte)


class Travail(threading.Thread):
    """Exécute `fonction(contexte)` dans un thread ; son résultat (s'il a une méthode `fermer`) est fermé par
    `Travaux` quand un autre travail le remplace."""

    def __init__(self, numero: int, nature: str, fonction: Callable[[Contexte], Any],
                 horloge: Callable[[], float] = time.monotonic) -> None:
        super().__init__(name="travail-%d-%s" % (numero, nature), daemon=False)
        self.numero = numero
        self.nature = nature
        self._fonction = fonction
        self._horloge = horloge
        self.annulation = threading.Event()
        self.fini = threading.Event()
        self._verrou = threading.Lock()
        self._progression = None  # type: Optional[Progression]
        self._avertissements = []  # type: List[str]
        self.debut = horloge()
        self.duree = None  # type: Optional[float]
        self.statut = EN_COURS
        self.code = None  # type: Optional[int]
        self.lignes = ()  # type: Tuple[str, ...]
        self.resultat = None  # type: Any

    def annuler(self) -> None:
        self.annulation.set()

    def poser_progression(self, p: Progression) -> None:
        with self._verrou:
            self._progression = Progression(**vars(p))   # copie : l'analyse continue de modifier la sienne

    def ajouter_avertissement(self, texte: str) -> None:
        with self._verrou:
            if len(self._avertissements) < MAX_AVERTISSEMENTS and texte not in self._avertissements:
                self._avertissements.append(texte)

    def run(self) -> None:
        try:
            resultat = self._fonction(Contexte(self))
            statut, code, lignes = (ANNULE if self.annulation.is_set() else TERMINE), CODE_OK, ()  # type: ignore
        except BaseException as erreur:   # un thread ne laisse rien filer : la page attend un état final
            resultat = None
            classement = classer_erreur(erreur)
            if classement is not None:
                statut, code, lignes = ERREUR, classement.code, classement.lignes
                for ligne in classement.journal:
                    journal.error("travail %d (%s) : %s", self.numero, self.nature, ligne)
            else:
                statut, code = ERREUR, CODE_INTERNE
                lignes = ("mémoire insuffisante : essayez moins de mémoire ou un seul processus",) \
                    if isinstance(erreur, MemoryError) else \
                    ("erreur interne inattendue (%s : %s) ; le détail est dans le journal" % (type(erreur).__name__, erreur),)
                journal.error("travail %d (%s) : erreur interne", self.numero, self.nature, exc_info=erreur)
        with self._verrou:
            self.resultat, self.statut, self.code, self.lignes = resultat, statut, code, tuple(lignes)
            self.duree = self._horloge() - self.debut
        self.fini.set()

    def etat(self) -> Dict[str, Any]:
        """Instantané pour la page (types JSON seulement)."""
        with self._verrou:
            p = self._progression
            ecoule = self.duree if self.duree is not None else self._horloge() - self.debut
            return {
                "numero": self.numero, "nature": self.nature, "statut": self.statut,
                "annulation_demandee": self.annulation.is_set(), "ecoule": round(ecoule, 3),
                "code": self.code, "messages": list(self.lignes), "avertissements": list(self._avertissements),
                "progression": None if p is None else vars(p).copy(),
            }


class Occupe(Exception):
    """Un travail tourne déjà : l'annuler (ou attendre sa fin) avant d'en lancer un autre."""


class Travaux:
    """Le travail courant de l'interface (un seul à la fois) et le résultat du dernier travail fini."""

    def __init__(self, horloge: Callable[[], float] = time.monotonic) -> None:
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._courant = None  # type: Optional[Travail]
        self._numero = 0

    @property
    def courant(self) -> Optional[Travail]:
        with self._verrou:
            return self._courant

    def lancer(self, nature: str, fonction: Callable[[Contexte], Any]) -> Travail:
        """Démarre un travail ; `Occupe` si le précédent tourne encore. Le résultat précédent est fermé."""
        with self._verrou:
            precedent = self._courant
            if precedent is not None and not precedent.fini.is_set():
                raise Occupe("un travail est en cours (%s) : annulez-le d'abord" % precedent.nature)
            self._numero += 1
            travail = Travail(self._numero, nature, fonction, self._horloge)
            self._courant = travail
        if precedent is not None:
            _fermer_resultat(precedent)
        travail.start()
        return travail

    def annuler(self) -> bool:
        """Demande l'arrêt du travail en cours ; faux s'il n'y en a pas."""
        travail = self.courant
        if travail is None or travail.fini.is_set():
            return False
        travail.annuler()
        return True

    def fermer(self, attente: Optional[float] = None) -> bool:
        """Annule le travail en cours, attend sa fin (au plus `attente` secondes) et ferme son résultat ;
        vrai si tout est terminé."""
        travail = self.courant
        if travail is None:
            return True
        travail.annuler()
        travail.join(attente)
        if travail.is_alive():
            return False
        _fermer_resultat(travail)
        return True


def _fermer_resultat(travail: Travail) -> None:
    fermer = getattr(travail.resultat, "fermer", None)
    if fermer is None:
        return
    try:
        message = fermer()
        if message:
            journal.warning("%s", message)
    except Exception as erreur:   # noqa: BLE001 - un nettoyage raté ne doit pas empêcher le travail suivant
        journal.warning("nettoyage du résultat %d impossible : %s", travail.numero, erreur)


# ------------------------------------------------------------------ recherche

class ResultatFerme(Exception):
    """Le résultat a été remplacé par une nouvelle recherche (ou le serveur s'arrête) : plus rien à lire."""


class ResultatSurDisque:
    """Résultats rangés dans des cahiers sur disque (dossier de session), lus par pages.

    Les lectures (`page`, `entree_complete`, l'export) se font depuis les threads des requêtes, chacune dans
    un bloc `lecture()`. `fermer()` (appelé quand un nouveau travail remplace celui-ci) refuse les nouvelles
    lectures, interrompt une relecture en cours et **diffère** la suppression des cahiers jusqu'à la fin des
    lectures ouvertes : un export en cours va jusqu'au bout au lieu d'être coupé sans signal.
    """

    def __init__(self, fichiers: Tuple[str, ...], profil: Profil, bilan: Bilan,
                 session: Optional[DossierSession]) -> None:
        self.fichiers = fichiers
        self.profil = profil
        self.bilan = bilan
        self._session = session
        self._ferme = threading.Event()
        self._relecteur = Relecteur(profil, arret=self._ferme.is_set)   # RelectureAnnulee dès la fermeture
        self._verrou_relecture = threading.Lock()
        self._verrou = threading.Lock()
        self._lecteurs = 0
        self._supprime = False

    def _cahiers(self) -> List[Cahier]:
        raise NotImplementedError   # chaque sous-classe dit quels cahiers supprimer à la fermeture

    @contextlib.contextmanager
    def lecture(self) -> Iterator[None]:
        """Garde le cahier en vie pendant le bloc ; `ResultatFerme` si le résultat est déjà fermé."""
        with self._verrou:
            if self._ferme.is_set():
                raise ResultatFerme("résultat remplacé par une nouvelle recherche")
            self._lecteurs += 1
        try:
            yield
        finally:
            with self._verrou:
                self._lecteurs -= 1
                a_supprimer = self._ferme.is_set() and self._lecteurs == 0
            if a_supprimer:
                message = self._supprimer()
                if message:
                    journal.warning("%s", message)

    def relire(self, fichier: int, lineno: int) -> Tuple[List[str], bool]:
        """Lignes de l'entrée relues dans le log (et si elle a été tronquée). L'index d'un gros fichier se
        construit au premier appel ; `RelectureAnnulee` si le résultat est fermé entre-temps."""
        with self.lecture(), self._verrou_relecture:
            return self._relecteur.entree(self.fichiers[fichier], lineno)

    def fermer(self) -> Optional[str]:
        """Refuse les nouvelles lectures ; supprime les cahiers tout de suite, ou à la fin de la dernière lecture."""
        with self._verrou:
            self._ferme.set()
            if self._lecteurs > 0:
                return None
        return self._supprimer()

    def _supprimer(self) -> Optional[str]:
        with self._verrou:
            if self._supprime:
                return None
            self._supprime = True
        for cahier in self._cahiers():
            cahier.supprimer()
        return self._session.fermer() if self._session is not None else None


class ResultatRecherche(ResultatSurDisque):
    """Résultats d'une recherche, rangés dans un cahier sur disque et lus par pages."""

    def __init__(self, fichiers: Tuple[str, ...], profil: Profil, bilan: Bilan, recherche: Optional[Recherche],
                 cahier: Optional[Cahier], session: Optional[DossierSession], limite: Optional[int]) -> None:
        super().__init__(fichiers, profil, bilan, session)
        self.champs = recherche.champs if recherche is not None else ()
        self.types = recherche.types if recherche is not None else ()
        self.limite = limite
        self.total = 0
        self.limite_atteinte = False
        self.cahier = cahier
        self._recherche = recherche

    def _cahiers(self) -> List[Cahier]:
        return [self.cahier] if self.cahier is not None else []

    def publies(self) -> int:
        return self.cahier.publies() if self.cahier is not None else 0

    def decodeur(self) -> Callable[[Any], Trouvaille]:
        """Événement du cahier -> `Trouvaille` (pour lire le cahier par lots dans une seule `lecture()`)."""
        if self._recherche is None:
            raise ResultatFerme("recherche sans résultats rangés")
        return self._recherche.decoder

    def page(self, debut: int, n: int) -> List[Trouvaille]:
        if self.cahier is None or self._recherche is None:
            return []
        decoder = self._recherche.decoder
        with self.lecture():
            return [decoder(e) for e in self.cahier.page(debut, n)]

    def aller_a_date(self, t: int) -> int:
        if self.cahier is None:
            return 0
        with self.lecture():
            return self.cahier.aller_a_date(t)

    def entree_complete(self, t: Trouvaille) -> Tuple[List[str], bool]:
        return self.relire(t.fichier, t.lineno)


def tache_recherche(formulaire: FormulaireRecherche, reglages: Reglages, ctx: Contexte) -> ResultatRecherche:
    """Lit les fichiers, puis range les résultats triés dans un cahier (ou les compte seulement).

    Annulée pendant la lecture : résultat vide. Annulée pendant le rangement : les résultats déjà rangés
    restent lisibles. `ErreurConfig` du critère : chemins traduits vers les champs du formulaire."""
    texte = formulaire.texte_profil if formulaire.texte_profil is not None else lire_texte_profil(formulaire.profil)
    fichiers = elargir_dossiers(list(formulaire.fichiers), None, formulaire.recursif)
    try:
        analyse = Analyse(fichiers, texte, formulaire.profil, reglages, arret=ctx.arret, progression=ctx.progression,
                          avertir=ctx.avertir, recherche=formulaire.demande)
    except ErreurConfig as erreur:
        raise traduire_chemins(erreur, NOMS_FORMULAIRE, formulaire.match_donne, formulaire.regex_donne) \
            if erreur.source == SOURCE_RECHERCHE else erreur
    for avertissement in analyse.avertissements:
        ctx.avertir(avertissement)
    limite = formulaire.limite
    with analyse as a:
        bilan = a.lire()
        resultat = ResultatRecherche(a.fichiers, a.profil, bilan, a.recherche, None, None, limite)
        if not bilan.complet:
            return resultat
        if formulaire.demande.compter:
            resultat.total = bilan.evenements if limite is None else min(bilan.evenements, limite)
            resultat.limite_atteinte = limite is not None and bilan.evenements > limite
            return resultat
        session = DossierSession(reglages.dossier)
        cahier = None  # type: Optional[Cahier]
        try:
            cahier = Cahier(session.nouveau("cahier"))
            for avertissement in session.avertissements:
                ctx.avertir(avertissement)
            resultat = ResultatRecherche(a.fichiers, a.profil, bilan, a.recherche, cahier, session, limite)
            n = 0
            for evenement in a.evenements():
                if limite is not None and n >= limite:
                    resultat.limite_atteinte = True
                    break
                cahier.ecrire(evenement)
                n += 1
            cahier.terminer()
            resultat.total = n
        except BaseException:
            if cahier is not None:
                cahier.supprimer()
            session.fermer()
            raise
        return resultat


# ------------------------------------------------------------------ trajectoires

class ResultatTrajectoires:
    """Scène des trajectoires (déjà réduite : tient en mémoire) et bilan de lecture."""

    def __init__(self, scene: Any, bilan: Bilan) -> None:
        self.scene = scene
        self.bilan = bilan


class ResultatAnomalies(ResultatSurDisque):
    """Détections d'une analyse d'anomalies, rangées dans l'ordre de leur date de fin : un cahier pour toutes
    (`None`) et un par règle (filtre instantané dans la page). Les compteurs viennent du `Detecteur`."""

    def __init__(self, fichiers: Tuple[str, ...], profil: Profil, bilan: Bilan, regles: Tuple[str, ...],
                 session: Optional[DossierSession], cahiers: Dict[Optional[str], Cahier], formulaire: FormulaireAnomalies) -> None:
        super().__init__(fichiers, profil, bilan, session)
        self.regles = regles
        self.cahiers = cahiers
        self.formulaire = formulaire
        self.detections = dict.fromkeys(regles, 0)   # type: Dict[str, int]
        self.incomplets = {}  # type: Dict[str, int]
        self.pertes = dict.fromkeys(regles, 0)       # type: Dict[str, int]
        self.evictions = self.debordements = self.then_seuls = 0
        self.partiel = False   # rangement interrompu (annulation) : ce qui est rangé reste lisible

    def _cahiers(self) -> List[Cahier]:
        return list(self.cahiers.values())

    def copier_compteurs(self, detecteur: Detecteur) -> None:
        self.detections = dict(detecteur.detections)
        self.incomplets = dict(detecteur.incomplets)
        self.evictions, self.debordements, self.then_seuls = detecteur.evictions, detecteur.debordements, detecteur.then_seuls
        self.pertes = {r.name: detecteur.pertes(r.index) for r in self.profil.rules if r.name in self.detections}

    def cahier(self, regle: Optional[str]) -> Optional[Cahier]:
        """Cahier de la règle (None : toutes) ; KeyError si la règle n'a pas été analysée."""
        if regle is not None and regle not in self.regles:
            raise KeyError(regle)
        return self.cahiers.get(regle)

    def publies(self, regle: Optional[str] = None) -> int:
        cahier = self.cahier(regle)
        return cahier.publies() if cahier is not None else 0

    def page(self, regle: Optional[str], debut: int, n: int) -> List[Detection]:
        cahier = self.cahier(regle)
        if cahier is None:
            return []
        with self.lecture():
            return [decoder_detection(e) for e in cahier.page(debut, n)]

    def aller_a_date(self, regle: Optional[str], t: int) -> int:
        cahier = self.cahier(regle)
        if cahier is None:
            return 0
        with self.lecture():
            return cahier.aller_a_date(t)


def tache_anomalies(formulaire: FormulaireAnomalies, reglages: Reglages, ctx: Contexte) -> ResultatAnomalies:
    """Lit les fichiers, puis range les détections des fenêtres et séquences choisies (ou les compte).

    Annulée pendant la lecture : résultat vide. Annulée pendant le rangement : ce qui est rangé reste lisible
    (`partiel`). Règle inconnue ou d'entrée : `ErreurConfig` sur `anomaly_rules[i]`."""
    commun = formulaire.commun
    texte = lire_texte_profil(commun.profil)
    profil = charger_profil_texte(texte, commun.profil)
    choisies = regles_anomalies(profil, formulaire.regles, SOURCE_FORMULAIRE, "anomaly_rules")
    fichiers = elargir_dossiers(list(commun.fichiers), None, commun.recursif)
    filtre = filtre_anomalies(profil, choisies, commun.depuis, commun.jusqua)
    with Analyse(fichiers, texte, commun.profil, reglages, arret=ctx.arret, progression=ctx.progression,
                 avertir=ctx.avertir, filtre=filtre) as a:
        for avertissement in a.avertissements:
            ctx.avertir(avertissement)
        bilan = a.lire()
        resultat = ResultatAnomalies(a.fichiers, a.profil, bilan, tuple(choisies), None, {}, formulaire)
        if not bilan.complet:
            return resultat
        detecteur = Detecteur(a.profil, choisies, GARDER_DETAILS if formulaire.details else GARDER_EXTREMITES)
        flux = detecteur.flux(a, commun.jusqua, formulaire.sans_incomplets)
        if formulaire.compter:
            for _ in flux:
                if ctx.arret():
                    resultat.partiel = True
                    break
            flux.close()
            resultat.copier_compteurs(detecteur)
            return resultat
        session = DossierSession(reglages.dossier)
        cahiers = {}  # type: Dict[Optional[str], Cahier]
        try:
            for avertissement in session.avertissements:
                ctx.avertir(avertissement)
            for cle in [None] + list(choisies):   # type: List[Optional[str]]
                cahiers[cle] = Cahier(session.nouveau("detections"))
            resultat = ResultatAnomalies(a.fichiers, a.profil, bilan, tuple(choisies), session, cahiers, formulaire)
            for d in flux:
                if ctx.arret():
                    resultat.partiel = True
                    break
                enregistrement = encoder_detection(d)
                cahiers[None].ecrire(enregistrement)
                cahiers[d.regle].ecrire(enregistrement)
            flux.close()
            for cahier in cahiers.values():
                cahier.terminer()
            resultat.copier_compteurs(detecteur)
            return resultat
        except BaseException:
            _nettoyer(cahiers.values(), session)   # sans masquer l'erreur d'origine
            raise


def _nettoyer(cahiers: Any, session: DossierSession) -> None:
    """Supprime chaque cahier puis la session, même si l'un d'eux échoue (disque plein) ; journalise seulement."""
    try:
        for cahier in cahiers:
            try:
                cahier.supprimer()
            except Exception as erreur:   # noqa: BLE001 - on continue avec les autres
                journal.warning("suppression d'un cahier impossible : %s", erreur)
    finally:
        try:
            message = session.fermer()
            if message:
                journal.warning("%s", message)
        except Exception as erreur:   # noqa: BLE001
            journal.warning("nettoyage de la session impossible : %s", erreur)


class ResultatPreanalyse(ResultatSurDisque):
    """Verdicts d'une pré-analyse (bornés : `details` cas par contrôle, tiennent en mémoire) et de quoi relire
    une entrée citée. Rien sur disque : la relecture seule vient de `ResultatSurDisque`."""

    def __init__(self, fichiers: Tuple[str, ...], profil: Profil, bilan: Bilan, synthese: Any) -> None:
        super().__init__(fichiers, profil, bilan, None)
        self.synthese = synthese   # `preanalyse.SynthesePreanalyse`, None si la lecture a été interrompue

    def _cahiers(self) -> List[Cahier]:
        return []


def tache_preanalyse(formulaire: FormulairePreanalyse, reglages: Reglages, ctx: Contexte,
                     genere_le: Callable[[], str] = date_generation) -> ResultatPreanalyse:
    """Lit les fichiers et rend un verdict par contrôle retenu, comme `pre-analyse`. Interrompue : pas de
    verdicts (des verdicts partiels seraient trompeurs). Contrôle inconnu : `ErreurConfig` sur `checks[i]`."""
    commun = formulaire.commun
    lu = lire_profil(commun.profil)
    profil = charger_profil_texte(lu.texte, commun.profil)
    retenus = controles_voulus(profil, formulaire.controles, SOURCE_FORMULAIRE, "checks")
    demande = DemandePreanalyse(retenus, commun.depuis, commun.jusqua, formulaire.details)
    fichiers = elargir_dossiers(list(commun.fichiers), None, commun.recursif)
    with Analyse(fichiers, lu.texte, commun.profil, reglages, arret=ctx.arret, progression=ctx.progression,
                 avertir=ctx.avertir, preanalyse=demande) as a:
        for avertissement in a.avertissements:
            ctx.avertir(avertissement)
        bilan = a.lire()
        if not a.complet:
            return ResultatPreanalyse(a.fichiers, a.profil, bilan, None)
        verdicts = verifier(a)
        synthese = SynthesePreanalyse(a.profil.name, verdicts, noms_fichiers_courts(a.fichiers),
                                      cles_des_regles(a.profil), date_a_millisecondes(a.profil),
                                      bornes_periode(a, demande), bilan.total.entrees)
        synthese.provenance = construire_provenance(
            ["interface", "pre-analyse"], os.getcwd(), commun.profil, lu.sha256, a.profil.version,
            # `par_fichier` suit l'ordre de `a.fichiers` (un bilan par fichier lu), comme dans la CLI
            [(chemin, s.octets_total, s.modifie_ns) for chemin, s in zip(a.fichiers, bilan.par_fichier)], genere_le())
        return ResultatPreanalyse(a.fichiers, a.profil, bilan, synthese)


def tache_trajectoires(formulaire: FormulaireFichiers, reglages: Reglages, ctx: Contexte) -> ResultatTrajectoires:
    from analyseur_logs import trajectoires   # import différé : seule cette tâche en a besoin
    texte = lire_texte_profil(formulaire.profil)
    fichiers = elargir_dossiers(list(formulaire.fichiers), None, formulaire.recursif)
    scene, bilan = trajectoires.analyser(fichiers, texte, formulaire.profil, reglages, formulaire.depuis,
                                         formulaire.jusqua, arret=ctx.arret, progression=ctx.progression,
                                         avertir=ctx.avertir)
    return ResultatTrajectoires(scene, bilan)

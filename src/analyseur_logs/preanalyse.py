"""Pré-analyse : contrôles « interdit » / « attendu » du profil, évalués en une seule lecture.

Un contrôle de la section `preanalyse` du profil compte des cas, selon sa source :
  - règle d'entrée ou `match` en ligne : les entrées sélectionnées, comptées pendant la lecture de
    chaque fichier (`CalculPreanalyse` est reconstruit dans chaque processus ; son `Constats` est
    fusionnable, comme l'`Agregat` de `stats`) ;
  - fenêtre ou séquence : les rafales, manques ou suivis du `Detecteur`, sur le flux trié ;
  - `max_gap` : les silences, calculés sur le flux trié par `Trou` à partir d'événements propres au
    contrôle (index de règle au-delà de `profil.rules`, donc ignorés par le `Detecteur`).

Ce module ne dépend ni de `anomalies` ni de `ordre` (c'est `ordre` qui l'importe) ; le flux trié est
consommé par `verification.Verificateur`.

Mémoire bornée : par contrôle et par fichier, un compteur et les `max_details` plus anciens cas
(`Limiteur`) ; par silence, le dernier événement et les `max_details` plus longs écarts.
"""
import datetime
import heapq
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from analyseur_logs.aide import suggestion
from analyseur_logs.config import Controle, ErreurConfig, ErreurValidation, Profil, RegleEntree
from analyseur_logs.detection import Detection
from analyseur_logs.matchers import compiler
from analyseur_logs.moteur import FiltreMulti, Observateurs, Sortie, microsecondes
from analyseur_logs.parser import Entree, Statistiques
from analyseur_logs.provenance import Provenance
from analyseur_logs.recherche import Limiteur

OK, KO, INCERTAIN = "OK", "KO", "INCERTAIN"
LONGUEUR_EXTRAIT = 200
_UNE_MICROSECONDE = datetime.timedelta(microseconds=1)

Position = Tuple[int, Optional[int], Optional[int]]   # (t en µs, fichier, ligne) ; fichier et ligne None pour un bord


# ------------------------------------------------------------------ demande

@dataclass(frozen=True)
class DemandePreanalyse:
    """Ce qu'on demande à une pré-analyse ; que des données (envoyée aux processus de lecture)."""
    retenus: Optional[Tuple[str, ...]] = None   # noms des contrôles voulus ; None : tous
    depuis: Optional[int] = None                # µs, inclus
    jusqua: Optional[int] = None                # µs, exclu
    details: Optional[int] = None               # cas listés au plus ; None : `max_details` du profil


def controles_voulus(profil: Profil, noms: Optional[Iterable[str]], source: str,
                     option: str = "--only") -> Optional[Tuple[str, ...]]:
    """Contrôles demandés (None : tous) ; `ErreurConfig` si le profil n'en définit aucun ou si un nom est inconnu.
    `option` nomme le réglage dans les erreurs (`--only[1]` en CLI, `checks[1]` dans l'interface)."""
    if profil.preanalyse is None:
        raise ErreurConfig(profil.source, [ErreurValidation("preanalyse", "ce profil ne définit aucun contrôle de "
                                                                          "pré-analyse (clé « preanalyse »)")])
    noms = list(noms or [])
    if not noms:
        return None
    connus = [c.name for c in profil.preanalyse.controles]
    erreurs = [ErreurValidation("%s[%d]" % (option, j), "contrôle inconnu « %s » (contrôles : %s)%s"
                                % (nom, ", ".join(connus), suggestion(nom, connus)))
               for j, nom in enumerate(noms) if nom not in connus]
    if erreurs:
        raise ErreurConfig(source, erreurs)
    return tuple(dict.fromkeys(noms))


# ------------------------------------------------------------------ constats par fichier

class ConstatEntree:
    """Cas d'un contrôle sur des entrées : compteur et plus anciens cas (mémoire bornée)."""

    def __init__(self, details: int) -> None:
        self.compte = 0
        self.sans_date = 0                     # parmi `compte` : entrées sans date valide (jamais listées)
        self.cas = Limiteur(details)

    def fusionner(self, autre: "ConstatEntree") -> None:
        self.compte += autre.compte
        self.sans_date += autre.sans_date
        for evenement in autre.cas.gardes():
            self.cas.ajouter(evenement)


class Constats:
    """Constats de tous les contrôles d'entrée pour un fichier ; fusionnables dans l'ordre des fichiers."""

    def __init__(self, noms: Iterable[str], details: int) -> None:
        self.par_controle = {nom: ConstatEntree(details) for nom in noms}   # type: Dict[str, ConstatEntree]

    def fusionner(self, autre: "Constats") -> None:
        for nom, constat in autre.par_controle.items():
            self.par_controle[nom].fusionner(constat)


# ------------------------------------------------------------------ silences

class Trou:
    """Silences d'un contrôle `max_gap` sur un flux trié : écarts strictement plus longs que `max_gap`.

    Les bords de période comptent : `debut` (début de période) et `fin` (`terminer`) servent de
    premier et de dernier événement. Sans `debut`, le silence avant le premier événement n'est pas
    mesurable ; sans événement ni `debut`, rien n'est mesurable.
    """

    def __init__(self, max_gap: int, details: int, debut: Optional[int] = None) -> None:
        self.max_gap = max_gap
        self.details = details
        self.nombre = 0
        self.dernier = (debut, None, None) if debut is not None else None   # type: Optional[Position]
        self._tas = []  # type: List[Tuple[int, int, Position, Position]]   # (durée, ordre, de, à) : racine = le plus court
        self._ordre = 0

    def evenement(self, t: int, fichier: int, ligne: int) -> None:
        position = (t, fichier, ligne)   # type: Position
        if self.dernier is not None:
            self._ecart(self.dernier, position)
        self.dernier = position

    def terminer(self, fin: Optional[int]) -> None:
        if fin is not None and self.dernier is not None:
            self._ecart(self.dernier, (fin, None, None))

    def _ecart(self, de: Position, a: Position) -> None:
        duree = a[0] - de[0]
        if duree <= self.max_gap:
            return
        self.nombre += 1
        self._ordre += 1
        element = (duree, self._ordre, de, a)
        if len(self._tas) < self.details:
            heapq.heappush(self._tas, element)
        elif element > self._tas[0]:
            heapq.heapreplace(self._tas, element)

    def plus_longs(self) -> List[Tuple[int, Position, Position]]:
        """Les `details` plus longs silences, dans l'ordre chronologique : (durée µs, de, à)."""
        return [(d, de, a) for d, _, de, a in sorted(self._tas, key=lambda x: (x[2][0], x[1]))]


# ------------------------------------------------------------------ calcul par processus

def _en_microsecondes(duree: datetime.timedelta) -> int:
    return duree // _UNE_MICROSECONDE


class CalculPreanalyse:
    """Contrôles retenus d'un profil, prêts à être appliqués ; reconstruit dans chaque processus."""

    def __init__(self, profil: Profil, demande: DemandePreanalyse) -> None:
        if profil.preanalyse is None:
            raise ValueError("ce profil ne définit aucun contrôle de pré-analyse")
        self.profil = profil
        self.demande = demande
        tous = profil.preanalyse.controles
        retenus = demande.retenus
        self.controles = tuple(c for c in tous if retenus is None or c.name in retenus)   # type: Tuple[Controle, ...]
        self.details = demande.details if demande.details is not None else profil.preanalyse.max_details
        # sur des entrées : règle d'entrée ou match ; sinon fenêtre / séquence (flux trié)
        self.sur_entrees = tuple(c for c in self.controles if c.match is not None or isinstance(c.regle, RegleEntree))
        self.sur_flux = tuple(c for c in self.controles if c not in self.sur_entrees)
        self.silences = tuple(c for c in self.sur_entrees if c.max_gap is not None)
        base = len(profil.rules)
        self.index_silence = {c.name: base + k for k, c in enumerate(self.silences)}   # type: Dict[str, int]

    def filtre(self) -> FiltreMulti:
        """Seules les règles multi-entrées citées par un contrôle produisent des événements."""
        indices = frozenset(c.regle.index for c in self.sur_flux if c.regle is not None)
        return FiltreMulti(indices, self.demande.depuis, self.demande.jusqua)

    def nouveaux_constats(self) -> Constats:
        return Constats([c.name for c in self.sur_entrees], self.details)

    def _enregistreur(self, constats: Constats, controle: Controle, sortie: Sortie,
                      fichier: int, stats: Statistiques) -> Callable[[Entree], None]:
        constat = constats.par_controle[controle.name]
        index = self.index_silence.get(controle.name)
        depuis, jusqua = self.demande.depuis, self.demande.jusqua
        borne = depuis is not None or jusqua is not None

        def enregistrer(e: Entree) -> None:
            if e.horodatage is None:
                if borne:
                    return
                constat.compte += 1
                constat.sans_date += 1
                return
            t = microsecondes(e.horodatage)
            if (depuis is not None and t < depuis) or (jusqua is not None and t >= jusqua):
                return
            constat.compte += 1
            constat.cas.ajouter((t, fichier, e.lineno, 0, 0, (e.lignes[0][:LONGUEUR_EXTRAIT],)))
            if index is not None:
                sortie((t, fichier, e.lineno, index, 0, ()))
                stats.evenements += 1
        return enregistrer

    def observateurs(self, constats: Constats, sortie: Sortie, fichier: int, stats: Statistiques) -> Observateurs:
        """Contrôles qui citent une règle d'entrée : appelés quand elle sélectionne (voir `Moteur`)."""
        par_regle = {}  # type: Dict[str, List[Callable[[Entree], None]]]
        for c in self.sur_entrees:
            if isinstance(c.regle, RegleEntree):
                par_regle.setdefault(c.regle.name, []).append(self._enregistreur(constats, c, sortie, fichier, stats))
        resultat = {}  # type: Observateurs
        for nom, fonctions in par_regle.items():
            resultat[nom] = fonctions[0] if len(fonctions) == 1 else _tous(fonctions)
        return resultat

    def collecte(self, constats: Constats) -> Optional[Callable[..., Callable[[Entree], bool]]]:
        """Étape finale du moteur pour les contrôles à `match` en ligne ; None s'il n'y en a pas."""
        en_ligne = [c for c in self.sur_entrees if c.match is not None]
        if not en_ligne:
            return None

        def etape(stats: Statistiques, sortie: Sortie, fichier: int, temps: Callable[[Entree], int]
                  ) -> Callable[[Entree], bool]:
            controles = tuple((compiler(c.match), self._enregistreur(constats, c, sortie, fichier, stats))
                              for c in en_ligne if c.match is not None)

            def collecter(e: Entree) -> bool:
                for predicat, enregistrer in controles:
                    if predicat(e):
                        enregistrer(e)
                return False   # une pré-analyse ne compte pas comme une sélection de règle
            return collecter
        return etape


def _tous(fonctions: List[Callable[[Entree], None]]) -> Callable[[Entree], None]:
    cibles = tuple(fonctions)

    def appeler(e: Entree) -> None:
        for fonction in cibles:
            fonction(e)
    return appeler


# ------------------------------------------------------------------ verdicts

@dataclass
class Verdict:
    controle: Controle
    statut: str                                          # OK, KO ou INCERTAIN
    nombre: int                                          # cas comptés (silences : occurrences)
    cas: List[Tuple[int, int, int, str]] = field(default_factory=list)   # entrées : (t µs, fichier, ligne, extrait)
    detections: List[Detection] = field(default_factory=list)            # rafales, manques ou suivis
    incomplets: int = 0                                  # séquence : A sans suite, échéance non atteinte (non comptés)
    sans_date: int = 0                                   # entrées comptées mais sans date valide
    trous: int = 0                                       # silences trop longs (`max_gap`)
    plus_longs: List[Tuple[int, Position, Position]] = field(default_factory=list)
    pertes: int = 0                                      # groupes évincés / attentes débordées : le verdict peut être faux
    reste: int = 0                                       # cas non listés (nombre - cas affichés)


@dataclass
class SynthesePreanalyse:
    """Tout ce qu'il faut pour écrire une pré-analyse (texte, CSV, HTML) : les verdicts et leur contexte."""
    profil: str                                          # nom du profil
    verdicts: List[Verdict]
    fichiers_courts: List[str]
    cles: Dict[int, Tuple[Tuple[str, ...], Tuple[str, ...]]]   # clés de group_by / correlate des règles (voir `report`)
    avec_ms: bool                                        # les dates du profil portent des millisecondes
    periode: Optional[Tuple[Optional[int], Optional[int]]] = None   # (début, fin) en µs
    entrees: int = 0                                     # entrées lues
    provenance: Optional[Provenance] = None              # de quoi refaire l'exécution (CSV et HTML)


def resume(verdicts: List[Verdict]) -> Tuple[int, int, int]:
    """(OK, KO, INCERTAIN)."""
    return (sum(v.statut == OK for v in verdicts), sum(v.statut == KO for v in verdicts),
            sum(v.statut == INCERTAIN for v in verdicts))

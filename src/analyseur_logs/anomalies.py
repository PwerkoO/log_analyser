"""Détection des anomalies multi-entrées : rafales (fenêtres) et séquences, sur le flux trié.

`Detecteur` est le point d'entrée partagé par la CLI et l'interface : il reçoit les événements
de `Analyse.evenements()` (triés sur l'ensemble des fichiers), les aiguille vers la `Fenetre` ou la
`Sequence` de leur règle et rend les `Detection` au fil de l'eau, **dans l'ordre où elles sont
constatées** (rien n'est gardé ni retrié). Les manques de séquence sont constatés quand un événement
postérieur à l'échéance arrive, toutes règles confondues, ou en fin de flux (`terminer`).

Fin de flux : un A en attente dont l'échéance est antérieure à la dernière date lue est un
**manque** ; sinon c'est un **incomplet** (on ne sait pas si B serait venu), compté à part. Une
analyse annulée ne doit pas appeler `terminer`.
"""

from typing import Collection, Dict, Generator, Iterator, List, Optional, Sequence as Suite, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation, Profil, RegleFenetre, RegleSequence, suggestion_proche
from analyseur_logs.detection import Detection
from analyseur_logs.moteur import CLE, FICHIER, LIGNE, REGLE, ROLE, T, Evenement, FiltreMulti, microsecondes
from analyseur_logs.ordre import Analyse
from analyseur_logs.sequences import Sequence
from analyseur_logs.windows import GARDER_EXTREMITES, Fenetre


def regles_multi(profil: Profil) -> Tuple[str, ...]:
    """Noms des règles de fenêtre et de séquence du profil, dans l'ordre."""
    return tuple(r.name for r in profil.rules if isinstance(r, (RegleFenetre, RegleSequence)))


def regles_anomalies(
    profil: Profil, noms: Optional[Suite[str]], source: str, option: str = "--rule", exiger: bool = True
) -> List[str]:
    """Règles à appliquer : celles demandées (fenêtres et séquences seulement), sinon toutes, sans doublon.
    Sans aucune règle de ce genre dans le profil : `ErreurConfig`, ou liste vide si `exiger` est faux (`report`).
    `option` nomme le réglage dans les erreurs (`--rule[1]` en CLI, `anomaly_rules[1]` dans l'interface)."""
    multi = regles_multi(profil)
    if not multi and (exiger or noms):
        raise ErreurConfig(
            source, [ErreurValidation("(profil)", "aucune règle de fenêtre ni de séquence dans ce profil")]
        )
    if not multi:
        return []
    if not noms:
        return list(multi)
    par_nom = {r.name: r for r in profil.rules}
    erreurs = []  # type: List[ErreurValidation]
    for j, nom in enumerate(noms):
        if nom not in par_nom:
            erreurs.append(
                ErreurValidation(
                    "%s[%d]" % (option, j), "règle inconnue « %s »%s" % (nom, suggestion_proche(nom, list(par_nom)))
                )
            )
        elif nom not in multi:
            erreurs.append(
                ErreurValidation(
                    "%s[%d]" % (option, j),
                    "« %s » est une règle d'entrée : seules les "
                    "règles de fenêtre et de séquence détectent des anomalies" % nom,
                )
            )
    if erreurs:
        raise ErreurConfig(source, erreurs)
    return list(dict.fromkeys(noms))


def filtre_anomalies(
    profil: Profil, choisies: Collection[str], depuis: Optional[int], jusqua: Optional[int]
) -> FiltreMulti:
    """Événements à garder pendant la lecture : ceux des règles choisies, dans la période (µs)."""
    return FiltreMulti(frozenset(r.index for r in profil.rules if r.name in choisies), depuis, jusqua)


class Detecteur:
    def __init__(
        self, profil: Profil, regles: Optional[Collection[str]] = None, garder: int = GARDER_EXTREMITES
    ) -> None:
        """`garder` : entrées conservées par rafale (2 : première et dernière ; `GARDER_TOUT` : toutes)."""
        self.profil = profil
        choisies = set(regles) if regles is not None else None
        self._fenetres = {}  # type: Dict[int, Fenetre]
        self._sequences = {}  # type: Dict[int, Sequence]
        for regle in profil.rules:
            if choisies is not None and regle.name not in choisies:
                continue
            if isinstance(regle, RegleFenetre):
                self._fenetres[regle.index] = Fenetre(regle, garder)
            elif isinstance(regle, RegleSequence):
                self._sequences[regle.index] = Sequence(regle)
        self._liste = [self._sequences[i] for i in sorted(self._sequences)]  # type: List[Sequence]
        self.detections = {}  # type: Dict[str, int]    # par règle : rafales, suivis et manques
        self.incomplets = {}  # type: Dict[str, int]    # par règle, rempli par `terminer`
        self._termine = False
        for regle in profil.rules:
            if (regle.index in self._fenetres) or (regle.index in self._sequences):
                self.detections[regle.name] = 0

    # -- compteurs d'état borné

    @property
    def evictions(self) -> int:
        return sum(f.evictions for f in self._fenetres.values())

    @property
    def debordements(self) -> int:
        return sum(s.debordements for s in self._liste)

    @property
    def then_seuls(self) -> int:
        return sum(s.then_seuls for s in self._liste)

    def pertes(self, index: int) -> int:
        """Groupes évincés (fenêtre) ou attentes débordées (séquence) de la règle `index` : au-delà de
        zéro, ses détections peuvent être incomplètes."""
        if index in self._fenetres:
            return self._fenetres[index].evictions
        if index in self._sequences:
            return self._sequences[index].debordements
        return 0

    # -- flux

    def traiter(self, evenement: Evenement) -> List[Detection]:
        """Détections constatées à l'arrivée de `evenement` (manques échus d'abord)."""
        t = evenement[T]
        sorties = self._expirer(t) if self._liste else []
        index = evenement[REGLE]
        fenetre = self._fenetres.get(index)
        if fenetre is not None:
            d = fenetre.ajouter(t, evenement[FICHIER], evenement[LIGNE], evenement[CLE])
        else:
            sequence = self._sequences.get(index)
            if sequence is None:
                return sorties
            d = sequence.ajouter(t, evenement[FICHIER], evenement[LIGNE], evenement[ROLE], evenement[CLE])
        if d is not None:
            sorties.append(d)
            self.detections[d.regle] += 1
        return sorties

    def flux(
        self, analyse: Analyse, jusqua: Optional[int] = None, sans_incomplets: bool = False
    ) -> Generator[Detection, None, None]:
        """Toutes les détections d'une analyse lue (`Analyse.lire()` fait) : celles du flux trié dans l'ordre
        de constat, puis les manques et (sauf `sans_incomplets`) les incomplets de fin de flux si l'analyse est
        complète.

        Fin de flux = dernière date lue sur l'ensemble des fichiers, ramenée à la veille de `jusqua`
        (`--to`, µs) : une requête dont le délai dépasse la période est incomplète, pas un manque.
        """
        for evenement in analyse.evenements():
            yield from self.traiter(evenement)
        yield from self.fin_de_flux(analyse, jusqua, sans_incomplets)

    def fin_de_flux(
        self, analyse: Analyse, jusqua: Optional[int] = None, sans_incomplets: bool = False
    ) -> Iterator[Detection]:
        """Manques puis (sauf `sans_incomplets`) incomplets de fin de flux, une fois tous les événements
        de `analyse` passés à `traiter`. Rien si l'analyse est annulée. Appelé par `flux` ; un autre
        consommateur du flux trié (pré-analyse) l'appelle après avoir lu lui-même les événements."""
        if not analyse.complet:  # annulée : ni manques ni incomplets
            return
        dates = [r.stats.horodatage_max for r in analyse.resultats if r.stats.horodatage_max is not None]
        t_fin = microsecondes(max(dates)) if dates else None
        if t_fin is not None and jusqua is not None:
            t_fin = min(t_fin, jusqua - 1)
        manques, incomplets = self.terminer(t_fin)
        yield from manques
        if not sans_incomplets:
            yield from incomplets

    def terminer(self, t_fin: Optional[int]) -> Tuple[List[Detection], List[Detection]]:
        """(manques, incomplets) de fin de flux ; `t_fin` = dernière date lue (µs), None si aucune.
        À appeler une seule fois."""
        if self._termine:
            raise RuntimeError("terminer() ne peut être appelé qu'une fois")
        self._termine = True
        manques = self._expirer(t_fin) if t_fin is not None else []
        # Triés par échéance : la date de fin reste croissante sur tout le flux (pages et saut à une date).
        incomplets = sorted((d for s in self._liste for d in s.incomplets()), key=lambda d: (d.fin, d.debut))
        for d in incomplets:
            self.incomplets[d.regle] = self.incomplets.get(d.regle, 0) + 1
        return manques, incomplets

    def _expirer(self, t: int) -> List[Detection]:
        """Manques dont l'échéance est strictement avant `t`, du plus ancien au plus récent."""
        sorties = []  # type: List[Detection]
        while True:
            meilleure = None  # type: Optional[Sequence]
            meilleure_echeance = t
            for s in self._liste:
                e = s.echeance()
                if e is not None and e < meilleure_echeance:
                    meilleure, meilleure_echeance = s, e
            if meilleure is None:
                return sorties
            d = meilleure.expirer_un()
            if d is not None:
                sorties.append(d)
                self.detections[d.regle] += 1

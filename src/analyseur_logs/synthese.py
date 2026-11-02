"""Synthèse d'une analyse pour `report` : bilan + statistiques + anomalies, en une seule lecture.

`construire_synthese` consomme le flux de détections (`Detecteur.flux`) sans le retenir en entier :
le total par règle est exact, mais seules les `max_detections` premières détections de chaque règle
sont gardées (la liste complète se demande à `anomalies --format csv`). Un seul objet que les
rendus texte, CSV et HTML (et plus tard l'interface graphique) consomment.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from analyseur_logs.anomalies import Detecteur
from analyseur_logs.config import ParamStats, Profil, RegleEntree
from analyseur_logs.detection import INCOMPLET, Detection
from analyseur_logs.ordre import Analyse, Bilan
from analyseur_logs.provenance import Provenance
from analyseur_logs.stats import Agregat


@dataclass
class Synthese:
    profil: str                                   # nom du profil
    bilan: Bilan
    fichiers_courts: Tuple[str, ...]
    agregat: Agregat
    params: ParamStats
    types: Mapping[str, str]                      # type de chaque champ de count_by et summary
    avec_ms: bool
    periode: bool                                 # --from ou --to donné
    cles: Dict[int, Tuple[Tuple[str, ...], Tuple[str, ...]]]
    regles_anomalies: Tuple[str, ...]             # règles appliquées, dans l'ordre du profil
    max_detections: int
    detections: Dict[str, List[Detection]] = field(default_factory=dict)   # par règle, au plus max_detections
    totaux: Dict[str, int] = field(default_factory=dict)                   # par règle : rafales, suivis, manques
    incomplets: Dict[str, List[Detection]] = field(default_factory=dict)   # idem, bornés
    totaux_incomplets: Dict[str, int] = field(default_factory=dict)
    evictions: int = 0
    debordements: int = 0
    then_seuls: int = 0
    provenance: Optional[Provenance] = None       # d'où vient le rapport (None : pas d'en-tête de provenance)
    regles_entree: Tuple[str, ...] = ()           # règles d'entrée du profil, dans l'ordre du profil
    selections: Dict[str, int] = field(default_factory=dict)   # par règle d'entrée : entrées retenues

    def total_detections(self) -> int:
        return sum(self.totaux.values())

    def tronquees(self, regle: str) -> int:
        """Détections de la règle non gardées dans le rapport."""
        return max(0, self.totaux.get(regle, 0) - len(self.detections.get(regle, [])))


def construire_synthese(analyse: Analyse, bilan: Bilan, profil: Profil, params: ParamStats, types: Mapping[str, str],
                        detecteur: Optional[Detecteur], regles: Sequence[str], jusqua: Optional[int],
                        sans_incomplets: bool, max_detections: int, fichiers_courts: Sequence[str],
                        avec_ms: bool, periode: bool, cles: Dict[int, Tuple[Tuple[str, ...], Tuple[str, ...]]]) -> Synthese:
    """Lit le flux d'anomalies (`detecteur` None : profil sans règle multi-entrées) et assemble la synthèse."""
    if bilan.agregat is None:
        raise ValueError("synthèse sans statistiques")
    synthese = Synthese(profil.name, bilan, tuple(fichiers_courts), bilan.agregat, params, types, avec_ms, periode,
                        cles, tuple(regles), max_detections)
    synthese.regles_entree = tuple(r.name for r in profil.rules if isinstance(r, RegleEntree))
    synthese.selections = {nom: bilan.total.selections.get(nom, 0) for nom in synthese.regles_entree}
    if detecteur is None:
        return synthese
    for nom in regles:
        synthese.detections[nom] = []
        synthese.incomplets[nom] = []
    for d in detecteur.flux(analyse, jusqua, sans_incomplets):
        gardees = synthese.incomplets if d.genre == INCOMPLET else synthese.detections
        liste = gardees[d.regle]
        if len(liste) < max_detections:
            liste.append(d)
    synthese.totaux = dict(detecteur.detections)
    synthese.totaux_incomplets = dict(detecteur.incomplets)
    synthese.evictions, synthese.debordements = detecteur.evictions, detecteur.debordements
    synthese.then_seuls = detecteur.then_seuls
    return synthese

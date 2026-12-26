"""Pré-analyse, côté flux trié : silences, rafales, séquences, puis un verdict par contrôle.

`Verificateur` consomme `Analyse.evenements()` (voir `preanalyse` pour les contrôles et leurs constats),
aiguille les événements de silence vers leur `Trou` et les autres vers le `Detecteur`, puis rend les
`Verdict`. Séparé de `preanalyse` : celui-ci (contrôles, constats par fichier) est importé par `ordre` et par les
processus de lecture ; ce module-ci lit le flux trié d'une `Analyse` et ne doit donc jamais être importé par
`ordre`. `synthese_preanalyse` réunit verdicts et contexte pour les rendus, sans dépendre de `report`.
"""

import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

from analyseur_logs.anomalies import Detecteur
from analyseur_logs.config import Controle, cles_des_regles, date_a_millisecondes
from analyseur_logs.detection import INCOMPLET, Detection
from analyseur_logs.ordre import noms_fichiers_courts
from analyseur_logs.moteur import FICHIER, LIGNE, REGLE, T, Evenement, microsecondes
from analyseur_logs.preanalyse import (
    INCERTAIN,
    KO,
    OK,
    CalculPreanalyse,
    ConstatEntree,
    Constats,
    DemandePreanalyse,
    SynthesePreanalyse,
    Trou,
    Verdict,
    _en_microsecondes,
)
from analyseur_logs.provenance import construire_provenance


def periode_effective(analyse: Any, demande: DemandePreanalyse) -> Tuple[Optional[int], Optional[int]]:
    """(début, fin) de la période en µs : `--from`/`--to` sinon dates lues ; fin = dernière date lue,
    ramenée à la veille de `--to`."""
    minima = [r.stats.horodatage_min for r in analyse.resultats if r.stats.horodatage_min is not None]
    maxima = [r.stats.horodatage_max for r in analyse.resultats if r.stats.horodatage_max is not None]
    debut = demande.depuis if demande.depuis is not None else (microsecondes(min(minima)) if minima else None)
    fin = microsecondes(max(maxima)) if maxima else None
    if fin is not None and demande.jusqua is not None:
        fin = min(fin, demande.jusqua - 1)
    return debut, fin


class Verificateur:
    """Consomme le flux trié (`Analyse.evenements()`) puis rend un verdict par contrôle retenu."""

    def __init__(self, calcul: CalculPreanalyse, debut: Optional[int], fin: Optional[int]) -> None:
        self.calcul = calcul
        self.debut, self.fin = debut, fin
        noms_regles = [c.regle.name for c in calcul.sur_flux if c.regle is not None]
        self.detecteur = Detecteur(calcul.profil, noms_regles) if noms_regles else None
        self.trous = {
            nom: Trou(_en_microsecondes(c.max_gap), calcul.details, debut)
            for c in calcul.silences
            for nom in [c.name]
            if c.max_gap is not None
        }  # type: Dict[str, Trou]
        self._par_index = {calcul.index_silence[nom]: self.trous[nom] for nom in self.trous}
        self.detections = {}  # type: Dict[str, List[Detection]]
        self.incomplets = {}  # type: Dict[str, int]

    def traiter(self, evenement: Evenement) -> None:
        trou = self._par_index.get(evenement[REGLE])
        if trou is not None:
            trou.evenement(evenement[T], evenement[FICHIER], evenement[LIGNE])
        elif self.detecteur is not None and evenement[REGLE] < len(self.calcul.profil.rules):
            self._garder(self.detecteur.traiter(evenement))

    def _garder(self, detections: Iterable[Detection]) -> None:
        for d in detections:
            if d.genre == INCOMPLET:
                self.incomplets[d.regle] = self.incomplets.get(d.regle, 0) + 1
                continue
            liste = self.detections.setdefault(d.regle, [])
            if len(liste) < self.calcul.details:
                liste.append(d)

    def verdicts(self, analyse: Any, constats: Optional[Constats]) -> List[Verdict]:
        """Verdicts dans l'ordre des contrôles ; `constats` : ceux de tous les fichiers fusionnés."""
        if self.detecteur is not None:
            self._garder(self.detecteur.fin_de_flux(analyse, self.calcul.demande.jusqua))
        for trou in self.trous.values():
            trou.terminer(self.fin)
        return [self._verdict(c, constats) for c in self.calcul.controles]

    def _verdict(self, c: Controle, constats: Optional[Constats]) -> Verdict:
        v = Verdict(c, OK, 0)
        if c in self.calcul.sur_entrees:
            constat = constats.par_controle[c.name] if constats is not None else ConstatEntree(self.calcul.details)
            v.nombre, v.sans_date = constat.compte, constat.sans_date
            v.cas = [(e[T], e[FICHIER], e[LIGNE], e[5][0]) for e in constat.cas.gardes()]
            v.reste = max(0, v.nombre - v.sans_date - len(v.cas))
        elif c.regle is not None:
            nom = c.regle.name
            v.nombre = self.detecteur.detections.get(nom, 0) if self.detecteur is not None else 0
            v.detections = list(self.detections.get(nom, []))
            v.incomplets = self.incomplets.get(nom, 0)
            v.reste = max(0, v.nombre - len(v.detections))
            if self.detecteur is not None:
                v.pertes = self.detecteur.pertes(c.regle.index)
        trou = self.trous.get(c.name)
        if trou is not None:
            v.trous, v.plus_longs = trou.nombre, trou.plus_longs()
        if c.kind == "forbidden":
            ko = v.nombre > c.seuil
        else:
            ko = v.nombre < c.seuil or v.trous > 0
        # un verdict peut être faux si l'état borné d'une fenêtre ou d'une séquence a perdu des cas :
        # OK d'un « interdit » (cas perdus) ou KO d'un « attendu » (cas perdus qui l'auraient satisfait)
        incertain = v.pertes > 0 and ((c.kind == "forbidden" and not ko) or (c.kind == "required" and ko))
        v.statut = INCERTAIN if incertain else (KO if ko else OK)
        return v


def verifier(analyse: Any) -> List[Verdict]:
    """Verdicts d'une `Analyse` créée avec `preanalyse=` et déjà lue (`lire()` fait).

    Une analyse annulée (`analyse.complet` faux) donne des verdicts partiels : l'appelant doit
    répondre « non conclu » plutôt que les montrer.
    """
    calcul = analyse.calcul_preanalyse
    if calcul is None:
        raise ValueError("l'analyse n'a pas été créée avec une pré-analyse")
    debut, fin = periode_effective(analyse, calcul.demande)
    verificateur = Verificateur(calcul, debut, fin)
    for evenement in analyse.evenements():
        verificateur.traiter(evenement)
    return verificateur.verdicts(analyse, analyse.constats)


def synthese_preanalyse(
    analyse: Any,
    bilan: Any,
    demande: DemandePreanalyse,
    chemin_profil: str,
    sha256: str,
    commande: Optional[List[str]],
    genere_le: str,
) -> SynthesePreanalyse:
    """Verdicts d'une pré-analyse terminée et leur contexte, communs à la CLI et à l'interface.

    `commande` : la ligne de commande à consigner dans la provenance, ou None pour s'en passer (`pre-analyse` en
    texte reste sans en-tête, comme `anomalies`). `genere_le` : date de génération, fournie par l'appelant."""
    synthese = SynthesePreanalyse(
        analyse.profil.name,
        verifier(analyse),
        noms_fichiers_courts(analyse.fichiers),
        cles_des_regles(analyse.profil),
        date_a_millisecondes(analyse.profil),
        periode_effective(analyse, demande),
        bilan.total.entrees,
    )
    if commande is not None:
        # `par_fichier` suit l'ordre de `analyse.fichiers` (un bilan par fichier lu)
        synthese.provenance = construire_provenance(
            commande,
            os.getcwd(),
            chemin_profil,
            sha256,
            analyse.profil.version,
            [(chemin, s.octets_total, s.modifie_ns) for chemin, s in zip(analyse.fichiers, bilan.par_fichier)],
            genere_le,
        )
    return synthese

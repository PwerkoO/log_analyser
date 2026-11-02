"""Résultat par règle de `run` : phase de lecture du flux trié (voir `execution` pour la phase de lecture des fichiers).

`Analyse.evenements()` rend un flux unique, trié, où se mêlent les événements de toutes les règles
choisies. `run` les affiche règle par règle : le flux est consommé **une seule fois** et réparti dans une
suite par règle (`Repartition`), chacune déjà triée, puis chaque section est produite à son tour :
  - règle d'entrée : les `Trouvaille` de sa suite (le total exact vient de `Retenues`, donc `limite` arrête la
    lecture sans rien perdre) ;
  - fenêtre ou séquence : un `Detecteur` propre à la règle lit sa suite. Il rend les mêmes détections que le
    `Detecteur` de toutes les règles : les fenêtres sont indépendantes, et l'état d'une séquence ne dépend que
    de ses propres événements (`traiter` expire ses attentes avant chaque ajout).
Une seule règle : pas de répartition, les sections lisent le flux directement.

Mémoire bornée : un tampon de `BLOC_REPARTITION` événements par règle au plus, le reste sur disque.
Disque : au pic, environ deux fois les événements (les suites des fichiers, puis celles des règles).
"""
import os
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Sequence, Tuple, Union

from analyseur_logs.anomalies import Detecteur
from analyseur_logs.detection import INCOMPLET, Detection
from analyseur_logs.execution import CalculExecution
from analyseur_logs.moteur import REGLE, Evenement
from analyseur_logs.ordre import Analyse
from analyseur_logs.recherche import Trouvaille
from analyseur_logs.suites import DossierSession, EcrivainSuite, Suite, lire_suite

BLOC_REPARTITION = 2048
Element = Union[Trouvaille, Detection]


class Repartition:
    """Répartit un flux trié en une suite triée par règle (index de règle -> événements)."""

    def __init__(self, session: DossierSession, indices: Sequence[int]) -> None:
        self._session = session
        self._tampons = {i: [] for i in indices}   # type: Dict[int, List[Evenement]]
        self._ecrivains = {}   # type: Dict[int, EcrivainSuite]
        self._suites = {}   # type: Dict[int, Suite]

    def ajouter(self, evenement: Evenement) -> None:
        tampon = self._tampons.get(evenement[REGLE])
        if tampon is None:
            return
        tampon.append(evenement)
        if len(tampon) >= BLOC_REPARTITION:
            self._vider(evenement[REGLE])

    def _vider(self, index: int) -> None:
        ecrivain = self._ecrivains.get(index)
        if ecrivain is None:
            ecrivain = self._ecrivains[index] = EcrivainSuite(self._session.nouveau("run"))
        ecrivain.ecrire(self._tampons[index])
        self._tampons[index] = []

    def terminer(self) -> None:
        for index, ecrivain in self._ecrivains.items():
            self._suites[index] = ecrivain.fermer()
        self._ecrivains = {}

    def abandonner(self) -> None:
        for ecrivain in self._ecrivains.values():
            ecrivain.abandonner()

    def lire(self, index: int) -> Iterator[Evenement]:
        """Événements de la règle, dans l'ordre : ceux du disque puis ceux restés en mémoire."""
        suite = self._suites.get(index)
        if suite is not None:
            yield from lire_suite(suite)
        yield from self._tampons.get(index, [])

    def oublier(self, index: int) -> None:
        """Libère la règle (suite supprimée) une fois sa section lue."""
        suite = self._suites.pop(index, None)
        self._tampons[index] = []
        if suite is not None:
            try:
                os.remove(suite.chemin)
            except OSError:
                pass   # le dossier de session sera supprimé en fin d'analyse


@dataclass
class Section:
    """Résultat d'une règle. `elements` se consomme une fois ; `total` (et le reste) est exact quand il est épuisé."""
    regle: str
    genre: str                                  # "entry", "window" ou "sequence"
    elements: Iterator[Element] = field(default_factory=lambda: iter(()))
    total: int = 0                              # entrées retenues, ou détections
    incomplets: int = 0                         # séquences : attentes sans suite à la fin des fichiers (non comptées)
    sans_date: int = 0                          # règles d'entrée : retenues mais sans date valide (non listées)
    limite_atteinte: bool = False               # `limite` a coupé la liste : total > éléments rendus
    pertes: int = 0                             # fenêtre / séquence : groupes évincés ou attentes débordées


def sections(analyse: Analyse, calcul: CalculExecution, jusqua: Optional[int] = None,
             limite: Optional[int] = None, garder: int = 2, sans_incomplets: bool = False) -> Iterator[Section]:
    """Sections dans l'ordre de `calcul.demande.regles`. `analyse` est lue (`lire()` fait) et son flux
    d'événements n'est consommé qu'ici. `limite` : éléments rendus au plus par section (les totaux restent exacts)."""
    par_nom = {r.name: r for r in calcul.profil.rules}
    noms = calcul.demande.regles
    indices = [par_nom[n].index for n in noms]
    repartition = None  # type: Optional[Repartition]
    if len(noms) > 1:
        repartition = Repartition(analyse.session, indices)
        try:
            for evenement in analyse.evenements():
                repartition.ajouter(evenement)
            repartition.terminer()
        except BaseException:
            repartition.abandonner()
            raise
    flux_unique = analyse.evenements() if repartition is None else None
    try:
        for nom in noms:
            regle = par_nom[nom]
            if repartition is not None:
                source = repartition.lire(regle.index)
            else:
                source = flux_unique if flux_unique is not None else iter(())
            section = (_section_entree(analyse, calcul, regle.name, source, limite) if regle in calcul.regles_entree
                       else _section_multi(analyse, calcul, regle, source, jusqua, limite, garder, sans_incomplets))
            yield section
            if repartition is not None:
                repartition.oublier(regle.index)
    finally:
        if flux_unique is not None:
            flux_unique.close()


def _section_entree(analyse: Analyse, calcul: CalculExecution, nom: str, source: Iterator[Evenement],
                    limite: Optional[int]) -> Section:
    retenues = analyse.retenues
    total = retenues.par_regle[nom] if retenues is not None else 0
    section = Section(nom, "entry", total=total, sans_date=retenues.sans_date[nom] if retenues is not None else 0,
                      limite_atteinte=limite is not None and total > limite)
    if calcul.demande.compter:
        return section
    decoder = calcul.recherche.decoder

    def elements() -> Iterator[Element]:
        rendus = 0
        for evenement in source:
            if limite is not None and rendus >= limite:
                return   # le total est exact (Retenues) : inutile de lire le reste
            rendus += 1
            yield decoder(evenement)
    section.elements = elements()
    return section


def _section_multi(analyse: Analyse, calcul: CalculExecution, regle: object, source: Iterator[Evenement],
                   jusqua: Optional[int], limite: Optional[int], garder: int, sans_incomplets: bool) -> Section:
    nom = getattr(regle, "name")
    section = Section(nom, getattr(regle, "kind"))
    detecteur = Detecteur(calcul.profil, [nom], garder)

    def elements() -> Iterator[Element]:
        rendus = 0

        def passer(detections: Iterator[Detection]) -> Iterator[Detection]:
            nonlocal rendus
            for d in detections:
                if d.genre == INCOMPLET:
                    section.incomplets += 1
                    if sans_incomplets:
                        continue
                if limite is not None and rendus >= limite:
                    section.limite_atteinte = True
                    continue   # on compte quand même : le total reste exact
                rendus += 1
                yield d

        for evenement in source:
            yield from passer(iter(detecteur.traiter(evenement)))
        yield from passer(detecteur.fin_de_flux(analyse, jusqua, False))
        section.total = detecteur.detections.get(nom, 0)
        section.incomplets = detecteur.incomplets.get(nom, 0)
        section.pertes = detecteur.pertes(getattr(regle, "index"))
        if limite is not None and section.total > limite:
            section.limite_atteinte = True
    section.elements = elements()
    return section


def compter(analyse: Analyse, calcul: CalculExecution, jusqua: Optional[int] = None,
            sans_incomplets: bool = False) -> List[Section]:
    """Un `Section` par règle, sans liste (`--count`) : entrées retenues, détections et incomplets, exacts."""
    resultat = []  # type: List[Section]
    par_nom = {r.name: r for r in calcul.profil.rules}
    detecteur = Detecteur(calcul.profil, [r.name for r in calcul.regles_multi]) if calcul.regles_multi else None
    if detecteur is not None:
        for evenement in analyse.evenements():
            detecteur.traiter(evenement)
        for _ in detecteur.fin_de_flux(analyse, jusqua, sans_incomplets):
            pass
    for nom in calcul.demande.regles:
        regle = par_nom[nom]
        if regle in calcul.regles_entree:
            resultat.append(_section_entree(analyse, calcul, nom, iter(()), None))
        else:
            assert detecteur is not None
            resultat.append(Section(nom, regle.kind, total=detecteur.detections.get(nom, 0),
                                    incomplets=detecteur.incomplets.get(nom, 0),
                                    pertes=detecteur.pertes(regle.index)))
    return resultat

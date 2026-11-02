"""Recherche d'entrées : critère validé, étape de collecte du moteur, décodage des résultats.

Une recherche est une **étape de collecte ajoutée en dernier au pipeline du moteur** : elle voit
l'entrée après toutes les règles (donc avec tous les champs extraits) et émet un événement par
entrée retenue, `(t, fichier, lineno, len(profil.rules), 0, valeurs)`. L'index de règle
`len(profil.rules)` est réservé aux recherches : le tri externe, la fusion et le parallélisme de
`ordre` s'appliquent sans changement. Rien n'est gardé en mémoire par l'étape.

`DemandeRecherche` est faite de données simples (picklable : chaque processus fils la recompile
contre son profil). Le critère se valide avec `config.valider_selection` : mêmes règles, mêmes
messages que le JSON du profil.

Sémantique du critère : ET entre `match` et `rules` ; les règles se combinent en OU. Une règle
choisie est **réévaluée** sur l'entrée complète (sa condition `match`), pas lue dans les
compteurs du moteur : les champs visibles sont ceux de fin de pipeline. Une entrée sans date
valide ne peut pas être placée dans le temps : elle n'est pas retenue, mais comptée dans
`Statistiques.sans_date`. Une entrée au niveau invalide, mais à la date valide, est retenue.
"""
import datetime
import heapq
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation, Profil, Selection, valider_selection
from analyseur_logs.matchers import compiler
from analyseur_logs.moteur import Evenement, Sortie, horodatage_de, microsecondes
from analyseur_logs.parser import LONGUEUR_EXTRAIT, Entree, Statistiques

CHAMP_PAR_DEFAUT = "_line"   # sans champ demandé ni préréglage du profil : première ligne de l'entrée
Etape = Callable[[Entree], bool]


@dataclass(frozen=True)
class DemandeRecherche:
    """Critère brut d'une recherche (CLI ou interface), avant validation contre un profil."""
    match: Optional[Dict[str, Any]] = None   # nœud de matcher (JSON décodé)
    regles: Tuple[str, ...] = ()             # noms de règles d'entrée, en OU
    champs: Tuple[str, ...] = ()             # champs affichés ; vide : préréglage du profil, sinon première ligne
    depuis: Optional[int] = None             # microsecondes depuis 1970, borne incluse
    jusqua: Optional[int] = None             # microsecondes depuis 1970, borne exclue
    limite: Optional[int] = None             # chaque fichier ne garde que ses `limite` plus anciens résultats
    compter: bool = False                    # seul le nombre de résultats compte : rien n'est gardé, trié ni écrit

    def donnees(self) -> Dict[str, Any]:
        """Objet à valider par `config.valider_selection`."""
        d = {}  # type: Dict[str, Any]
        if self.match is not None:
            d["match"] = self.match
        if self.regles:
            d["rules"] = list(self.regles)
        if self.champs:
            d["fields"] = list(self.champs)
        return d


@dataclass(frozen=True)
class Trouvaille:
    t: int                           # microsecondes depuis 1970
    fichier: int                     # index du fichier dans l'analyse
    lineno: int                      # première ligne de l'entrée
    valeurs: Tuple[Any, ...]         # une par champ affiché (None si absent ou invalide) ; dates en datetime

    @property
    def horodatage(self) -> datetime.datetime:
        return horodatage_de(self.t)


class Recherche:
    """Demande compilée contre un profil : un objet par processus (les prédicats ne se transmettent pas)."""

    def __init__(self, profil: Profil, demande: DemandeRecherche) -> None:
        self.demande = demande
        if profil.timestamp_field is None:
            raise ErreurConfig("recherche", [ErreurValidation(
                "(profil)", "la recherche classe les résultats par date : le profil doit avoir un "
                "timestamp_field (groupe « date » typé date, ou clé timestamp_field)")])
        self.selection = valider_selection(profil, demande.donnees(), "recherche")   # ErreurConfig
        self.index_regle = len(profil.rules)
        self.champs = self.selection.champs or (CHAMP_PAR_DEFAUT,)
        self.types = tuple(profil.champs[nom].type.nom for nom in self.champs)
        self.predicat = predicat_de_selection(self.selection)

    def lecteurs(self) -> Tuple[Callable[[Entree], Any], ...]:
        """Un lecteur par champ affiché (valeur d'événement : voir `_lecteur`) ; réutilisé par `execution`."""
        return tuple(_lecteur(nom, type_) for nom, type_ in zip(self.champs, self.types))

    # -- côté moteur

    def etape(self, stats: Statistiques, sortie: Sortie, fichier: int,
              temps: Callable[[Entree], int]) -> Etape:
        """Étape de collecte d'un fichier (voir `moteur.Moteur`, paramètre `collecte`)."""
        predicat, index = self.predicat, self.index_regle
        lecteurs = self.lecteurs()
        depuis, jusqua = self.demande.depuis, self.demande.jusqua
        bornee = depuis is not None or jusqua is not None

        def collecter(e: Entree) -> bool:
            if predicat is not None and not predicat(e):
                return False
            if e.horodatage is None:
                stats.sans_date += 1
                return False
            t = temps(e)
            if bornee and ((depuis is not None and t < depuis) or (jusqua is not None and t >= jusqua)):
                return False
            sortie((t, fichier, e.lineno, index, 0, tuple([lire(e) for lire in lecteurs])))
            stats.evenements += 1
            return False   # une recherche ne compte pas comme une sélection de règle
        return collecter

    # -- côté affichage

    def decoder(self, evenement: Evenement) -> Trouvaille:
        """Événement de recherche -> `Trouvaille` (les dates redeviennent des `datetime`)."""
        cle = evenement[5]
        valeurs = tuple([horodatage_de(v) if type_ == "date" and v is not None else v
                         for v, type_ in zip(cle, self.types)])
        return Trouvaille(evenement[0], evenement[1], evenement[2], valeurs)


class Limiteur:
    """Les `n` plus anciens événements d'un fichier, en mémoire bornée (tas) : rien ne va sur disque.

    Un fichier peut être dans le désordre : on garde donc les `n` plus petits de `(t, ligne)` vus,
    pas les `n` premiers. Pour obtenir les `n` plus anciens de plusieurs fichiers, il suffit de
    garder les `n` plus anciens de chacun puis de fusionner.
    """

    def __init__(self, n: int) -> None:
        self.n = n
        self._tas = []  # type: List[Tuple[Tuple[int, int, int], Evenement]]   # clés négées : racine = le plus récent

    def ajouter(self, evenement: Evenement) -> None:
        cle = (-evenement[0], -evenement[1], -evenement[2])   # unique : l'événement n'est jamais comparé
        if len(self._tas) < self.n:
            heapq.heappush(self._tas, (cle, evenement))
        elif cle > self._tas[0][0]:
            heapq.heapreplace(self._tas, (cle, evenement))

    def gardes(self) -> List[Evenement]:
        """Événements gardés, du plus ancien au plus récent."""
        return [e for _, e in sorted(self._tas, reverse=True)]


def predicat_de_selection(selection: Selection) -> Optional[Callable[[Entree], bool]]:
    """ET entre le matcher et le OU des règles choisies ; None si aucun critère."""
    parties = []  # type: List[Callable[[Entree], bool]]
    if selection.match is not None:
        parties.append(compiler(selection.match))
    if selection.regles:
        regles = tuple(compiler(r.match) for r in selection.regles)
        parties.append(regles[0] if len(regles) == 1 else (lambda e: any(p(e) for p in regles)))
    if not parties:
        return None
    if len(parties) == 1:
        return parties[0]
    premier, second = parties
    return lambda e: premier(e) and second(e)


def _lecteur(nom: str, type_: str) -> Callable[[Entree], Any]:
    """Valeur d'un champ pour l'événement : scalaire marshal-able, texte tronqué, date en microsecondes."""
    if nom == "_line":
        return lambda e: e.lignes[0][:LONGUEUR_EXTRAIT]
    if nom == "_lineno":
        return lambda e: e.lineno
    if type_ == "date":
        def date(e: Entree) -> Optional[int]:
            v = e.champs.get(nom)
            return None if v is None else microsecondes(v)
        return date
    if type_ == "str":
        def texte(e: Entree) -> Optional[str]:
            v = e.champs.get(nom)
            return None if v is None else v[:LONGUEUR_EXTRAIT]
        return texte
    return lambda e: e.champs.get(nom)

"""Règles de fenêtre : N entrées en T secondes, par groupe (docs/grammaire.md §4).

Logique pure : `Fenetre.ajouter` reçoit les événements d'**une** règle dans l'ordre global du flux
trié (`ordre`) et rend une `Detection` quand le groupe atteint `count` entrées dans `within`.
Le temps vient des événements (horodatage du log), jamais de l'horloge système.

Sémantique : les bornes sont incluses (deux entrées à exactement `within` d'écart restent dans la
même fenêtre) ; après une détection le groupe repart de zéro (pas de recouvrement).

Mémoire : au plus `max_groups` groupes de moins de `count` entrées. Une détection ne garde que sa première
et sa dernière entrée (`garder`) : `Detection.nombre` donne le total. Sans cela, `report` qui garde
`max_detections` détections par règle retiendrait `max_detections × count` entrées. Un groupe inactif depuis plus
de `within` est retiré sans bruit (rien n'est perdu : il serait vide). Un groupe actif évincé
parce que `max_groups` est atteint perd son comptage partiel : c'est compté dans `evictions`.
"""

import datetime
from collections import OrderedDict, deque
from typing import Any, Deque, List, Optional, Tuple

from analyseur_logs.config import RegleFenetre
from analyseur_logs.detection import RAFALE, Detection, Entree

UNE_MICROSECONDE = datetime.timedelta(microseconds=1)


def microsecondes_de(duree: datetime.timedelta) -> int:
    return duree // UNE_MICROSECONDE


GARDER_EXTREMITES = 2  # une détection garde sa première et sa dernière entrée
GARDER_TOUT = 0  # toutes les entrées (flux écrit au fil de l'eau)
GARDER_DETAILS = 100  # `report --details` et l'interface : entrées gardées par rafale (99 premières + la dernière)


class Fenetre:
    def __init__(self, regle: RegleFenetre, garder: int = GARDER_EXTREMITES) -> None:
        self.regle = regle
        self.garder = garder
        self.count = regle.count
        self.within = microsecondes_de(regle.within)
        self.max_groups = regle.max_groups
        self.evictions = 0
        # clé -> [t de la dernière entrée, entrées dans la fenêtre] ; l'ordre est celui de l'activité
        self._groupes = OrderedDict()  # type: OrderedDict[Tuple[Any, ...], List[Any]]

    def __len__(self) -> int:
        return len(self._groupes)

    def ajouter(self, t: int, fichier: int, lineno: int, cle: Tuple[Any, ...]) -> Optional[Detection]:
        groupes = self._groupes
        limite = t - self.within
        while groupes:  # groupes inactifs : tête de l'OrderedDict = activité la plus ancienne
            cle_ancienne = next(iter(groupes))
            if groupes[cle_ancienne][0] >= limite:
                break
            del groupes[cle_ancienne]
        groupe = groupes.get(cle)
        if groupe is None:
            if len(groupes) >= self.max_groups:
                groupes.popitem(last=False)
                self.evictions += 1
            entrees = deque()  # type: Deque[Entree]
            groupe = groupes[cle] = [t, entrees]
        else:
            groupes.move_to_end(cle)
            entrees = groupe[1]
            while entrees and entrees[0][0] < limite:
                entrees.popleft()
        groupe[0] = t
        entrees.append((t, fichier, lineno))
        if len(entrees) < self.count:
            return None
        toutes = tuple(entrees)
        # `garder` entrées au plus : les `garder - 1` premières et la dernière
        gardees = toutes[: self.garder - 1] + toutes[-1:] if 0 < self.garder < len(toutes) else toutes
        detection = Detection(
            self.regle.name,
            self.regle.index,
            RAFALE,
            toutes[0][0],
            t,
            cle,
            gardees,
            len(toutes) if len(gardees) < len(toutes) else 0,
        )
        entrees.clear()
        return detection

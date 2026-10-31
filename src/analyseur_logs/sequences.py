"""Règles de séquence : A suivi de B, ou A sans B, par clé de corrélation (docs/grammaire.md §5).

Logique pure : `Sequence` reçoit les événements d'**une** règle dans l'ordre global du flux trié.
Un événement porte un rôle (bit 1 = `first`, bit 2 = `then`, 3 = les deux) et la clé `correlate`.
B solde le plus ancien A de même clé (FIFO). Un B à exactement `within` de A le solde ; un A
n'expire que si `t > t_A + within`.

Les expirations ne dépendent pas des événements de la règle seule : le `Detecteur`
(`anomalies`) les déclenche à chaque événement du flux, toutes règles confondues, en appelant
`echeance()` puis `expirer_un()`, ce qui donne les manques dans l'ordre chronologique. Comme
`within` est fixe par règle et le flux trié, l'ordre d'insertion est l'ordre des échéances :
pas de tas.

Mémoire : au plus `max_pending` A en attente ; le plus ancien est retiré, et compté dans
`debordements`, quand il faut faire de la place.
"""
from collections import OrderedDict, deque
from typing import Any, Deque, Dict, Iterator, Optional, Tuple

from analyseur_logs.config import RegleSequence
from analyseur_logs.detection import INCOMPLET, MANQUE, SUIVI, Detection, Entree
from analyseur_logs.windows import microsecondes_de

ROLE_FIRST, ROLE_THEN = 1, 2


class Sequence:
    def __init__(self, regle: RegleSequence) -> None:
        self.regle = regle
        self.manque = regle.mode == "missing"
        self.within = microsecondes_de(regle.within)
        self.max_pending = regle.max_pending
        self.debordements = 0
        self.then_seuls = 0      # B sans A en attente
        self._attente = OrderedDict()  # type: OrderedDict[Entree, Tuple[Any, ...]]   # A -> clé, par ordre d'échéance
        self._par_cle = {}  # type: Dict[Tuple[Any, ...], Deque[Entree]]             # clé -> A en attente (FIFO)

    def __len__(self) -> int:
        return len(self._attente)

    def echeance(self) -> Optional[int]:
        """Échéance (µs) du plus ancien A en attente : il expire dès qu'un événement est strictement après."""
        for a in self._attente:
            return a[0] + self.within
        return None

    def expirer_un(self) -> Optional[Detection]:
        """Retire le plus ancien A (son délai est écoulé) ; en mode `missing` c'est un manque."""
        a, cle = self._attente.popitem(last=False)
        self._retirer_de_la_file(a, cle)
        if not self.manque:
            return None
        return Detection(self.regle.name, self.regle.index, MANQUE, a[0], a[0] + self.within, cle, (a,))

    def incomplets(self) -> Iterator[Detection]:
        """En fin de flux, les A encore dans leur délai (mode `missing` seulement), du plus ancien au plus récent."""
        if not self.manque:
            return
        for a, cle in self._attente.items():
            yield Detection(self.regle.name, self.regle.index, INCOMPLET, a[0], a[0] + self.within, cle, (a,))

    def ajouter(self, t: int, fichier: int, lineno: int, role: int, cle: Tuple[Any, ...]) -> Optional[Detection]:
        """Traite un événement (les expirations sont déjà faites). Rend une détection « suivi » éventuelle."""
        detection = None
        if role & ROLE_THEN:
            file = self._par_cle.get(cle)
            if file:
                a = file.popleft()
                del self._attente[a]
                if not file:
                    del self._par_cle[cle]
                if not self.manque:
                    detection = Detection(self.regle.name, self.regle.index, SUIVI, a[0], t, cle,
                                          (a, (t, fichier, lineno)))
            else:
                self.then_seuls += 1
        if role & ROLE_FIRST:
            if len(self._attente) >= self.max_pending:
                ancien, cle_ancienne = self._attente.popitem(last=False)
                self._retirer_de_la_file(ancien, cle_ancienne)
                self.debordements += 1
            a = (t, fichier, lineno)
            self._attente[a] = cle
            file = self._par_cle.get(cle)
            if file is None:
                file = self._par_cle[cle] = deque()
            file.append(a)
        return detection

    def _retirer_de_la_file(self, a: Entree, cle: Tuple[Any, ...]) -> None:
        file = self._par_cle[cle]
        file.popleft()   # le plus ancien A de la clé est aussi le plus ancien de la file
        if not file:
            del self._par_cle[cle]

"""Arrêt propre sur SIGTERM et SIGHUP (coupure de session MobaXterm, `kill`, arrêt de la machine).

Sans gestionnaire, ces signaux tuent le processus sans exécuter aucun `finally` : le dossier temporaire
du tri reste sur le disque. `arret_sur_signal` transforme le signal en exception `ArretSignal`, qui
remonte par les `with` et `finally` existants (suppression du dossier temporaire, arrêt des processus
fils, suppression du rapport à moitié écrit) ; `main` la traduit en code de sortie `128 + n`.

`ArretSignal` hérite de `BaseException` : le filet `except Exception` de la CLI ne doit pas l'avaler.
Les gestionnaires ne s'installent que dans le thread principal (`signal.signal` l'exige) : une
interface graphique qui lance l'analyse dans un thread s'annule par son `threading.Event`, pas par signal.
"""

import contextlib
import signal
import threading
from typing import Any, Dict, Iterator, Optional, Sequence


class ArretSignal(BaseException):
    """Le processus a reçu un signal d'arrêt (SIGTERM, SIGHUP) : nettoyer puis sortir avec `code`."""

    def __init__(self, numero: int) -> None:
        super().__init__(numero)
        self.numero = numero

    @property
    def nom(self) -> str:
        try:
            return signal.Signals(self.numero).name
        except ValueError:
            return "signal %d" % self.numero

    @property
    def code(self) -> int:
        return 128 + self.numero


def signaux_d_arret() -> Sequence[int]:
    """SIGTERM, et SIGHUP quand le système le connaît (absent hors POSIX)."""
    return [n for n in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if n is not None]


class _Report:
    """État de `signaux_differes` ; lu et écrit par le thread principal seulement."""

    actif = False
    recu = None  # type: Optional[int]


@contextlib.contextmanager
def signaux_differes() -> Iterator[None]:
    """Dans le bloc, un signal d'arrêt est retenu ; `ArretSignal` n'est levée qu'à la sortie.

    Pour une suite d'étapes à ne pas couper en deux, courte : lancer un processus fils et le noter. Sans effet
    hors du thread principal ou sans `arret_sur_signal` autour. Ne s'imbrique pas. Si le bloc échoue aussi, le signal
    l'emporte (l'erreur reste en `__context__`)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    _Report.actif = True
    try:
        yield
    finally:
        _Report.actif = False
        recu, _Report.recu = _Report.recu, None
        if recu is not None:
            raise ArretSignal(recu)


@contextlib.contextmanager
def arret_sur_signal(signaux: Optional[Sequence[int]] = None) -> Iterator[None]:
    """Dans le bloc, ces signaux lèvent `ArretSignal` dans le thread principal.

    Un signal déjà ignoré au départ (`nohup`) le reste. Dès le premier signal, les suivants sont ignorés :
    une coupure de terminal en envoie souvent deux, et un nettoyage interrompu laisserait des orphelins.
    Les anciens gestionnaires sont restaurés à la sortie.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    numeros = list(signaux_d_arret() if signaux is None else signaux)
    anciens = {}  # type: Dict[int, Any]

    def gestionnaire(numero: int, cadre: Any) -> None:
        for n in numeros:
            signal.signal(n, signal.SIG_IGN)
        if _Report.actif:
            _Report.recu = numero
            return
        raise ArretSignal(numero)

    try:
        for n in numeros:
            precedent = signal.getsignal(n)
            if precedent == signal.SIG_IGN:
                continue
            anciens[n] = signal.SIG_DFL if precedent is None else precedent  # None : posé hors de Python
            signal.signal(n, gestionnaire)
        yield
    finally:
        for n, precedent in anciens.items():
            signal.signal(n, precedent)

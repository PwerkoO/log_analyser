"""Arrêt propre sur SIGTERM et SIGHUP (coupure de session MobaXterm, `kill`, arrêt de la machine).

Sans gestionnaire, ces signaux tuent le processus sans exécuter aucun `finally` : le dossier temporaire
du tri reste sur le disque. `arret_sur_signal` transforme le signal en exception `ArretSignal`, qui
remonte par les `with` et `finally` existants (suppression du dossier temporaire, arrêt des processus
fils, suppression du rapport à moitié écrit) ; `main` la traduit en code de sortie `128 + n`.

`ArretSignal` hérite de `BaseException` : le filet `except Exception` de la CLI ne doit pas l'avaler.
Les gestionnaires ne s'installent que dans le thread principal (`signal.signal` l'exige) : une
interface graphique qui lance l'analyse dans un thread s'annule par son `threading.Event`, pas par signal.
Cette interface utilise `drapeau_sur_signal` : le signal pose seulement l'`Event` (une exception levée
dans la boucle de Tk serait avalée par `report_callback_exception`), et la fenêtre annule puis se ferme.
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
        raise ArretSignal(numero)

    try:
        for n in numeros:
            precedent = signal.getsignal(n)
            if precedent == signal.SIG_IGN:
                continue
            anciens[n] = signal.SIG_DFL if precedent is None else precedent   # None : posé hors de Python
            signal.signal(n, gestionnaire)
        yield
    finally:
        for n, precedent in anciens.items():
            signal.signal(n, precedent)


class SignalRecu:
    """Le dernier signal d'arrêt reçu par `drapeau_sur_signal` (`numero` est None tant qu'aucun n'est arrivé)."""

    def __init__(self) -> None:
        self.numero = None  # type: Optional[int]

    @property
    def nom(self) -> str:
        return "" if self.numero is None else ArretSignal(self.numero).nom


@contextlib.contextmanager
def drapeau_sur_signal(evenement: threading.Event, signaux: Optional[Sequence[int]] = None,
                       interruption: bool = True) -> Iterator[SignalRecu]:
    """Dans le bloc, ces signaux (SIGTERM, SIGHUP, et SIGINT si `interruption`) posent `evenement` au lieu
    de lever une exception ; le bloc rend un `SignalRecu` qui dit lequel est arrivé.

    Pour une interface qui consulte l'événement à intervalle régulier. Comme pour `arret_sur_signal`, un
    signal déjà ignoré au départ le reste, les anciens gestionnaires sont restaurés à la sortie, et rien
    n'est installé hors du thread principal.
    """
    recu = SignalRecu()
    if threading.current_thread() is not threading.main_thread():
        yield recu
        return
    numeros = list(signaux_d_arret() if signaux is None else signaux)
    if interruption and signal.SIGINT not in numeros:
        numeros.append(signal.SIGINT)
    anciens = {}  # type: Dict[int, Any]

    def gestionnaire(numero: int, cadre: Any) -> None:
        if recu.numero is None:
            recu.numero = numero
        evenement.set()

    try:
        for n in numeros:
            precedent = signal.getsignal(n)
            if precedent == signal.SIG_IGN:
                continue
            anciens[n] = signal.SIG_DFL if precedent is None else precedent
            signal.signal(n, gestionnaire)
        yield recu
    finally:
        for n, precedent in anciens.items():
            signal.signal(n, precedent)

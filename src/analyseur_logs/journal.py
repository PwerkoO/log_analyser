"""Journal facultatif d'une exécution (`--log FICHIER`, `--debug`) : durées par phase, débordements sur
disque, avertissements. Logique pure autour du module `logging` de la stdlib.

La bibliothèque journalise toujours sur le logger `analyseur_logs` (muet par défaut : `NullHandler`) ; seule
la CLI ajoute un gestionnaire. Les processus de lecture (spawn) ne journalisent pas : leurs durées remontent
dans `ResultatFichier` et c'est le parent qui écrit.
"""
import logging
import sys
from typing import Optional, TextIO

NOM = "analyseur_logs"
FORMAT = "%(asctime)s %(levelname)s %(message)s"
FORMAT_DATE = "%Y-%m-%d %H:%M:%S"


class _SansTrace:
    """Mélangé à un gestionnaire : un échec d'écriture (disque plein...) donne un seul message français, jamais
    la trace brute « --- Logging error --- » de `logging`."""
    _signale = False

    def handleError(self, record: logging.LogRecord) -> None:
        if not self._signale:
            self._signale = True
            try:
                print("attention : le journal n'est plus écrit (erreur d'écriture)", file=sys.stderr)
            except (OSError, ValueError):
                pass


class _Fichier(_SansTrace, logging.FileHandler):
    pass


class _Flux(_SansTrace, logging.StreamHandler):  # type: ignore[type-arg]
    pass


def journal() -> logging.Logger:
    return logging.getLogger(NOM)


def configurer_journal(chemin: Optional[str], debug: bool, flux_erreur: Optional[TextIO] = None
                       ) -> Optional[logging.Handler]:
    """Branche le journal : fichier `chemin` (ouvert en ajout, UTF-8) ou, avec `debug` seul, la sortie d'erreur.

    Niveau INFO, ou DEBUG avec `debug`. Rend le gestionnaire à passer à `fermer_journal` (`None` : rien à
    faire). Lève `OSError` si le fichier ne peut pas être ouvert."""
    if chemin is None and not debug:
        return None
    if chemin is not None:
        gestionnaire = _Fichier(chemin, mode="a", encoding="utf-8")  # type: logging.Handler
    else:
        gestionnaire = _Flux(flux_erreur if flux_erreur is not None else sys.stderr)
        # les erreurs sont déjà dites à l'utilisateur sur cette même sortie : pas de doublon horodaté
        gestionnaire.addFilter(lambda enregistrement: enregistrement.levelno < logging.ERROR)
    gestionnaire.setFormatter(logging.Formatter(FORMAT, FORMAT_DATE))
    logger = journal()
    logger.addHandler(gestionnaire)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    return gestionnaire


def fermer_journal(gestionnaire: Optional[logging.Handler]) -> None:
    """Retire et ferme le gestionnaire ; remet le logger dans son état muet."""
    if gestionnaire is None:
        return
    logger = journal()
    logger.removeHandler(gestionnaire)
    try:
        gestionnaire.close()
    except OSError:
        pass
    logger.setLevel(logging.NOTSET)
    logger.propagate = True


def secondes(debut: float, fin: float) -> str:
    return "%.1f s" % max(0.0, fin - debut)


def debit(octets: int, duree: float) -> str:
    """« 40.6 Mo/s » ; « — » si la durée est nulle."""
    if duree <= 0:
        return "—"
    return "%.1f Mo/s" % (octets / duree / 1e6)

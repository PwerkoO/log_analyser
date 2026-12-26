"""Sentinelle : analyse de logs en ligne de commande et interface web locale (bibliothèque standard seulement)."""

import logging
import sys
from typing import Optional, Sequence

PYTHON_MINIMUM = (3, 12)  # cible : Python 3.12.7 (VM) ; vérifié ici, avant tout autre module du paquet
if sys.version_info < PYTHON_MINIMUM:
    sys.exit(
        "sentinelle demande Python %d.%d ou plus récent (ici %s)."
        % (PYTHON_MINIMUM + (".".join(str(n) for n in sys.version_info[:3]),))
    )

PYTHON_CIBLE = (3, 12)  # écrit et vérifié pour cette version : une autre est acceptée mais signalée


def avertissement_python(version: Sequence[int | str]) -> Optional[str]:
    """Message si `version` (comme `sys.version_info`) n'est pas la cible ; None pour un 3.12.x."""
    if tuple(version[:2]) == PYTHON_CIBLE:
        return None
    return (
        "Python %s : l'outil est écrit et vérifié pour Python %d.%d (celui de la VM) ; lancez-le avec "
        "python%d.%d" % ((".".join(str(n) for n in version[:3]),) + PYTHON_CIBLE + PYTHON_CIBLE)
    )


__version__ = "0.10.0"  # majeur.mineur.correctif ; 1.0.0 à la livraison

# Sans gestionnaire, le journal « lastResort » de logging écrirait les avertissements sur la sortie d'erreur :
# la bibliothèque reste muette tant que la CLI n'a pas configuré --log.
logging.getLogger("analyseur_logs").addHandler(logging.NullHandler())

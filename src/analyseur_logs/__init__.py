"""Analyseur de logs en ligne de commande (bibliothèque standard seulement)."""
import logging

__version__ = "0.10.0"   # majeur.mineur.correctif ; 1.0.0 à la livraison

# Sans gestionnaire, le journal « lastResort » de logging écrirait les avertissements sur la sortie d'erreur :
# la bibliothèque reste muette tant que la CLI n'a pas configuré --log.
logging.getLogger("analyseur_logs").addHandler(logging.NullHandler())

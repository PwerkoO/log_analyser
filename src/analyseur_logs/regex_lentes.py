"""Repère les regex qui peuvent devenir extrêmement lentes (ReDoS) sur certaines lignes.

Le module `re` n'a pas de délai d'expiration : un motif comme `(\\w+\\s?)+$` appliqué à une ligne qui
ne correspond pas peut prendre un temps exponentiel et figer un processus. Cette vérification est une
**heuristique** (des faux positifs sont possibles, par exemple `(?:[^,]*,)+`) : elle ne sert qu'à
avertir au chargement du profil, jamais à refuser un motif.

Cas signalé : une répétition non bornée (`*`, `+`, `{n,}`) dont le corps contient lui-même une
répétition non bornée : `(a+)+`, `(\\w+\\s?)+`, `(.*,)*`. Les alternatives qui se recouvrent, comme
`(a|aa)+`, ne sont pas repérées : le module `re` les réécrit avant que l'arbre soit lisible.

L'analyse lit l'arbre de `re` (`re._parser`) ; toute surprise
(version différente, motif très profond) donne « pas de risque connu » : la vérification ne doit jamais
empêcher de charger un profil.
"""
from typing import Any, Optional

try:
    from re import _parser as _arbre  # type: ignore[attr-defined]
except ImportError:   # module privé de `re` : absent ou renommé dans un autre Python, l'outil doit se charger
    _arbre = None

IMBRIQUES = ("quantificateurs imbriqués (une répétition non bornée dans un groupe lui-même répété) : "
             "risque de lenteur extrême sur certaines lignes")


def risque_redos(motif: str, flags: int = 0) -> Optional[str]:
    """Message décrivant le risque, ou `None` si aucun cas connu n'est trouvé."""
    if _arbre is None:
        return None
    try:
        arbre = _arbre.parse(motif, flags)
        return _chercher(arbre)
    except Exception:   # version de Python différente, RecursionError... : jamais d'erreur à cause de ce contrôle
        return None


def _nom(op: Any) -> str:
    return str(getattr(op, "name", op))


def _non_borne(maximum: int) -> bool:
    return maximum >= _arbre.MAXREPEAT


def _contient_repetition_non_bornee(sous_arbre: Any) -> bool:
    for op, argument in sous_arbre:
        nom = _nom(op)
        if nom in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            if _non_borne(argument[1]) or _contient_repetition_non_bornee(argument[2]):
                return True
        else:
            for enfant in _enfants(nom, argument):
                if _contient_repetition_non_bornee(enfant):
                    return True
    return False


def _enfants(nom: str, argument: Any) -> Any:
    """Sous-arbres d'un nœud qui n'est pas une répétition."""
    if nom == "SUBPATTERN":
        return [argument[3]]
    if nom == "BRANCH":
        return list(argument[1])
    if nom in ("ASSERT", "ASSERT_NOT"):
        return [argument[1]]
    if nom == "ATOMIC_GROUP":
        return [argument]
    if nom == "GROUPREF_EXISTS":
        return [s for s in argument[1:] if s is not None]
    return []


def _chercher(sous_arbre: Any) -> Optional[str]:
    for op, argument in sous_arbre:
        nom = _nom(op)
        if nom in ("MAX_REPEAT", "MIN_REPEAT"):
            minimum, maximum, corps = argument
            if _non_borne(maximum):
                if _contient_repetition_non_bornee(corps):
                    return IMBRIQUES
            message = _chercher(corps)
            if message:
                return message
        else:
            for enfant in _enfants(nom, argument):
                message = _chercher(enfant)
                if message:
                    return message
    return None

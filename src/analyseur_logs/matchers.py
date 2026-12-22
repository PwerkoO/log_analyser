"""Compilation des matchers validés en fonctions `Entree -> bool` (docs/grammaire.md §2).

`compiler` transforme une fois, au chargement, un nœud validé par `config`
(`Et`, `Ou`, `Non`, `Feuille`) en fermetures emboîtées : le chemin chaud (une évaluation
par entrée, des millions d'entrées) n'interprète jamais l'arbre. Ce module évalue
seulement : il ne compte rien, n'extrait rien et ne choisit pas quelles entrées passent
par quelles règles (c'est le rôle du futur `moteur`).

Sémantique : un champ absent ou `None` rend la feuille fausse (donc vraie sous `not`),
sauf `exists: false`. `ignore_case: true` applique le repli de casse de `re.IGNORECASE` (la
regex d'un opérateur `regex` reste sensible à la casse tant que `ignore_case` est faux).
Les enfants d'un `all` / `any` sont évalués dans l'ordre du profil (court-circuit) :
mettre en premier le test le moins coûteux ou le plus sélectif.
"""
import re
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

from analyseur_logs.config import INCONNU, OPERATEURS_ORDRE, Et, Feuille, Noeud, Non, Ou, Profil
from analyseur_logs.parser import Entree

Predicat = Callable[[Entree], bool]


@dataclass(frozen=True)
class Predicats:
    """Prédicats compilés d'un profil, alignés sur les listes de règles du `Profil`."""
    entree: Tuple[Predicat, ...]                        # profil.regles_entree
    fenetres: Tuple[Predicat, ...]                      # profil.fenetres
    sequences: Tuple[Tuple[Predicat, Predicat], ...]    # (first, then) de profil.sequences


def compiler_profil(profil: Profil) -> Predicats:
    return Predicats(
        entree=tuple(compiler(r.match) for r in profil.regles_entree),
        fenetres=tuple(compiler(r.match) for r in profil.fenetres),
        sequences=tuple((compiler(r.first), compiler(r.then)) for r in profil.sequences),
    )


def compiler(noeud: Noeud) -> Predicat:
    """Prédicat d'un nœud validé ; `ValueError` si le nœud n'est pas celui d'un profil valide."""
    if isinstance(noeud, Feuille):
        return _feuille(noeud)
    if isinstance(noeud, Et):
        return _et([compiler(e) for e in noeud.enfants])
    if isinstance(noeud, Ou):
        return _ou([compiler(e) for e in noeud.enfants])
    if isinstance(noeud, Non):
        if isinstance(noeud.enfant, Non):  # not (not x) == x
            return compiler(noeud.enfant.enfant)
        predicat = compiler(noeud.enfant)
        return lambda e: not predicat(e)
    raise ValueError("nœud de matcher inconnu : %r" % (noeud,))


# ------------------------------------------------------------------ logique

def _et(ps: List[Predicat]) -> Predicat:
    if len(ps) == 1:
        return ps[0]
    if len(ps) == 2:
        a, b = ps
        return lambda e: a(e) and b(e)
    if len(ps) == 3:
        a, b, c = ps
        return lambda e: a(e) and b(e) and c(e)
    suite = tuple(ps)

    def tous(e: Entree) -> bool:
        for p in suite:
            if not p(e):
                return False
        return True
    return tous


def _ou(ps: List[Predicat]) -> Predicat:
    if len(ps) == 1:
        return ps[0]
    if len(ps) == 2:
        a, b = ps
        return lambda e: a(e) or b(e)
    if len(ps) == 3:
        a, b, c = ps
        return lambda e: a(e) or b(e) or c(e)
    suite = tuple(ps)

    def un(e: Entree) -> bool:
        for p in suite:
            if p(e):
                return True
        return False
    return un


# ------------------------------------------------------------------- feuilles

def _feuille(f: Feuille) -> Predicat:
    if f.type_champ.nom == INCONNU:
        raise ValueError("feuille %s : type de champ indéterminé (profil non validé ?)" % f.chemin)
    nom = f.champ
    pseudo = nom in ("_raw", "_line", "_lineno")

    if f.operateur == "exists":
        voulu = bool(f.valeur)
        if pseudo:  # un pseudo-champ n'est jamais None
            return lambda e: voulu
        return lambda e: (e.champs.get(nom) is not None) is voulu

    if nom in ("_raw", "_line"):
        rapide = _feuille_texte_rapide(f)
    elif pseudo:  # _lineno : chemin générique
        rapide = None
    else:
        rapide = _feuille_rapide(f)
    if rapide is not None:
        return rapide
    operation = _operation(f)
    if nom == "_raw":
        def sur_raw(e: Entree) -> bool:
            lignes = e.lignes
            return operation(lignes[0] if len(lignes) == 1 else e.raw)
        return sur_raw
    if nom == "_line":
        return lambda e: operation(e.lignes[0])
    if nom == "_lineno":
        return lambda e: operation(e.lineno)

    def sur_champ(e: Entree) -> bool:
        v = e.champs.get(nom)
        return v is not None and operation(v)
    return sur_champ


def _feuille_rapide(f: Feuille) -> Optional[Predicat]:
    """Fermetures spécialisées (un seul appel Python) pour les cas les plus fréquents :
    champ ordinaire, sans `ignore_case`. None si le cas n'est pas spécialisé."""
    nom, operateur, valeur = f.champ, f.operateur, f.valeur
    if operateur == "regex":
        recherche = f.regex.search  # type: ignore[union-attr]

        def regex(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and recherche(v) is not None
        return regex
    if f.ignore_case:
        return None
    if operateur == "contains":
        def contient(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and valeur in v
        return contient
    if operateur == "starts_with":
        def commence(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and v.startswith(valeur)
        return commence
    if operateur == "ends_with":
        def finit(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and v.endswith(valeur)
        return finit
    if operateur == "equals":
        def egal(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and v == valeur
        return egal
    if operateur == "in":
        ensemble = frozenset(valeur)

        def dans(e: Entree) -> bool:
            v = e.champs.get(nom)
            return v is not None and v in ensemble
        return dans
    return None


def _feuille_texte_rapide(f: Feuille) -> Optional[Predicat]:
    """Comme `_feuille_rapide` pour `_raw` (champ par défaut d'une feuille sans `field`) et `_line` :
    un seul appel Python. Ces pseudo-champs ne sont jamais None. Une entrée d'une ligne ne
    construit pas `raw`."""
    est_raw = f.champ == "_raw"
    operateur, valeur = f.operateur, f.valeur
    if operateur == "regex":
        recherche = f.regex.search  # type: ignore[union-attr]

        def regex(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return recherche(v) is not None
        return regex
    if f.ignore_case:
        return None
    if operateur == "contains":
        def contient(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return valeur in v
        return contient
    if operateur == "starts_with":
        def commence(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return v.startswith(valeur)
        return commence
    if operateur == "ends_with":
        def finit(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return v.endswith(valeur)
        return finit
    if operateur == "equals":
        def egal(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return v == valeur
        return egal
    if operateur == "in":
        ensemble = frozenset(valeur)

        def dans(e: Entree) -> bool:
            v = (e.raw if len(e.lignes) > 1 else e.lignes[0]) if est_raw else e.lignes[0]
            return v in ensemble
        return dans
    return None


def _operation(f: Feuille) -> Callable[[Any], bool]:
    """Test d'une valeur déjà lue (jamais None) : cas généraux et `ignore_case`."""
    operateur, valeur = f.operateur, f.valeur
    if operateur == "regex":
        recherche = f.regex.search  # type: ignore[union-attr]
        return lambda v: recherche(v) is not None
    if operateur in OPERATEURS_ORDRE:
        if operateur == "gt":
            return lambda v: v > valeur
        if operateur == "gte":
            return lambda v: v >= valeur
        if operateur == "lt":
            return lambda v: v < valeur
        return lambda v: v <= valeur
    if f.ignore_case:
        return _operation_sans_casse(operateur, valeur)
    if operateur == "contains":
        return lambda v: valeur in v
    if operateur == "starts_with":
        return lambda v: v.startswith(valeur)
    if operateur == "ends_with":
        return lambda v: v.endswith(valeur)
    if operateur == "equals":
        return lambda v: v == valeur
    if operateur == "in":
        ensemble = frozenset(valeur)
        return lambda v: v in ensemble
    raise ValueError("feuille %s : opérateur inconnu « %s »" % (f.chemin, operateur))


def _operation_sans_casse(operateur: str, valeur: Any) -> Callable[[Any], bool]:
    """Opérateurs de texte avec `re.IGNORECASE` : ni `lower()` ni copie du texte."""
    if operateur == "in":
        motif = re.compile("(?:" + "|".join(re.escape(x) for x in valeur) + ")", re.IGNORECASE)
        return lambda v: motif.fullmatch(v) is not None
    motif = re.compile(re.escape(valeur), re.IGNORECASE)
    if operateur == "contains":
        return lambda v: motif.search(v) is not None
    if operateur == "starts_with":
        return lambda v: motif.match(v) is not None
    if operateur == "equals":
        return lambda v: motif.fullmatch(v) is not None
    if operateur == "ends_with":
        n = len(valeur)
        if n == 0:
            return lambda v: True
        # re.IGNORECASE replie caractère pour caractère : les longueurs se conservent
        return lambda v: motif.fullmatch(v[-n:]) is not None
    raise ValueError("opérateur inconnu avec ignore_case : « %s »" % operateur)

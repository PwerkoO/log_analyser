"""Forme commune des détections des règles multi-entrées (fenêtres et séquences)."""
from dataclasses import dataclass
from typing import Any, Tuple

RAFALE, SUIVI, MANQUE, INCOMPLET = "rafale", "suivi", "manque", "incomplet"
GENRES = (RAFALE, SUIVI, MANQUE, INCOMPLET)
Entree = Tuple[int, int, int]    # (t en microsecondes, index du fichier, numéro de ligne)


@dataclass(frozen=True)
class Detection:
    regle: str                   # nom de la règle
    index: int                   # index dans profil.rules
    genre: str                   # un élément de GENRES
    debut: int                   # µs : première entrée (rafale) ou A (séquence)
    fin: int                     # µs : dernière entrée, B, ou échéance de A (manque, incomplet)
    cle: Tuple[Any, ...]         # valeurs de group_by / correlate (une date reste en µs)
    entrees: Tuple[Entree, ...]  # les `count` entrées d'une rafale, (A, B) d'un suivi, (A,) sinon

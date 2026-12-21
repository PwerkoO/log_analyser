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
    entrees: Tuple[Entree, ...]  # entrées gardées : celles d'une rafale (voir `nombre`), (A, B) d'un suivi, (A,) sinon
    nombre: int = 0              # entrées de la rafale s'il y en a plus que celles gardées (0 : `len(entrees)`)

    @property
    def nb_entrees(self) -> int:
        return self.nombre or len(self.entrees)


def encoder_detection(d: Detection) -> Tuple[Any, ...]:
    """Forme `marshal` d'une détection (cahier paginé de l'interface), la date de **fin** en tête : c'est la
    clé de tri du flux des détections (croissante, voir `anomalies.Detecteur`)."""
    return (d.fin, d.debut, d.index, d.genre, d.regle, tuple(d.cle), tuple(tuple(e) for e in d.entrees), d.nombre)


def decoder_detection(e: Tuple[Any, ...]) -> Detection:
    fin, debut, index, genre, regle, cle, entrees, nombre = e
    return Detection(regle, index, genre, debut, fin, tuple(cle), tuple(tuple(x) for x in entrees), nombre)

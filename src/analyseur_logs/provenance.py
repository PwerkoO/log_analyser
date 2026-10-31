"""Provenance d'un rapport : de quoi retrouver et refaire exactement l'exécution qui l'a produit.

Logique pure (aucune lecture de fichier ni d'horloge cachée) : la CLI fournit la ligne de commande, le
dossier courant, le profil lu et le bilan ; la date est injectable (et `SOURCE_DATE_EPOCH` la fixe, pour des
rapports reproductibles à l'octet près). Les logs analysés sont décrits par chemin absolu, taille et date de
modification, sans empreinte (elle coûterait une lecture de plus sur plusieurs Go).
"""
import datetime
import os
import platform
import shlex
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from analyseur_logs import __version__
from analyseur_logs.aide import PROG


@dataclass(frozen=True)
class FichierLu:
    chemin: str                  # absolu
    octets: int                  # taille à l'ouverture (fstat)
    modifie: Optional[str]       # « 2026-10-30T23:59:58 », heure locale du fichier ; None si inconnue


@dataclass(frozen=True)
class Provenance:
    outil: str                   # « analyseur-logs 0.9.0 »
    python: str                  # « 3.9.24 »
    genere_le: str               # ISO 8601 avec décalage
    dossier: str                 # dossier courant : la commande est relative à lui
    commande: str
    profil: str                  # chemin donné
    profil_sha256: str
    grammaire: int
    fichiers: Tuple[FichierLu, ...]

    @property
    def octets_total(self) -> int:
        return sum(f.octets for f in self.fichiers)


def date_generation(maintenant: Optional[datetime.datetime] = None,
                    environ: Optional[Mapping[str, str]] = None) -> str:
    """Date de génération en ISO 8601 avec décalage horaire (secondes).

    `SOURCE_DATE_EPOCH` (secondes depuis 1970, convention des builds reproductibles) l'emporte et donne
    de l'UTC ; une valeur invalide est ignorée. Sans lui, `maintenant` ou l'heure locale de la machine."""
    environ = os.environ if environ is None else environ
    brut = environ.get("SOURCE_DATE_EPOCH")
    if brut:
        try:
            instant = datetime.datetime.fromtimestamp(int(brut), datetime.timezone.utc)
            return instant.isoformat(timespec="seconds")
        except (ValueError, OverflowError, OSError):
            pass
    if maintenant is None:
        maintenant = datetime.datetime.now().astimezone()
    elif maintenant.tzinfo is None:
        maintenant = maintenant.astimezone()
    return maintenant.isoformat(timespec="seconds")


def ligne_commande(argv: Sequence[str], prog: str = PROG) -> str:
    """Commande rejouable dans un shell (arguments protégés si besoin)."""
    return shlex.join([prog] + list(argv))


def date_modification(nanosecondes: Optional[int]) -> Optional[str]:
    if nanosecondes is None:
        return None
    try:
        return datetime.datetime.fromtimestamp(nanosecondes / 1e9).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return None


def construire_provenance(argv: Sequence[str], dossier: str, profil: str, profil_sha256: str, grammaire: int,
                          fichiers: Sequence[Tuple[str, int, Optional[int]]], genere_le: str) -> Provenance:
    """`fichiers` : (chemin absolu, octets, date de modification en nanosecondes ou None) dans l'ordre de lecture."""
    return Provenance(
        outil="%s %s" % (PROG, __version__), python=platform.python_version(), genere_le=genere_le,
        dossier=dossier, commande=ligne_commande(argv), profil=profil, profil_sha256=profil_sha256,
        grammaire=grammaire,
        fichiers=tuple(FichierLu(chemin, octets, date_modification(modifie)) for chemin, octets, modifie in fichiers))

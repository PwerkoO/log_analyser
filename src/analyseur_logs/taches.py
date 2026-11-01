"""Préparation et fin d'une analyse, partagées par la ligne de commande et l'interface graphique.

Logique pure, sans `argparse` ni affichage : codes de sortie, lecture des bornes de période, règles
d'anomalies demandées, écriture atomique d'un fichier de sortie, traduction d'une erreur en message
français et code de sortie. La CLI imprime ces messages ; l'interface les montre dans une boîte de dialogue.
"""
import contextlib
import datetime
import errno
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Iterator, List, Optional, TextIO, Tuple

from analyseur_logs.anomalies import regles_multi
from analyseur_logs.config import ErreurConfig, ErreurValidation, Profil
from analyseur_logs.moteur import microsecondes
from analyseur_logs.parser import ArretStrict, ErreurLecture
from analyseur_logs.suites import ErreurProcessus, ErreurTri

CODE_OK = 0
CODE_CONFIG_INVALIDE = 2  # profil refusé ; argparse utilise aussi 2 pour un mauvais usage
CODE_ARRET_STRICT = 3     # mode `strict` : premier élément non reconnu
CODE_LECTURE = 4          # log illisible (introuvable, droits, erreur d'entrée-sortie)
CODE_ECRITURE = 5         # écriture et ressources : tri temporaire, `report -o`, processus de lecture
CODE_DETECTION = 1        # anomalies --fail-on-detection : au moins une détection
CODE_INTERROMPU = 130     # Ctrl+C
CODE_INTERNE = 70         # erreur interne inattendue (EX_SOFTWARE) : bug ou mémoire épuisée
SOURCE_RECHERCHE = "recherche"
SOURCE_ANOMALIES = "anomalies"
SOURCE_STATS = "stats"
SOURCE_REPORT = "report"
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?)?")


def erreur_option(option: str, message: str, source: str = SOURCE_RECHERCHE) -> ErreurConfig:
    return ErreurConfig(source, [ErreurValidation(option, message)])


def lire_date(texte: str, option: str, source: str = SOURCE_RECHERCHE) -> int:
    """`AAAA-MM-JJ[ HH:MM[:SS]]` -> microsecondes depuis 1970 (même forme sur tous les Python 3.x)."""
    if _DATE.fullmatch(texte):
        entier, point, fraction = texte.partition(".")
        try:   # Python 3.9 n'accepte que 3 ou 6 chiffres de fraction : on complète à 6
            return microsecondes(datetime.datetime.fromisoformat(entier + point + fraction.ljust(6, "0") if point else texte))
        except ValueError:
            pass   # jour ou heure impossible : même message que pour une forme incorrecte
    raise erreur_option(option, "date invalide « %s » (attendu AAAA-MM-JJ[ HH:MM[:SS]])" % texte, source)


def bornes_periode(depuis: Optional[str], jusqua: Optional[str],
                   source: str = SOURCE_RECHERCHE) -> Tuple[Optional[int], Optional[int]]:
    """`--from` et `--to` (texte) -> microsecondes ; `ErreurConfig` si une date est invalide ou si
    la première n'est pas antérieure à la seconde."""
    d = lire_date(depuis, "--from", source) if depuis is not None else None
    j = lire_date(jusqua, "--to", source) if jusqua is not None else None
    if d is not None and j is not None and d >= j:
        raise erreur_option("--from", "doit être antérieure à --to", source)
    return d, j


def meme_fichier(a: str, b: str) -> bool:
    """Même fichier, existant (`samefile`) ou pas encore créé (même chemin absolu normalisé)."""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def regles_anomalies(profil: Profil, noms: Optional[List[str]], exiger: bool = True,
                     source: str = SOURCE_ANOMALIES) -> List[str]:
    """Règles à appliquer : celles demandées par `--rule` (fenêtres et séquences seulement), sinon toutes.
    Sans aucune règle de ce genre dans le profil : erreur, ou liste vide si `exiger` est faux (`report`)."""
    multi = regles_multi(profil)
    if not multi and (exiger or noms):
        raise erreur_option("(profil)", "aucune règle de fenêtre ni de séquence dans ce profil", source)
    if not multi:
        return []
    if not noms:
        return list(multi)
    par_nom = {r.name: r for r in profil.rules}
    erreurs = []  # type: List[ErreurValidation]
    for j, nom in enumerate(noms):
        if nom not in par_nom:
            erreurs.append(ErreurValidation("--rule[%d]" % j, "règle inconnue « %s »" % nom))
        elif nom not in multi:
            erreurs.append(ErreurValidation("--rule[%d]" % j, "« %s » est une règle d'entrée : seules les règles "
                                            "de fenêtre et de séquence détectent des anomalies" % nom))
    if erreurs:
        raise ErreurConfig(source, erreurs)
    return list(dict.fromkeys(noms))


@contextlib.contextmanager
def ecrire_atomique(chemin: str) -> Iterator[TextIO]:
    """Un fichier remplacé d'un bloc : écrit dans un temporaire du même dossier puis `os.replace`
    (un rapport n'est jamais à moitié écrit ; le temporaire est supprimé en cas d'erreur)."""
    dossier = os.path.dirname(os.path.abspath(chemin))
    if not os.path.isdir(dossier):
        raise OSError(errno.ENOENT, "dossier de sortie introuvable", dossier)
    try:
        descripteur, temporaire = tempfile.mkstemp(prefix=".rapport-", suffix=".tmp", dir=dossier)
    except OSError as erreur:   # le message doit citer la cible, pas le nom du temporaire
        raise OSError(erreur.errno, erreur.strerror or "écriture impossible", chemin)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8", newline="\n") as f:
            yield f
        masque = os.umask(0)
        os.umask(masque)
        try:
            os.chmod(temporaire, 0o666 & ~masque)   # mkstemp crée en 0600 : droits d'un fichier ordinaire
        except OSError:
            pass   # certains partages refusent chmod : le rapport reste valable
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except OSError:
            pass
        raise


@dataclass(frozen=True)
class Classement:
    """Une erreur d'analyse traduite : code de sortie, lignes à montrer, lignes pour le journal."""
    code: int
    lignes: Tuple[str, ...]
    journal: Tuple[str, ...]


def classer_erreur(erreur: BaseException) -> Optional[Classement]:
    """Erreur attendue d'une analyse -> message français et code de sortie ; None si inattendue
    (le filet de la CLI s'en charge) ou si c'est un tube fermé (`| head`, traité par la CLI)."""
    if isinstance(erreur, ErreurConfig):
        lignes = tuple(erreur.lignes())
        return Classement(CODE_CONFIG_INVALIDE, lignes, lignes)
    if isinstance(erreur, ArretStrict):
        texte = "arrêt (mode strict) : %s" % erreur
        return Classement(CODE_ARRET_STRICT, (texte,), (texte,))
    if isinstance(erreur, ErreurLecture):
        return Classement(CODE_LECTURE, ("lecture impossible : %s" % erreur,), ("lecture impossible : %s" % erreur,))
    if isinstance(erreur, ErreurProcessus):
        return Classement(CODE_ECRITURE,
                          ("erreur de processus de lecture : %s (essayez --processes 1)" % erreur,),
                          ("processus de lecture : %s" % erreur,))
    if isinstance(erreur, ErreurTri):
        return Classement(CODE_ECRITURE,
                          ("erreur de fichier temporaire : %s (essayez --tmp-dir sur un disque avec plus de place)"
                           % erreur,), ("fichier temporaire : %s" % erreur,))
    if isinstance(erreur, KeyboardInterrupt):
        return Classement(CODE_INTERROMPU, ("analyse annulée",), ("interrompu (Ctrl+C)",))
    if isinstance(erreur, BrokenPipeError):
        return None
    if isinstance(erreur, OSError):   # écriture du rapport impossible (dossier, droits, disque plein)
        return Classement(CODE_ECRITURE, ("erreur de fichier : %s" % erreur,), ("fichier : %s" % erreur,))
    return None

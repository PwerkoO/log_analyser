"""Lecture en flux d'un fichier de log : découpage en entrées typées (docs/grammaire.md).

`lire_entrees` lit ligne par ligne, rattache chaque ligne qui ne commence pas une
entrée (`start_line`) à l'entrée en cours, type les groupes de `start_line` et traite
les éléments non reconnus selon `unmatched`. Il n'évalue ni matchers, ni actions, ni
fenêtres : ces modules consomment le flux d'`Entree`.

Mémoire bornée : une seule entrée en cours (au plus `max_entry_lines` lignes et `max_entry_length`
caractères gardés), des compteurs et au plus `unmatched_limit` éléments non reconnus. Une ligne
de plus de `max_line_length` caractères est coupée : son début est gardé, le reste est lu par
morceaux et jeté (`Statistiques.lignes_coupees`), sans changer la numérotation des lignes.
"""
import datetime
import io
import os
import stat
from dataclasses import dataclass, field
from functools import cached_property, partial
from typing import Any, BinaryIO, Callable, Dict, Iterable, Iterator, List, Match, Optional, TextIO, Tuple

from analyseur_logs.config import Profil
from analyseur_logs.valeurs import convertisseur

RAISONS = ("orpheline", "date", "niveau")
LONGUEUR_EXTRAIT = 200
TAILLE_TAMPON = 1024 * 1024
CADENCE_SUIVI = 0x10000  # `suivi` est appelé toutes les 65 536 lignes
TAILLE_AVALEE = 65536    # caractères lus à la fois pour jeter la fin d'une ligne coupée


class ErreurLecture(Exception):
    """Log illisible : introuvable, dossier, droits, erreur d'entrée-sortie."""

    def __init__(self, source: str, message: str) -> None:
        Exception.__init__(self, "%s: %s" % (source, message))
        self.source = source
        self.message = message

    def __reduce__(self) -> Any:  # passage entre processus (init à plusieurs arguments)
        return (ErreurLecture, (self.source, self.message))


class ArretStrict(Exception):
    """Mode `strict` : premier élément non reconnu rencontré."""

    def __init__(self, source: str, ligne: int, raison: str, detail: str, extrait: str) -> None:
        Exception.__init__(self, "%s:%d : %s" % (source, ligne, detail))
        self.source = source
        self.ligne = ligne
        self.raison = raison
        self.detail = detail
        self.extrait = extrait

    def __reduce__(self) -> Any:
        return (ArretStrict, (self.source, self.ligne, self.raison, self.detail, self.extrait))


@dataclass(frozen=True)
class NonReconnu:
    ligne: int
    raison: str     # un élément de RAISONS
    detail: str
    extrait: str    # début de la ligne, 200 caractères au plus


@dataclass
class Statistiques:
    """Compteurs mis à jour en place pendant le flux ; définitifs quand le flux est épuisé."""
    source: str
    lignes: int = 0
    entrees: int = 0
    tronquees: int = 0
    lignes_coupees: int = 0                 # lignes de plus de `max_line_length` caractères (début gardé, fin jetée)
    desordre: int = 0                       # entrées à horodatage valide plus anciennes que la plus récente déjà vue
                                            # (celles au niveau invalide comptent, celles à la date invalide non)
    octets_lus: int = 0                     # position dans le fichier (progression), approximative
    octets_total: int = 0
    modifie_ns: Optional[int] = None        # date de modification du fichier à l'ouverture (nanosecondes)
    non_reconnus: Dict[str, int] = field(default_factory=lambda: {r: 0 for r in RAISONS})
    elements: List[NonReconnu] = field(default_factory=list)   # mode `liste` seulement
    exemples: Dict[str, NonReconnu] = field(default_factory=dict)   # première ligne de chaque raison (bilan)
    invalides: Dict[str, int] = field(default_factory=dict)    # champs de start_line et d'`extract` (moteur)
    selections: Dict[str, int] = field(default_factory=dict)   # par règle d'entrée (rempli par le moteur)
    sans_cle: Dict[str, int] = field(default_factory=dict)     # entrées sans clé group_by / correlate
    evenements: int = 0                                        # événements émis pour fenêtres, séquences et recherches
    cles_coupees: int = 0                                      # valeurs de group_by / correlate coupées à max_key_length
    sans_date: int = 0                                         # recherche : entrées qui correspondent mais sans date valide
    horodatage_max: Optional[datetime.datetime] = None         # date valide la plus récente lue (fin de flux des séquences)
    horodatage_min: Optional[datetime.datetime] = None         # date valide la plus ancienne lue (début de période des contrôles)


@dataclass
class Entree:
    source: str                             # fichier d'origine
    lineno: int                             # numéro de la première ligne (comme `grep -n`)
    lignes: List[str]                       # lignes gardées, sans fin de ligne ; lignes[0] = première
    nb_lignes: int                          # lignes lues (>= len(lignes) si tronquée)
    tronquee: bool
    champs: Dict[str, Any]                  # groupes de start_line typés ; None si absent ou invalide
    horodatage: Optional[datetime.datetime]
    date_invalide: bool
    niveau_invalide: bool

    @property
    def ligne(self) -> str:
        """Pseudo-champ `_line` : première ligne."""
        return self.lignes[0]

    @cached_property
    def raw(self) -> str:
        """Pseudo-champ `_raw` : lignes gardées jointes par `\\n`, construit au premier accès."""
        return "\n".join(self.lignes)

    @property
    def pour_multi(self) -> bool:
        """Visible des fenêtres et séquences : ni date ni niveau invalide."""
        return not (self.date_invalide or self.niveau_invalide)

    def valeur(self, nom: str) -> Any:
        """Valeur d'un champ ou d'un pseudo-champ (`_raw`, `_line`, `_lineno`)."""
        if nom == "_raw":
            return self.raw
        if nom == "_line":
            return self.lignes[0]
        if nom == "_lineno":
            return self.lineno
        return self.champs.get(nom)


# ------------------------------------------------------------------ ouverture

def ouvrir_log(chemin: str, profil: Profil) -> TextIO:
    """Ouvre `chemin` en texte : encodage du profil, octets invalides remplacés, seul `\\n` coupe."""
    try:
        etat = os.stat(chemin)
    except FileNotFoundError:
        raise ErreurLecture(chemin, "fichier introuvable")
    except OSError as e:
        raise ErreurLecture(chemin, "lecture impossible : %s" % (e.strerror or e))
    if stat.S_ISDIR(etat.st_mode):
        raise ErreurLecture(chemin, "c'est un dossier, pas un fichier")
    try:
        return open(chemin, encoding=profil.encodage_lecture, errors="replace", newline="\n",
                    buffering=TAILLE_TAMPON)
    except OSError as e:
        raise ErreurLecture(chemin, "lecture impossible : %s" % (e.strerror or e))


def envelopper(binaire: BinaryIO, profil: Profil) -> TextIO:
    """Même lecture sur un flux binaire déjà ouvert (tests : `io.BytesIO`)."""
    return io.TextIOWrapper(binaire, encoding=profil.encodage_lecture, errors="replace", newline="\n")


def lire_fichier(chemin: str, profil: Profil, stats: Optional[Statistiques] = None) -> Iterator[Entree]:
    """Entrées d'un fichier : ouverture, lecture en flux, progression dans `stats`.

    Lève `ErreurLecture` (log illisible) ou `ArretStrict` (mode strict). Comme c'est un
    générateur, `ErreurLecture` n'est levée qu'au premier `next()` : l'appelant doit
    attraper les erreurs autour de la consommation, pas seulement de l'appel. Le fichier
    est refermé quand le générateur est épuisé ou fermé.
    """
    if stats is None:
        stats = Statistiques(chemin)
    with ouvrir_log(chemin, profil) as f:
        try:
            ouvert = os.fstat(f.fileno())
            stats.octets_total = ouvert.st_size
            stats.modifie_ns = ouvert.st_mtime_ns
            tampon = f.buffer

            def suivi() -> None:
                stats.octets_lus = tampon.tell()

            lignes = iter(partial(f.readline, profil.max_line_length + 2), "")
            yield from lire_entrees(profil, lignes, stats, suivi, partial(avaler_fin_de_ligne, f))
            stats.octets_lus = stats.octets_total
        except OSError as e:
            raise ErreurLecture(chemin, "erreur pendant la lecture : %s" % (e.strerror or e))


def avaler_fin_de_ligne(flux: TextIO) -> None:
    """Jette le reste de la ligne en cours (jusqu'au `\\n` ou à la fin du flux), par morceaux : mémoire bornée."""
    while True:
        morceau = flux.readline(TAILLE_AVALEE)
        if not morceau or morceau.endswith("\n"):
            return


def ligne_bornee(flux: TextIO, maximum: int) -> Optional[Tuple[str, bool]]:
    """Ligne suivante sans fin de ligne, coupée à `maximum` caractères : (texte, coupée) ; `None` en fin de flux.

    Même règle que `lire_entrees` (fin de ligne `\\n` ou `\\r\\n` non comptée) ; utilisé par `relecture`."""
    brute = flux.readline(maximum + 2)
    if not brute:
        return None
    coupee = False
    if len(brute) >= maximum + 2 and not brute.endswith("\n"):
        avaler_fin_de_ligne(flux)
        coupee = True
    if brute.endswith("\n"):
        brute = brute[:-1]
    if brute.endswith("\r"):
        brute = brute[:-1]
    if coupee or len(brute) > maximum:
        return brute[:maximum], True
    return brute, False


# ------------------------------------------------------------------ découpage

def _convertisseurs(profil: Profil) -> List[Tuple[str, Callable[[str], Optional[Any]], bool]]:
    """(groupe, fonction, est l'horodatage) pour les groupes qui ne sont pas du texte."""
    liste = []  # type: List[Tuple[str, Callable[[str], Optional[Any]], bool]]
    for nom in profil.groupes:
        type_ = profil.types_debut[nom]
        fonction = convertisseur(type_.nom, type_.format, type_.unit, type_.decimal, type_.exposant)
        if fonction is not None:
            liste.append((nom, fonction, nom == profil.timestamp_field))
    return liste


def lire_entrees(profil: Profil, lignes: Iterable[str], stats: Statistiques,
                 suivi: Optional[Callable[[], None]] = None,
                 avaler: Optional[Callable[[], None]] = None) -> Iterator[Entree]:
    """Découpe un flux de lignes en entrées typées ; lève `ArretStrict` en mode strict.

    `lignes` est n'importe quel itérable de lignes avec ou sans fin de ligne (fichier
    ouvert par `ouvrir_log`, liste, générateur). `suivi`, s'il est donné, est appelé
    toutes les 65 536 lignes (progression). Toute ligne de plus de `max_line_length` caractères est
    coupée. Si `lignes` fournit des lignes d'au plus `max_line_length + 2` caractères (`readline(n)`),
    `avaler` jette la suite d'une ligne coupée par cette lecture.
    """
    match = profil.start_line.match
    max_lignes = profil.max_entry_lines
    max_ligne = profil.max_line_length
    lecture = max_ligne + 2        # `\r\n` compris : une ligne de `max_ligne` caractères tient
    max_caracteres = profil.max_entry_length
    taille = 0                     # caractères gardés dans l'entrée en cours
    plein = False                  # une ligne a été refusée : l'entrée ne garde plus rien
    convertir = _convertisseurs(profil)
    niveaux = profil.levels
    champ_horodatage = profil.timestamp_field
    champ_niveau = profil.level_field
    mode = profil.unmatched
    limite = profil.unmatched_limit
    source = stats.source
    non_reconnus = stats.non_reconnus
    invalides = stats.invalides
    courante = None  # type: Optional[Entree]
    plus_recent = None  # type: Optional[datetime.datetime]
    plus_ancien = None  # type: Optional[datetime.datetime]

    def signaler(numero: int, raison: str, detail: str, ligne: str) -> None:
        extrait = ligne[:LONGUEUR_EXTRAIT]
        non_reconnus[raison] += 1
        if raison not in stats.exemples:
            stats.exemples[raison] = NonReconnu(numero, raison, detail, extrait)
        if mode == "strict":
            raise ArretStrict(source, numero, raison, detail, extrait)
        if mode == "liste" and len(stats.elements) < limite:
            stats.elements.append(NonReconnu(numero, raison, detail, extrait))

    for numero, ligne in enumerate(lignes, 1):
        stats.lignes = numero
        if suivi is not None and not numero & (CADENCE_SUIVI - 1):
            suivi()
        coupee = False
        if avaler is not None and len(ligne) >= lecture and not ligne.endswith("\n"):
            avaler()   # la lecture s'est arrêtée au milieu de la ligne
            coupee = True
        if ligne.endswith("\n"):
            ligne = ligne[:-1]
        if ligne.endswith("\r"):
            ligne = ligne[:-1]
        if coupee or len(ligne) > max_ligne:
            ligne = ligne[:max_ligne]
            stats.lignes_coupees += 1
            coupee = True
        trouve = match(ligne)

        if trouve is None:  # suite de l'entrée en cours, ou ligne orpheline
            if courante is None:
                signaler(numero, "orpheline", "ligne avant la première entrée", ligne)
            else:
                courante.nb_lignes += 1
                # un refus verrouille l'entrée : les lignes suivantes ne sont plus gardées (comme `relecture`)
                garde = (not plein and len(courante.lignes) < max_lignes
                         and taille + len(ligne) <= max_caracteres)
                if not garde:
                    plein = True
                if garde:
                    courante.lignes.append(ligne)
                    taille += len(ligne)
                if (coupee or not garde) and not courante.tronquee:
                    courante.tronquee = True
                    stats.tronquees += 1
            continue

        if courante is not None:
            yield courante
            courante = None

        champs = trouve.groupdict()
        horodatage = None  # type: Optional[datetime.datetime]
        date_invalide = False
        for nom, fonction, est_horodatage in convertir:
            texte = champs[nom]
            if texte is None:  # groupe optionnel non capturé
                if est_horodatage:
                    date_invalide = True
                continue
            valeur = fonction(texte)
            champs[nom] = valeur
            if valeur is None:
                if est_horodatage:
                    date_invalide = True
                else:
                    invalides[nom] = invalides.get(nom, 0) + 1
            elif est_horodatage:
                horodatage = valeur
        niveau_invalide = niveaux is not None and champs.get(champ_niveau) not in niveaux

        stats.entrees += 1  # entrée lue, même si elle arrête l'analyse en mode strict
        if horodatage is not None:
            if plus_ancien is None or horodatage < plus_ancien:
                plus_ancien = horodatage
            if plus_recent is None or horodatage >= plus_recent:
                plus_recent = horodatage
            else:
                stats.desordre += 1
        if date_invalide:  # un seul élément par entrée : la date est prioritaire
            signaler(numero, "date", _detail_date(trouve, champ_horodatage), ligne)
        elif niveau_invalide:
            signaler(numero, "niveau", _detail_niveau(champs.get(champ_niveau)), ligne)

        courante = Entree(source, numero, [ligne], 1, coupee, champs, horodatage, date_invalide,
                          niveau_invalide)
        taille = len(ligne)
        plein = False
        if coupee:
            stats.tronquees += 1

    stats.horodatage_max = plus_recent
    stats.horodatage_min = plus_ancien
    if courante is not None:
        yield courante


def _detail_date(trouve: Match, champ_horodatage: Optional[str]) -> str:
    """Message d'une date invalide, avec le texte tel qu'il est écrit dans le log."""
    texte = trouve.group(champ_horodatage) if champ_horodatage is not None else None
    if texte is None:
        return "horodatage absent de l'entrée"
    return "horodatage invalide « %s »" % texte


def _detail_niveau(niveau: Optional[str]) -> str:
    if niveau is None:
        return "niveau absent de l'entrée"
    return "niveau « %s » absent de levels" % niveau

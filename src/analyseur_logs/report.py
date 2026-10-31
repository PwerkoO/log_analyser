"""Rendu des résultats : ligne condensée, CSV, noms de fichiers courts, bilan, couleurs ANSI.

Logique pure, partagée par la CLI et l'interface graphique (et plus tard par `stats` et les
traces) : même rendu partout. Rien de propre à un logiciel : les noms de champs et leurs types
viennent du profil, les couleurs ne dépendent d'aucune valeur du log.
"""
import csv
import datetime
from typing import Any, List, Mapping, Optional, Sequence, TextIO

from analyseur_logs.config import Profil
from analyseur_logs.ordre import Bilan
from analyseur_logs.recherche import CHAMP_PAR_DEFAUT, Trouvaille

ABSENT = "?"                         # champ absent ou invalide
_DEBUTS_FORMULE = ("=", "+", "-", "@", "\t", "\r")   # un tableur les lirait comme une formule


# ------------------------------------------------------------------ valeurs

def date_a_millisecondes(profil: Profil) -> bool:
    """Le format de l'horodatage du profil contient-il `%f` ? Alors l'affichage garde les millisecondes."""
    nom = profil.timestamp_field
    if nom is None:
        return False
    format_date = profil.champs[nom].type.format
    return format_date is not None and "%f" in format_date


def formater_date(horodatage: datetime.datetime, avec_ms: bool = False) -> str:
    """`AAAA-MM-JJ HH:MM:SS`, plus `.mmm` si `avec_ms`."""
    texte = "%04d-%02d-%02d %02d:%02d:%02d" % (horodatage.year, horodatage.month, horodatage.day,
                                                horodatage.hour, horodatage.minute, horodatage.second)
    if avec_ms:
        texte += ".%03d" % (horodatage.microsecond // 1000)
    return texte


def formater_duree(secondes: float) -> str:
    """`512ms`, `1.5s`, `2min`, `3.2h` : l'unité la plus lisible, sans zéros inutiles."""
    for limite, facteur, unite in ((1.0, 0.001, "ms"), (60.0, 1.0, "s"), (3600.0, 60.0, "min")):
        if abs(secondes) < limite:
            return "%s%s" % (_court(secondes / facteur), unite)
    return "%sh" % _court(secondes / 3600.0)


def _court(nombre: float) -> str:
    texte = ("%.3f" % nombre).rstrip("0").rstrip(".")
    return "0" if texte in ("-0", "") else texte


def formater_valeur(type_: str, valeur: Any, avec_ms: bool = False) -> str:
    """Valeur d'un champ pour l'affichage ; `?` si absente ou invalide."""
    if valeur is None:
        return ABSENT
    if type_ == "date":
        return formater_date(valeur, avec_ms)
    if type_ == "duration":
        return formater_duree(valeur)
    if type_ == "float":
        return "%.6g" % valeur
    return str(valeur)


# ------------------------------------------------------------------ fichiers

def noms_fichiers_courts(chemins: Sequence[str]) -> List[str]:
    """Nom court de chaque chemin : `app.log`, ou le plus petit bout de chemin qui le distingue
    des autres (`serveurA/app.log`) quand deux fichiers portent le même nom."""
    morceaux = [[m for m in chemin.replace("\\", "/").split("/") if m] for chemin in chemins]
    profondeur = [1] * len(chemins)

    def nom(i: int) -> str:
        return "/".join(morceaux[i][-profondeur[i]:])

    while True:
        groupes = {}  # type: dict
        for i in range(len(chemins)):
            groupes.setdefault(nom(i), []).append(i)
        agrandi = False
        for indices in groupes.values():
            if len(indices) > 1:
                for i in indices:
                    if profondeur[i] < len(morceaux[i]):
                        profondeur[i] += 1
                        agrandi = True
        if not agrandi:
            return [nom(i) for i in range(len(chemins))]


# ------------------------------------------------------------------ couleurs

def couleur_active(option: Optional[bool], flux: TextIO, environ: Mapping[str, str]) -> bool:
    """`--color` / `--no-color` (True / False) l'emportent ; sinon couleur si le flux est un terminal,
    `NO_COLOR` absent et `TERM` différent de `dumb`."""
    if option is not None:
        return option
    if environ.get("NO_COLOR") or environ.get("TERM") == "dumb":
        return False
    try:
        return bool(flux.isatty())
    except (AttributeError, ValueError):
        return False


def attenuer(texte: str, actif: bool) -> str:
    """Texte en gris (séquence ANSI écrite à la main) ; l'information ne repose jamais sur la couleur."""
    return "\x1b[2m%s\x1b[0m" % texte if actif else texte


# ------------------------------------------------------------------ résultats

def _nettoyer(texte: str) -> str:
    """Une ligne = un résultat : tout caractère de contrôle (hors espace) devient une espace."""
    if texte.isprintable():
        return texte
    return "".join([c if c.isprintable() else " " for c in texte])


def ligne_condensee(t: Trouvaille, champs: Sequence[str], types: Sequence[str], fichier_court: str,
                    avec_ms: bool = False, couleur: bool = False) -> str:
    """`date  fichier:ligne  valeurs`. La première ligne de l'entrée s'affiche telle quelle ;
    les champs choisis s'affichent `nom=valeur`."""
    debut = "%s  %s:%d" % (formater_date(t.horodatage, avec_ms), fichier_court, t.lineno)
    if tuple(champs) == (CHAMP_PAR_DEFAUT,):
        reste = _nettoyer(formater_valeur("str", t.valeurs[0]))
    else:
        reste = "  ".join(["%s=%s" % (nom, _nettoyer(formater_valeur(type_, v, avec_ms)))
                           for nom, type_, v in zip(champs, types, t.valeurs)])
    return "%s  %s" % (attenuer(debut, couleur), reste)


def _cellule(type_: str, valeur: Any, avec_ms: bool) -> Any:
    if valeur is None:
        return ""
    if type_ == "date":
        return formater_date(valeur, avec_ms)
    if type_ in ("int", "float", "duration"):
        return valeur
    texte = str(valeur)
    # texte du log lu par un tableur : une cellule qui commence par = + - @ serait une formule
    return "'" + texte if texte.startswith(_DEBUTS_FORMULE) else texte


def ecrire_csv(trouvailles: Sequence[Trouvaille], sortie: TextIO, fichiers_courts: Sequence[str],
               champs: Sequence[str], types: Sequence[str], avec_ms: bool = False,
               entete: bool = True) -> int:
    """Écrit les résultats en CSV (`date,fichier,ligne,<champs>`) ; rend le nombre de lignes écrites.

    `trouvailles` peut être n'importe quel itérable (flux paresseux). Les durées sont en secondes,
    un champ absent est une cellule vide, et un texte qui commencerait par `=`, `+`, `-` ou `@` est
    précédé d'une apostrophe (protection contre les formules des tableurs).
    """
    ecrivain = csv.writer(sortie, lineterminator="\n")
    if entete:
        ecrivain.writerow(["date", "fichier", "ligne"] + list(champs))
    n = 0
    for t in trouvailles:
        ecrivain.writerow([formater_date(t.horodatage, avec_ms), fichiers_courts[t.fichier], t.lineno]
                          + [_cellule(type_, v, avec_ms) for type_, v in zip(types, t.valeurs)])
        n += 1
    return n


# ------------------------------------------------------------------ bilan

def lignes_bilan(bilan: Bilan, trouvees: int, limite_atteinte: bool = False) -> List[str]:
    """Bilan d'une recherche (pour la sortie d'erreur / la barre d'état), une phrase par ligne."""
    total = bilan.total
    lignes = ["%d résultat(s)%s dans %d fichier(s) — %d entrée(s) lue(s)"
              % (trouvees, " (limite atteinte)" if limite_atteinte else "", len(bilan.fichiers), total.entrees)]
    if total.sans_date:
        lignes.append("%d résultat(s) sans date valide, non affiché(s)" % total.sans_date)
    non_reconnus = sum(total.non_reconnus.values())
    if non_reconnus:
        detail = ", ".join(["%d %s" % (n, raison) for raison, n in total.non_reconnus.items() if n])
        lignes.append("%d élément(s) non reconnu(s) (%s)" % (non_reconnus, detail))
    if total.desordre:
        lignes.append("%d entrée(s) plus ancienne(s) que la précédente (fichier dans le désordre)" % total.desordre)
    if not bilan.complet:
        lignes.append("analyse incomplète (annulée)")
    lignes.extend(bilan.avertissements)
    return lignes


"""Rendu des résultats : ligne condensée, CSV, noms de fichiers courts, bilan, couleurs ANSI.

Logique pure, partagée par la CLI et l'interface graphique : même rendu partout. Rien de propre à un
logiciel : les noms de champs et leurs types viennent du profil, les couleurs ne dépendent d'aucune
valeur du log.
"""

import csv
import datetime
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, TextIO, Tuple

from analyseur_logs.config import TYPES_NUMERIQUES, ClesRegles, ParamStats, RegleEntree, RegleFenetre
from analyseur_logs.detection import MANQUE, RAFALE, SUIVI, Detection
from analyseur_logs.moteur import horodatage_de
from analyseur_logs.ordre import Bilan, Progression, noms_fichiers_courts
from analyseur_logs.parser import RAISONS
from analyseur_logs.preanalyse import INCERTAIN, KO, OK, SynthesePreanalyse, Verdict, resume
from analyseur_logs.recherche import CHAMP_PAR_DEFAUT, Trouvaille
from analyseur_logs.stats import PERCENTILES, Agregat, Frequences, Resume, Serie
from analyseur_logs.provenance import Provenance
from analyseur_logs.synthese import Synthese

ABSENT = "?"  # champ absent ou invalide
_DEBUTS_FORMULE = ("=", "+", "-", "@", "\t", "\r")  # un tableur les lirait comme une formule


# ------------------------------------------------------------------ valeurs


def formater_date(horodatage: datetime.datetime, avec_ms: bool = False) -> str:
    """`AAAA-MM-JJ HH:MM:SS`, plus `.mmm` si `avec_ms`."""
    texte = "%04d-%02d-%02d %02d:%02d:%02d" % (
        horodatage.year,
        horodatage.month,
        horodatage.day,
        horodatage.hour,
        horodatage.minute,
        horodatage.second,
    )
    if avec_ms:
        texte += ".%03d" % (horodatage.microsecond // 1000)
    return texte


def formater_duree(secondes: float) -> str:
    """`512ms`, `1.5s`, `2min`, `3.2h` : l'unité la plus lisible, sans zéros inutiles."""
    for limite, facteur, unite in ((1.0, 0.001, "ms"), (60.0, 1.0, "s"), (3600.0, 60.0, "min")):
        if abs(secondes) < limite:
            return "%s%s" % (_court(secondes / facteur), unite)
    return "%sh" % _court(secondes / 3600.0)


def formater_duree_arrondie(secondes: float) -> str:
    """Comme `formater_duree`, à une décimale au plus (`59min` plutôt que `58.983min`) : pour une phrase.
    L'unité est choisie après l'arrondi : 3598,8 s donne `1h`, jamais `60min`."""
    for limite, facteur, unite in ((1.0, 0.001, "ms"), (60.0, 1.0, "s"), (3600.0, 60.0, "min")):
        valeur = round(secondes / facteur, 1)
        if abs(valeur * facteur) < limite:
            return "%s%s" % (_court(valeur), unite)
    return "%sh" % _court(round(secondes / 3600.0, 1))


def formater_octets(octets: float) -> str:
    """`512 o`, `1,2 Mo`, `3,4 Go` (virgule décimale, comme le reste de l'affichage français)."""
    for facteur, unite in ((2**30, "Go"), (2**20, "Mo"), (2**10, "Ko")):
        if octets >= facteur:
            return ("%.1f %s" % (octets / facteur, unite)).replace(".", ",")
    return "%d o" % octets


def formater_reste(secondes: float) -> str:
    """`45 s`, `2 min 40`, `1 h 05` : durée restante arrondie, pour la progression."""
    secondes = int(round(secondes))
    if secondes < 60:
        return "%d s" % secondes
    if secondes < 3600:
        return "%d min %02d" % (secondes // 60, secondes % 60)
    return "%d h %02d" % (secondes // 3600, secondes % 3600 // 60)


SEUIL_DEBIT_S = 0.5  # pas de débit avant ce temps écoulé (valeur absurde sinon)
SEUIL_ESTIMATION_S = 2.0  # pas d'estimation avant ce temps écoulé...
SEUIL_ESTIMATION_PART = 0.01  # ... ni avant cette part lue


def texte_progression(p: Progression, ecoule: float) -> str:
    """Ligne de progression de la lecture : fichiers, volume, pourcentage, débit moyen, temps restant estimé.
    Le pourcentage reste sous 100 tant que la lecture n'est pas finie (un fichier peut grossir en cours de lecture)."""
    texte = "lecture : %d/%d fichier(s), %s" % (p.fichiers_finis, p.fichiers_total, formater_octets(p.octets_lus))
    if p.octets_total <= 0:
        return texte
    total = max(p.octets_total, p.octets_lus)  # un fichier qui a grossi : jamais « 1,3 Go/1,2 Go »
    part = p.octets_lus / total
    fini = p.fichiers_finis >= p.fichiers_total > 0
    pourcent = 100 if fini else min(99, int(part * 100))
    texte += "/%s (%d %%)" % (formater_octets(total), pourcent)
    if ecoule >= SEUIL_DEBIT_S and p.octets_lus > 0:
        texte += ", %s/s" % formater_octets(p.octets_lus / ecoule)
        if not fini and ecoule >= SEUIL_ESTIMATION_S and part >= SEUIL_ESTIMATION_PART:
            texte += ", reste ≈ %s" % formater_reste(ecoule * (1.0 - part) / part)
    return texte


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


def nettoyer(texte: str) -> str:
    """Une ligne = un résultat : tout caractère de contrôle (hors espace) devient une espace."""
    if texte.isprintable():
        return texte
    return "".join([c if c.isprintable() else " " for c in texte])


def ligne_condensee(
    t: Trouvaille,
    champs: Sequence[str],
    types: Sequence[str],
    fichier_court: str,
    avec_ms: bool = False,
    couleur: bool = False,
) -> str:
    """`date  fichier:ligne  valeurs`. La première ligne de l'entrée s'affiche telle quelle ;
    les champs choisis s'affichent `nom=valeur`."""
    debut = "%s  %s:%d" % (formater_date(t.horodatage, avec_ms), nettoyer(fichier_court), t.lineno)
    if tuple(champs) == (CHAMP_PAR_DEFAUT,):
        reste = nettoyer(formater_valeur("str", t.valeurs[0]))
    else:
        reste = "  ".join(
            [
                "%s=%s" % (nom, nettoyer(formater_valeur(type_, v, avec_ms)))
                for nom, type_, v in zip(champs, types, t.valeurs)
            ]
        )
    return "%s  %s" % (attenuer(debut, couleur), reste)


def lignes_entree_complete(
    t: Trouvaille,
    champs: Sequence[str],
    types: Sequence[str],
    fichier_court: str,
    lignes: Sequence[str],
    tronquee: bool,
    avec_ms: bool = False,
    couleur: bool = False,
    maximum: int = 0,
) -> List[str]:
    """`search --full` : `date  fichier:ligne` (plus les champs demandés), puis l'entrée complète indentée.
    Les tabulations deviennent quatre espaces (piles d'appels) ; tout autre caractère de contrôle est remplacé."""
    entete = "%s  %s:%d" % (formater_date(t.horodatage, avec_ms), nettoyer(fichier_court), t.lineno)
    if tuple(champs) != (CHAMP_PAR_DEFAUT,):  # la première ligne figure déjà dans l'entrée complète
        entete += "  " + "  ".join(
            [
                "%s=%s" % (nom, nettoyer(formater_valeur(type_, v, avec_ms)))
                for nom, type_, v in zip(champs, types, t.valeurs)
            ]
        )
    sortie = [attenuer(entete, couleur)]
    sortie.extend(["  " + nettoyer(ligne.replace("\t", "    ")) for ligne in lignes])
    if tronquee:
        sortie.append("  … (entrée tronquée à %d lignes)" % maximum)
    return sortie


def _cellule(type_: str, valeur: Any, avec_ms: bool) -> Any:
    if valeur is None:
        return ""
    if type_ == "date":
        return formater_date(valeur, avec_ms)
    if type_ in TYPES_NUMERIQUES:
        return valeur
    texte = str(valeur)
    # texte du log lu par un tableur : une cellule qui commence par = + - @ serait une formule
    return "'" + texte if texte.startswith(_DEBUTS_FORMULE) else texte


def ecrire_csv(
    trouvailles: Iterable[Trouvaille],
    sortie: TextIO,
    fichiers_courts: Sequence[str],
    champs: Sequence[str],
    types: Sequence[str],
    avec_ms: bool = False,
    entete: bool = True,
    entree: Optional[Callable[[Trouvaille], str]] = None,
) -> int:
    """Écrit les résultats en CSV (`date,fichier,ligne,<champs>`) ; rend le nombre de lignes écrites.

    `trouvailles` peut être n'importe quel itérable (flux paresseux). Les durées sont en secondes,
    un champ absent est une cellule vide, et un texte qui commencerait par `=`, `+`, `-` ou `@` est
    précédé d'une apostrophe (protection contre les formules des tableurs). `entree` (`search --full`) ajoute
    une colonne `entree` : l'entrée complète, lignes séparées par un saut de ligne.
    """
    ecrivain = csv.writer(sortie, lineterminator="\n")
    if entete:
        ecrivain.writerow(["date", "fichier", "ligne"] + list(champs) + (["entree"] if entree is not None else []))
    n = 0
    for t in trouvailles:
        ecrivain.writerow(
            [formater_date(t.horodatage, avec_ms), _texte_csv(fichiers_courts[t.fichier]), t.lineno]
            + [_cellule(type_, v, avec_ms) for type_, v in zip(types, t.valeurs)]
            + ([_texte_csv(entree(t))] if entree is not None else [])
        )
        n += 1
    return n


# ------------------------------------------------------------------ bilan


def lignes_bilan(bilan: Bilan, trouvees: int, limite_atteinte: bool = False) -> List[str]:
    """Bilan d'une recherche (pour la sortie d'erreur / la barre d'état), une phrase par ligne."""
    total = bilan.total
    lignes = [
        "%d résultat(s)%s dans %d fichier(s) — %d entrée(s) lue(s)"
        % (trouvees, " (limite atteinte)" if limite_atteinte else "", len(bilan.fichiers), total.entrees)
    ]
    if total.sans_date:
        lignes.append("%d résultat(s) sans date valide, non affiché(s)" % total.sans_date)
    return lignes + lignes_diagnostic(bilan)


LONGUEUR_EXEMPLE = 120  # caractères de la ligne fautive montrés dans le bilan


def _lignes_exemples(bilan: Bilan) -> List[str]:
    """Une ligne par raison de non-reconnaissance : le premier exemple (dans l'ordre des fichiers), avec
    `fichier:ligne`, et le nombre d'autres fichiers touchés."""
    noms = noms_fichiers_courts(bilan.fichiers)
    lignes = []  # type: List[str]
    for raison in RAISONS:
        concernes = [(i, s.exemples[raison]) for i, s in enumerate(bilan.par_fichier) if raison in s.exemples]
        if not concernes:
            continue
        index, exemple = concernes[0]
        extrait = nettoyer(exemple.extrait)
        if len(extrait) > LONGUEUR_EXEMPLE:
            extrait = extrait[:LONGUEUR_EXEMPLE] + "…"
        nom = noms[index] if index < len(noms) else bilan.par_fichier[index].source
        extrait = "« %s »" % extrait if extrait.strip() else "(ligne vide)"
        texte = "  %s : %s:%d %s (%s)" % (raison, nettoyer(nom), exemple.ligne, extrait, nettoyer(exemple.detail))
        if len(concernes) > 1:
            texte += " — aussi dans %d autre(s) fichier(s)" % (len(concernes) - 1)
        lignes.append(texte)
    return lignes


def lignes_diagnostic(bilan: Bilan) -> List[str]:
    """Ce qui concerne la qualité de la lecture, commun à toutes les commandes : non reconnus, désordre,
    analyse annulée, avertissements."""
    total = bilan.total
    lignes = []  # type: List[str]
    non_reconnus = sum(total.non_reconnus.values())
    if non_reconnus:
        detail = ", ".join(["%d %s" % (n, raison) for raison, n in total.non_reconnus.items() if n])
        lignes.append("%d élément(s) non reconnu(s) (%s)" % (non_reconnus, detail))
        lignes.extend(_lignes_exemples(bilan))
    if total.desordre:
        lignes.append("%d entrée(s) plus ancienne(s) que la précédente (fichier dans le désordre)" % total.desordre)
    if total.lignes_coupees:
        lignes.append(
            "%d ligne(s) coupée(s) : plus longues que max_line_length du profil (début gardé, fin ignorée)"
            % total.lignes_coupees
        )
    if total.cles_coupees:
        lignes.append(
            "%d valeur(s) de clé group_by / correlate coupée(s) à max_key_length du profil "
            "(deux clés qui ne diffèrent qu'après sont confondues)" % total.cles_coupees
        )
    if not bilan.complet:
        lignes.append("analyse incomplète (annulée)")
    lignes.extend(bilan.avertissements)
    return lignes


# ------------------------------------------------------------------ détections (anomalies)


def cle_texte(d: Detection, cles: ClesRegles, avec_ms: bool) -> str:
    noms, types = cles.get(d.index, ((), ()))
    return " ".join(
        [
            "%s=%s" % (nom, nettoyer(formater_valeur(type_, horodatage_de(v) if type_ == "date" else v, avec_ms)))
            for nom, type_, v in zip(noms, types, d.cle)
        ]
    )


def entree_texte(e: Tuple[int, int, int], fichiers_courts: Sequence[str]) -> str:
    return "%s:%d" % (nettoyer(fichiers_courts[e[1]]), e[2])


def fin_texte(d: Detection, avec_ms: bool) -> str:
    """Date de fin : l'heure seule si c'est le même jour que le début."""
    debut, fin = formater_date(horodatage_de(d.debut), avec_ms), formater_date(horodatage_de(d.fin), avec_ms)
    return fin[len("AAAA-MM-JJ ") :] if fin[:10] == debut[:10] else fin


def description_detection(d: Detection) -> str:
    duree = formater_duree((d.fin - d.debut) / 1e6)
    if d.genre == RAFALE:
        return "%d entrées en %s" % (d.nb_entrees, duree)
    if d.genre == SUIVI:
        return "suivi en %s" % duree
    if d.genre == MANQUE:
        return "sans suite en %s" % duree
    return "sans suite à ce jour (délai de %s en cours à la fin des fichiers)" % duree


def _localisation(d: Detection, fichiers_courts: Sequence[str], details: bool) -> str:
    """`fichier:ligne` des entrées gardées : première … dernière pour une rafale, toutes avec `details`
    (« … et N autres » quand la détection n'a gardé qu'une partie des entrées), A → B pour un suivi."""
    textes = [entree_texte(e, fichiers_courts) for e in d.entrees]
    if len(textes) == 1:
        return textes[0]
    if details:
        omises = d.nb_entrees - len(textes)
        if d.genre == RAFALE and omises > 0:
            textes.insert(len(textes) - 1, "… et %d autres" % omises)
        return " ".join(textes)
    if d.genre == RAFALE:
        return "%s … %s" % (textes[0], textes[-1])
    return " → ".join(textes)


def ligne_detection(
    d: Detection,
    cles: ClesRegles,
    fichiers_courts: Sequence[str],
    avec_ms: bool = False,
    couleur: bool = False,
    details: bool = False,
) -> str:
    """`début → fin  règle  clé  description  fichier:ligne …` (première et dernière entrée, ou toutes
    avec `details`)."""
    debut = "%s → %s" % (formater_date(horodatage_de(d.debut), avec_ms), fin_texte(d, avec_ms))
    localisation = _localisation(d, fichiers_courts, details)
    morceaux = [attenuer(debut, couleur), d.regle]
    cle = cle_texte(d, cles, avec_ms)
    if cle:
        morceaux.append(cle)
    morceaux.extend([description_detection(d), localisation])
    return "  ".join(morceaux)


def _texte_csv(texte: str) -> str:
    return "'" + texte if texte.startswith(_DEBUTS_FORMULE) else texte


def ecrire_csv_detections(
    detections: Iterable[Detection],
    sortie: TextIO,
    cles: ClesRegles,
    fichiers_courts: Sequence[str],
    avec_ms: bool = False,
    details: bool = False,
    entete: bool = True,
) -> int:
    """CSV `type,regle,debut,fin,duree_s,cle,nb_entrees,fichier_debut,ligne_debut,fichier_fin,ligne_fin`
    (plus `entrees` avec `details`) ; rend le nombre de lignes. Les textes sont protégés comme dans
    `ecrire_csv`."""
    ecrivain = csv.writer(sortie, lineterminator="\n")
    if entete:
        colonnes = [
            "type",
            "regle",
            "debut",
            "fin",
            "duree_s",
            "cle",
            "nb_entrees",
            "fichier_debut",
            "ligne_debut",
            "fichier_fin",
            "ligne_fin",
        ]
        ecrivain.writerow(colonnes + (["entrees"] if details else []))
    n = 0
    for d in detections:
        ligne = _colonnes_detection(d, cles, fichiers_courts, avec_ms)
        if details:
            ligne.append(_texte_csv(_localisation(d, fichiers_courts, True)))
        ecrivain.writerow(ligne)
        n += 1
    return n


def _colonnes_detection(d: Detection, cles: ClesRegles, fichiers_courts: Sequence[str], avec_ms: bool) -> List[Any]:
    """Les 11 premières colonnes du CSV d'une détection (voir `ecrire_csv_detections`)."""
    premiere, derniere = d.entrees[0], d.entrees[-1]
    return [
        d.genre,
        _texte_csv(d.regle),
        formater_date(horodatage_de(d.debut), avec_ms),
        formater_date(horodatage_de(d.fin), avec_ms),
        "%.3f" % ((d.fin - d.debut) / 1e6),
        _texte_csv(cle_texte(d, cles, avec_ms)),
        d.nb_entrees,
        _texte_csv(fichiers_courts[premiere[1]]),
        premiere[2],
        _texte_csv(fichiers_courts[derniere[1]]),
        derniere[2],
    ]


# ------------------------------------------------------------------ run (résultat par règle)

GENRES_REGLE = {"entry": "règle d'entrée", "window": "fenêtre", "sequence": "séquence"}


def ligne_entete_section(section: Any) -> str:
    return "== %s (%s) ==" % (nettoyer(section.regle), GENRES_REGLE.get(section.genre, section.genre))


def ligne_pied_section(section: Any, affichees: int) -> str:
    """`→ N entrée(s) retenue(s)` ou `→ N détection(s)`, avec ce que `--limit` a coupé et ce qui n'est pas listé."""
    if section.genre == "entry":
        texte = "→ %d entrée(s) retenue(s)" % section.total
        if section.sans_date:
            texte += " ; %d autre(s) sans date valide, non affichée(s)" % section.sans_date
    else:
        texte = "→ %d détection(s)" % section.total
        if section.incomplets:
            texte += " ; %d incomplet(s) (délai encore ouvert à la fin des fichiers), non comptés" % section.incomplets
        if section.pertes:
            texte += " ; %d perte(s) d'état (augmenter max_groups ou max_pending)" % section.pertes
    if section.limite_atteinte:
        texte += " ; limite atteinte : %d affichée(s)" % affichees
    return texte


def lignes_bilan_run(bilan: Bilan, sections: Sequence[Any]) -> List[str]:
    """Bilan de `run` (sortie d'erreur) : règles exécutées, ce qui a été perdu ou non listé, diagnostic de lecture."""
    total = bilan.total
    lignes = [
        "%d règle(s) exécutée(s) dans %d fichier(s) — %d entrée(s) lue(s)"
        % (len(sections), len(bilan.fichiers), total.entrees)
    ]
    for section in sections:
        if section.genre == "entry" and section.sans_date:
            lignes.append(
                "%s : %d résultat(s) sans date valide, non affiché(s)" % (nettoyer(section.regle), section.sans_date)
            )
        if section.pertes:
            lignes.append(
                "%s : %d perte(s) d'état, détections possiblement incomplètes (augmenter max_groups ou max_pending)"
                % (nettoyer(section.regle), section.pertes)
            )
    sans_cle = {nom: c for nom, c in total.sans_cle.items() if c}
    if sans_cle:
        lignes.append(
            "%d entrée(s) sans clé, ignorée(s) par la règle : %s"
            % (sum(sans_cle.values()), ", ".join(["%s : %d" % kv for kv in sans_cle.items()]))
        )
    return lignes + lignes_diagnostic(bilan)


COLONNES_EXECUTION = [
    "regle",
    "type",
    "debut",
    "fin",
    "duree_s",
    "cle",
    "nb_entrees",
    "fichier_debut",
    "ligne_debut",
    "fichier_fin",
    "ligne_fin",
    "entrees",
]


def colonnes_csv_execution(champs: Sequence[str], avec_entree: bool) -> List[str]:
    return list(COLONNES_EXECUTION) + list(champs) + (["entree"] if avec_entree else [])


def ligne_csv_execution(
    section: Any,
    element: Any,
    cles: ClesRegles,
    fichiers_courts: Sequence[str],
    champs: Sequence[str],
    types: Sequence[str],
    avec_ms: bool,
    details: bool,
    entree: Optional[str] = None,
) -> List[Any]:
    """Une ligne du CSV de `run` : colonnes des détections (type `entree` pour une entrée retenue), puis les
    champs affichés (vides pour une détection), puis l'entrée complète (`--full`)."""
    supplement = [""] * len(champs)
    if section.genre == "entry":
        date = formater_date(element.horodatage, avec_ms)
        nom = _texte_csv(fichiers_courts[element.fichier])
        ligne = [
            _texte_csv(section.regle),
            "entree",
            date,
            date,
            "0.000",
            "",
            1,
            nom,
            element.lineno,
            nom,
            element.lineno,
            "",
        ]  # type: List[Any]
        supplement = [_cellule(type_, v, avec_ms) for type_, v in zip(types, element.valeurs)]
    else:
        colonnes = _colonnes_detection(element, cles, fichiers_courts, avec_ms)  # type, règle, début...
        ligne = (
            [colonnes[1], colonnes[0]]
            + colonnes[2:]
            + [_texte_csv(_localisation(element, fichiers_courts, True)) if details else ""]
        )
    return ligne + supplement + ([_texte_csv(entree)] if entree is not None else [])


def lignes_bilan_anomalies(
    bilan: Bilan,
    detections: Mapping[str, int],
    incomplets: Mapping[str, int],
    evictions: int = 0,
    debordements: int = 0,
    then_seuls: int = 0,
    afficher_incomplets: bool = True,
) -> List[str]:
    """Bilan de `anomalies` : détections par règle, incomplets, entrées sans clé, limites d'état atteintes."""
    total = bilan.total
    n = sum(detections.values())
    detail = ", ".join(["%s : %d" % (nom, c) for nom, c in detections.items() if c])
    lignes = [
        "%d détection(s)%s dans %d fichier(s) — %d entrée(s) lue(s)"
        % (n, " (%s)" % detail if detail else "", len(bilan.fichiers), total.entrees)
    ]
    if incomplets:
        lignes.append(
            "%d incomplet(s) (délai encore ouvert à la fin des fichiers), non comptés comme détections : %s"
            % (sum(incomplets.values()), ", ".join(["%s : %d" % kv for kv in incomplets.items()]))
        )
        if not afficher_incomplets:
            lignes[-1] += " (non affichés)"
    sans_cle = {nom: c for nom, c in total.sans_cle.items() if c}
    if sans_cle:
        lignes.append(
            "%d entrée(s) sans clé, ignorée(s) par la règle : %s"
            % (sum(sans_cle.values()), ", ".join(["%s : %d" % kv for kv in sans_cle.items()]))
        )
    if evictions:
        lignes.append(
            "%d groupe(s) de fenêtre évincé(s) : un comptage partiel a été perdu (augmenter max_groups)" % evictions
        )
    if debordements:
        lignes.append(
            "%d séquence(s) en attente abandonnée(s) : trop de A sans B (augmenter max_pending)" % debordements
        )
    if then_seuls:
        lignes.append("%d B sans A en attente" % then_seuls)
    return lignes + lignes_diagnostic(bilan)


# ------------------------------------------------------------------ statistiques

LARGEUR_BARRE = 40
SECTIONS_CSV = ("total", "frequence", "sans_valeur", "resume", "serie")


def compte_texte(f: Frequences, n: int) -> str:
    return "≈ %d (± %d)" % (n, f.erreur_max) if f.approx else str(n)


def format_case(debut: int, pas: int) -> str:
    """Début de case de série : l'heure s'arrête à la précision du pas."""
    try:
        texte = formater_date(horodatage_de(debut), avec_ms=pas % 10**6 != 0)  # pas sous la seconde : millisecondes
    except OverflowError:  # case de la première année, arrondie avant la date minimale
        return "(date hors plage)"
    if pas % (86400 * 10**6) == 0:
        return texte[:10]
    if pas % (3600 * 10**6) == 0 or pas % (60 * 10**6) == 0:
        return texte[:16]
    return texte


def lignes_frequences(nom: str, f: Frequences, type_: str, top: int) -> List[str]:
    lignes = [
        "%s : %d valeur(s) comptée(s)%s"
        % (nom, f.total, "" if not f.approx else ", plus de %d valeurs distinctes : comptes approchés" % f.max_keys)
    ]
    if not f.approx:
        lignes[0] += ", %d distincte(s)" % f.distinctes()
    classees = f.top(top)
    largeur = max([len(compte_texte(f, n)) for _, n in classees] + [1])
    for valeur, n in classees:
        part = 100.0 * n / f.total if f.total else 0.0
        lignes.append(
            "  %*s  %5.1f %%  %s" % (largeur, compte_texte(f, n), part, nettoyer(formater_valeur(type_, valeur)))
        )
    reste = f.distinctes() - len(classees)
    if reste > 0:
        lignes.append("  … et %d autre(s) valeur(s)" % reste)
    if f.sans_valeur:
        lignes.append("  (sans valeur) : %d" % f.sans_valeur)
    return lignes


def lignes_resume(nom: str, r: Resume, type_: str) -> List[str]:
    en_tete = "%s : %d valeur(s)" % (nom, r.n) + (", %d sans valeur" % r.sans_valeur if r.sans_valeur else "")
    if not r.n:
        return [en_tete]
    exact = "min %s  max %s  moyenne %s" % (
        formater_valeur(type_, r.minimum),
        formater_valeur(type_, r.maximum),
        formater_valeur("float" if type_ == "int" else type_, r.moyenne()),
    )
    approche = "  ".join(
        ["p%d ≈ %s" % (q, formater_valeur(type_ if type_ != "int" else "float", r.percentile(q))) for q in PERCENTILES]
    )
    return [en_tete, "  " + exact, "  " + approche]


def lignes_serie(serie: Serie, avec_barres: bool = True) -> List[str]:
    cases, complete = serie.lignes()
    lignes = [
        "série par pas de %s : %d case(s)%s"
        % (
            formater_duree(serie.pas / 1e6),
            len(cases),
            "" if complete else " (série creuse : intervalle trop grand pour être complété par des zéros)",
        )
    ]
    plus_grand = max([n for _, n in cases] + [1])
    largeur = len(str(plus_grand))
    for debut, n in cases:
        barre = "#" * int(round(LARGEUR_BARRE * n / plus_grand)) if avec_barres else ""
        lignes.append("  %s  %*d  %s" % (format_case(debut, serie.pas), largeur, n, barre))
    if serie.hors_plafond:
        lignes.append(
            "  %d entrée(s) dans des cases au-delà du plafond de %d cases : augmenter le pas (--by) ou max_buckets"
            % (serie.hors_plafond, serie.max_buckets)
        )
    return lignes


def lignes_stats(agregat: Agregat, params: ParamStats, types: Mapping[str, str]) -> List[str]:
    """Rendu texte des statistiques (stdout) : total, comptages, résumés, série."""
    lignes = [
        "%d entrée(s) comptée(s)" % agregat.entrees
        + (", dont %d sans date valide (hors série)" % agregat.sans_date if agregat.sans_date else "")
    ]
    for nom in params.count_by:
        lignes.append("")
        lignes.extend(lignes_frequences(nom, agregat.frequences[nom], types[nom], params.top))
    for nom in params.summary:
        lignes.append("")
        lignes.extend(lignes_resume(nom, agregat.resumes[nom], types[nom]))
    if agregat.serie is not None:
        lignes.append("")
        lignes.extend(lignes_serie(agregat.serie))
    return lignes


def ecrire_csv_stats(
    agregat: Agregat, params: ParamStats, types: Mapping[str, str], sortie: TextIO, entete: bool = True
) -> int:
    """CSV long `section,champ,cle,valeur,erreur_max` (sections de `SECTIONS_CSV`) ; rend le nombre de lignes.

    `frequence` : les `top` valeurs ; `valeur` est le compte (un minorant, à `erreur_max` près, si le champ
    a dépassé `max_keys`). `resume` : n, min, max, moyenne, p50..p99 (percentiles à 1 % près, durées en
    secondes). `serie` : `cle` = début de case. Textes protégés contre les formules des tableurs.
    """
    ecrivain = csv.writer(sortie, lineterminator="\n")
    lignes = []  # type: List[List[Any]]
    lignes.append(["total", "", "entrees", agregat.entrees, ""])
    lignes.append(["total", "", "sans_date", agregat.sans_date, ""])
    for nom in params.count_by:
        f = agregat.frequences[nom]
        for valeur, n in f.top(params.top):
            lignes.append(["frequence", _texte_csv(nom), _cellule(types[nom], valeur, False), n, f.erreur_max])
        lignes.append(["sans_valeur", _texte_csv(nom), "", f.sans_valeur, ""])
    for nom in params.summary:
        r = agregat.resumes[nom]
        lignes.append(["resume", _texte_csv(nom), "n", r.n, ""])
        lignes.append(["sans_valeur", _texte_csv(nom), "", r.sans_valeur, ""])
        if r.n:
            for cle, valeur in [("min", r.minimum), ("max", r.maximum), ("moyenne", r.moyenne())] + [
                ("p%d" % q, r.percentile(q)) for q in PERCENTILES
            ]:
                lignes.append(["resume", _texte_csv(nom), cle, valeur, ""])
    if agregat.serie is not None:
        cases, _ = agregat.serie.lignes()
        for debut, n in cases:
            lignes.append(["serie", "", format_case(debut, agregat.serie.pas), n, ""])
        if agregat.serie.hors_plafond:
            lignes.append(["serie", "", "hors_plafond", agregat.serie.hors_plafond, ""])
    if entete:
        ecrivain.writerow(["section", "champ", "cle", "valeur", "erreur_max"])
    ecrivain.writerows(lignes)
    return len(lignes)


def lignes_bilan_stats(bilan: Bilan, agregat: Agregat, periode: bool = False) -> List[str]:
    """Bilan de `stats` (stderr) : entrées comptées, sans date, champs invalides, approximations."""
    total = bilan.total
    lignes = [
        "%d entrée(s) comptée(s) sur %d lue(s), dans %d fichier(s)"
        % (agregat.entrees, total.entrees, len(bilan.fichiers))
    ]
    if agregat.sans_date:
        lignes.append(
            "%d entrée(s) retenue(s) sans date valide : %s"
            % (agregat.sans_date, "exclues de la période" if periode else "comptées, mais hors de la série")
        )
    invalides = {nom: n for nom, n in total.invalides.items() if n}
    if invalides:
        lignes.append(
            "valeurs invalides (devenues « sans valeur », sur toutes les entrées lues) : %s"
            % ", ".join(["%s : %d" % kv for kv in sorted(invalides.items())])
        )
    approchees = [nom for nom, f in agregat.frequences.items() if f.approx]
    if approchees:
        lignes.append("comptes approchés (plus de valeurs distinctes que max_keys) : %s" % ", ".join(approchees))
    return lignes + lignes_diagnostic(bilan)


# ------------------------------------------------------------------ synthèse (report)


def lignes_detections_synthese(syn: Synthese, couleur: bool = False, details: bool = False) -> List[str]:
    """Section « anomalies » du rapport : par règle, total exact puis détections gardées, puis incomplets."""
    if not syn.regles_anomalies:
        return ["aucune règle de fenêtre ni de séquence dans ce profil"]
    lignes = []  # type: List[str]
    for nom in syn.regles_anomalies:
        total = syn.totaux.get(nom, 0)
        lignes.append("%s : %d détection(s)" % (nom, total))
        for d in syn.detections.get(nom, []):
            lignes.append("  " + ligne_detection(d, syn.cles, syn.fichiers_courts, syn.avec_ms, couleur, details))
        reste = syn.tronquees(nom)
        if reste:
            lignes.append(
                "  … et %d autre(s) (liste complète : sentinelle anomalies --rule %s --format csv)" % (reste, nom)
            )
    for nom in syn.regles_anomalies:
        liste = syn.incomplets.get(nom, [])
        total = syn.totaux_incomplets.get(nom, 0)
        if total:
            lignes.append("%s : %d incomplet(s) (délai encore ouvert à la fin des fichiers)" % (nom, total))
            lignes.extend(
                ["  " + ligne_detection(d, syn.cles, syn.fichiers_courts, syn.avec_ms, couleur, details) for d in liste]
            )
            if total > len(liste):
                lignes.append("  … et %d autre(s)" % (total - len(liste)))
    return lignes


def lignes_bilan_synthese(syn: Synthese) -> List[str]:
    """Bilan complet du rapport : statistiques puis anomalies (sans doublon des lignes de diagnostic)."""
    lignes = lignes_bilan_stats(syn.bilan, syn.agregat, syn.periode)
    if syn.regles_anomalies:
        anomalies = lignes_bilan_anomalies(
            syn.bilan, syn.totaux, syn.totaux_incomplets, syn.evictions, syn.debordements, syn.then_seuls
        )
        diagnostic = set(lignes_diagnostic(syn.bilan))
        lignes.extend([l for l in anomalies[1:] if l not in diagnostic])  # [0] répète le total des entrées lues
    return lignes


def lignes_provenance(p: Provenance) -> List[str]:
    """Bloc « Provenance » du rapport texte : de quoi refaire la même exécution."""
    lignes = [
        "== Provenance ==",
        "outil : %s (Python %s)" % (nettoyer(p.outil), nettoyer(p.python)),
        "généré le : %s" % nettoyer(p.genere_le),
        "profil : %s (grammaire %d)" % (nettoyer(p.profil), p.grammaire),
        "empreinte SHA-256 du profil : %s" % nettoyer(p.profil_sha256),
        "dossier : %s" % nettoyer(p.dossier),
        "commande : %s" % nettoyer(p.commande),
        "fichiers : %d (%d octets)" % (len(p.fichiers), p.octets_total),
    ]
    for f in p.fichiers:
        modifie = ", modifié le %s" % nettoyer(f.modifie) if f.modifie else ""
        lignes.append("  %s : %d octets%s" % (nettoyer(f.chemin), f.octets, modifie))
    return lignes


def lignes_csv_provenance(p: Provenance) -> List[List[Any]]:
    """Lignes de la section `provenance` du CSV du rapport (mêmes 5 colonnes que le reste)."""
    champs = [
        ("outil", p.outil),
        ("python", p.python),
        ("genere_le", p.genere_le),
        ("dossier", p.dossier),
        ("commande", p.commande),
        ("profil", p.profil),
        ("profil_sha256", p.profil_sha256),
        ("grammaire", p.grammaire),
    ]
    lignes = [
        ["provenance", "", cle, _texte_csv(valeur) if isinstance(valeur, str) else valeur, ""] for cle, valeur in champs
    ]  # type: List[List[Any]]
    for f in p.fichiers:
        lignes.append(["provenance", "fichier", _texte_csv(f.chemin), f.octets, ""])
        if f.modifie:
            lignes.append(["provenance", "fichier_modifie", _texte_csv(f.chemin), f.modifie, ""])
    return lignes


def lignes_regles_entree(syn: Synthese) -> List[str]:
    """Une ligne par règle d'entrée du profil : combien d'entrées elle retient."""
    if not syn.regles_entree:
        return ["aucune règle d'entrée dans ce profil"]
    return ["%s : %d entrée(s) retenue(s)" % (nettoyer(nom), syn.selections.get(nom, 0)) for nom in syn.regles_entree]


def lignes_rapport(syn: Synthese, couleur: bool = False, details: bool = False) -> List[str]:
    """Rapport texte : en-tête, bilan, statistiques, anomalies."""
    entete = "Rapport — profil « %s » — %d fichier(s) : %s" % (
        nettoyer(syn.profil),
        len(syn.bilan.fichiers),
        ", ".join([nettoyer(n) for n in syn.fichiers_courts]),
    )
    lignes = [entete, ""]
    if syn.provenance is not None:
        lignes.extend(lignes_provenance(syn.provenance))
        lignes.append("")
    lignes.append("== Bilan ==")
    lignes.extend(lignes_bilan_synthese(syn))
    lignes.extend(["", "== Statistiques =="])
    lignes.extend(lignes_stats(syn.agregat, syn.params, syn.types))
    lignes.extend(["", "== Règles d'entrée : %d règle(s) ==" % len(syn.regles_entree)])
    lignes.extend(lignes_regles_entree(syn))
    lignes.extend(["", "== Anomalies : %d détection(s) ==" % syn.total_detections()])
    lignes.extend(lignes_detections_synthese(syn, couleur, details))
    return lignes


def ecrire_csv_synthese(syn: Synthese, sortie: TextIO) -> int:
    """CSV du rapport : celui de `stats` plus les sections `anomalie_total` (champ = règle, cle = genre,
    valeur = nombre exact) et `anomalie` (champ = règle, cle = `début;fin;clé;fichier:ligne…`, valeur = genre,
    au plus `max_detections` par règle)."""
    ecrivain = csv.writer(sortie, lineterminator="\n")
    if syn.provenance is None:
        n = ecrire_csv_stats(syn.agregat, syn.params, syn.types, sortie)
    else:  # l'en-tête reste la première ligne ; la provenance vient juste après, avant les statistiques
        ecrivain.writerow(["section", "champ", "cle", "valeur", "erreur_max"])
        provenance = lignes_csv_provenance(syn.provenance)
        ecrivain.writerows(provenance)
        n = len(provenance) + ecrire_csv_stats(syn.agregat, syn.params, syn.types, sortie, entete=False)
    lignes = []  # type: List[List[Any]]
    for nom in syn.regles_entree:
        lignes.append(["regle_entree", _texte_csv(nom), "selections", syn.selections.get(nom, 0), ""])
    for nom in syn.regles_anomalies:
        lignes.append(["anomalie_total", _texte_csv(nom), "detections", syn.totaux.get(nom, 0), ""])
        lignes.append(["anomalie_total", _texte_csv(nom), "incomplets", syn.totaux_incomplets.get(nom, 0), ""])
        for d in syn.detections.get(nom, []) + syn.incomplets.get(nom, []):
            localisation = _localisation(d, syn.fichiers_courts, True)
            cle = ";".join(
                [
                    formater_date(horodatage_de(d.debut), syn.avec_ms),
                    formater_date(horodatage_de(d.fin), syn.avec_ms),
                    cle_texte(d, syn.cles, syn.avec_ms),
                    localisation,
                ]
            )
            lignes.append(["anomalie", _texte_csv(nom), _texte_csv(cle), d.genre, ""])
    ecrivain.writerows(lignes)
    return n + len(lignes)


# ------------------------------------------------------------------ pré-analyse

_COULEURS_VERDICT = {OK: "32", KO: "31", INCERTAIN: "33"}  # vert, rouge, jaune : le mot est toujours écrit aussi


def _verdict_colore(statut: str, couleur: bool) -> str:
    marque = "[%s]" % statut
    return "\x1b[%sm%s\x1b[0m" % (_COULEURS_VERDICT[statut], marque) if couleur else marque


def position_texte(
    position: Tuple[int, Optional[int], Optional[int]], fichiers_courts: Sequence[str], avec_ms: bool, debut: bool
) -> str:
    t, fichier, ligne = position
    date = formater_date(horodatage_de(t), avec_ms)
    if fichier is None or ligne is None:
        return "%s (%s de période)" % (date, "début" if debut else "fin")
    return "%s (%s:%d)" % (date, nettoyer(fichiers_courts[fichier]), ligne)


def accord(n: int, singulier: str, pluriel: str) -> str:
    """Singulier pour 0 et 1, comme en français (« 0 attendue », « 2 attendues »)."""
    return singulier if n <= 1 else pluriel


def _objet_controle(v: Verdict) -> Tuple[str, str, bool]:
    """Ce que compte un contrôle : (singulier, pluriel, féminin) ; entrées, ou détections de la règle citée."""
    regle = v.controle.regle
    if regle is None or isinstance(regle, RegleEntree):
        return "entrée", "entrées", True
    if isinstance(regle, RegleFenetre):
        return "rafale", "rafales", True
    if regle.mode == "missing":
        return "manque", "manques", False
    if regle.mode == "followed_by":
        return "suivi", "suivis", False
    raise ValueError("mode de séquence inconnu : %r" % regle.mode)


def raison_verdict(v: Verdict) -> str:
    """Pourquoi un contrôle est OK, KO ou INCERTAIN, en une phrase : « 25 entrées trouvées, aucune n'est permise »,
    « 40 entrées trouvées, mais 5 silences de plus de 5s (le plus long : 12s) ». Commune à la CLI, au CSV, au
    rapport HTML et à la page ; la description du contrôle (le profil) dit de quoi il s'agit."""
    c = v.controle
    singulier, pluriel, feminin = _objet_controle(v)
    e = "e" if feminin else ""
    n = v.nombre
    if n == 0:
        texte = "aucun%s %s trouvé%s" % (e, singulier, e)
    else:
        texte = "%d %s trouvé%s" % (n, accord(n, singulier, pluriel), e + accord(n, "", "s"))
    if c.kind == "forbidden":
        if c.seuil == 0:
            if n:
                texte += ", aucun%s n'est permis%s" % (e, e)
        else:
            texte += ", %d au plus %s permis%s" % (
                c.seuil,
                accord(c.seuil, "est", "sont"),
                e + accord(c.seuil, "", "s") if feminin else "",
            )
    else:
        texte += ", au moins %d attendu%s" % (c.seuil, e + accord(c.seuil, "", "s"))
    if v.trous:
        duree = formater_duree(c.max_gap.total_seconds()) if c.max_gap else "?"
        texte += ", mais %d %s de plus de %s" % (v.trous, accord(v.trous, "silence", "silences"), duree)
        if v.plus_longs:
            texte += " (le plus long : %s)" % formater_duree_arrondie(max(d for d, _, _ in v.plus_longs) / 1e6)
    if v.incomplets:
        texte += " ; %d %s non compté%s (délai encore ouvert à la fin des fichiers)" % (
            v.incomplets,
            accord(v.incomplets, "incomplet", "incomplets"),
            accord(v.incomplets, "", "s"),
        )
    if v.sans_date:
        texte += " ; dont %d sans date valide" % v.sans_date
    if v.statut == INCERTAIN:
        texte += " ; résultat incertain : %d %s par la limite de mémoire (augmenter max_groups ou max_pending)" % (
            v.pertes,
            accord(v.pertes, "groupe ou attente perdu", "groupes ou attentes perdus"),
        )
    return texte


def titre_controle(v: Verdict) -> str:
    """Ce que vérifie le contrôle : sa description, ou son nom s'il n'en a pas."""
    return v.controle.description or v.controle.name


def lignes_details(
    v: Verdict, fichiers_courts: Sequence[str], cles: ClesRegles, avec_ms: bool, couleur: bool
) -> List[str]:
    nom = nettoyer(v.controle.name)
    lignes = []  # type: List[str]
    if v.cas:
        lignes.append(
            "-- %s : %d cas, %s --" % (nom, v.nombre, "les %d plus anciens" % len(v.cas) if v.reste else "tous")
        )
        for t, fichier, ligne, extrait in v.cas:
            lignes.append(
                "  %s  %s:%d  %s"
                % (
                    attenuer(formater_date(horodatage_de(t), avec_ms), couleur),
                    nettoyer(fichiers_courts[fichier]),
                    ligne,
                    nettoyer(extrait),
                )
            )
    elif v.detections:
        lignes.append(
            "-- %s : %d détection(s), %s --"
            % (nom, v.nombre, "les %d premières" % len(v.detections) if v.reste else "toutes")
        )
        for d in v.detections:
            lignes.append("  " + ligne_detection(d, cles, fichiers_courts, avec_ms, couleur))
    if v.reste:
        lignes.append("  … et %d autre(s)" % v.reste)
    if v.plus_longs:
        lignes.append(
            "-- %s : %d silence(s), %s --"
            % (nom, v.trous, "les %d plus longs" % len(v.plus_longs) if v.trous > len(v.plus_longs) else "tous")
        )
        for duree, de, a in v.plus_longs:
            lignes.append(
                "  %s  de %s à %s"
                % (
                    formater_duree(duree / 1e6),
                    position_texte(de, fichiers_courts, avec_ms, True),
                    position_texte(a, fichiers_courts, avec_ms, False),
                )
            )
    return lignes


def lignes_preanalyse(
    nom_profil: str,
    verdicts: Sequence[Verdict],
    fichiers_courts: Sequence[str],
    cles: ClesRegles,
    avec_ms: bool = False,
    couleur: bool = False,
    periode: Optional[Tuple[Optional[int], Optional[int]]] = None,
    entrees: int = 0,
) -> List[str]:
    """Rendu texte de la pré-analyse : un verdict par contrôle, puis le détail des seuls contrôles non OK."""
    lignes = ["== Pré-analyse : %s ==" % nettoyer(nom_profil)]
    if periode is not None and periode[0] is not None and periode[1] is not None:
        lignes.append(
            "Période : %s → %s (%d fichier(s), %d entrée(s))"
            % (
                formater_date(horodatage_de(periode[0]), avec_ms),
                formater_date(horodatage_de(periode[1]), avec_ms),
                len(fichiers_courts),
                entrees,
            )
        )
    lignes.append("")
    largeur = max([len(v.controle.name) for v in verdicts] + [1])
    marques = len("[INCERTAIN]") if any(v.statut == INCERTAIN for v in verdicts) else len("[OK]") + 1
    for v in verdicts:
        c = v.controle
        marque = _verdict_colore(v.statut, couleur) + " " * (marques - len("[%s]" % v.statut))
        ligne = "%s %s  %s" % (marque, nettoyer(c.name).ljust(largeur), raison_verdict(v))
        if c.description:
            ligne += "   " + attenuer("— " + nettoyer(c.description), couleur)
        lignes.append(ligne)
    for v in verdicts:
        if v.statut != OK:
            details = lignes_details(v, fichiers_courts, cles, avec_ms, couleur)
            if details:
                lignes.append("")
                lignes.extend(details)
    ok, ko, incertain = resume(list(verdicts))
    lignes.append("")
    lignes.append(
        "Verdict : %d KO, %d OK%s sur %d contrôle(s)"
        % (ko, ok, ", %d INCERTAIN" % incertain if incertain else "", len(verdicts))
    )
    return lignes


def ecrire_csv_preanalyse(syn: SynthesePreanalyse, sortie: TextIO) -> int:
    """CSV de la pré-analyse, mêmes 5 colonnes que les autres (`section,champ,cle,valeur,erreur_max`) :
    `provenance` (si connue), `controle` (champ = nom ; clés `type`, `verdict`, `cas`, `seuil`, `silences`,
    `incomplets`, `sans_date`, `pertes`, `raison` : la phrase de `raison_verdict`),
    `cas` (cle = `date;fichier:ligne`, valeur = extrait de l'entrée),
    `detection` (cle = `début;fin;clé;localisation`, valeur = genre), `silence` (cle = `de;à`, valeur = durée en
    secondes) et `resume` (cle = `ok`, `ko` ou `incertain`). Tout texte venu du log passe par `_texte_csv`."""
    ecrivain = csv.writer(sortie, lineterminator="\n")
    ecrivain.writerow(["section", "champ", "cle", "valeur", "erreur_max"])
    lignes = []  # type: List[List[Any]]
    if syn.provenance is not None:
        lignes.extend(lignes_csv_provenance(syn.provenance))
    for v in syn.verdicts:
        c = v.controle
        nom = _texte_csv(c.name)
        for cle, valeur in (
            ("type", c.kind),
            ("verdict", v.statut),
            ("cas", v.nombre),
            ("seuil", c.seuil),
            ("silences", v.trous),
            ("incomplets", v.incomplets),
            ("sans_date", v.sans_date),
            ("pertes", v.pertes),
            ("raison", raison_verdict(v)),
        ):
            lignes.append(["controle", nom, cle, valeur, ""])
        for t, fichier, ligne, extrait in v.cas:
            lignes.append(
                [
                    "cas",
                    nom,
                    _texte_csv(
                        "%s;%s:%d" % (formater_date(horodatage_de(t), syn.avec_ms), syn.fichiers_courts[fichier], ligne)
                    ),
                    _texte_csv(extrait),
                    "",
                ]
            )
        for d in v.detections:
            cle = ";".join(
                [
                    formater_date(horodatage_de(d.debut), syn.avec_ms),
                    formater_date(horodatage_de(d.fin), syn.avec_ms),
                    cle_texte(d, syn.cles, syn.avec_ms),
                    _localisation(d, syn.fichiers_courts, True),
                ]
            )
            lignes.append(["detection", nom, _texte_csv(cle), d.genre, ""])
        for duree, de, a in v.plus_longs:
            lignes.append(
                [
                    "silence",
                    nom,
                    _texte_csv(
                        "%s;%s"
                        % (
                            position_texte(de, syn.fichiers_courts, syn.avec_ms, True),
                            position_texte(a, syn.fichiers_courts, syn.avec_ms, False),
                        )
                    ),
                    duree / 1e6,
                    "",
                ]
            )
    ok, ko, incertain = resume(syn.verdicts)
    lignes.extend(
        [["resume", "", "ok", ok, ""], ["resume", "", "ko", ko, ""], ["resume", "", "incertain", incertain, ""]]
    )
    ecrivain.writerows(lignes)
    return len(lignes)


# ------------------------------------------------------------------ trajectoires


def _distance(valeur: float, unite: str) -> str:
    return "%s %s" % (("%.3f" % valeur).rstrip("0").rstrip(".") or "0", unite)


def lignes_trajectoires(scene: Any, avec_ms: bool = False) -> List[str]:
    """Résumé de `trajectoires` : une ligne par entité, puis les cônes par type et ce qui a été écarté."""
    if not scene.entites:
        lignes = ["aucune position lue"]
    else:
        largeur = max(len(nettoyer(e.nom)) for e in scene.entites)
        lignes = [
            "%s  %s → %s  %d position(s), %d gardée(s) pour l'affichage, %d morceau(x), portée %s"
            % (
                nettoyer(e.nom).ljust(largeur),
                formater_date(horodatage_de(e.debut), avec_ms),
                formater_date(horodatage_de(e.fin), avec_ms),
                e.positions,
                len(e.reduction.points()),
                e.segments,
                _distance(e.portee, scene.unite),
            )
            for e in scene.entites
        ]
    if scene.portee_cones is not None:
        par_type = {}  # type: Dict[Optional[str], int]
        for c in scene.cones:
            par_type[c.type] = par_type.get(c.type, 0) + 1
        libelles = {cle: libelle for cle, libelle, _ in scene.types_cones}
        detail = ", ".join(
            "%s : %d" % (nettoyer(libelles.get(cle, cle) or "sans type"), n) for cle, n in par_type.items()
        )
        lignes.append(
            "%d cône(s) (portée %s)%s"
            % (len(scene.cones), _distance(scene.portee_cones, scene.unite), " — " + detail if detail else "")
        )
    return lignes


def lignes_bilan_trajectoires(scene: Any, bilan: Bilan) -> List[str]:
    lignes = [
        "%d entité(s), %d cône(s) dans %d fichier(s) — %d entrée(s) lue(s)"
        % (len(scene.entites), len(scene.cones), len(bilan.fichiers), bilan.total.entrees)
    ]
    for n, texte in (
        (
            scene.positions_incompletes,
            "position(s) incomplète(s) ignorée(s) (identifiant ou coordonnée absent ou invalide)",
        ),
        (
            scene.entites_ignorees,
            "entité(s) au-delà de max_entities ignorée(s) (%d position(s))" % scene.positions_ignorees,
        ),
        (
            scene.coupures_ignorees,
            "coupure(s) ignorée(s), trop nombreuses pour max_points : la fin des trajectoires concernées est tracée "
            "d'un seul trait (break_after est sans doute plus court que la période des positions)",
        ),
        (scene.cones_incomplets, "cône(s) incomplet(s) ignoré(s) (angle ou type absent ou invalide)"),
        (scene.cones_ignores, "cône(s) au-delà de max_cones ignoré(s)"),
    ):
        if n:
            lignes.append("%d %s" % (n, texte))
    return lignes + lignes_diagnostic(bilan)


def ecrire_csv_trajectoires(scene: Any, sortie: TextIO, avec_ms: bool = False) -> int:
    """Résumé par entité en CSV (`entite,debut,fin,positions,gardees,morceaux,portee`) ; rend le nombre de lignes."""
    ecrivain = csv.writer(sortie, lineterminator="\n")
    ecrivain.writerow(["entite", "debut", "fin", "positions", "gardees", "morceaux", "portee_" + scene.unite])
    for e in scene.entites:
        ecrivain.writerow(
            [
                _texte_csv(e.nom),
                formater_date(horodatage_de(e.debut), avec_ms),
                formater_date(horodatage_de(e.fin), avec_ms),
                e.positions,
                len(e.reduction.points()),
                e.segments,
                "%.3f" % e.portee,
            ]
        )
    return len(scene.entites)

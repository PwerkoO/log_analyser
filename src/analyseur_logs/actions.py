"""Exécution des actions prédéfinies du profil (docs/grammaire.md §3).

`config.ACTIONS` porte la grammaire de chaque action (clés de règle admises), ce module
porte son exécution : `EXECUTEURS` doit avoir exactement les mêmes noms (un test le
vérifie). Le JSON ne contient aucun code : il nomme une action que ce registre connaît.

Seule action de la v1 : `extract`, qui transforme du texte en champs typés ajoutés à
l'entrée. Les règles suivantes les voient ; les champs invalides sont comptés dans
`Statistiques.invalides` (partagé avec les groupes de `start_line`).
"""
from typing import Callable, Dict, Optional

from analyseur_logs.config import ChampExtrait, RegleEntree
from analyseur_logs.parser import Entree
from analyseur_logs.valeurs import convertisseur

Executeur = Callable[[Entree], None]
Fabrique = Callable[[RegleEntree, Dict[str, int]], Executeur]


def compiler_champ(x: ChampExtrait, invalides: Dict[str, int]) -> Executeur:
    """Fonction qui extrait un champ d'une entrée (regex déjà compilée, conversion précalculée).

    - Sans correspondance, ou groupe `v` non capturé, ou source absente : le champ est
      **absent** (la clé n'est pas créée) et une valeur déjà extraite par une règle
      précédente reste.
    - Valeur trouvée mais invalide : le champ vaut `None` et `invalides[nom]` augmente ;
      l'entrée n'est jamais rejetée.
    - La source est lue sans `Entree.valeur` : une entrée d'une ligne ne construit pas `raw`.
    """
    nom, source, groupe = x.nom, x.source, x.groupe
    recherche = x.regex.search
    conversion = convertisseur(x.type.nom, x.type.format, x.type.unit, x.type.decimal, x.type.exposant)
    genre = 1 if source == "_raw" else 2 if source == "_line" else 0

    def extraire(e: Entree) -> None:
        if genre == 0:
            texte = e.champs.get(source)
            if texte is None:
                return
        elif genre == 1:
            lignes = e.lignes
            texte = lignes[0] if len(lignes) == 1 else e.raw
        else:
            texte = e.lignes[0]
        trouve = recherche(texte)
        if trouve is None:
            return
        valeur = trouve.group(groupe)
        if valeur is None:  # groupe optionnel non capturé
            return
        if conversion is None:
            e.champs[nom] = valeur
            return
        convertie = conversion(valeur)
        e.champs[nom] = convertie
        if convertie is None:
            invalides[nom] = invalides.get(nom, 0) + 1
    return extraire


def _fabrique_extract(regle: RegleEntree, invalides: Dict[str, int]) -> Executeur:
    executeurs = tuple(compiler_champ(x, invalides) for x in regle.extraits)
    if len(executeurs) == 1:
        return executeurs[0]

    def extraire_tout(e: Entree) -> None:
        for executeur in executeurs:
            executeur(e)
    return extraire_tout


EXECUTEURS = {"extract": _fabrique_extract}  # type: Dict[str, Fabrique]


def compiler_action(regle: RegleEntree, invalides: Dict[str, int]) -> Optional[Executeur]:
    """Exécuteur de l'action d'une règle d'entrée ; None si la règle n'a pas d'action.

    `ValueError` si l'action est validée par `config` sans avoir d'exécuteur ici
    (parité rompue : bug interne, pas erreur de l'utilisateur).
    """
    if regle.action is None:
        return None
    fabrique = EXECUTEURS.get(regle.action)
    if fabrique is None:
        raise ValueError("action « %s » sans exécuteur (config.ACTIONS et actions.EXECUTEURS divergent)"
                         % regle.action)
    return fabrique(regle, invalides)

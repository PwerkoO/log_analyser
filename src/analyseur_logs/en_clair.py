"""Règles du profil racontées en français, pour l'onglet Règles de l'interface (logique pure).

On part du JSON tel qu'il est écrit (dictionnaires et listes), pas du `Profil` validé : une règle en cours
d'édition, même invalide, se raconte quand même. Une forme inattendue est rendue en JSON compact, jamais
d'exception. Le rendu est un arbre de phrases `{"texte": str, "enfants": [...]}` que la page insère par
`textContent` (aucun HTML ici).
"""

import json
from typing import Any, Dict, List, Optional

from analyseur_logs.config import OPERATEURS_FEUILLE

Phrase = Dict[str, Any]

NOMS_PSEUDO = {"_raw": "le texte", "_line": "la première ligne", "_lineno": "le numéro de ligne"}
NOMS_TYPES = {"str": "texte", "int": "entier", "float": "décimal", "date": "date", "duration": "durée"}
LIBELLES_OPERATEURS = {
    "regex": "correspond à la regex",
    "contains": "contient",
    "starts_with": "commence par",
    "ends_with": "finit par",
    "equals": "vaut",
    "in": "vaut l'une de",
    "exists": "est présent",
    "gt": ">",
    "gte": "≥",
    "lt": "<",
    "lte": "≤",
}
assert set(LIBELLES_OPERATEURS) == set(OPERATEURS_FEUILLE)  # parité avec la grammaire


def phrase(texte: str, enfants: Optional[List[Phrase]] = None) -> Phrase:
    return {"texte": texte, "enfants": list(enfants or [])}


def _brut(valeur: Any) -> str:
    try:
        return json.dumps(valeur, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(valeur)


def cible(champ: Any) -> str:
    if champ is None:
        champ = "_raw"
    if isinstance(champ, str):
        return NOMS_PSEUDO.get(champ, "« %s »" % champ)
    return _brut(champ)


def valeur_texte(valeur: Any) -> str:
    """Littéral d'une condition : texte entre guillemets français, nombre ou durée tels quels."""
    if valeur is None:
        return "?"  # clé absente (règle en cours d'écriture)
    if isinstance(valeur, str):
        return "« %s »" % valeur
    if isinstance(valeur, bool):
        return "vrai" if valeur else "faux"
    if isinstance(valeur, (int, float)):
        return str(valeur)
    if isinstance(valeur, list):
        return ", ".join(valeur_texte(v) for v in valeur)
    return _brut(valeur)


def feuille_en_clair(noeud: Dict[str, Any]) -> str:
    operateurs = [k for k in noeud if k in OPERATEURS_FEUILLE]
    if len(operateurs) != 1:
        return _brut(noeud)
    op = operateurs[0]
    qui, valeur = cible(noeud.get("field")), noeud[op]
    if op == "exists":
        texte = "%s %s" % (qui, "est présent" if valeur is not False else "est absent")
    else:
        texte = "%s %s %s" % (qui, LIBELLES_OPERATEURS[op], valeur_texte(valeur))
    if noeud.get("ignore_case") is True:
        texte += " (sans tenir compte de la casse)"
    return texte


def noeud_en_clair(noeud: Any) -> Phrase:
    """Un nœud de matcher (`all` / `any` / `not` ou feuille)."""
    if not isinstance(noeud, dict):
        return phrase(_brut(noeud))
    if set(noeud) == {"all"} and isinstance(noeud["all"], list):
        return phrase("TOUTES ces conditions :", [noeud_en_clair(n) for n in noeud["all"]])
    if set(noeud) == {"any"} and isinstance(noeud["any"], list):
        return phrase("AU MOINS UNE de ces conditions :", [noeud_en_clair(n) for n in noeud["any"]])
    if set(noeud) == {"not"}:
        dedans = noeud_en_clair(noeud["not"])
        if not dedans["enfants"]:
            return phrase("PAS : " + dedans["texte"])
        return phrase("PAS :", [dedans])
    return phrase(feuille_en_clair(noeud))


def _duree(valeur: Any) -> str:
    return valeur if isinstance(valeur, str) else "?" if valeur is None else _brut(valeur)


def _liste_noms(valeur: Any) -> str:
    if isinstance(valeur, list) and all(isinstance(v, str) for v in valeur):
        return ", ".join(valeur)
    return _brut(valeur)


def champ_extrait_en_clair(nom: str, definition: Any) -> Phrase:
    if not isinstance(definition, dict):
        return phrase("« %s » : %s" % (nom, _brut(definition)))
    type_ = definition.get("type")
    precision = NOMS_TYPES.get(type_, _brut(type_)) if type_ is not None else "texte"
    if type_ == "duration":
        precision += ", en %s" % definition.get("unit", "s")
    elif type_ == "date" and "format" in definition:
        precision += ", format %s" % definition["format"]
    elif type_ == "float" and definition.get("decimal") == ",":
        precision += ", virgule décimale"
    texte = "« %s » (%s) lu dans %s avec la regex « %s »" % (
        nom,
        precision,
        cible(definition.get("source")),
        definition.get("regex", ""),
    )
    return phrase(texte)


def regle_en_clair(regle: Any) -> Phrase:
    """Une règle du profil : une phrase de titre et ses détails."""
    if not isinstance(regle, dict):
        return phrase(_brut(regle))
    nom = regle.get("name")
    nom = "« %s »" % nom if isinstance(nom, str) else "sans nom"
    kind = regle.get("kind", "entry")
    if kind == "window":
        par = " par %s" % _liste_noms(regle["group_by"]) if regle.get("group_by") else ""
        titre = "Fenêtre %s : au moins %s entrées en %s%s" % (
            nom,
            valeur_texte(regle.get("count")),
            _duree(regle.get("within")),
            par,
        )
        return phrase(titre, [phrase("entrées comptées :", [noeud_en_clair(regle.get("match"))])])
    if kind == "sequence":
        lien = "sans" if regle.get("mode") == "missing" else "suivi de"
        par = ", corrélés par %s" % _liste_noms(regle["correlate"]) if regle.get("correlate") else ""
        titre = "Séquence %s : A %s B dans %s%s" % (nom, lien, _duree(regle.get("within")), par)
        return phrase(
            titre,
            [phrase("A :", [noeud_en_clair(regle.get("first"))]), phrase("B :", [noeud_en_clair(regle.get("then"))])],
        )
    if kind != "entry":
        return phrase("Règle %s de type inconnu %s" % (nom, _brut(kind)))
    enfants = [phrase("retient les entrées où :", [noeud_en_clair(regle.get("match"))])]
    champs = regle.get("fields")
    if regle.get("action") == "extract" and isinstance(champs, dict):
        enfants.append(phrase("et extrait :", [champ_extrait_en_clair(n, d) for n, d in champs.items()]))
    elif "action" in regle:
        enfants.append(phrase("action %s" % _brut(regle["action"])))
    return phrase("Règle %s" % nom, enfants)


# ---------------------------------------------------------------- résumé compact (cartes de l'onglet Règles)


def noeud_en_ligne(noeud: Any, imbrique: bool = False) -> str:
    """Un matcher en une seule ligne : « et » / « ou » / « pas », parenthèses pour un groupe dans un groupe."""
    if isinstance(noeud, dict) and len(noeud) == 1 and isinstance(noeud.get("all", noeud.get("any")), list):
        lien, membres = (" et ", noeud["all"]) if "all" in noeud else (" ou ", noeud["any"])
        if not membres:
            return "toujours" if lien == " et " else "jamais"
        if len(membres) == 1:
            return noeud_en_ligne(membres[0], imbrique)
        texte = lien.join(noeud_en_ligne(m, True) for m in membres)
        return "(%s)" % texte if imbrique else texte
    if isinstance(noeud, dict) and set(noeud) == {"not"}:
        return "pas " + noeud_en_ligne(noeud["not"], True)
    if not isinstance(noeud, dict):
        return _brut(noeud)
    return feuille_en_clair(noeud)


def _pastille(nom: str, definition: Any) -> Dict[str, str]:
    if not isinstance(definition, dict):
        return {"nom": nom, "type": "?", "detail": _brut(definition)}
    type_ = definition.get("type")
    libelle = NOMS_TYPES.get(type_, _brut(type_)) if type_ is not None else "texte"
    return {"nom": nom, "type": libelle, "detail": champ_extrait_en_clair(nom, definition)["texte"]}


def resume_en_clair(regle: Any) -> Dict[str, Any]:
    """Résumé d'une carte : quelques lignes « libellé : texte » et les champs extraits en pastilles."""
    lignes: List[Dict[str, str]] = []
    pastilles: List[Dict[str, str]] = []
    if not isinstance(regle, dict):
        return {"lignes": [{"libelle": "règle", "texte": _brut(regle)}], "pastilles": []}
    kind = regle.get("kind", "entry")
    if kind == "window":
        par = " par %s" % _liste_noms(regle["group_by"]) if regle.get("group_by") else ""
        lignes.append(
            {
                "libelle": "seuil",
                "texte": "au moins %s entrées en %s%s"
                % (valeur_texte(regle.get("count")), _duree(regle.get("within")), par),
            }
        )
        lignes.append({"libelle": "compte", "texte": noeud_en_ligne(regle.get("match"))})
    elif kind == "sequence":
        manque = regle.get("mode") == "missing"
        par = ", même %s" % _liste_noms(regle["correlate"]) if regle.get("correlate") else ""
        lignes.append({"libelle": "A", "texte": noeud_en_ligne(regle.get("first"))})
        lignes.append({"libelle": "sans B" if manque else "puis B", "texte": noeud_en_ligne(regle.get("then"))})
        lignes.append({"libelle": "délai", "texte": "%s%s" % (_duree(regle.get("within")), par)})
    elif kind == "entry":
        lignes.append({"libelle": "retient", "texte": noeud_en_ligne(regle.get("match"))})
        champs = regle.get("fields")
        if regle.get("action") == "extract" and isinstance(champs, dict):
            pastilles = [_pastille(n, d) for n, d in champs.items()]
        elif "action" in regle:
            lignes.append({"libelle": "action", "texte": _brut(regle["action"])})
    else:
        lignes.append({"libelle": "type", "texte": "inconnu %s" % _brut(kind)})
    return {"lignes": lignes, "pastilles": pastilles}

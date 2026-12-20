"""Mise en forme JSON des objets du moteur pour l'interface web (logique pure, types JSON seulement).

Les textes sont rendus tels quels (la page les insère par `textContent`) ; les dates et valeurs sont
formatées comme dans le terminal (`report.formater_date`, `formater_valeur`), pour qu'une recherche donne
les mêmes colonnes en CLI et dans l'interface.
"""
from typing import Any, Dict, List, Optional, Sequence

from analyseur_logs.config import Profil
from analyseur_logs.recherche import CHAMP_PAR_DEFAUT, Trouvaille
from analyseur_logs.report import date_a_millisecondes, formater_date, formater_valeur, lignes_bilan, noms_fichiers_courts


def vue_profil(chemin: str, sha256: str, profil: Profil) -> Dict[str, Any]:
    return {
        "chemin": chemin,
        "nom": profil.name,
        "sha256": sha256,
        "regles": [{"nom": r.name, "type": type(r).__name__} for r in profil.rules],
        "champs": sorted(profil.champs),
        "champs_recherche": list(profil.search_fields),
        "avertissements": ["%s : %s" % (a.chemin, a.message) for a in profil.avertissements],
    }


def colonnes(champs: Sequence[str]) -> List[str]:
    """En-têtes du tableau : date, fichier:ligne, puis les champs (ou « entrée » pour la première ligne)."""
    return ["date", "fichier:ligne"] + ["entrée" if c == CHAMP_PAR_DEFAUT else c for c in champs]


def vue_trouvaille(index: int, t: Trouvaille, types: Sequence[str], noms: Sequence[str],
                   avec_ms: bool) -> Dict[str, Any]:
    """Une ligne du tableau ; `index` est son rang dans les résultats (pour demander l'entrée complète)."""
    return {
        "index": index,
        "t": t.t,
        "date": formater_date(t.horodatage, avec_ms),
        "fichier": noms[t.fichier],
        "ligne": t.lineno,
        "valeurs": [formater_valeur(type_, v, avec_ms) for type_, v in zip(types, t.valeurs)],
    }


def vue_resultat_recherche(resultat: Any) -> Dict[str, Any]:
    """Résumé d'un `travaux.ResultatRecherche` : total, colonnes, fichiers, bilan."""
    return {
        "total": resultat.total,
        "publies": resultat.publies(),
        "limite_atteinte": resultat.limite_atteinte,
        "compte_seulement": resultat.cahier is None,
        "colonnes": colonnes(resultat.champs),
        "fichiers": list(resultat.fichiers),
        "bilan": lignes_bilan(resultat.bilan, resultat.total, resultat.limite_atteinte),
    }


def vue_page(resultat: Any, debut: int, trouvailles: Sequence[Trouvaille]) -> Dict[str, Any]:
    noms = noms_fichiers_courts(resultat.fichiers)
    avec_ms = date_a_millisecondes(resultat.profil)
    return {
        "debut": debut,
        "publies": resultat.publies(),
        "lignes": [vue_trouvaille(debut + i, t, resultat.types, noms, avec_ms) for i, t in enumerate(trouvailles)],
    }


def vue_entree(resultat: Any, index: int, t: Trouvaille, lignes: Sequence[str], tronquee: bool,
               max_lignes: Optional[int]) -> Dict[str, Any]:
    return {
        "index": index,
        "fichier": resultat.fichiers[t.fichier],
        "ligne": t.lineno,
        "lignes": list(lignes),
        "tronquee": tronquee,
        "max_lignes": max_lignes,
    }

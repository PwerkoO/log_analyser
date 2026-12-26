"""Mise en forme JSON des objets du moteur pour l'interface web (logique pure, types JSON seulement).

Les textes sont rendus tels quels (la page les insère par `textContent`) ; les dates et valeurs sont
formatées comme dans le terminal (`report.formater_date`, `formater_valeur`), pour qu'une recherche donne
les mêmes colonnes en CLI et dans l'interface.
"""

import json
from typing import Any, Dict, List, Optional, Sequence

from analyseur_logs.config import (
    OPERATEURS_FEUILLE,
    OPERATEURS_TEXTE,
    TYPES,
    TYPES_PAR_OPERATEUR,
    Profil,
    RegleEntree,
    RegleFenetre,
    RegleSequence,
)
from analyseur_logs.en_clair import LIBELLES_OPERATEURS, NOMS_TYPES, regle_en_clair, resume_en_clair
from analyseur_logs.valeurs import UNITES_CHAMP
from analyseur_logs.recherche import CHAMP_PAR_DEFAUT, Trouvaille
from analyseur_logs.detection import INCOMPLET, MANQUE, RAFALE, SUIVI, Detection
from analyseur_logs.preanalyse import resume as resume_preanalyse
from analyseur_logs.report import (
    cle_texte,
    description_detection,
    fin_texte,
    formater_date,
    formater_duree_arrondie,
    accord,
    formater_valeur,
    lignes_bilan,
    lignes_bilan_anomalies,
    lignes_preanalyse,
    nettoyer,
    position_texte,
    raison_verdict,
    titre_controle,
)
from analyseur_logs.config import cles_des_regles, date_a_millisecondes
from analyseur_logs.ordre import noms_fichiers_courts
from analyseur_logs.moteur import horodatage_de


def vue_profil(chemin: str, sha256: str, profil: Profil) -> Dict[str, Any]:
    return {
        "chemin": chemin,
        "nom": profil.name,
        "sha256": sha256,
        "regles": [{"nom": r.name, "type": type(r).__name__} for r in profil.rules],
        "champs": sorted(profil.champs),
        # Formulaire Recherche : listes de choix (champ et type, règles d'entrée seules, celles que `rules` accepte).
        "champs_types": [{"nom": nom, "type": profil.champs[nom].type.nom} for nom in sorted(profil.champs)],
        "regles_entree": [r.name for r in profil.rules if isinstance(r, RegleEntree)],
        "regles_anomalies": [r.name for r in profil.rules if isinstance(r, (RegleFenetre, RegleSequence))],
        "controles": [
            {
                "nom": c.name,
                "type": "interdit" if c.kind == "forbidden" else "attendu",
                "description": c.description or "",
            }
            for c in (profil.preanalyse.controles if profil.preanalyse is not None else ())
        ],
        "champs_recherche": list(profil.search_fields),
        # Colonnes par défaut quand des règles sont cochées : leurs champs extraits (`config.champs_par_defaut`).
        "champs_regles": {r.name: [c.nom for c in r.extraits] for r in profil.rules if isinstance(r, RegleEntree)},
        "avertissements": ["%s : %s" % (a.chemin, a.message) for a in profil.avertissements],
    }


def colonnes(champs: Sequence[str]) -> List[str]:
    """En-têtes du tableau : date, fichier:ligne, puis les champs (ou « entrée » pour la première ligne)."""
    return ["date", "fichier:ligne"] + ["entrée" if c == CHAMP_PAR_DEFAUT else c for c in champs]


def vue_trouvaille(
    index: int, t: Trouvaille, types: Sequence[str], noms: Sequence[str], avec_ms: bool
) -> Dict[str, Any]:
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
        "retenues": resultat.bilan.evenements,  # entrées retenues par le critère, même au-delà de la limite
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


def vue_entree(
    resultat: Any, index: int, t: Trouvaille, lignes: Sequence[str], tronquee: bool, max_lignes: Optional[int]
) -> Dict[str, Any]:
    return {
        "index": index,
        "fichier": resultat.fichiers[t.fichier],
        "ligne": t.lineno,
        "lignes": list(lignes),
        "tronquee": tronquee,
        "max_lignes": max_lignes,
    }


def vue_scene(scene: Any) -> Dict[str, Any]:
    """Scène des trajectoires (`trajectoires.Scene`) en colonnes, pour la vue 3D.

    Les dates sont en millisecondes depuis `debut_ms` (date du log, sans fuseau) ; chaque entité donne ses points
    en tableaux parallèles (t, x, y, z, fichier, ligne, segment), plus compacts qu'une liste d'objets."""
    debut = scene.debut if scene.debut is not None else 0

    def ms(t: int) -> int:
        return (t - debut) // 1000

    entites = []  # type: List[Dict[str, Any]]
    for e in scene.entites:
        points = e.reduction.points()
        entites.append(
            {
                "nom": e.nom,
                "positions": e.positions,
                "gardes": len(points),
                "segments": e.segments,
                "portee": round(e.portee, 3),
                "debut": ms(e.debut),
                "fin": ms(e.fin),
                "t": [ms(p[0]) for p in points],
                "x": [round(p[1], 4) for p in points],
                "y": [round(p[2], 4) for p in points],
                "z": [round(p[3], 4) for p in points],
                "fichier": [p[4] for p in points],
                "ligne": [p[5] for p in points],
                "segment": [p[6] for p in points],
            }
        )
    cones = scene.cones
    return {
        "unite": scene.unite,
        "debut_ms": debut // 1000,
        "duree_ms": ms(scene.fin) if scene.fin is not None else 0,
        "fichiers": list(scene.fichiers),
        "noms_fichiers": noms_fichiers_courts(scene.fichiers),
        "entites": entites,
        "cones": {
            "portee": scene.portee_cones,
            "affichage_s": scene.affichage_cones,
            "t": [ms(c.t) for c in cones],
            "type": [c.type for c in cones],
            "az1": [c.az1 for c in cones],
            "az2": [c.az2 for c in cones],
            "el1": [c.el1 for c in cones],
            "el2": [c.el2 for c in cones],
            "fichier": [c.fichier for c in cones],
            "ligne": [c.ligne for c in cones],
            "id": [c.id for c in cones],
            "resultat": [c.resultat for c in cones],
            "delai_ms": [round(c.delai / 1000, 3) if c.delai is not None else None for c in cones],
            "tardive": [c.tardive for c in cones],
        },
        "types_cones": [
            {"cle": cle, "libelle": libelle, "couleur": couleur} for cle, libelle, couleur in scene.types_cones
        ],
        # Réponses des cônes (section `cones.results`) ; None : le profil n'en décrit pas.
        "resultats": None
        if scene.fenetre_resultats is None
        else {
            "fenetre_ms": round(scene.fenetre_resultats * 1000, 3),
            "valeurs": [
                {"cle": cle, "libelle": libelle, "couleur": couleur}
                for cle, libelle, couleur in scene.valeurs_resultats
            ],
            "sans_reponse": {"libelle": scene.sans_reponse[0], "couleur": scene.sans_reponse[1]},
            "reponses": scene.reponses,
            "tardives": scene.reponses_tardives,
            "orphelines": scene.reponses_orphelines,
            "incompletes": scene.reponses_incompletes,
        },
        "compteurs": {
            "positions_incompletes": scene.positions_incompletes,
            "entites_ignorees": scene.entites_ignorees,
            "positions_ignorees": scene.positions_ignorees,
            "coupures_ignorees": scene.coupures_ignorees,
            "cones_incomplets": scene.cones_incomplets,
            "cones_ignores": scene.cones_ignores,
        },
        "complet": scene.complet,
    }


# ------------------------------------------------------------------ onglet Règles

_EXEMPLES_SAISIE = {
    "regex": "expression régulière",
    "in": "une valeur par ligne",
    "gt": "nombre ou durée (2s, 500ms)",
    "gte": "nombre ou durée (2s, 500ms)",
    "lt": "nombre ou durée (2s, 500ms)",
    "lte": "nombre ou durée (2s, 500ms)",
}
# Modèles d'une règle ajoutée dans la page : un point de départ valide, à modifier.
MODELES_REGLES = {
    "entry": {"name": "nouvelle-regle", "match": {"contains": "ERROR"}},
    "window": {
        "name": "nouvelle-rafale",
        "kind": "window",
        "match": {"contains": "ERROR"},
        "count": 5,
        "within": "1min",
    },
    "sequence": {
        "name": "nouvelle-sequence",
        "kind": "sequence",
        "mode": "missing",
        "first": {"contains": "REQ"},
        "then": {"contains": "RESP"},
        "within": "30s",
    },
}


def catalogue_regles() -> Dict[str, Any]:
    """Ce que l'éditeur de la page propose, tiré de la grammaire (aucun opérateur écrit en dur dans le JS)."""
    return {
        # saisie : « texte » (une valeur), « liste » (une par ligne) ou « oui_non » ; casse : `ignore_case` admis.
        "operateurs": [
            {
                "op": op,
                "libelle": LIBELLES_OPERATEURS[op],
                "types": list(TYPES_PAR_OPERATEUR[op]),
                "texte": op in OPERATEURS_TEXTE,
                "casse": op in OPERATEURS_TEXTE + ("equals", "in"),
                "saisie": "liste" if op == "in" else "oui_non" if op == "exists" else "texte",
                "exemple": _EXEMPLES_SAISIE.get(op, "valeur"),
            }
            for op in OPERATEURS_FEUILLE
        ],
        "logiques": [
            {"op": "all", "libelle": "TOUTES ces conditions"},
            {"op": "any", "libelle": "AU MOINS UNE de ces conditions"},
            {"op": "not", "libelle": "PAS"},
        ],
        "types": [{"type": t, "libelle": NOMS_TYPES[t]} for t in TYPES],
        "unites": list(UNITES_CHAMP),
        "modeles": MODELES_REGLES,
        # Champ extrait : option non écrite quand elle vaut le défaut de la grammaire et n'était pas dans le JSON.
        "defauts_extraits": {"unit": "s", "decimal": ".", "format": ""},
        "champ_entree": "_raw",  # pseudo-champ « toute l'entrée » (cible par défaut d'une condition)
        "type_texte": "str",  # type des champs où « sans casse » et les opérateurs de texte s'appliquent
        "libelles_kind": {"entry": "règle d'entrée", "window": "fenêtre (rafale)", "sequence": "séquence (A puis B)"},
    }


def vue_regle(index: int, regle: Any) -> Dict[str, Any]:
    nom = regle.get("name") if isinstance(regle, dict) else None
    kind = regle.get("kind", "entry") if isinstance(regle, dict) else None
    return {
        "index": index,
        "nom": nom if isinstance(nom, str) else "",
        "kind": kind if isinstance(kind, str) else "?",
        "en_clair": regle_en_clair(regle),
        "resume": resume_en_clair(regle),
        "json": regle,
    }


def regles_du_texte(texte: str) -> Optional[List[Any]]:
    """Tableau `rules` du texte du profil, ou None s'il est illisible (JSON abîmé, pas d'objet)."""
    try:
        donnees = json.loads(texte[1:] if texte.startswith("\ufeff") else texte)
    except ValueError:
        return None
    regles = donnees.get("rules") if isinstance(donnees, dict) else None
    return regles if isinstance(regles, list) else None


def vue_regles(
    argument: str,
    chemin: str,
    texte: str,
    sha256: str,
    profil: Optional[Profil],
    erreurs: Sequence[Dict[str, str]],
    modifiable: bool,
    raison: str,
) -> Dict[str, Any]:
    """Profil ouvert dans l'onglet Règles. `profil` est None s'il est invalide : ses règles restent affichées
    (et modifiables en JSON brut) avec les `erreurs` de la validation."""
    regles = regles_du_texte(texte)
    return {
        "profil": argument,
        "chemin": chemin,
        "sha256": sha256,
        "modifiable": modifiable,
        "raison": raison,
        "valide": profil is not None,
        "erreurs": list(erreurs),
        "avertissements": ["%s : %s" % (a.chemin, a.message) for a in profil.avertissements] if profil else [],
        "lisible": regles is not None,
        "regles": [vue_regle(i, r) for i, r in enumerate(regles or [])],
        "champs_types": [{"nom": nom, "type": profil.champs[nom].type.nom} for nom in sorted(profil.champs)]
        if profil
        else [],
        "texte": texte,
    }


# ------------------------------------------------------------------ onglet Anomalies

LIBELLES_GENRES = {RAFALE: "rafale", SUIVI: "suivi", MANQUE: "manque", INCOMPLET: "incomplet"}


def vue_detection(index: int, d: Detection, cles: Any, noms: Sequence[str], avec_ms: bool) -> Dict[str, Any]:
    """Une ligne du tableau des détections, mêmes textes que `sentinelle anomalies` ; `index` : son rang
    dans la liste affichée (toutes les règles ou une seule), pour demander ses entrées."""
    return {
        "index": index,
        "t": d.fin,
        "debut": formater_date(horodatage_de(d.debut), avec_ms),
        "fin": fin_texte(d, avec_ms),
        "regle": d.regle,
        "genre": LIBELLES_GENRES.get(d.genre, d.genre),
        "cle": cle_texte(d, cles, avec_ms),
        "description": description_detection(d),
        "nombre": d.nb_entrees,
        "entrees": [
            {"k": k, "fichier": noms[e[1]], "ligne": e[2], "date": formater_date(horodatage_de(e[0]), avec_ms)}
            for k, e in enumerate(d.entrees)
        ],
        "omises": max(0, d.nb_entrees - len(d.entrees)),
    }


def vue_resultat_anomalies(r: Any) -> Dict[str, Any]:
    """Résumé d'un `travaux.ResultatAnomalies` : par règle, bilan (lignes de la CLI), état du rangement."""
    f = r.formulaire
    return {
        "publies": r.publies(None),
        "compte_seulement": f.compter,
        "partiel": r.partiel,
        "details": f.details,
        "regles": [
            {
                "nom": nom,
                "detections": r.detections.get(nom, 0),
                "incomplets": r.incomplets.get(nom, 0),
                "pertes": r.pertes.get(nom, 0),
                "publies": r.publies(nom),
            }
            for nom in r.regles
        ],
        "fichiers": list(r.fichiers),
        "bilan": lignes_bilan_anomalies(
            r.bilan, r.detections, r.incomplets, r.evictions, r.debordements, r.then_seuls, not f.sans_incomplets
        ),
    }


def vue_page_anomalies(r: Any, regle: Optional[str], debut: int, detections: Sequence[Detection]) -> Dict[str, Any]:
    noms = noms_fichiers_courts(r.fichiers)
    avec_ms = date_a_millisecondes(r.profil)
    cles = cles_des_regles(r.profil)
    return {
        "regle": regle,
        "debut": debut,
        "publies": r.publies(regle),
        "lignes": [vue_detection(debut + i, d, cles, noms, avec_ms) for i, d in enumerate(detections)],
    }


# ------------------------------------------------------------------ onglet Pré-analyse


def _groupes_verdict(v: Any, noms: Sequence[str], cles: Any, avec_ms: bool) -> List[Dict[str, Any]]:
    """Cas cités par un verdict, par groupe (entrées, détections, silences) : une ligne par cas, avec la position
    (`fichier`, `ligne`) de l'entrée à relire au clic. Mêmes cas que le détail de `pre-analyse`."""

    def ligne(t: int, fichier: Optional[int], numero: Optional[int], texte: str, lieu: str = "") -> Dict[str, Any]:
        vue = {
            "date": formater_date(horodatage_de(t), avec_ms),
            "texte": texte,
            "lieu": lieu or ("%s:%d" % (noms[fichier], numero) if fichier is not None and numero is not None else ""),
        }  # type: Dict[str, Any]
        if fichier is not None and numero is not None:
            vue.update(fichier=fichier, ligne=numero)
        return vue

    groupes = []  # type: List[Dict[str, Any]]
    reste = "… et %d %s" % (v.reste, accord(v.reste, "autre", "autres")) if v.reste else ""
    if v.cas:
        groupes.append(
            {
                "titre": "%d %s, %s"
                % (
                    v.nombre,
                    accord(v.nombre, "entrée", "entrées"),
                    "les %d plus anciennes" % len(v.cas) if v.reste else "toutes",
                ),
                "lignes": [ligne(t, f, n, nettoyer(extrait)) for t, f, n, extrait in v.cas],
                "reste": reste,
            }
        )
    elif v.detections:
        lignes = []
        for d in v.detections:
            premiere = d.entrees[0] if d.entrees else None
            texte = " ".join(x for x in (description_detection(d), cle_texte(d, cles, avec_ms)) if x)
            lignes.append(ligne(d.debut, premiere[1] if premiere else None, premiere[2] if premiere else None, texte))
        groupes.append(
            {
                "titre": "%d %s, %s"
                % (
                    v.nombre,
                    accord(v.nombre, "détection", "détections"),
                    "les %d premières" % len(v.detections) if v.reste else "toutes",
                ),
                "lignes": lignes,
                "reste": reste,
            }
        )
    if v.plus_longs:
        groupes.append(
            {
                "titre": "%d %s, %s"
                % (
                    v.trous,
                    accord(v.trous, "silence", "silences"),
                    "les %d plus longs" % len(v.plus_longs) if v.trous > len(v.plus_longs) else "tous",
                ),
                "lignes": [
                    ligne(
                        de[0],
                        de[1],
                        de[2],
                        "silence de %s, jusqu'à %s"
                        % (formater_duree_arrondie(duree / 1e6), position_texte(a, noms, avec_ms, False)),
                    )
                    for duree, de, a in v.plus_longs
                ],
                "reste": "",
            }
        )
    return groupes


def vue_resultat_preanalyse(r: Any) -> Dict[str, Any]:
    """Résumé d'un `travaux.ResultatPreanalyse` : un verdict par contrôle, mêmes textes que `pre-analyse`."""
    syn = r.synthese
    if syn is None:
        return {
            "conclu": False,
            "controles": [],
            "periode": "",
            "titre": "",
            "verdict": "pré-analyse non conclue : la lecture a été interrompue",
        }
    ok, ko, incertain = resume_preanalyse(syn.verdicts)
    entete = lignes_preanalyse(
        syn.profil, syn.verdicts, syn.fichiers_courts, syn.cles, syn.avec_ms, False, syn.periode, syn.entrees
    )
    return {
        "conclu": True,
        "titre": entete[0].strip("= "),
        "periode": next((l for l in entete if l.startswith("Période")), ""),
        "verdict": entete[-1],
        "resume": {"ok": ok, "ko": ko, "incertain": incertain},
        "controles": [
            {
                "nom": v.controle.name,
                "statut": v.statut,
                "titre": titre_controle(v),
                "raison": raison_verdict(v),
                "groupes": _groupes_verdict(v, syn.fichiers_courts, syn.cles, syn.avec_ms),
            }
            for v in syn.verdicts
        ],
        "fichiers": list(r.fichiers),
    }

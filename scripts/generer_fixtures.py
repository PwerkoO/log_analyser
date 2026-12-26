#!/usr/bin/env python3
"""Génère les fixtures de tests/fixtures/ avec des octets exacts.

Les logs fictifs testent des octets particuliers (CRLF, `\\r` isolé, BOM, dernière
ligne sans fin de ligne, octets non UTF-8) qu'un éditeur « corrigerait » : on les
produit donc par script, sans heure courante ni aléatoire.

    python3 scripts/generer_fixtures.py             écrit les fichiers
    python3 scripts/generer_fixtures.py --verifier  compare avec le disque (code 1 si écart)

Ce script n'analyse rien : il écrit des octets et les attentes chiffrées
(`tests/fixtures/attentes.json`, lues par les futurs tests). Une clé absente d'un
compteur d'attentes vaut 0.
"""

import argparse
import copy
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOSSIER = os.path.join("tests", "fixtures")
DATE = "2026-10-28"
BOM = b"\xef\xbb\xbf"
SUPPR = object()  # marqueur : supprimer la clé lors d'une mutation de profil


def heure(base: int, secondes: int) -> str:
    """`base` heures plus `secondes` secondes, au format HH:MM:SS."""
    return "%02d:%02d:%02d" % (base + secondes // 3600, secondes // 60 % 60, secondes % 60)


def entree(hms: str, niveau: str, hote: str, message: str, date: str = DATE) -> str:
    return "%s %s [%s] %s %s" % (date, hms, niveau, hote, message)


def texte(lignes: List[str], fin: str = "\n") -> bytes:
    """Lignes UTF-8, chacune terminée par `fin`."""
    return "".join(ligne + fin for ligne in lignes).encode("utf-8")


# --------------------------------------------------------------------------- logs


def log_simple() -> bytes:
    h = lambda s: heure(10, s)  # noqa: E731
    return texte(
        [
            entree(h(0), "INFO", "web-01", "démarrage du service"),
            entree(h(1), "DEBUG", "web-01", "cache chargé"),
            entree(h(2), "WARN", "web-02", "disque à 85 %"),
            entree(h(3), "ERROR", "web-01", "requête échouée duree=750ms code=500"),
            entree(h(4), "ERROR", "web-02", "Timeout amont duree=900ms"),
            entree(h(5), "ERROR", "web-01", "limite atteinte duree=500ms"),
            entree(h(6), "ERROR", "web-02", "connexion lente duree=499ms"),
            entree(h(7), "INFO", "web-01", ""),
            entree(h(8), "INFO", "web-02", "cpu=12,5"),
            entree(h(9), "INFO", "web-01", "arrêt du service"),
        ]
    )


def log_multilignes() -> bytes:
    h = lambda s: heure(11, s)  # noqa: E731
    return texte(
        [
            entree(h(0), "INFO", "app-01", "démarrage"),
            entree(h(1), "ERROR", "app-01", "exception non gérée"),
            "Traceback (most recent call last):",
            '  File "app.py", line 10, in run',
            '    raise ValueError("duree=999ms")',
            "ValueError: échec",
            entree(h(2), "WARN", "app-02", "entrée avec ligne vide"),
            "",
            "    suite du détail",
            "  " + entree(h(3), "INFO", "app-02", "ligne datée mais indentée"),
            entree(h(4), "ERROR", "app-01", "échec final"),
            DATE + " pas une entrée",
            entree(h(5), "INFO", "app-01", "fin"),
        ]
    )


def log_sans_fin_ligne() -> bytes:
    h = lambda s: heure(12, s)  # noqa: E731
    return texte(
        [
            entree(h(0), "INFO", "app-01", "début"),
            entree(h(1), "ERROR", "app-01", "dernier duree=600ms"),
        ]
    ) + "  détail sans saut de ligne final".encode("utf-8")


def log_crlf() -> bytes:
    h = lambda s: heure(13, s)  # noqa: E731
    return texte(
        [
            entree(h(0), "INFO", "app-01", "première ligne"),
            entree(h(1), "ERROR", "app-01", "lente duree=700ms"),
            "  suite CRLF",
            entree(h(2), "WARN", "app-01", "retour\rchariot isolé"),
        ],
        "\r\n",
    ) + entree(h(3), "INFO", "app-01", "fin sans terminateur").encode("utf-8")


def log_orphelines() -> bytes:
    h = lambda s: heure(14, s)  # noqa: E731
    return texte(
        [
            "",
            "démarrage du journal (bannière)",
            "   ",
            entree(h(0), "INFO", "app-01", "première entrée"),
            "  suite",
            entree(h(1), "WARN", "app-01", "seconde entrée"),
        ]
    )


def log_dates_invalides() -> bytes:
    return texte(
        [
            entree("15:00:00", "INFO", "app-01", "date valide"),
            entree("15:00:01", "ERROR", "app-01", "mois 13", date="2026-13-01"),
            entree("15:00:02", "ERROR", "app-01", "29 février hors année bissextile", date="2026-02-29"),
            entree("24:00:00", "ERROR", "app-01", "heure 24"),
            entree("15:60:00", "ERROR", "app-01", "minute 60"),
            entree("15:00:05", "ERROR", "app-01", "année zéro", date="0000-01-01"),
            entree("15:00:59", "WARN", "app-01", "date valide"),
            entree("15:01:00", "ERROR", "app-01", "date valide"),
            entree("15:02:00", "INFO", "app-01", "29 février bissextile", date="2028-02-29"),
            "2026-1-05 15:00:00 [INFO] app-01 date mal formée (suite, pas une entrée)",
        ]
    )


def log_niveaux() -> bytes:
    h = lambda s: heure(16, s)  # noqa: E731
    return texte(
        [
            entree(h(0), "INFO", "app-01", "niveau connu"),
            entree(h(1), "TRACE", "app-01", "niveau hors liste"),
            entree(h(2), "error", "app-01", "casse différente"),
            entree(h(3), "FATAL", "app-01", "niveau hors liste"),
            entree(h(4), "WARN", "app-01", "niveau connu"),
            "%s %s [] app-01 niveau vide (suite, pas une entrée)" % (DATE, h(5)),
            entree(h(6), "ERROR", "app-01", "niveau connu"),
        ]
    )


def log_valeurs_invalides() -> bytes:
    h = lambda s: heure(17, s)  # noqa: E731
    messages = [
        ("INFO", "code=200 duree=120ms cpu=0,5"),
        ("INFO", "code=abc"),
        ("INFO", "code=-1"),
        ("INFO", "code="),
        ("INFO", "duree=12x4ms"),
        ("INFO", "duree=750"),
        ("INFO", "cpu=1.5"),
        ("INFO", "cpu=abc"),
        ("ERROR", "duree=abcms"),
        ("INFO", "code=99999999999999999999"),
        ("INFO", "duree=1.5ms"),
    ]
    return texte([entree(h(i), niveau, "app-01", msg) for i, (niveau, msg) in enumerate(messages)])


def log_rafale() -> bytes:
    evenements = []  # (t, hôte, niveau)
    evenements += [(t, "a-01", "ERROR") for t in (0, 10, 20, 30, 60)]
    evenements += [(t, "b-01", "ERROR") for t in (0, 15, 30, 45, 61)]
    evenements += [(t, "c-01", "ERROR") for t in range(10)]
    evenements += [(t, "d-01", "ERROR") for t in (3, 4, 6, 8)] + [(5, "d-01", "WARN")]
    ordre = {"a-01": 0, "b-01": 1, "c-01": 2, "d-01": 3}
    evenements.sort(key=lambda e: (e[0], ordre[e[1]]))
    evenements.append((5, "c-01", "ERROR"))  # horodatage qui recule
    return texte(
        [entree(heure(18, t), niveau, hote, "erreur %d" % i) for i, (t, hote, niveau) in enumerate(evenements, 1)]
    )


def log_sequence() -> bytes:
    evenements = [
        (0, "INFO", "REQ id=R1"),
        (1, "INFO", "REQ id=R2"),
        (2, "INFO", "REQ id=R3"),
        (3, "INFO", "REQ id=R4"),
        (4, "INFO", "REQ id=R4"),
        (5, "INFO", "RESP id=R1"),
        (6, "INFO", "RESP id=R4"),
        (7, "INFO", "RESP id=R5"),
        (8, "INFO", "REQ id=R6"),
        (9, "INFO", "REQ sans identifiant"),
        (31, "INFO", "RESP id=R2"),
        (33, "INFO", "RESP id=R3"),
        (35, "INFO", "REQ id=R7"),
        (40, "INFO", "fin du lot"),
    ]
    return texte([entree(heure(19, t), niveau, "api-01", msg) for t, niveau, msg in evenements])


def suite(n: int) -> str:
    return "    at module.fonction_%04d (fichier.py:%04d)" % (n % 10000, n % 10000)


def log_entree_geante() -> bytes:
    lignes = [entree("20:00:00", "INFO", "app-01", "entrée de 200 lignes")]
    lignes += [suite(n) for n in range(2, 201)]  # l1 à l200
    lignes.append(entree("20:00:01", "WARN", "app-01", "entrée de 201 lignes"))
    lignes += [suite(n) for n in range(202, 402)]  # l201 à l401
    lignes.append(entree("20:00:02", "ERROR", "app-01", "entrée de 1000 lignes duree=800ms"))
    lignes += [suite(n) for n in range(403, 1402)]  # l402 à l1401
    lignes.append(entree("20:00:03", "INFO", "app-01", "x" * 65536))
    lignes.append(entree("20:00:04", "INFO", "app-01", "fin"))
    return texte(lignes)


def log_encodage() -> bytes:
    h = lambda s: heure(21, s)  # noqa: E731
    pref = lambda s: ("%s %s [INFO] app-01 " % (DATE, h(s))).encode("utf-8")  # noqa: E731
    return b"".join(
        [
            pref(0) + "accents é à ç €".encode("utf-8") + b"\n",
            pref(1) + b"caf\xe9\n",
            pref(2) + b"octet \xff isole\n",
            pref(3) + b"tronque \xc3 fin\n",
            pref(4) + b"nul \x00 dans le message\n",
            pref(5) + b"sequence \xe2\x82\n",
            ("%s %s [IN" % (DATE, h(6))).encode("utf-8") + b"\xff" + b"FO] app-01 niveau casse\n",
        ]
    )


def log_encodage_bom() -> bytes:
    h = lambda s: heure(22, s)  # noqa: E731
    return BOM + texte(
        [
            entree(h(0), "INFO", "app-01", "première entrée"),
            entree(h(1), "INFO", "app-01", "deuxième entrée"),
            entree(h(2), "INFO", "app-01", "troisième entrée"),
        ]
    )


LOGS = {
    "vide.log": lambda: b"",
    "simple.log": log_simple,
    "multilignes.log": log_multilignes,
    "sans_fin_ligne.log": log_sans_fin_ligne,
    "crlf.log": log_crlf,
    "orphelines.log": log_orphelines,
    "dates_invalides.log": log_dates_invalides,
    "niveaux.log": log_niveaux,
    "valeurs_invalides.log": log_valeurs_invalides,
    "rafale.log": log_rafale,
    "sequence.log": log_sequence,
    "entree_geante.log": log_entree_geante,
    "encodage.log": log_encodage,
    "encodage_bom.log": log_encodage_bom,
}


# ----------------------------------------------------------------- attentes (logs)


def att(lignes: int, entrees: int, debuts: Optional[List[int]] = None, **autres: Any) -> Dict[str, Any]:
    """Attentes d'un log (profil `profiles/exemple.json`) ; clé absente d'un compteur = 0."""
    res = {
        "lignes": lignes,
        "entrees": entrees,
        "debuts": list(range(1, entrees + 1)) if debuts is None else debuts,
        "non_reconnus": {"orpheline": 0, "date": 0, "niveau": 0},
        "strict_arret": None,
        "tronquees": 0,
        "invalides": {},
        "selections": {},
        "detections": {},
        "incomplets": {},
        "sans_cle": {},
        "desordre": 0,
    }  # type: Dict[str, Any]
    res.update(autres)
    return res


def attentes_logs() -> Dict[str, Any]:
    return {
        "vide.log": att(0, 0),
        "simple.log": att(10, 10, selections={"extraire-mesures": 5, "erreur-lente": 2}),
        "multilignes.log": att(13, 5, [1, 2, 7, 11, 13], taille_entrees=[1, 5, 4, 2, 1]),
        "sans_fin_ligne.log": att(
            3,
            2,
            [1, 2],
            taille_entrees=[1, 2],
            derniere_ligne_sans_fin=True,
            selections={"extraire-mesures": 1, "erreur-lente": 1},
        ),
        "crlf.log": att(
            5,
            4,
            [1, 2, 4, 5],
            taille_entrees=[1, 2, 1, 1],
            messages={"1": "première ligne", "4": "retour\rchariot isolé"},
            selections={"extraire-mesures": 1, "erreur-lente": 1},
        ),
        "orphelines.log": att(
            6,
            2,
            [4, 6],
            taille_entrees=[2, 1],
            non_reconnus={"orpheline": 3, "date": 0, "niveau": 0},
            strict_arret={"ligne": 1, "code": 3},
        ),
        "dates_invalides.log": att(
            10,
            9,
            taille_entrees=[1, 1, 1, 1, 1, 1, 1, 1, 2],
            non_reconnus={"orpheline": 0, "date": 5, "niveau": 0},
            strict_arret={"ligne": 2, "code": 3},
        ),
        "niveaux.log": att(
            7,
            6,
            [1, 2, 3, 4, 5, 7],
            taille_entrees=[1, 1, 1, 1, 2, 1],
            non_reconnus={"orpheline": 0, "date": 0, "niveau": 3},
            strict_arret={"ligne": 2, "code": 3},
        ),
        "valeurs_invalides.log": att(
            11, 11, invalides={"code": 1, "duree": 2, "cpu": 2}, selections={"extraire-mesures": 11}
        ),
        "rafale.log": att(26, 26, desordre=1, detections={"rafale-erreurs": 3}, detail_rafale={"a-01": 1, "c-01": 2}),
        "sequence.log": att(
            14,
            14,
            selections={"extraire-requete": 13},
            detections={"requete-sans-reponse": 3, "requete-repondue": 3},
            incomplets={"requete-sans-reponse": 1},
            sans_cle={"requete-sans-reponse": 1, "requete-repondue": 1},
            detail_sequences={
                "requete-repondue": ["R1", "R4", "R2"],
                "requete-sans-reponse": ["R3", "R4", "R6"],
                "incomplet": ["R7"],
            },
        ),
        "entree_geante.log": att(
            1403,
            5,
            [1, 201, 402, 1402, 1403],
            tronquees=3,
            taille_entrees=[200, 201, 1000, 1, 1],
            lignes_gardees=[200, 200, 200, 1, 1],
            selections={"extraire-mesures": 1, "erreur-lente": 1},
        ),
        "encodage.log": att(
            7, 6, [1, 2, 3, 4, 5, 6], taille_entrees=[1, 1, 1, 1, 1, 2], avec_remplacement=[2, 3, 4, 6]
        ),
        "encodage_bom.log": att(3, 3, bom=True),
    }


# ----------------------------------------------------------------------- profils

BASE = {
    "version": 1,
    "name": "minimal",
    "start_line": "^(?P<date>\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}) \\[(?P<level>\\w+)\\] "
    "(?P<code>\\d+) (?P<message>.*)$",
    "fields": {"date": {"type": "date"}, "code": {"type": "int"}},
    "date_format": "%Y-%m-%d %H:%M:%S",
    "levels": ["INFO", "ERROR"],
    "rules": [
        {
            "name": "extraire-duree",
            "match": {"field": "message", "contains": "duree="},
            "action": "extract",
            "fields": {
                "duree": {"source": "message", "regex": "duree=(?P<v>\\d+)ms", "type": "duration", "unit": "ms"}
            },
        },
        {
            "name": "rafale",
            "kind": "window",
            "match": {"field": "level", "equals": "ERROR"},
            "count": 3,
            "within": "10s",
            "group_by": ["code"],
        },
        {
            "name": "sans-reponse",
            "kind": "sequence",
            "mode": "missing",
            "first": {"field": "message", "starts_with": "REQ"},
            "then": {"field": "message", "starts_with": "RESP"},
            "correlate": ["code"],
            "within": "5s",
        },
    ],
}  # type: Dict[str, Any]

Chemin = Tuple[Any, ...]


def muter(*changements: Tuple[Chemin, Any]) -> Dict[str, Any]:
    """Copie de BASE avec des changements (chemin, valeur) ; `SUPPR` supprime la clé."""
    profil = copy.deepcopy(BASE)
    for chemin, valeur in changements:
        cible = profil  # type: Any
        for cle in chemin[:-1]:
            cible = cible[cle]
        dernier = chemin[-1]
        if valeur is SUPPR:
            del cible[dernier]
        elif isinstance(cible, list) and dernier == len(cible):
            cible.append(valeur)
        else:
            cible[dernier] = valeur
    return profil


def json_texte(profil: Dict[str, Any]) -> bytes:
    return (json.dumps(profil, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def profils() -> Dict[str, Tuple[bytes, Dict[str, Any]]]:
    """nom -> (octets, attendu) ; attendu = {"valide": True} ou {"chemin": …}."""
    res = {}  # type: Dict[str, Tuple[bytes, Dict[str, Any]]]
    valide = {"valide": True}

    def inv(nom: str, chemin: str, *changements: Tuple[Chemin, Any]) -> None:
        res[nom + ".json"] = (json_texte(muter(*changements)), {"chemin": chemin})

    def brut(nom: str, octets: bytes, attendu: Dict[str, Any]) -> None:
        res[nom + ".json"] = (octets, attendu)

    # témoins valides
    brut("valide_minimal", json_texte(BASE), valide)
    brut("valide_sans_regle", json_texte(muter((("rules",), []))), valide)
    brut("valide_bom", BOM + json_texte(BASE), valide)

    # fichier
    brut("json_mal_forme", b'{"version": 1,}\n', {"chemin": "(fichier)"})
    brut("vide", b"", {"chemin": "(fichier)"})
    brut("racine_non_objet", b"[1, 2]\n", {"chemin": "(fichier)"})
    brut(
        "cle_double",
        b'{"version": 1, "name": "a", "name": "b", "start_line": "^(?P<m>.*)$", "rules": []}\n',
        {"chemin": "(fichier)"},
    )
    inv("cle_inconnue", "levles", (("levles",), ["INFO"]))

    # version, name, start_line, rules
    inv("version_absente", "version", (("version",), SUPPR))
    inv("version_2", "version", (("version",), 2))
    inv("version_texte", "version", (("version",), "1"))
    inv("version_booleen", "version", (("version",), True))
    inv("name_absent", "name", (("name",), SUPPR))
    inv("name_vide", "name", (("name",), ""))
    inv("start_line_absente", "start_line", (("start_line",), SUPPR))
    inv("start_line_regex_invalide", "start_line", (("start_line",), BASE["start_line"] + "("))
    inv("start_line_sans_groupe", "start_line", (("start_line",), "^\\d+ .*$"))
    inv("start_line_groupe_underscore", "start_line", (("start_line",), "^(?P<_x>)" + BASE["start_line"][1:]))
    inv("rules_absentes", "rules", (("rules",), SUPPR))
    inv("rules_objet", "rules", (("rules",), {}))

    # racine
    inv("fields_type_inconnu", "fields.code.type", (("fields", "code", "type"), "entier"))
    inv("fields_format_invalide", "fields.date.format", (("fields", "date", "format"), "%Q"))
    inv("fields_groupe_inconnu", "fields.absent", (("fields", "absent"), {"type": "str"}))
    inv("date_format_z", "date_format", (("date_format",), "%Y-%m-%d %H:%M:%S%z"))
    inv("timestamp_field_inexistant", "timestamp_field", (("timestamp_field",), "heure"))
    inv("timestamp_field_non_date", "timestamp_field", (("timestamp_field",), "code"))
    inv("level_field_inexistant", "level_field", (("level_field",), "niveau"))
    inv("levels_vide", "levels", (("levels",), []))
    inv("levels_doublons", "levels", (("levels",), ["INFO", "INFO"]))
    inv("unmatched_inconnu", "unmatched", (("unmatched",), "tolerant"))
    inv("encoding_inconnu", "encoding", (("encoding",), "utf-9"))
    inv("unmatched_limit_zero", "unmatched_limit", (("unmatched_limit",), 0))
    inv("max_entry_lines_zero", "max_entry_lines", (("max_entry_lines",), 0))

    # règles
    inv("regle_nom_absent", "rules[0].name", (("rules", 0, "name"), SUPPR))
    inv("regle_nom_double", "rules[1].name", (("rules", 1, "name"), "extraire-duree"))
    inv("regle_kind_inconnu", "rules[1].kind", (("rules", 1, "kind"), "flux"))
    inv("regle_action_inconnue", "rules[0].action", (("rules", 0, "action"), "supprimer"))
    inv("regle_action_sur_fenetre", "rules[1].action", (("rules", 1, "action"), "extract"))
    inv("match_vide", "rules[0].match", (("rules", 0, "match"), {}))
    inv(
        "match_deux_operateurs",
        "rules[0].match",
        (("rules", 0, "match"), {"field": "message", "contains": "a", "starts_with": "b"}),
    )
    inv(
        "match_operateur_inconnu",
        "rules[0].match.contain",
        (("rules", 0, "match"), {"field": "message", "contain": "a"}),
    )
    inv("match_liste_vide", "rules[0].match.all", (("rules", 0, "match"), {"all": []}))
    inv("match_regex_invalide", "rules[0].match.regex", (("rules", 0, "match"), {"field": "message", "regex": "("}))
    inv(
        "match_litteral_incoherent",
        "rules[0].match.equals",
        (("rules", 0, "match"), {"field": "code", "equals": "abc"}),
    )
    inv("match_champ_inconnu", "rules[0].match.field", (("rules", 0, "match"), {"field": "inconnu", "equals": "x"}))
    inv(
        "match_not_liste",
        "rules[0].match.not",
        (("rules", 0, "match"), {"not": [{"field": "message", "contains": "a"}]}),
    )
    inv(
        "match_ignore_case_numerique",
        "rules[0].match.ignore_case",
        (("rules", 0, "match"), {"field": "code", "equals": 1, "ignore_case": True}),
    )
    inv(
        "extract_regex_invalide",
        "rules[0].fields.duree.regex",
        (("rules", 0, "fields", "duree", "regex"), "duree=(?P<v>"),
    )
    inv(
        "extract_groupes",
        "rules[0].fields.duree.regex",
        (("rules", 0, "fields", "duree", "regex"), "duree=(?P<a>\\d+)(?P<b>ms)"),
    )
    inv("extract_unite_inconnue", "rules[0].fields.duree.unit", (("rules", 0, "fields", "duree", "unit"), "ns"))
    inv(
        "extract_conflit_champ",
        "rules[0].fields.level",
        (("rules", 0, "fields", "level"), {"source": "message", "regex": "l=(?P<v>\\w+)", "type": "str"}),
    )
    inv(
        "extract_conflit_type",
        "rules[3].fields.duree.type",
        (
            ("rules", 3),
            {
                "name": "mesure-bis",
                "match": {"field": "message", "contains": "duree="},
                "action": "extract",
                "fields": {"duree": {"source": "message", "regex": "duree=(?P<v>\\d+)", "type": "int"}},
            },
        ),
    )
    inv("within_mal_forme", "rules[1].within", (("rules", 1, "within"), "10 s"))
    inv("within_sans_unite", "rules[1].within", (("rules", 1, "within"), "10"))
    inv("within_nul", "rules[1].within", (("rules", 1, "within"), "0s"))
    inv("count_un", "rules[1].count", (("rules", 1, "count"), 1))
    inv("count_flottant", "rules[1].count", (("rules", 1, "count"), 3.5))
    inv("count_booleen", "rules[1].count", (("rules", 1, "count"), True))
    inv("group_by_inconnu", "rules[1].group_by[0]", (("rules", 1, "group_by"), ["hote"]))
    inv("correlate_inconnu", "rules[2].correlate[0]", (("rules", 2, "correlate"), ["hote"]))
    inv("first_absent", "rules[2].first", (("rules", 2, "first"), SUPPR))
    inv("then_invalide", "rules[2].then", (("rules", 2, "then"), {"field": "message"}))
    inv("mode_inconnu", "rules[2].mode", (("rules", 2, "mode"), "tout"))
    inv("max_groups_zero", "rules[1].max_groups", (("rules", 1, "max_groups"), 0))
    inv("max_pending_zero", "rules[2].max_pending", (("rules", 2, "max_pending"), 0))

    # collecte des erreurs
    brut(
        "erreurs_multiples",
        json_texte(muter((("version",), 2), (("levels",), []), (("rules", 1, "count"), 1))),
        {"chemins": ["version", "levels", "rules[1].count"], "nombre": 3},
    )
    regles = [{"name": "r%d" % i, "kind": "flux", "match": {"field": "message", "contains": "a"}} for i in range(60)]
    brut("erreurs_plafond", json_texte(muter((("rules",), regles))), {"nombre": 50, "plafond": True})
    return res


# ------------------------------------------------------------------- trajectoires
# Profil `profiles/trajectoires-exemple.json` ; format de lignes inventé (positions en km, cônes en degrés).


def ligne_traj(hms: str, message: str, fil: str = "radar") -> str:
    return (
        "%s %s.000 INFO  [%s] %s" % (DATE, hms, fil, message)
        if "." not in hms
        else "%s %s INFO  [%s] %s" % (DATE, hms, fil, message)
    )


def pos(hms: str, objet: str, x: str, y: str, z: Optional[str]) -> str:
    return ligne_traj(hms, "POS id=%s x=%s y=%s%s" % (objet, x, y, "" if z is None else " z=" + z))


def cone(hms: str, type_: str, az1: str, az2: str, el1: str, el2: str) -> str:
    return ligne_traj(hms, "joue le cone %s azimuth : %s -> %s elevation : %s -> %s" % (type_, az1, az2, el1, el2))


def log_trajectoires_a() -> bytes:
    return texte(
        [
            pos("08:00:00", "OBJ-1", "10.000", "0.000", "1.000"),
            pos("08:00:00", "OBJ-2", "-5.000", "5.000", "2.000"),
            pos("08:00:01", "OBJ-1", "11.000", "0.000", "1.000"),
            pos("08:00:01", "OBJ-2", "-6.000", "5.000", "2.000"),
            pos("08:00:02", "OBJ-1", "12.000", "1.000", "1.500"),
            cone("08:00:02.500", "suivi", "80.0", "95.0", "0.0", "10.0"),
            pos("08:00:03", "OBJ-1", "abc", "1.000", "1.000"),  # x invalide : position incomplète
            pos("08:00:03", "OBJ-2", "-7.000", "6.000", None),  # sans z : position incomplète
            pos("08:00:04", "OBJ-1", "13.000", "2.000", "2.000"),
            cone("08:00:04.500", "balayage", "350.0", "20.0", "0.0", "5.0"),  # type absent du profil, passe par le nord
            cone("08:00:05", "suivi", "10.0", "abc", "0.0", "5.0"),  # angle invalide : cône incomplet
            ligne_traj("08:00:05", "heartbeat", "main"),
        ]
    )


def log_trajectoires_b() -> bytes:
    return texte(
        [
            pos("08:00:01.500", "OBJ-3", "100.000", "-50.000", "5.000"),
            pos("08:00:02.500", "OBJ-3", "101.000", "-50.000", "5.000"),
            pos("08:00:01", "OBJ-3", "99.000", "-50.000", "5.000"),  # écrite en retard (désordre)
            cone("08:00:03", "recherche", "100.0", "150.0", "0.0", "20.0"),
            pos("08:00:05", "OBJ-1", "14.000", "2.000", "2.000"),
            pos("08:00:20", "OBJ-1", "30.000", "5.000", "3.000"),  # 15 s de silence > break_after : nouveau segment
            pos("08:00:21", "OBJ-1", "31.000", "5.000", "3.000"),
        ]
    )


def attentes_trajectoires() -> Dict[str, Any]:
    return {
        "profil": "profiles/trajectoires-exemple.json",
        "fichiers": ["trajectoires/a.log", "trajectoires/b.log"],
        "entites": {
            "OBJ-1": {"positions": 7, "segments": 2, "debut": "08:00:00", "fin": "08:00:21"},
            "OBJ-2": {"positions": 2, "segments": 1, "debut": "08:00:00", "fin": "08:00:01"},
            "OBJ-3": {"positions": 3, "segments": 1, "debut": "08:00:01", "fin": "08:00:02.500"},
        },
        "ordre_entites": ["OBJ-1", "OBJ-2", "OBJ-3"],
        "positions_incompletes": 2,
        "cones": [["08:00:02.500", "suivi"], ["08:00:03", "recherche"], ["08:00:04.500", "balayage"]],
        "cones_incomplets": 1,
        "types_cones": ["suivi", "recherche", "balayage"],
        "desordre": {"trajectoires/b.log": 1},
    }


# -------------------------------------------------------------------------- sortie


def fichiers() -> Dict[str, bytes]:
    """Chemin relatif (séparateur `/`) -> octets attendus, pour tout ce que le script produit."""
    res = {}  # type: Dict[str, bytes]
    for nom, fabrique in LOGS.items():
        res["tests/fixtures/" + nom] = fabrique()
    res["tests/fixtures/trajectoires/a.log"] = log_trajectoires_a()
    res["tests/fixtures/trajectoires/b.log"] = log_trajectoires_b()
    prof = profils()
    for nom, (octets, _) in prof.items():
        res["tests/fixtures/profils/" + nom] = octets
    attentes = {
        "profil": "profiles/exemple.json",
        "logs": attentes_logs(),
        "profils": {nom: attendu for nom, (_, attendu) in prof.items()},
        "trajectoires": attentes_trajectoires(),
    }
    res["tests/fixtures/attentes.json"] = (json.dumps(attentes, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return res


def main(argv: Optional[List[str]] = None) -> int:
    parseur = argparse.ArgumentParser(description="Génère les fixtures de tests/fixtures/.")
    parseur.add_argument(
        "--verifier", action="store_true", help="compare avec le disque sans rien écrire (code 1 si écart)"
    )
    args = parseur.parse_args(argv)

    attendus = fichiers()
    ecarts = []  # type: List[str]
    for relatif, octets in sorted(attendus.items()):
        chemin = os.path.join(RACINE, *relatif.split("/"))
        if args.verifier:
            try:
                with open(chemin, "rb") as f:
                    actuel = f.read()
            except OSError:
                ecarts.append("manquant : " + relatif)
                continue
            if actuel != octets:
                ecarts.append("différent : " + relatif)
        else:
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "wb") as f:
                f.write(octets)

    if args.verifier:
        for ligne in ecarts:
            print(ligne, file=sys.stderr)
        if ecarts:
            print("%d fixture(s) à régénérer : python3 scripts/generer_fixtures.py" % len(ecarts), file=sys.stderr)
            return 1
        print("%d fixtures conformes." % len(attendus))
        return 0
    print("%d fichiers écrits." % len(attendus))
    return 0


if __name__ == "__main__":
    sys.exit(main())

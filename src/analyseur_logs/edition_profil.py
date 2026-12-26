"""Modifier un profil depuis l'interface : texte recomposé, valeurs saisies typées, enregistrement sûr.

Le JSON reste la seule source : on ne fait que réécrire son tableau `rules` (ou tout le texte, en mode
« JSON brut »), et le résultat passe par la même validation que `sentinelle check`
(`config.charger_profil_texte`). Logique pure, sauf `enregistrer` (fichier) ; aucune dépendance réseau.

- `recomposer` : une règle inchangée garde son texte d'origine octet pour octet ; une règle nouvelle ou
  modifiée est écrite une clé par ligne, comme dans les profils d'exemple. Le reste du fichier (autres clés,
  BOM, fins de ligne CRLF, saut de ligne final) ne bouge pas.
- `depuis_editeur` : l'éditeur de la page n'assemble que des champs saisis : conditions
  `{"feuille": {"field", "op", "valeur" (texte saisi), "ignore_case"}}` et groupes
  `{"groupe": {"op": "all" | "any" | "not", "enfants": [...]}}`, règle marquée `"_editeur": true` avec ses
  champs extraits dans `fields`. On en fait des règles de la grammaire : valeur typée selon le champ (`500` ->
  entier, `2s` reste une durée), `not` de plusieurs enfants -> `not` d'un `all`, condition seule écrite sans
  groupe, action qui porte `fields` posée ou retirée selon qu'il y a des champs extraits. Une saisie
  impossible reste un texte : la validation donne alors le message habituel, avec son chemin.
- `cible_modifiable` : seul un profil trouvé **par son nom** dans les dossiers de `SENTINELLE_PROFILS`
  s'écrit ; jamais un chemin venu de la page.
- `enregistrer` : contrôle d'empreinte (fichier changé entre-temps -> `Conflit`), copie `.bak` datée des
  octets d'origine, écriture dans un fichier temporaire du même dossier puis `os.replace`.
"""

import datetime
import hashlib
import json
import math
import os
import re
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Tuple

from analyseur_logs.config import ACTIONS, OPERATEURS_TEXTE, TAILLE_MAX_PROFIL, Profil
from analyseur_logs.profils import SUFFIXE, VARIABLE, dossiers_profils, est_un_chemin, lister_profils

BOM = "\ufeff"
_ENTIER = re.compile(r"[+-]?[0-9]+\Z")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


class ErreurEdition(Exception):
    """Modification refusée avant validation (texte illisible, profil non modifiable) ; message pour la page."""


class Conflit(ErreurEdition):
    """Le fichier a changé sur disque depuis son ouverture dans la page."""


# ------------------------------------------------------------------ positions dans le texte


def _blancs(texte: str, i: int) -> int:
    while i < len(texte) and texte[i] in " \t\r\n":
        i += 1
    return i


def _attendre(texte: str, i: int, caractere: str) -> int:
    i = _blancs(texte, i)
    if i >= len(texte) or texte[i] != caractere:
        raise ErreurEdition("texte du profil inattendu à la position %d (attendu « %s »)" % (i, caractere))
    return i + 1


def portee_regles(texte: str) -> Tuple[int, int, List[Tuple[int, int]]]:
    """Début et fin (exclue) du tableau `rules` de la racine, et portée de chacun de ses éléments.

    Avance de valeur en valeur avec `json.JSONDecoder.raw_decode` : aucun analyseur JSON écrit à la main.
    Lève `ErreurEdition` si le texte n'est pas un objet JSON avec un tableau `rules`."""
    decodeur = json.JSONDecoder()
    try:
        i = _attendre(texte, 0, "{")
        while True:
            i = _blancs(texte, i)
            if i < len(texte) and texte[i] == "}":
                break
            cle, i = decodeur.raw_decode(texte, i)
            i = _attendre(texte, i, ":")
            debut = _blancs(texte, i)
            valeur, fin = decodeur.raw_decode(texte, debut)
            if cle == "rules" and isinstance(valeur, list):
                return debut, fin, _elements(texte, debut, decodeur)
            i = _blancs(texte, fin)
            if i < len(texte) and texte[i] == ",":
                i += 1
    except json.JSONDecodeError as e:
        raise ErreurEdition("JSON mal formé, ligne %d, colonne %d : %s" % (e.lineno, e.colno, e.msg))
    raise ErreurEdition("le profil n'a pas de tableau « rules »")


def _elements(texte: str, debut: int, decodeur: json.JSONDecoder) -> List[Tuple[int, int]]:
    portees = []
    i = _blancs(texte, debut + 1)
    while i < len(texte) and texte[i] != "]":
        _, fin = decodeur.raw_decode(texte, i)
        portees.append((i, fin))
        i = _blancs(texte, fin)
        if i < len(texte) and texte[i] == ",":
            i = _blancs(texte, i + 1)
    return portees


# ------------------------------------------------------------------ recomposition


def _identiques(a: Any, b: Any) -> bool:
    # json.dumps distingue 1, 1.0 et true (que == confond) ; l'ordre des clés compte aussi.
    return json.dumps(a, ensure_ascii=False) == json.dumps(b, ensure_ascii=False)


def _retrait_ligne(texte: str, position: int) -> str:
    """Blancs en tête de la ligne qui contient `position`."""
    debut = texte.rfind("\n", 0, position) + 1
    ligne = texte[debut:position]
    return ligne[: len(ligne) - len(ligne.lstrip(" \t"))]


def _seul_en_debut_de_ligne(texte: str, position: int) -> bool:
    return not texte[texte.rfind("\n", 0, position) + 1 : position].strip()


def _json(valeur: Any) -> str:
    return json.dumps(valeur, ensure_ascii=False)


def ecrire_noeud(noeud: Any, retrait: str, saut: str) -> str:
    """Condition sur plusieurs lignes comme dans les profils d'exemple : un enfant de `all` / `any` par ligne."""
    if isinstance(noeud, dict) and len(noeud) == 1:
        cle, valeur = next(iter(noeud.items()))
        if cle in ("all", "any") and isinstance(valeur, list) and valeur:
            interieur = retrait + "  "
            enfants = ("," + saut).join(interieur + ecrire_noeud(n, interieur, saut) for n in valeur)
            return "{%s: [%s%s%s%s]}" % (_json(cle), saut, enfants, saut, retrait)
        if cle == "not":
            return "{%s: %s}" % (_json(cle), ecrire_noeud(valeur, retrait, saut))
    return _json(noeud)


def ecrire_regle(regle: Any, retrait: str, saut: str) -> str:
    """Une règle nouvelle ou modifiée : une clé par ligne ; conditions et champs extraits sur plusieurs lignes."""
    if not isinstance(regle, dict) or not regle:
        return _json(regle)
    interieur = retrait + "  "
    lignes = []
    for cle, valeur in regle.items():
        if cle in ("match", "first", "then"):
            texte = ecrire_noeud(valeur, interieur, saut)
        elif cle == "fields" and isinstance(valeur, dict) and valeur:
            champs = ("," + saut).join("%s    %s: %s" % (retrait, _json(k), _json(v)) for k, v in valeur.items())
            texte = "{" + saut + champs + saut + interieur + "}"
        else:
            texte = _json(valeur)
        lignes.append("%s%s: %s" % (interieur, _json(cle), texte))
    return "{" + saut + ("," + saut).join(lignes) + saut + retrait + "}"


def recomposer(texte: str, regles: List[Any]) -> str:
    """`texte` dont le tableau `rules` est remplacé par `regles` (texte d'origine gardé pour les inchangées)."""
    bom = BOM if texte.startswith(BOM) else ""
    corps = texte[len(bom) :]
    debut, fin, portees = portee_regles(corps)
    saut = "\r\n" if "\r\n" in corps else "\n"
    decodeur = json.JSONDecoder()
    origines = []  # (valeur, texte) des règles d'origine, chacune réutilisable une fois
    for d, f in portees:
        origines.append((decodeur.raw_decode(corps, d)[0], corps[d:f]))
    fermeture = _retrait_ligne(corps, debut)  # retrait de la ligne de « "rules": [ »
    if portees and _seul_en_debut_de_ligne(corps, portees[0][0]):
        retrait = _retrait_ligne(corps, portees[0][0])
    else:
        retrait = fermeture + "  "
    morceaux = []
    for regle in regles:
        for k, (valeur, morceau) in enumerate(origines):
            if _identiques(valeur, regle):
                morceaux.append(morceau)
                del origines[k]
                break
        else:
            morceaux.append(ecrire_regle(regle, retrait, saut))
    if not morceaux:
        tableau = "[]"
    else:
        tableau = "[" + saut + ("," + saut).join(retrait + m for m in morceaux) + saut + fermeture + "]"
    return bom + corps[:debut] + tableau + corps[fin:]


# ------------------------------------------------------------------ saisies de l'éditeur


def types_des_champs(profil: Optional[Profil], regles: List[Any]) -> Dict[str, str]:
    """Type de chaque champ connu : ceux du profil d'origine (s'il est valide), plus ceux qu'extraient les
    règles éditées."""
    types = {nom: champ.type.nom for nom, champ in profil.champs.items()} if profil is not None else {}
    for regle in regles:
        champs = regle.get("fields") if isinstance(regle, dict) else None
        if isinstance(champs, dict):
            for nom, definition in champs.items():
                if isinstance(definition, dict) and isinstance(definition.get("type"), str):
                    types[nom] = definition["type"]
    return types


def _nombre(t: str) -> Optional[Any]:
    """Entier ou flottant fini écrit dans `t`, sinon None (1e999 et les entiers géants restent du texte)."""
    try:
        if _ENTIER.match(t):
            return int(t)
        if _DECIMAL.match(t):
            valeur = float(t.replace(",", "."))
            return valeur if math.isfinite(valeur) else None
    except ValueError:  # entier de plus de 4300 chiffres (Python ≥ 3.11)
        return None
    return None


def scalaire(texte: str, type_: Optional[str]) -> Any:
    """Texte saisi -> littéral JSON du type du champ ; une saisie impossible reste un texte (refusée ensuite)."""
    t = texte.strip()
    nombre = _nombre(t)
    if type_ in ("str", "date"):
        return texte
    if type_ == "duration":  # « 2s », « 500ms » restent des durées ; un nombre seul compte en secondes
        return nombre if nombre is not None else t
    if type_ == "int":
        return nombre if isinstance(nombre, int) else texte
    if type_ == "float":
        return float(nombre) if nombre is not None else texte
    return nombre if nombre is not None else texte  # type inconnu


def feuille(saisie: Mapping[str, Any], types: Mapping[str, str]) -> Dict[str, Any]:
    champ = saisie.get("field") or "_raw"
    op = saisie.get("op")
    valeur = saisie.get("valeur", "")
    if not isinstance(op, str) or not isinstance(champ, str):
        return dict(saisie)  # forme refusée telle quelle par la validation, avec son chemin
    type_ = types.get(champ)
    if not isinstance(valeur, str):
        litteral = valeur
    elif op == "exists":
        litteral = valeur.strip().lower() not in ("false", "faux", "non", "0")
    elif op in OPERATEURS_TEXTE:
        litteral = valeur
    elif op == "in":
        litteral = [scalaire(v, type_) for v in valeur.split("\n") if v.strip()]
    else:
        litteral = scalaire(valeur, type_)
    resultat = {} if champ == "_raw" else {"field": champ}  # type: Dict[str, Any]
    resultat[op] = litteral
    if saisie.get("ignore_case") is True:
        resultat["ignore_case"] = True
    return resultat


def _noeud(noeud: Any, types: Mapping[str, str], racine: bool = False) -> Any:
    if isinstance(noeud, dict):
        if set(noeud) == {"feuille"} and isinstance(noeud["feuille"], dict):
            return feuille(noeud["feuille"], types)
        groupe = noeud.get("groupe") if set(noeud) == {"groupe"} else None
        if isinstance(groupe, dict) and isinstance(groupe.get("enfants"), list):
            op, enfants = groupe.get("op"), [_noeud(n, types) for n in groupe["enfants"]]
            if op == "not":
                return {"not": enfants[0] if len(enfants) == 1 else {"all": enfants}}
            if racine and op == "all" and len(enfants) == 1:
                return enfants[0]  # une seule condition : écrite sans groupe
            return {op: enfants}
        if set(noeud) in ({"all"}, {"any"}) and isinstance(next(iter(noeud.values())), list):
            cle = next(iter(noeud))
            return {cle: [_noeud(n, types) for n in noeud[cle]]}
        if set(noeud) == {"not"}:
            return {"not": _noeud(noeud["not"], types)}
    return noeud


_ACTION_CHAMPS = [nom for nom, spec in ACTIONS.items() if "fields" in spec.cles]


def _action_selon_champs(regle: Dict[str, Any]) -> Dict[str, Any]:
    """Règle venue de l'éditeur : l'action qui porte `fields` est posée s'il y a des champs extraits, retirée
    sinon ; une autre action éventuelle n'est pas touchée."""
    champs = regle.get("fields")
    action = regle.get("action")
    porteuse = _ACTION_CHAMPS[0] if _ACTION_CHAMPS else None
    sortie = {}  # type: Dict[str, Any]
    for cle, valeur in regle.items():
        if cle == "fields":
            if not champs:
                continue
            if action is None and porteuse is not None:
                sortie["action"] = porteuse
        elif cle == "action" and not champs and valeur in _ACTION_CHAMPS:
            continue
        sortie[cle] = valeur
    return sortie


def depuis_editeur(regles: List[Any], profil: Optional[Profil]) -> List[Any]:
    """Règles envoyées par l'éditeur -> règles de la grammaire (seules les conditions sont converties)."""
    types = types_des_champs(profil, regles)
    resultat = []
    for regle in regles:
        if isinstance(regle, dict):
            regle = dict(regle)
            editeur = regle.pop("_editeur", False) is True
            for cle in ("match", "first", "then"):
                if cle in regle:
                    regle[cle] = _noeud(regle[cle], types, racine=True)
            if editeur:
                regle = _action_selon_champs(regle)
        resultat.append(regle)
    return resultat


# ------------------------------------------------------------------ profil cible et enregistrement


def raison_lecture_seule(nom: str, env: Mapping[str, str]) -> str:
    """Pourquoi le profil `nom` ne se modifie pas dans l'interface, et comment faire pour qu'il le puisse."""
    if est_un_chemin(nom):  # chemin hors des dossiers de profils (sinon `cible_modifiable` l'aurait trouvé)
        base = os.path.basename(nom)
        if base.lower().endswith(SUFFIXE):
            base = base[: -len(SUFFIXE)]
        return (
            "lecture seule : ce fichier n'est dans aucun dossier de %s. Pour le modifier, relancez "
            "l'interface avec %s=%s (son nom de profil sera « %s »)"
            % (VARIABLE, VARIABLE, os.path.dirname(os.path.abspath(nom)), base)
        )
    if not dossiers_profils(env):
        return (
            "lecture seule : %s n'est pas défini. Pour modifier ce profil, relancez l'interface avec "
            "%s=<dossier des profils>" % (VARIABLE, VARIABLE)
        )
    return "lecture seule : « %s » n'est dans aucun dossier de %s" % (nom, VARIABLE)


def cible_modifiable(nom: str, env: Mapping[str, str]) -> Tuple[Optional[str], str]:
    """(chemin, "") du profil `nom` s'il peut être réécrit ; sinon (chemin ou None, raison pour la page).

    Seuls les profils des dossiers de `SENTINELLE_PROFILS` s'écrivent. Un chemin tapé dans la page
    désigne le même fichier qu'un profil de ces dossiers (même chemin réel, non masqué) : c'est le chemin
    de la liste qui est rendu, jamais celui reçu ; tout autre chemin s'ouvre en lecture seule."""
    profils = lister_profils(env)
    trouves = [(chemin, masque) for n, chemin, masque in profils if n == nom and masque is None]
    if not trouves and est_un_chemin(nom):  # le nom d'abord : un fichier homonyme du dossier courant n'y change rien
        reel = os.path.realpath(nom)
        trouves = [
            (chemin, masque) for _, chemin, masque in profils if masque is None and os.path.realpath(chemin) == reel
        ]
    if not trouves:
        return None, raison_lecture_seule(nom, env)
    chemin = trouves[0][0]
    dossier = os.path.dirname(chemin)
    if os.path.islink(chemin) or not os.path.isfile(chemin):
        return chemin, "lecture seule : le profil est un lien symbolique ou n'est pas un fichier ordinaire"
    if os.path.dirname(os.path.realpath(chemin)) != os.path.realpath(dossier) or not chemin.lower().endswith(SUFFIXE):
        return chemin, "lecture seule : le profil n'est pas directement dans son dossier"
    if not os.access(chemin, os.W_OK) or not os.access(dossier, os.W_OK):
        return chemin, "lecture seule : pas le droit d'écrire le fichier ou son dossier"
    return chemin, ""


def nom_sauvegarde(chemin: str, maintenant: datetime.datetime) -> str:
    """`profil.json.AAAA-MM-JJ-HHMM.bak`, avec `-2`, `-3`… si ce nom existe déjà (même minute)."""
    base = "%s.%s" % (chemin, maintenant.strftime("%Y-%m-%d-%H%M"))
    candidat, n = base + ".bak", 1
    while os.path.exists(candidat):
        n += 1
        candidat = "%s-%d.bak" % (base, n)
    return candidat


def enregistrer(
    chemin: str, texte: str, sha256_attendu: str, maintenant: datetime.datetime
) -> Tuple[str, str, List[str]]:
    """Réécrit `chemin` avec `texte` (déjà validé) ; rend (nouvelle empreinte, chemin du .bak, avertissements).

    Lève `Conflit` si le fichier ne correspond plus à `sha256_attendu`, `ErreurEdition` si l'écriture
    échoue (le fichier d'origine est alors intact et le fichier temporaire supprimé)."""
    octets = texte.encode("utf-8")
    try:
        with open(chemin, "rb") as f:
            origine = f.read()
        droits = os.stat(chemin).st_mode & 0o7777
    except OSError as e:
        raise ErreurEdition("lecture impossible : %s" % (e.strerror or e))
    if origine.startswith(BOM.encode("utf-8")) and not texte.startswith(BOM):
        octets = BOM.encode("utf-8") + octets  # BOM d'origine conservé (le texte lu l'a retiré)
    if len(octets) > TAILLE_MAX_PROFIL:
        raise ErreurEdition("profil trop gros (%d octets, maximum %d)" % (len(octets), TAILLE_MAX_PROFIL))
    if hashlib.sha256(origine).hexdigest() != sha256_attendu:
        raise Conflit(
            "le profil a changé sur disque depuis son ouverture : rechargez-le avant de l'enregistrer "
            "(vos modifications sont encore dans la page)"
        )
    avertissements = []  # type: List[str]
    dossier = os.path.dirname(os.path.abspath(chemin))
    sauvegarde = nom_sauvegarde(chemin, maintenant)
    temporaire = None  # type: Optional[str]
    copie = False
    try:
        descripteur, temporaire = tempfile.mkstemp(prefix="." + os.path.basename(chemin) + ".tmp-", dir=dossier)
        with os.fdopen(descripteur, "wb") as f:
            f.write(octets)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                avertissements.append("écriture non forcée sur le disque (fsync refusé par le partage)")
        try:
            os.chmod(temporaire, droits)
        except OSError:
            avertissements.append("droits d'origine non recopiés (refusé par le partage)")
        with open(sauvegarde, "xb") as f:  # copie seulement quand le nouveau texte est prêt
            copie = True
            f.write(origine)
        if os.path.islink(chemin):  # remplacé par un lien depuis l'ouverture : on n'écrit pas à travers
            raise OSError("le profil est devenu un lien symbolique")
        os.replace(temporaire, chemin)
        temporaire = None
    except OSError as e:
        raise ErreurEdition("enregistrement impossible : %s" % (e.strerror or e))
    finally:
        if temporaire is not None:
            for reste in [temporaire, sauvegarde] if copie else [temporaire]:  # rien n'a changé : pas de copie
                try:
                    os.unlink(reste)
                except OSError:
                    pass
    return hashlib.sha256(octets).hexdigest(), sauvegarde, avertissements

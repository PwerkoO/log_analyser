#!/usr/bin/env python3
"""Génère un scénario fictif de trajectoires et de cônes, pour essayer l'onglet Trajectoires et la commande
`trajectoires` avec le profil `profiles/trajectoires-exemple.json` (format de ligne inventé).

    python3 scripts/generer_scenario.py                          10 min, 6 entités, dans out/scenario/
    python3 scripts/generer_scenario.py --duree 8h --entites 10  8 h (≈ 1,15 million de positions, ≈ 100 Mo)
    python3 scripts/generer_scenario.py --format enu             lignes du vrai format (profiles/trajectoires-enu.json)

Deux fichiers (`radar-1.log`, `radar-2.log`) qui se chevauchent dans le temps : chaque entité est suivie par
l'un des deux, une position toutes les 250 ms (km), quelques lignes écrites en retard. Les cônes partent de
l'origine : « suivi » (étroit, pointé sur une entité), « recherche » (secteur moyen) et « balayage » (large et
bas, type absent du profil : couleur choisie par l'interface). Format `enu` : chaque cône « Cone played » porte un
id, et une réponse « Beam result {id=…, result=1..7} » suit parfois sous 100 ms (quelques-unes en retard, deux
orphelines) ; un cône « Pixel (elStart …) » sur quatre garde la forme actuelle, sans id ni réponse. Aléatoire à
graine fixe : même commande, mêmes fichiers. Bibliothèque standard seulement ; les gros volumes vont hors du dépôt (`out/` est ignoré par git).
"""

import argparse
import datetime
import math
import os
import random
import sys
from typing import List, Optional, Tuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEBUT = datetime.datetime(2026, 10, 28, 8, 0, 0)
PAS = 0.25  # s entre deux positions d'une entité


def lire_duree(texte: str) -> float:
    """`600`, `90s`, `10min`, `8h` -> secondes."""
    for suffixe, facteur in (("min", 60.0), ("h", 3600.0), ("s", 1.0)):
        if texte.endswith(suffixe):
            return float(texte[: -len(suffixe)]) * facteur
    return float(texte)


FORMATS = ("exemple", "enu")
TYPES_ENU = {"suivi": "Pixel", "recherche": "Beam1", "balayage": "Beam2"}  # cônes du format enu
PROFILS = {"exemple": "profiles/trajectoires-exemple.json", "enu": "profiles/trajectoires-enu.json"}


def horodatage(secondes: float, separateur: str = ".") -> str:
    instant = DEBUT + datetime.timedelta(seconds=secondes)
    return instant.strftime("%Y-%m-%d %H:%M:%S") + separateur + "%03d" % (instant.microsecond // 1000)


def ligne_position(format_: str, t: float, fichier: int, numero: int, x: float, y: float, z: float) -> str:
    """Une position (km) écrite dans le format choisi : `enu` = format réel (Logback, mètres, A.B.C)."""
    if format_ == "enu":
        return (
            "%s INFO  Entity EntitiId{siteId=SITE-%d, applicationId=radar, entityId=%d} is now at ENU position "
            "x:%r, y:%r, z:%r"
            % (horodatage(t, ":"), fichier + 1, numero, round(x * 1000, 2), round(y * 1000, 2), round(z * 1000, 2))
        )
    return "%s INFO  [radar-%d] POS id=OBJ-%03d x=%.3f y=%.3f z=%.3f" % (horodatage(t), fichier + 1, numero, x, y, z)


def ligne_cone(
    format_: str, t: float, type_: str, az1: float, az2: float, el1: float, el2: float, ident: Optional[int] = None
) -> str:
    if format_ == "enu" and ident is None:  # forme actuelle des logs : le type est le mot devant « (elStart »
        return "%s INFO  %s (elStart %r, elStop %r, azStart %r, azStop %r)" % (
            horodatage(t, ":"),
            TYPES_ENU[type_],
            round(el1, 2),
            round(el2, 2),
            round(az1, 2),
            round(az2, 2),
        )
    if (
        format_ == "enu" and ident is not None
    ):  # forme proposée (2026-12-22) : « Cone played {type=…, elStart=…, …, id=…} »
        return "%s INFO  Cone played {type=%s, elStart=%r, elStop=%r, azStart=%r, azStop=%r, id=%d}" % (
            horodatage(t, ":"),
            TYPES_ENU[type_],
            round(el1, 2),
            round(el2, 2),
            round(az1, 2),
            round(az2, 2),
            ident,
        )
    return "%s INFO  [conduite] joue le cone %s azimuth : %.1f -> %.1f elevation : %.1f -> %.1f" % (
        horodatage(t),
        type_,
        az1,
        az2,
        el1,
        el2,
    )


# Réponses d'un cône (format enu) : probabilité de réponse et poids des résultats 1 à 7, par type.
REPONSES = {
    "suivi": (0.85, (10, 5, 3, 1, 1, 1, 1)),
    "recherche": (0.5, (3, 4, 5, 3, 2, 1, 1)),
    "balayage": (0.35, (1, 2, 3, 3, 2, 2, 3)),
}
PREMIER_ID = 1041


def ligne_reponse(t: float, ident: int, resultat: int) -> str:
    return "%s INFO  Beam result {id=%d, result=%d}" % (horodatage(t, ":"), ident, resultat)


def reponse(rng: random.Random, type_: str) -> Optional[Tuple[float, int]]:
    """(délai en s, résultat 1 à 7), ou None sans réponse ; 7 % des réponses arrivent après 100 ms."""
    probabilite, poids = REPONSES[type_]
    if rng.random() >= probabilite:
        return None
    resultat = rng.choices(range(1, 8), weights=poids)[0]
    delai = rng.uniform(0.105, 0.185) if rng.random() < 0.07 else rng.uniform(0.012, 0.092)
    return delai, resultat


def azimut(x: float, y: float) -> float:
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def generer(
    duree: float, entites: int, graine: int, format_: str = "exemple"
) -> Tuple[List[Tuple[float, int, str]], List[Tuple[float, str]], int]:
    """(positions (t, fichier, ligne), cônes (t, ligne), nombre de positions) ; fichier 0 ou 1."""
    rng = random.Random(graine)
    n = int(duree / PAS) + 1
    positions = []  # type: List[Tuple[float, int, str]]
    pistes = []  # type: List[List[Tuple[float, float, float]]]
    for i in range(entites):
        angle, r0 = rng.uniform(0, 2 * math.pi), rng.uniform(60, 260)
        x, y = r0 * math.sin(angle), r0 * math.cos(angle)
        cap, virage, vitesse = rng.uniform(0, 2 * math.pi), 0.0, rng.uniform(0.12, 0.28)
        z = rng.uniform(1.5, 10.5)
        z_cible = z
        debut = int(rng.uniform(0, 0.15) * n) if rng.random() < 0.4 else 0  # arrive en cours de route
        fin = int(rng.uniform(0.8, 1.0) * n) if rng.random() < 0.3 else n  # disparaît avant la fin
        trou = (int(n * rng.uniform(0.3, 0.6)), int(40 / PAS)) if rng.random() < 0.3 else None  # silence de 40 s
        fichier = i % 2
        piste = []  # type: List[Tuple[float, float, float]]
        for j in range(n):
            piste.append((x, y, z))
            virage += rng.gauss(0, 0.0015) - virage * 0.01
            virage = max(-0.03, min(0.03, virage))
            if math.hypot(x, y) > 265:  # revient vers l'intérieur de la zone
                vers_centre = math.atan2(-x, -y)
                ecart = math.atan2(math.sin(vers_centre - cap), math.cos(vers_centre - cap))
                virage = math.copysign(0.025, ecart)
            cap += virage * PAS
            x += math.sin(cap) * vitesse * PAS
            y += math.cos(cap) * vitesse * PAS
            if rng.random() < 0.002:
                z_cible = rng.uniform(1.5, 11.5)
            z += (z_cible - z) * 0.004 + rng.gauss(0, 0.002)
            if j < debut or j >= fin or (trou is not None and trou[0] <= j < trou[0] + trou[1]):
                continue
            t = j * PAS
            positions.append((t, fichier, ligne_position(format_, t, fichier, i + 1, x, y, z)))
        pistes.append(piste)
    cones = []  # type: List[Tuple[float, str]]
    rng_reponses = random.Random(graine + 2)  # à part : les trajectoires et les cônes restent ceux d'avant
    numero = 0
    t = 2.0
    while t < duree - 1:
        tirage = rng.random()
        if tirage < 0.6:  # suivi : pointé sur une entité
            px, py, pz = pistes[rng.randrange(entites)][min(n - 1, int(t / PAS))]
            az, el, demi = azimut(px, py), math.degrees(math.atan2(pz, math.hypot(px, py))), rng.uniform(3, 9)
            type_, az1, az2 = "suivi", (az - demi) % 360, (az + demi) % 360
            el1, el2 = max(0.0, el - rng.uniform(1, 3)), el + rng.uniform(2, 6)
        elif tirage < 0.85:
            type_, az1 = "recherche", rng.uniform(0, 360)
            az2, el1, el2 = (az1 + rng.uniform(20, 70)) % 360, 0.0, rng.uniform(8, 30)
        else:
            type_, az1 = "balayage", rng.uniform(0, 360)
            az2, el1, el2 = (az1 + rng.uniform(70, 140)) % 360, 0.0, rng.uniform(3, 7)
        ident = None  # type: Optional[int]
        if format_ == "enu" and not (type_ == "suivi" and numero % 4 == 0):
            ident = PREMIER_ID + numero
            rep = reponse(rng_reponses, type_)
            if rep is not None:
                cones.append((t + rep[0], ligne_reponse(t + rep[0], ident, rep[1])))
        cones.append((t, ligne_cone(format_, t, type_, az1, az2, el1, el2, ident)))
        numero += 1
        t += rng.uniform(2.5, 8.5)
    if format_ == "enu" and duree > 60:  # réponses orphelines : id d'aucun cône
        for t_orpheline, ident in ((duree * 0.07, 987), (duree * 0.63, 99999)):
            cones.append((t_orpheline, ligne_reponse(t_orpheline, ident, 4)))
    return positions, cones, len(positions)


def ecrire(dossier: str, duree: float, entites: int, graine: int, format_: str = "exemple") -> List[str]:
    positions, cones, _ = generer(duree, entites, graine, format_)
    rng = random.Random(graine + 1)
    os.makedirs(dossier, exist_ok=True)
    chemins = []
    for numero in (0, 1):
        lignes = [(t, l) for t, f, l in positions if f == numero]
        if numero == 0:
            lignes += cones  # les cônes sont écrits par radar-1
        lignes.sort(key=lambda e: e[0])
        for k in range(1, len(lignes) - 1, 997):  # quelques lignes écrites en retard (désordre rattrapé par le tri)
            if rng.random() < 0.5:
                lignes[k], lignes[k + 1] = lignes[k + 1], lignes[k]
        chemin = os.path.join(dossier, "radar-%d.log" % (numero + 1))
        with open(chemin, "w", encoding="utf-8", newline="\n") as f:
            for _, ligne in lignes:
                f.write(ligne + "\n")
        chemins.append(chemin)
    return chemins


def main(argv: Optional[List[str]] = None) -> int:
    parseur = argparse.ArgumentParser(description="Génère un scénario fictif de trajectoires et de cônes.")
    parseur.add_argument(
        "--dossier",
        default=os.path.join(RACINE, "out", "scenario"),
        help="dossier de sortie (défaut : out/scenario, ignoré par git)",
    )
    parseur.add_argument("--duree", default="10min", help="durée du scénario : 600, 90s, 10min, 8h (défaut 10min)")
    parseur.add_argument("--entites", type=int, default=6, help="nombre d'entités (défaut 6)")
    parseur.add_argument("--graine", type=int, default=20261028, help="graine de l'aléatoire (défaut fixe)")
    parseur.add_argument(
        "--format",
        choices=FORMATS,
        default="exemple",
        help="exemple : format inventé (km) ; enu : format réel des lignes (mètres, entités A.B.C)",
    )
    args = parseur.parse_args(argv)
    duree = lire_duree(args.duree)
    if duree < 10 or args.entites < 1:
        parseur.error("durée d'au moins 10 s et au moins une entité")
    for chemin in ecrire(args.dossier, duree, args.entites, args.graine, args.format):
        print("%s  (%d Ko)" % (chemin, os.path.getsize(chemin) // 1024))
    print("profil : %s" % PROFILS[args.format])
    return 0


if __name__ == "__main__":
    sys.exit(main())

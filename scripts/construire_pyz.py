#!/usr/bin/env python3
"""Construit la livraison en un seul fichier : `dist/sentinelle-X.Y.Z.pyz` (archive exécutable, stdlib `zipfile`).

Usage :
    python3 scripts/construire_pyz.py                 # construit dist/ (pyz, SHA256SUMS, MODULES-STDLIB.txt)
    python3 scripts/construire_pyz.py --verifier      # recalcule les empreintes de dist/ et les compare
    python3 scripts/construire_pyz.py --essai-vm      # construit dist/, puis dist/essai-vm/ (docs/essai-vm.md)

L'archive est **reproductible** : entrées triées, dates fixées, droits fixés ; deux constructions du même code
donnent le même fichier, donc la même empreinte (contrôle en réseau fermé). Elle ne contient que le paquet
`analyseur_logs` et un `__main__.py` ; aucun module tiers. `MODULES-STDLIB.txt` liste les modules de la
bibliothèque standard importés par le code, pour l'audit des bibliothèques autorisées.

Lancement sur la machine cible (Python 3.12 ou plus) :  python3 sentinelle-X.Y.Z.pyz COMMANDE ...
"""
import argparse
import ast
import hashlib
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

RACINE = Path(__file__).resolve().parent.parent
PAQUET = "analyseur_logs"
DATE_FIXE = (2020, 1, 1, 0, 0, 0)
DROITS = 0o644 << 16
POINT_D_ENTREE = '''import sys

from analyseur_logs.cli import main

if __name__ == "__main__":  # garde indispensable : un processus fils (spawn) réexécute ce fichier
    sys.exit(main())
'''
SHEBANG = b"#!/usr/bin/env python3\n"
DOSSIER_STATIQUE = "statique"
EXTENSIONS_STATIQUES = (".html", ".css", ".js")


def version(racine: Path = RACINE) -> str:
    """Numéro de version lu dans `__init__.py` (sans importer le paquet)."""
    for ligne in (racine / "src" / PAQUET / "__init__.py").read_text(encoding="utf-8").splitlines():
        if ligne.startswith("__version__"):
            return ligne.split("=", 1)[1].split("#")[0].strip().strip("\"'")
    raise SystemExit("__version__ introuvable dans src/%s/__init__.py" % PAQUET)


def sources(racine: Path = RACINE) -> List[Tuple[str, bytes]]:
    """(nom dans l'archive, contenu) de chaque fichier du paquet, triés, plus `__main__.py`.

    Le paquet donne ses `*.py` et les fichiers de l'interface (`statique/*.html|css|js`, lus par `pkgutil.get_data`)."""
    fichiers = [("__main__.py", POINT_D_ENTREE.encode("utf-8"))]
    base = racine / "src"
    for chemin in sorted((base / PAQUET).rglob("*")):
        if "__pycache__" in chemin.parts or not chemin.is_file():
            continue
        relatif = chemin.relative_to(base / PAQUET)
        if chemin.suffix == ".py" or (relatif.parts[0] == DOSSIER_STATIQUE and chemin.suffix in EXTENSIONS_STATIQUES):
            fichiers.append((chemin.relative_to(base).as_posix(), chemin.read_bytes()))
    return fichiers


def construire_archive(destination: Path, racine: Path = RACINE) -> bytes:
    """Écrit le `.pyz` et rend son contenu (shebang + zip reproductible)."""
    chemin_zip = destination.with_suffix(".zip.tmp")
    with zipfile.ZipFile(str(chemin_zip), "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in sources(racine):
            info = zipfile.ZipInfo(nom, DATE_FIXE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = DROITS
            z.writestr(info, contenu)
    contenu_zip = chemin_zip.read_bytes()
    chemin_zip.unlink()
    octets = SHEBANG + contenu_zip
    destination.write_bytes(octets)
    destination.chmod(0o755)
    return octets


def modules_stdlib(racine: Path = RACINE) -> List[str]:
    """Modules importés par le paquet qui ne sont pas le paquet lui-même (stdlib, d'après la règle du projet)."""
    noms = set()  # type: Set[str]
    for nom, contenu in sources(racine):
        if nom == "__main__.py" or not nom.endswith(".py"):
            continue
        for noeud in ast.walk(ast.parse(contenu.decode("utf-8"), filename=nom)):
            if isinstance(noeud, ast.Import):
                noms.update(a.name.split(".")[0] for a in noeud.names)
            elif isinstance(noeud, ast.ImportFrom) and noeud.level == 0 and noeud.module:
                noms.add(noeud.module.split(".")[0])
    noms.discard(PAQUET)
    return sorted(noms)


def empreinte(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


def ecrire_livraison(dossier: Path, racine: Path = RACINE) -> List[Path]:
    dossier.mkdir(parents=True, exist_ok=True)
    pyz = dossier / ("sentinelle-%s.pyz" % version(racine))
    octets = construire_archive(pyz, racine)
    modules = dossier / "MODULES-STDLIB.txt"
    modules.write_text("Modules de la bibliothèque standard importés par sentinelle %s :\n%s\n"
                       % (version(racine), "\n".join(modules_stdlib(racine))), encoding="utf-8")
    sommes = dossier / "SHA256SUMS"
    sommes.write_text("".join("%s  %s\n" % (empreinte(f.read_bytes()), f.name) for f in (pyz, modules)),
                      encoding="utf-8")
    return [pyz, modules, sommes]


# Dossier à copier tel quel sur la VM pour la fiche docs/essai-vm.md : (source dans le dépôt, nom dans le dossier).
FICHIERS_ESSAI_VM = (
    ("profiles/trajectoires-exemple.json", "profils/trajectoires-exemple.json"),
    ("profiles/trajectoires-enu.json", "profils/trajectoires-enu.json"),   # format réel des lignes (2026-12-22)
    ("profiles/controle-exemple.json", "profils/essai.json"),   # copie : l'onglet Règles peut la modifier sans risque
    ("tests/fixtures/rafale.log", "logs/rafale.log"),
    ("tests/fixtures/sequence.log", "logs/sequence.log"),
    ("scripts/generer_scenario.py", "generer_scenario.py"),
    ("docs/essai-vm.md", "essai-vm.md"),
    ("docs/guide-interface.md", "guide-interface.md"),   # mode d'emploi de la page, avec ses captures :
    ("docs/captures/recherche.png", "captures/recherche.png"),
    ("docs/captures/export.png", "captures/export.png"),
    ("docs/captures/anomalies.png", "captures/anomalies.png"),
    ("docs/captures/pre-analyse.png", "captures/pre-analyse.png"),
    ("docs/captures/regles.png", "captures/regles.png"),
    ("docs/captures/trajectoires.png", "captures/trajectoires.png"),
    ("docs/captures/accueil.png", "captures/accueil.png"),
)


def preparer_essai_vm(dossier: Path, pyz: Path, racine: Path = RACINE) -> List[Path]:
    """`dossier` (recréé) : le `.pyz`, les fichiers de `FICHIERS_ESSAI_VM` et un `SHA256SUMS` de l'ensemble."""
    if dossier.exists():
        shutil.rmtree(str(dossier))
    dossier.mkdir(parents=True)
    copies = [dossier / pyz.name]
    shutil.copyfile(str(pyz), str(copies[0]))
    for source, nom in FICHIERS_ESSAI_VM:
        cible = dossier / nom
        cible.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(racine / source), str(cible))
        copies.append(cible)
    sommes = dossier / "SHA256SUMS"
    sommes.write_text("".join("%s  %s\n" % (empreinte(f.read_bytes()), f.relative_to(dossier).as_posix())
                              for f in copies), encoding="utf-8")
    return copies + [sommes]


def verifier(dossier: Path) -> List[str]:
    """Problèmes trouvés en comparant `SHA256SUMS` aux fichiers (format de `sha256sum -c`) ; liste vide si tout va bien."""
    fichier = dossier / "SHA256SUMS"
    if not fichier.is_file():
        return ["%s introuvable" % fichier]
    problemes = []
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        if not ligne.strip():
            continue
        somme, _, nom = ligne.partition("  ")
        cible = dossier / nom
        if not cible.is_file():
            problemes.append("%s : fichier manquant" % nom)
        elif empreinte(cible.read_bytes()) != somme:
            problemes.append("%s : empreinte différente" % nom)
    return problemes


def main(argv: Optional[Sequence[str]] = None) -> int:
    parseur = argparse.ArgumentParser(description="Construit ou vérifie la livraison .pyz.")
    parseur.add_argument("--verifier", action="store_true", help="compare dist/SHA256SUMS aux fichiers de dist/")
    parseur.add_argument("--dossier", default=str(RACINE / "dist"), help="dossier de sortie (défaut : dist/)")
    parseur.add_argument("--essai-vm", action="store_true",
                         help="prépare aussi DOSSIER/essai-vm/ à copier sur la VM (docs/essai-vm.md)")
    args = parseur.parse_args(argv)
    dossier = Path(args.dossier)
    if args.verifier:
        problemes = verifier(dossier)
        for p in problemes:
            print(p)
        print("livraison conforme" if not problemes else "livraison NON conforme")
        return 1 if problemes else 0
    livres = ecrire_livraison(dossier)
    if args.essai_vm:
        livres += preparer_essai_vm(dossier / "essai-vm", livres[0])
    for f in livres:
        print("%s  (%d octets)" % (f, os.path.getsize(str(f))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

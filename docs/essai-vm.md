# Fiche d'essai sur la VM

But : savoir si l'outil et son interface fonctionnent sur la VM du travail comme sur le PC de développement
(Chrome sous WSLg, 33-34 images/s en plein écran sur la vue 3D, rendu Canvas 2D). Cinq étapes, chacune de
quelques secondes, à faire dans l'ordre depuis le terminal MobaXterm de la VM. Notez chaque résultat dans la
case et renvoyez la fiche remplie.

## À copier sur la VM

| Fichier | Rôle |
|---|---|
| `dist/analyseur-logs-<version>.pyz` et `dist/SHA256SUMS` | l'outil, en un seul fichier (`python3 scripts/construire_pyz.py` sur le PC) |
| `profiles/trajectoires-exemple.json` | profil du scénario fictif |
| `scripts/generer_scenario.py` | crée le scénario fictif sur la VM (ou copier `out/scenario/*.log`) |

Vérifier la copie : `sha256sum -c SHA256SUMS` (ligne « OK » attendue pour le `.pyz`).

## 1. Python

```sh
python3 --version
```
Attendu : 3.9 ou plus récent. Résultat : `________`

## 2. L'outil

```sh
python3 analyseur-logs-*.pyz --version
python3 analyseur-logs-*.pyz check trajectoires-exemple.json
```
Attendu : un numéro de version, puis « profil valide ». Si oui, recherches, anomalies et rapports fonctionneront.
Résultat : `________`

## 3. Chromium

```sh
which google-chrome chromium chromium-browser
```
Résultat (chemin affiché) : `________`

Si le chemin contient `/snap/` : Chromium en snap ne voit pas le `/tmp` du système, où l'interface dépose sa page
d'ouverture. À l'étape 5, lancer alors l'interface avec `--no-browser` et coller l'adresse affichée dans Chromium.

## 4. Affichage

```sh
echo "$DISPLAY"
```
Attendu : non vide (par exemple `localhost:10.0`). Vide : activer le X11 de MobaXterm (bouton « X server » vert)
et rouvrir la session. Résultat : `________`

## 5. Interface et fluidité

```sh
python3 generer_scenario.py --dossier scenario --duree 8h --entites 10   # ≈ 100 Mo dans ./scenario/
python3 analyseur-logs-*.pyz interface                 # ou : ... interface --no-browser
```
Dans la page : onglet **Trajectoires**, profil `trajectoires-exemple.json`, fichiers : le dossier `scenario/`, « Lire ».
Puis « Plein écran » et « Lecture ». Recopier l'encadré en haut à droite de la vue (une capture suffit) :

| Ligne | Valeur | Ce qu'elle dit |
|---|---|---|
| `rendu` | | « WebGL » : la carte graphique dessine ; « Canvas 2D » : le processeur |
| `images/s` | | fluidité réelle (33-34 sur le PC en Canvas 2D) |
| `dessin` / `textes` / `panneau` | | travail du programme par image (0,7 ms en tout sur le PC) |
| `image` | | temps entre deux images (30 ms sur le PC) |
| `toile` | | taille dessinée en pixels |

Lecture des chiffres : si `dessin` + `textes` + `panneau` restent petits mais `images/s` est bas, c'est l'affichage
(peinture des pixels, transport X11 par MobaXterm) qui freine, pas le programme. Refaire alors la mesure fenêtre
réduite à la moitié de l'écran.

Durée de la lecture des 8 h de scénario (de « Lire » à la vue affichée) : `________`

## Remarques

`________`

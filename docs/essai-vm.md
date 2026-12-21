# Fiche d'essai sur la VM

But : savoir si l'outil et son interface fonctionnent sur la VM du travail comme sur le PC de développement
(Chrome sous WSLg, 33-34 images/s en plein écran sur la vue 3D, rendu Canvas 2D). Six étapes, à faire dans
l'ordre depuis le terminal MobaXterm de la VM. Notez chaque résultat dans la case et renvoyez la fiche remplie.

## À copier sur la VM

Un seul dossier : `dist/essai-vm/`, préparé sur le PC par `python3 scripts/construire_pyz.py --essai-vm`. Le copier
tel quel dans le dossier personnel de la VM (`~/essai-vm`), puis `cd ~/essai-vm`. Il contient :

| Fichier | Rôle |
|---|---|
| `analyseur-logs-<version>.pyz`, `SHA256SUMS` | l'outil, en un seul fichier, et son empreinte |
| `profils/trajectoires-exemple.json` | profil du scénario fictif (étape 5) |
| `profils/trajectoires-enu.json` | profil des vraies lignes de position et de cône (étape 5, variante) |
| `profils/essai.json`, `logs/rafale.log`, `logs/sequence.log` | profil fictif (copie de `controle-exemple.json` : les règles de l'exemple et cinq contrôles de pré-analyse) et ses logs (étape 6) |
| `generer_scenario.py` | crée le scénario fictif de l'étape 5 |
| `essai-vm.md` | cette fiche |

Vérifier la copie : `sha256sum -c SHA256SUMS` (lignes « OK » attendues).

## 1. Python

```sh
python3 --version
```
Attendu : 3.12 ou plus récent (3.12.7 sur la VM). Résultat : `________`

## 2. L'outil

```sh
python3 analyseur-logs-*.pyz --version
python3 analyseur-logs-*.pyz check profils/trajectoires-exemple.json
```
Attendu : un numéro de version, puis « profil valide ». Si oui, recherches, anomalies et rapports fonctionneront.
Résultat : `________`

## 3. Chromium

```sh
which google-chrome chromium chromium-browser
```
Résultat (chemin affiché) : `________`

Si le chemin contient `/snap/` (ou si `chromium-browser` est un petit script qui lance `/snap/bin/chromium`) :
Chromium en snap ne voit ni `/tmp` ni les dossiers cachés du dossier personnel ; l'interface le détecte et met
son profil et sa page d'ouverture dans `~/snap/chromium/common/analyseur-logs`. Si la fenêtre affiche quand même
« fichier introuvable », lancer l'interface avec `--no-browser` et coller l'adresse affichée dans Chromium.

## 4. Affichage

```sh
echo "$DISPLAY"
```
Attendu : non vide (par exemple `localhost:10.0`). Vide : activer le X11 de MobaXterm (bouton « X server » vert)
et rouvrir la session. Résultat : `________`

Fluidité : se connecter à la VM avec **compression**, `ssh -X -C` (et la compression cochée dans MobaXterm). Sans
`-C`, à travers deux sauts X11, la vue 3D tombait à 2 images/s ; avec, 30 images/s (essai du 2026-12-22).
Lancer l'interface avec `--no-browser` et coller l'adresse `/ouvrir?jeton=…` dans Chromium : l'ouverture
automatique s'arrête sur « clé absente ou invalide » avec le Chromium de la VM (à corriger).

## 5. Interface et fluidité

```sh
python3 generer_scenario.py --dossier scenario --duree 8h --entites 10   # ≈ 100 Mo dans ./scenario/
export ANALYSEUR_LOGS_PROFILS="$PWD/profils"           # profils retrouvés par leur nom (essai, trajectoires-exemple)
python3 analyseur-logs-*.pyz interface                 # ou : ... interface --no-browser
```
Dans la page (mode d'emploi : `docs/guide-interface.md`) : onglet **Trajectoires**, profil `trajectoires-exemple`, fichiers : le dossier `scenario/`, « Lire ».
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

Variante dans le format réel des lignes (« Entity EntitiId{…} is now at ENU position … », « Pixel (…) » et la forme proposée « Cone played {type=Beam1, …, id=…} », suivie de « Beam result {id=…, result=…} ») :
`python3 generer_scenario.py --format enu --dossier scenario-enu`, puis profil `trajectoires-enu`, fichiers le dossier
`scenario-enu/`. Les entités s'appellent « SITE-1.radar.3 » ? `________` ; si de vrais logs sont disponibles sur la VM,
les essayer aussi avec ce profil : nombre d'entités et de cônes, « positions incomplètes » : `________` ; onglets de cônes « Pixel », « Beam1 », « Beam2 » ? `________` Réponses (profil `trajectoires-enu`) : combien de réponses, d'orphelines et d'incomplètes au bilan ? `________` ; les libellés « Résultat 1 » à « Résultat 7 » sont-ils à remplacer par les vrais (quelles valeurs apparaissent) ? `________`

## 6. Autres onglets, sur le profil d'essai

L'interface de l'étape 5 reste ouverte. Le profil `essai` est une copie : on peut le modifier sans risque (le profil
de production n'est pas touché). En haut de la page, « Modifier » : profil **essai** (le nom, pas un chemin : seul
un profil choisi par son nom s'enregistre), fichiers : le dossier `logs/`.

1. **Recherche** : cocher la règle `extraire-requete`, « Rechercher ». Nombre de résultats (attendu : 13) : `________`
2. **Anomalies** : « Chercher les anomalies ». Première ligne du bilan (attendu : « 9 détection(s) … ») : `________`
   Un clic sur une détection, puis sur une de ses entrées : l'entrée complète s'affiche ? `________`
3. **Pré-analyse** : « Vérifier les fichiers ». Ligne « Verdict » (attendu : « 3 KO, 2 OK sur 5 contrôle(s) ») :
   `________`. Le détail de `aucune-erreur` s'ouvre ; « Rapport HTML… » : choisir un dossier, « Exporter ici » ; le chemin écrit s'affiche et la page est lisible ? `________`
4. **Règles** : ouvrir `extraire-requete`, « Tester sur les fichiers » (attendu : 13 entrées). Retirer la condition
   « commence par RESP » (bouton ×), « Appliquer », tester de nouveau (attendu : 8) : `________`
   Puis « Enregistrer dans le fichier ». Dans le terminal, `ls profils` montre une copie
   `essai.json.AAAA-MM-JJ-HHMM.bak` ? `________`

Rien d'anormal à l'écran (mise en page, boutons qui ne répondent pas, message d'erreur) ? `________`

## Remarques

`________`

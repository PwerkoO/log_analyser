# Guide de l'interface

L'interface fait dans Chrome ce que font les commandes `search`, `anomalies`, `pre-analyse` et `trajectoires`, et
permet de modifier les règles d'un profil. Elle tourne **sur la machine qui lit les logs** (la VM) : un petit
serveur n'écoute que sur cette machine (`127.0.0.1`), protégé par une clé, sans aucune connexion sortante. Les
profils et la grammaire des règles sont décrits dans le [guide utilisateur](guide-utilisateur.md) (§3).

| Onglet | Commande équivalente | Pour quoi faire |
|---|---|---|
| [Accueil](#3-le-formulaire-commun) | — | les fichiers choisis (taille, date, total), les derniers résultats de chaque onglet, des raccourcis |
| [Recherche](#4-recherche) | `search` | lister les entrées qui correspondent à un critère |
| [Anomalies](#5-anomalies) | `anomalies` | rafales (fenêtres) et séquences (A puis B, A sans B) |
| [Pré-analyse](#6-pré-analyse) | `pre-analyse` | un verdict OK / KO par contrôle du profil |
| [Trajectoires](#7-trajectoires) | `trajectoires` | positions et cônes dans une vue 3D |
| [Règles](#8-règles) | — | voir, modifier, tester et enregistrer les règles du profil |

## Sommaire

1. [Démarrer](#1-démarrer)
2. [Le haut de la page](#2-le-haut-de-la-page)
3. [Le formulaire commun](#3-le-formulaire-commun)
4. [Recherche](#4-recherche)
5. [Anomalies](#5-anomalies)
6. [Pré-analyse](#6-pré-analyse)
7. [Trajectoires](#7-trajectoires)
8. [Règles](#8-règles)
9. [Exports](#9-exports)
10. [Problèmes fréquents](#10-problèmes-fréquents)
11. [Essayer sans vrai log](#11-essayer-sans-vrai-log)

---

## 1. Démarrer

**Une fois pour toutes**, dans `~/.bashrc` de la VM :

```
export SENTINELLE_PROFILS=/chemin/vers/les/profils
```

Les profils de ce dossier se choisissent par leur nom et **se modifient** dans l'onglet Règles. Sans cette variable,
tout profil s'ouvre en lecture seule (voir [§8](#8-règles)). L'outil est écrit pour **Python 3.12**
(`python3 --version` doit répondre 3.12.x).

**Lancer** :

```
./sentinelle interface
```

Le serveur démarre et ouvre Chrome dans sa propre fenêtre. Le terminal reste occupé tant que l'interface tourne. Au
démarrage, le terminal (et un bandeau en haut de la page) signale ce qui gênera : un Python autre que 3.12, ou
`SENTINELLE_PROFILS` absente, introuvable ou sans profil. Ces avertissements n'empêchent pas de travailler.

- **Sans affichage** ou sans Chrome trouvé, l'adresse à ouvrir est écrite dans le terminal ; `--no-browser` la
  demande d'office, `--browser /chemin/de/chrome` désigne Chrome. Cette adresse (`/ouvrir?jeton=…`) contient une
  clé **à usage unique** : elle n'ouvre l'interface qu'une fois.
- **Port** : toujours le même (47615) pour que Chrome retrouve les champs remplis, l'onglet choisi et la largeur
  des panneaux ; `--port N` pour un autre. S'il est pris, un port libre est choisi et ces réglages repartent de zéro.
- **Ressources** : `--processes N`, `--memory 1G` et `--tmp-dir /disque/local` valent pour toutes les analyses
  lancées depuis la page, comme pour les commandes en ligne. Sur la VM, si `/tmp` est en mémoire (tmpfs), lancez
  l'interface avec `--tmp-dir` sur un disque local ; un dossier absent est refusé dès le lancement.
- **Arrêter** : bouton **Quitter** de la page, ou Ctrl+C dans le terminal.
- **Après une mise à jour de l'outil**, relancer l'interface : elle sert la page de la version avec laquelle elle a
  démarré. Une page plus récente que le serveur affiche « le serveur ne connaît pas cette action… relancez-la ».

**Affichage à distance (X11).** Chaque image de la page traverse le réseau jusqu'à l'écran. Sur la VM du travail
(Windows → MobaXterm → machine Linux → `ssh -X` → VM), la vue 3D tombait à 2 images/s ; avec la compression,
`ssh -X -C`, elle tient 30 images/s (mesuré le 2026-12-22) : ajouter `-C`, et cocher la compression dans la session
MobaXterm.

## 2. Le haut de la page

À gauche, le menu des écrans (icône et libellé) : Accueil, Recherche, Anomalies, Pré-analyse, Trajectoires, Règles ;
en bas du menu, la version de l'outil et de Python, et **Quitter**. En haut, le titre de l'écran et l'état de la
connexion. Un encadré à bordure rouge, en tête de l'écran,
reprend les avertissements du démarrage (§1). Une seule analyse tourne à la fois : tant qu'elle tourne, les boutons de lancement
des autres onglets sont grisés ; **Annuler** l'arrête.

## 3. Le formulaire commun

L'**Accueil** est le premier écran : le formulaire déplié, l'inventaire des fichiers choisis et, dans le cadre
« Derniers résultats », une ligne par onglet (la première phrase du bilan du dernier travail, avec l'heure et le
profil ; un clic ouvre l'onglet). Ces résultats sont gardés dans le navigateur : ils disparaissent avec lui, pas avec
le serveur. Des raccourcis mènent à chaque onglet.

![Accueil : deux fichiers choisis, un introuvable, et les derniers résultats des onglets](captures/accueil.png)

Le formulaire sert à tous les onglets :

- **Profil** : un nom (les profils de `SENTINELLE_PROFILS` sont proposés à la saisie) ou un chemin. Le profil
  est vérifié aussitôt : « ✓ profil valide » ou l'erreur, avec son chemin dans le JSON.
- **Fichiers** : un chemin, un dossier ou un motif par ligne (`/partage/logs/app-*.log`). **Parcourir…** ouvre un
  explorateur des dossiers de la machine, où l'on coche des fichiers ou ajoute un dossier entier.
  Sur l'Accueil, la liste se déplie au fil de la saisie : chaque fichier avec sa taille et sa date, un total, et une
  ligne par problème (introuvable, motif sans fichier, dossier vide ou illisible) ; **Vérifier les fichiers** relance
  le compte, arrêté à 100 000 fichiers. La case **sous-dossiers** descend dans les dossiers.
- **Du / au** : la période, dans l'heure du log (vide = tout).

Le formulaire est **déplié sur l'Accueil**. Dans les autres onglets, il est replié en une ligne (profil · fichiers ·
période) : **Modifier** ramène à l'Accueil, **Lire** relance la lecture de l'onglet affiché. Une erreur s'affiche
sous le champ concerné, déplie le formulaire sur place et disparaît dès qu'on le modifie.

## 4. Recherche

![Onglet Recherche : 4 résultats ERROR, l'entrée complète de la première ouverte](captures/recherche.png)

- **Expression régulière** (« sans casse » possible), cherchée dans **toute l'entrée**, lignes de suite comprises.
- **Règles** : les règles d'entrée du profil, en OU (aucune cochée : toutes les entrées). Les fenêtres et séquences
  n'y figurent pas : une ligne les nomme et renvoie à l'onglet Anomalies.
- **Colonnes** : « + colonne » ajoute un champ, × le retire. Sans choix, les colonnes sont celles des règles
  cochées (les champs qu'elles extraient, puis la ligne du log), sinon la clé `search.fields` du profil, sinon la
  première ligne de l'entrée ; le libellé « défaut : … » dit lesquelles.
- **Limite** ; la **condition JSON** (`search --match`) est repliée sous **Avancé**.

**Rechercher** liste les résultats triés par date, 200 par page ; **Aller à** saute à une date ; un clic sur une
ligne relit l'entrée complète dans le log (pile d'appels comprise). **Compter** donne seulement le nombre.
**Exporter en CSV…** : voir [§9](#9-exports).

## 5. Anomalies

![Onglet Anomalies : 9 détections, filtrables par règle](captures/anomalies.png)

Les rafales (fenêtres) et les séquences du profil, comme `anomalies`. Seules les règles cochées sont lues (le choix
est gardé par profil dans le navigateur).

- **masquer les incomplets** retire les délais encore ouverts à la fin des fichiers.
- **toutes les entrées des rafales** garde jusqu'à 100 entrées par rafale au lieu de la première et de la dernière
  (`anomalies --details`, en ligne de commande, les garde toutes).
- **Chercher les anomalies** lance l'analyse, **Compter** donne le nombre par règle.

Le bilan est celui de la ligne de commande ; les boutons par règle filtrent la liste (avec les incomplets, et « état
plein » quand une règle a dû abandonner des groupes faute de place). Les détections sont rangées par date de fin,
200 par page ; **Fin à partir de** saute à une date ; un clic sur une ligne montre ses entrées, un clic sur une
entrée la relit en entier dans le log. **Exporter en CSV…** donne les colonnes de `anomalies --format csv`, pour la
règle affichée ou toutes.

## 6. Pré-analyse

![Onglet Pré-analyse : verdict 3 KO, 2 OK, détail du premier contrôle en défaut](captures/pre-analyse.png)

Les contrôles « interdit » et « attendu » de la section `preanalyse` du profil, comme `pre-analyse`. Seuls les
contrôles cochés sont vérifiés (le choix est gardé par profil) ; **Avancé › Exemples par contrôle** remplace
`max_details` du profil (nombre de cas montrés au plus par contrôle).

**Vérifier les fichiers** donne la ligne « Verdict : … » puis une ligne par contrôle, les **KO** et **INCERTAIN**
d'abord : le verdict (écrit en toutes lettres), ce que vérifie le contrôle (sa `description`, ou son nom), puis
pourquoi, en une phrase (« 25 entrées trouvées, aucune n'est permise », « 40 entrées trouvées, au moins 1 attendue,
mais 5 silences de plus de 5s (le plus long : 59min) »). Le premier contrôle en défaut se déplie d'office ; un clic
sur une autre ligne déplie ou replie la sienne. Ses cas (entrées, détections ou silences) forment une seule liste :
un clic sur un cas relit l'entrée dans le log, juste en dessous. Une lecture annulée ne donne aucun verdict.
**Rapport HTML…** et **Exporter en CSV…** écrivent les fichiers de
`pre-analyse --format html` et `--format csv` ([§9](#9-exports)).

## 7. Trajectoires

![Onglet Trajectoires : trois entités et leurs traînées dans la vue 3D](captures/trajectoires.png)

**Lire les trajectoires** (profil avec une section `trajectories`), puis la vue occupe la fenêtre :

- **Lecture** fait défiler le temps du log (×0,1 à ×3600) ; le curseur choisit un instant ; la **traînée** montre
  les dernières minutes de chaque entité.
- **Souris, comme une carte** : glisser déplace, clic droit (ou Maj + glisser) tourne, la molette zoome vers le
  point visé, double-clic recadre. **2D (dessus)** donne la vue de dessus. Un clic sur un point donne sa date, ses
  coordonnées et son `fichier:ligne`.
- **Cônes joués** : les cônes actifs à l'instant, des onglets par type (un clic masque ou réaffiche un type), la
  liste des cônes joués (un clic y amène la lecture), **Précédent** / **Suivant**, **−10 ms** / **+10 ms**.
- **Réponses des cônes** (si le profil les décrit) : l'étiquette du cône donne la réponse (« En attente… » pendant
  la fenêtre, puis la valeur ou « Rien trouvé ») ; une réponse tardive est marquée ⚠. Des onglets par réponse se
  combinent avec les types ; le **bilan des réponses** (type × réponse) filtre par un clic sur une case ;
  « Colorer les cônes par réponse » prend la couleur de la réponse.
- **Plein écran** (en bas à droite) ; Échap pour revenir. Le panneau de gauche se redimensionne par sa poignée et se
  replie par `‹‹`.
- En haut à droite, **images/s** et le rendu utilisé : WebGL, ou **Canvas 2D** quand la carte graphique n'est pas
  disponible (cas de la VM et de WSL), plus lent sur de gros volumes.

## 8. Règles

![Onglet Règles : une fenêtre ajoutée, appliquée, prête à être enregistrée](captures/regles.png)

Les règles du profil du formulaire commun, chacune en carte résumée en français. Un clic sur une règle l'ouvre dans l'éditeur ;
**Règle d'entrée**, **Fenêtre (rafale)** et **Séquence (A puis B)** en ajoutent une ; **↑** / **↓** changent
l'ordre (les règles s'appliquent dans cet ordre) ; **Supprimer** la retire. **Rien n'est écrit avant « Enregistrer
dans le fichier ».**

- **Cartes** : une règle d'entrée se résume en « retient » ; une fenêtre en « seuil » et « compte » ; une séquence
  en « A », « puis B » (ou « sans B ») et « délai ». Les champs extraits sont des pastilles « nom · type » : le
  survol donne la source et la regex, un clic ouvre l'éditeur sur ce champ.
- **Règle d'entrée** : un formulaire. Conditions en arbre (**TOUTES** / **AU MOINS UNE** / **PAS** ; champ ·
  opérateur · valeur ; les opérateurs dépendent du type du champ ; « 500 » pour un entier, « 2s » ou « 500ms » pour
  une durée, une valeur par ligne pour « vaut l'une de ») et champs extraits (nom, champ lu, regex avec
  `(?P<v>…)`, type).
- **Fenêtre ou séquence** : en JSON, vérifié avant d'être appliqué. Tout le profil : **JSON brut**.
- **Appliquer** vérifie aussitôt le profil ; une erreur s'affiche sous la règle, avec son chemin dans le JSON.
- **Tester sur les fichiers** compte les entrées retenues par la règle, sur les fichiers et la période du formulaire
  commun, sans rien enregistrer (compte exact, 20 exemples, colonnes = champs extraits par la règle puis la ligne
  du log). Ce test remplace le dernier résultat de l'onglet Recherche.
- **Enregistrer dans le fichier** réécrit le profil ; une règle modifiée garde sa mise en forme, le fichier ne
  change qu'aux lignes touchées. Une copie `profil.json.AAAA-MM-JJ-HHMM.bak` des octets d'origine est créée à côté
  et n'est jamais supprimée par l'outil. Si le fichier a changé sur disque depuis son ouverture, l'enregistrement
  est refusé ; **Recharger** relit le fichier (les modifications non enregistrées sont perdues).
- Une fenêtre ou une séquence ajoutée ici ne s'exécute pas dans Recherche mais dans **Anomalies**.

**Modifiable ou en lecture seule.** Un profil s'écrit s'il est dans un dossier de `SENTINELLE_PROFILS`, qu'on
l'ait choisi par son nom ou par son chemin, et si c'est un fichier ordinaire (pas un lien) directement dans ce
dossier. Sinon il s'ouvre en lecture seule : le bouton « Enregistrer » est grisé et la barre du bas dit pourquoi et
quoi faire (le dossier à donner à la variable, ou la variable à définir). Renommer une règle citée par une
pré-analyse est refusé par la validation. Pour essayer sans risque : copier le profil sous un autre nom dans le
dossier des profils.

## 9. Exports

![Panneau d'export : dossier choisi dans l'explorateur, nom automatique](captures/export.png)

**Exporter en CSV…** (Recherche, Anomalies, Pré-analyse) et **Rapport HTML…** (Pré-analyse) ouvrent un panneau :

- **Dossier** : l'explorateur des dossiers de la machine (un clic sur un dossier y entre, ↑ remonte) ou un chemin
  tapé puis **Aller**. Les fichiers déjà présents sont listés en gris. Le dernier dossier choisi est retenu.
- **Nom du fichier** : facultatif ; sans nom, il est daté (`recherche-2026-12-21-2327.csv`,
  `anomalies-<règle>-….csv`, `pre-analyse-….html`). L'extension est ajoutée si elle manque ; un nom avec un
  dossier (`../x`) est refusé.
- **Exporter ici** écrit le fichier **sur la machine qui fait tourner l'interface** (la VM ; un partage Windows
  monté en écriture convient) et affiche son chemin et sa taille sous les boutons.

Un fichier existant n'est **jamais remplacé** : « -2 », « -3 »… sont ajoutés au nom. Si l'écriture échoue (disque
plein, droits), le fichier commencé est effacé et le message le dit.

## 10. Problèmes fréquents

| Ce qu'on voit | Pourquoi | Que faire |
|---|---|---|
| « refusé : clé absente ou invalide » | l'adresse à clé a déjà servi, ou Chromium n'a pas gardé le cookie | relancer avec `--no-browser` et coller l'adresse affichée, une seule fois |
| « le serveur ne connaît pas cette action… relancez-la » | l'outil a été mis à jour pendant que l'interface tournait | Quitter (ou Ctrl+C) puis relancer |
| bouton « Enregistrer dans le fichier » grisé | profil en lecture seule (raison dans la barre du bas), ou erreurs à corriger | voir [§8](#8-règles) ; souvent : définir `SENTINELLE_PROFILS` et relancer |
| bandeau « Python 3.x : l'outil est écrit… pour Python 3.12 » | la fenêtre utilise un autre Python | `python3 --version` ; lancer avec Python 3.12 |
| bandeau « SENTINELLE_PROFILS n'est pas définie » | variable absente dans ce terminal | `export SENTINELLE_PROFILS=…` (dans `~/.bashrc`) puis relancer |
| une fenêtre ou séquence n'apparaît pas dans Recherche | Recherche ne prend que les règles d'entrée | onglet Anomalies |
| des colonnes pleines de « ? » | champs d'une autre règle que celle choisie | choisir les colonnes, ou laisser le défaut (champs des règles cochées) |
| « port 47615 déjà pris » | une autre interface tourne (autre utilisateur, autre terminal) | rien : un port libre est pris ; ou `--port N` |
| « Chrome introuvable » | ni `google-chrome` ni `chromium` dans le PATH | `--browser /chemin/de/chrome`, ou `--no-browser` |
| boutons de lancement grisés | une analyse tourne déjà (une seule à la fois) | attendre, ou **Annuler** |
| vue 3D saccadée | affichage X11 sans compression, ou Canvas 2D sur un gros volume | `ssh -X -C` ; réduire la période ou la traînée |
| « dossier temporaire en mémoire (tmpfs) » | le tri déborde dans `/tmp`, qui est en RAM | relancer avec `--tmp-dir` sur un disque local |
| « introuvable » ou « aucun fichier ne correspond à ce motif » sur l'Accueil | chemin ou motif faux ; un dossier ne donne que ses `*.log` (et ses sous-dossiers si la case est cochée) | corriger la ligne ; les autres lignes restent comptées |

## 11. Essayer sans vrai log

- **Accueil** : fichiers `tests/fixtures/sequence.log` et `tests/fixtures/rafale.log` ; le compte et les tailles
  s'affichent sans lancer d'analyse.
- **Recherche, Anomalies, Pré-analyse** : profil `controle-exemple` (dans `profiles/`), fichiers
  `tests/fixtures/sequence.log` et `tests/fixtures/rafale.log` ; la pré-analyse donne « 3 KO, 2 OK sur 5
  contrôle(s) ».
- **Trajectoires** : `python3 scripts/generer_scenario.py --format enu`, puis profil `trajectoires-enu`, fichiers
  `out/scenario/*.log`, **Lire les trajectoires**, **Lecture**.
- **Pour les développeurs** : `python3 scripts/essai_navigateur.py` joue tous les onglets dans un Chrome sans
  fenêtre, sur des copies (profils, logs fictifs), et rend constats et captures dans `out/essai-navigateur/` (code 0
  si tout est OK). `--captures-doc docs/captures` met à jour les images de ce guide.

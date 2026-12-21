# Analyseur de logs

**Statut :** en cours de réalisation : cœur, `check`, `search` et tri de plusieurs fichiers livrés
**Date :** 2026-10-28

## L'idée
Un logiciel en ligne de commande, en Python 3.12 pur (bibliothèque standard uniquement, aucune dépendance), qui analyse des fichiers `.log` d'un logiciel dont chaque entrée commence par un format précis. Il filtre, calcule des statistiques, repère des anomalies et produit un rapport.

## Pourquoi
Lire à la main des logs de plusieurs Go est impossible. Un outil sans installation, utilisable sur n'importe quelle machine avec Python 3.12.

## Décisions prises
- **Langage** : Python 3.12 (3.12.7 sur la VM ; 3.9 visé jusqu'au 2026-12-22), stdlib seulement (`argparse`, `re`, `json`, `csv`, `gzip`/`bz2` si utile, `collections`, `html`).
- **Interface** : ligne de commande, avec sous-commandes.
- **Principe** : tout est configurable depuis le JSON, mais le logiciel n'exécute que des comportements prédéfinis. Le JSON décrit des **règles** (matchers dynamiques) ; le code fournit un jeu fixe d'**actions**. Pas de code dans le JSON.
- **Format** : entièrement configurable depuis un **fichier de profil JSON** (un profil par logiciel, réutilisable), sans rien coder en dur. Clé principale : `start_line`, une expression régulière avec groupes nommés qui marque le début d'une entrée. Exemple :
  ```json
  {
    "name": "mon-logiciel",
    "start_line": "^(?P<date>\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}) \\[(?P<level>\\w+)\\] (?P<message>.*)$",
    "date_format": "%Y-%m-%d %H:%M:%S",
    "levels": ["DEBUG", "INFO", "WARN", "ERROR"]
  }
  ```
  Toute ligne qui ne correspond pas à `start_line` est une suite de l'entrée précédente. Pas de vrai log fourni : les règles de parsing sont le cœur du projet, rien n'est supposé sur le logiciel d'origine.
- **Entrées multi-lignes** : une ligne qui ne commence pas par le format de début est rattachée à l'entrée précédente (traces d'erreur, piles d'appels).
- **Volume** : gros fichiers (Go) : lecture en flux, ligne par ligne, mémoire bornée (générateurs, compteurs, pas de chargement complet).
- **Usage et volume réels** : jusqu'à 22 fichiers de ~500 Mo (≈ 11 Go). Aujourd'hui l'analyse se fait à la main dans Notepad (recherche par regex). Deux usages visés :
  - **manuel** : `search` par regex avec un affichage condensé (date, fichier:ligne, champs extraits) pour suivre l'évolution d'une donnée ;
  - **automatique** : détection des `Exception` et des `ERROR`, et règles de séquences (ex. un `ping` envoyé doit recevoir un `pong`).
- **Plusieurs fichiers, ordre non fiable** : une analyse porte sur un ensemble de fichiers qui peuvent se chevaucher ou ne pas être rangés dans l'ordre (le fichier suivant peut être plus ancien). Aucun fichier n'est ignoré et une entrée écrite en retard est prise en compte. On trie donc les entrées retenues par horodatage avant les fenêtres et séquences : tri externe (suites déjà triées, écrites sur disque au besoin, fusion `heapq.merge`), mémoire bornée. Le désordre reste compté comme diagnostic.
- **Exception dans une pile** : le mot `Exception` est souvent dans les lignes de suite, pas dans la première : le matcher porte sur `_raw`. `max_entry_lines` tronque les très longues piles.
- **Interface graphique (objectif final)** : tout ce qui se fait en ligne de commande doit aussi se faire par une interface graphique. Contrainte d'architecture dès maintenant : la CLI et l'interface ne font qu'appeler les mêmes modules ; une analyse est un travail pouvant tourner en arrière-plan, avec progression et annulation (11 Go se comptent en minutes). Technologie (décidée le 2026-12-20, remplace `tkinter`, jugé trop pauvre visuellement) : **application web locale**. `analyseur-logs interface` démarre un serveur stdlib (`http.server`) qui écoute **uniquement sur `127.0.0.1`**, protégé par une clé aléatoire, et ouvre Chrome **sur la VM** (affiché par MobaXterm, X11 : vérifié par l'utilisateur). HTML, CSS et JS écrits à la main, sans bibliothèque ni ressource externe. L'utilisateur n'a pas le droit d'exécuter de logiciel sur son poste Windows : tout tourne sur la VM. Cible : VM Linux accessibles par MobaXterm, fichiers sur un partage Windows.
- **Trajectoires (2026-12-20)** : des entités dont les entrées donnent des coordonnées x, y, z ; suivre chacune dans une vue 3D (WebGL écrit à la main) avec bascule 2D vue de dessus (X, Y, sans Z), origine (0, 0, 0) au centre, lecture dans le temps (vitesse ×1 à ×3600 en temps du log), grille adaptative au zoom, flèches vers les objets hors champ, clic sur un point = date et `fichier:ligne`. Volume annoncé : une dizaine d'entités, une position toutes les 250 ms (≈ 115 000 points par entité pour 8 h), étendue de l'ordre de centaines de km. Entité et coordonnées viennent du profil (section `trajectories`), rien en dur. Prototype visuel validé, hors dépôt (`prototype-3d/trajectoires-3d.html`). Conception de l'architecte : trajectoire = recherche réduite par entité (cases de temps, points réels gardés), détail complet sur disque pour le zoom.
- **Fonctions** : recherche / filtre, statistiques, détection d'anomalies, rapport.
- **Matchers** : assemblés par combinaisons logiques (`all`, `any`, `not`).
- **Action de la v1** : extraire des champs (transformer l'entrée en champs typés). Comptages, marquage, alertes et regroupements viendront ensuite, construits sur ces champs.
- **Contexte** : les règles peuvent porter sur plusieurs entrées, par fenêtres de temps (ex : N erreurs en 1 minute) et par séquences (A suivi de B, ou A sans B).
- **Entrée non reconnue** : réglage dans le JSON (`strict`, `liste` ou `ignore`).
- **Rapports** : texte dans le terminal, CSV, HTML (page autonome).

- **Déploiement** : réseau fermé, Python 3.12.7 sur la cible, contrôle strict des bibliothèques. Stdlib seule, modules système-dépendants (`gzip`, `bz2`, `lzma`) en import différé, aucune connexion sortante (seule exception : le serveur local de l'interface, `127.0.0.1` uniquement), HTML autonome sans ressource externe. Livraison envisagée en `.pyz` (voir BACKLOG).
- **Rendu terminal** : couleurs ANSI sans bibliothèque, désactivées hors terminal ou avec `NO_COLOR` ; la couleur n'est jamais la seule information. Détails du rendu (HTML interactif ou non, plafond d'entrées) encore à trancher.

## Premières pistes
- Modules : `config` (lecture et validation du JSON, erreurs claires), `matchers` (arbre `all` / `any` / `not` et ses feuilles), `actions` (registre des comportements prédéfinis), `parser` (flux d'entrées, multi-lignes), `windows` et `sequences` (règles multi-entrées), `report` (texte, CSV, HTML).
- Les feuilles des matchers ne sont pas encore choisies. Proposition : regex sur la ligne ou sur un champ, « contient » / « commence par », comparaison d'un champ (`==`, `>`, `dans une liste`).
- Esquisse d'une règle (à affiner) :
  ```json
  {
    "rules": [
      {
        "name": "erreur-lente",
        "match": {"all": [{"field": "level", "equals": "ERROR"}, {"not": {"regex": "timeout"}}]},
        "action": "extract",
        "fields": {"duration": {"regex": "(?P<v>\\d+)ms", "type": "int"}}
      }
    ],
    "unmatched": "liste"
  }
  ```
- Validation stricte du JSON au chargement : une règle inconnue ou une regex invalide est refusée avec le chemin de l'erreur.
- Mémoire bornée pour les fenêtres et séquences (état par règle, purge au fil du temps).
- Tests avec `unittest` (stdlib).

## Questions ouvertes
- Feuilles des matchers : la proposition ci-dessus convient-elle ?
- Types de champs à extraire : texte, entier, flottant, date (formats), durée ?
- Les séquences et fenêtres s'expriment comment dans le JSON (clés, unités de temps) ?
- Fichiers compressés (`.gz`) ou rotation de logs à gérer ?
- Fuseaux horaires dans les dates ?
- Suivi en direct (`tail -f`) : hors périmètre pour l'instant.
- Cônes (2026-12-20) : la vue 3D montre aussi des cônes partant du centre du repère (0, 0, 0). Tranché par l'utilisateur : les angles viennent des **lignes de log** (champs extraits par le profil ; forme indicative : « joue le cone azimuth :{} elevation : {} ») ; **portée 300 km** ; pendant la lecture du scénario, un cône reste affiché **1 seconde** (temps du log) après sa ligne ; **azimut compté depuis le nord**, angles en **degrés**. Une ligne donne des **bornes** : azimut de début et de fin, élévation de début et de fin (le cône remplit ce secteur). Azimut **horaire** (0 nord, 90 est) ; repère X est, **Y nord**, Z haut ; élévation **0 à l'horizontale**, 90 à la verticale. Forme exacte de la ligne encore attendue (la forme indicative ne montre qu'un azimut et une élévation).
- Trajectoires : forme réelle des lignes de position (champs, une ou plusieurs entités par ligne), repère (cartésien m / km ou latitude-longitude), sens de Z, écriture des nombres (exposant, virgule), disparitions et retours d'une entité. Réponse de l'utilisateur attendue.
- Interface (tranché le 2026-12-20) : commande `interface` ; Trajectoires livrée juste après le squelette du serveur ; en 3D, déplacement « comme une carte » (glisser = déplacer, clic droit = tourner, molette = zoom, jamais sous le sol). Reste ouvert : export HTML autonome en 3D (plus tard, recommandé).

## Décidé en autonome (nuit du 2026-12-21), à valider
- Mise en page « application » : onglets dans l'en-tête ; le formulaire commun se replie en une ligne (profil · fichiers · période, « Modifier », « Lire ») dès qu'une lecture est lancée avec succès, et se rouvre sur une erreur ; l'onglet Trajectoires occupe toute la hauteur de la fenêtre (page sans défilement), l'onglet Recherche garde une page qui défile.
- Plein écran : bouton « Plein écran » sur la vue 3D ; plein écran du navigateur si permis, sinon la vue couvre la fenêtre (Échap ou le même bouton pour revenir).
- Traînée par défaut : 10 dernières minutes (au lieu de 60 s, presque invisible à l'échelle de 300 km).
- Sans WebGL (Chrome sous WSL) : traits de 2 px et au plus 4 000 points dessinés par trait (le dernier toujours) pour rester fluide.
- Bouton lecture / pause : icônes dessinées en CSS (le symbole ⏸ manquait dans la police) ; l'explorateur de fichiers se referme après « Ajouter ».

## Décidé en autonome (nuit du 2026-12-22, branche `auto/nuit-2026-12-22`), à valider
- Onglet Règles : profils modifiables **par leur nom seulement** (`ANALYSEUR_LOGS_PROFILS`) ; un chemin saisi dans la page s'ouvre en lecture seule, le serveur n'écrit jamais un chemin reçu.
- Sauvegardes : une copie `.bak` datée par enregistrement réussi, jamais supprimée par l'outil (seule la copie d'un enregistrement qui échoue est retirée).
- Test d'une règle : sur les fichiers et la période du formulaire commun, sans rien enregistrer ; 20 exemples au plus, compte exact.
- Fenêtres et séquences éditées en JSON vérifié ; les règles d'entrée ont un formulaire (conditions typées en arbre, champs extraits).
- Renommer une règle citée ailleurs : refusé par la validation (« renommer partout » plus tard).
- Une règle modifiée est réécrite comme les profils d'exemple (une condition, un champ extrait par ligne) ; les autres gardent leur texte exact.
- Anomalies : règles choisies avant la lecture **et** filtre instantané par règle dans la page (un cahier par règle sur disque) ; 100 entrées au plus par rafale dans l'interface ; détections rangées par date de fin (pages et saut à une date), incomplets triés par fin.
- Chromium en snap : profil et page d'ouverture dans `~/snap/<nom>/common/analyseur-logs`.

## Ligne de cône proposée (2026-12-22)

Pour distinguer les faisceaux, la ligne à écrire côté Java est
`Cone played {type=Beam1, elStart=0.5, elStop=12, azStart=350, azStop=20.75}` : un repère fixe (« Cone played {»), puis
des paires `clé=valeur` comme la ligne de position. Le type est une valeur nommée (pas un mot à une place donnée) ;
l'ordre des clés est libre ; une clé ajoutée plus tard (`siteId=…`, portée) ne casse pas la lecture. Angles en degrés,
point décimal, exposant Java admis. La forme actuelle `Pixel (elStart …)` reste lue pendant la transition.

Réponse proposée (2026-12-21, non confirmée) : chaque cône porte aussi un identifiant (`Cone played {type=Beam1, …, id=1041}`), et sa réponse arrive sur une ligne `Beam result {id=1041, result=3}`, en général moins de 100 ms après le cône (parfois plus tard, ou pas du tout : rien trouvé). Le profil `trajectoires-enu.json` la lit par `cones.id` et `cones.results` (grammaire §13). Valeurs 1 à 7 : libellés et couleurs à confirmer avec le code Java.

## Prochaine étape
Grammaire fixée (`docs/grammaire.md`), fixtures (`tests/fixtures/`, `profiles/exemple.json`), cœur, sous-commandes `check` et `search`. Étapes suivantes : `stats`, `anomalies`, `report`, puis l'interface graphique (voir `BACKLOG.md`).

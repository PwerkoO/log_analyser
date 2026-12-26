# Guide utilisateur

Ce guide explique comment analyser des fichiers de log avec `sentinelle` : chercher des entrées, compter,
repérer des anomalies et valider automatiquement un ensemble de contrôles. Il suppose seulement que vous savez
ouvrir un terminal.

Pour la liste complète des clés d'un profil, voir [`grammaire.md`](grammaire.md). Pour l'installation et les
codes de sortie en un coup d'œil, voir le [`README.md`](../README.md).

## Sommaire

1. [Le principe en deux minutes](#1-le-principe-en-deux-minutes)
2. [Premier essai](#2-premier-essai)
3. [Écrire son profil](#3-écrire-son-profil)
4. [Les commandes](#4-les-commandes)
5. [Choisir fichiers et période](#5-choisir-fichiers-et-période)
6. [Gros volumes](#6-gros-volumes)
7. [Automatiser et garder une trace](#7-automatiser-et-garder-une-trace)
8. [En cas de problème](#8-en-cas-de-problème)
9. [Aide-mémoire](#9-aide-mémoire)
10. [L'interface (Chrome)](#10-linterface-chrome)

---

## 1. Le principe en deux minutes

L'outil ne connaît **aucun format de log**. Ce qui décrit votre logiciel est dans un **profil** : un fichier
`.json` qui dit

- comment reconnaître le **début d'une entrée** (en général une date en début de ligne) ;
- quels **champs** en extraire (date, niveau, message, durée, code...) ;
- quelles **règles** appliquer (« une erreur lente », « 5 erreurs en 1 minute », « une requête sans réponse »...) ;
- quels **contrôles** vérifier (« aucune exception », « pas de silence de plus de 10 minutes »...).

Une ligne qui ne commence pas comme une entrée est la **suite de l'entrée précédente** : une pile d'appels
Java appartient donc à l'entrée qui l'a produite.

Ensuite, vous choisissez une **commande** :

| Je veux... | Commande |
|---|---|
| vérifier que mon profil est correct | `check` |
| exécuter une ou toutes les règles du profil, sans choisir entre `search` et `anomalies` | `run` |
| retrouver des entrées (remplace la recherche dans un éditeur) | `search` |
| compter, résumer des durées, voir l'activité heure par heure | `stats` |
| repérer les rafales d'erreurs et les requêtes sans réponse | `anomalies` |
| un verdict OK / KO sur un ensemble de contrôles | `pre-analyse` |
| tout dans une page à partager | `report` |

Toutes s'écrivent de la même façon :

```
sentinelle COMMANDE PROFIL FICHIER [FICHIER ...] [options]
```

Les fichiers sont lus **en flux**, sans jamais tout charger en mémoire : quelques Go, ou plusieurs fichiers à la
fois, ne posent pas de problème. Plusieurs fichiers sont **fusionnés et triés par date**, même s'ils se
chevauchent ou arrivent dans le désordre.

> **Sur ce guide.** Les exemples utilisent `./sentinelle` depuis le dossier du projet. Avec la livraison
> (`.pyz`), remplacez par `python3 sentinelle-X.Y.Z.pyz`.

---

## 2. Premier essai

Le dossier `profiles/` contient deux profils d'exemple. `java-logback.json` correspond au motif Logback
`%d{YYYY-MM-dd HH:mm:ss:SSS, UTC} %-5level %msg%n`, c'est-à-dire des lignes comme :

```
2026-11-02 10:00:00:123 INFO  Demarrage du service
2026-11-02 10:00:02:500 ERROR Echec du traitement
java.lang.IllegalStateException: boom
	at com.exemple.Service.run(Service.java:42)
2026-11-02 10:30:00:000 INFO  fin
```

**1. Vérifier le profil.**

```
./sentinelle check profiles/java-logback.json
```

```
profiles/java-logback.json : profil valide (« java-logback », 4 règle(s))
  3 contrôle(s) de pré-analyse
  empreinte SHA-256 : 6cb6ea41...
```

**2. Chercher les erreurs** (la pile d'appels reste rattachée à son entrée) :

```
./sentinelle search profiles/java-logback.json app.log --rule erreur
```

```
2026-11-02 10:00:02.500  app.log:3  2026-11-02 10:00:02:500 ERROR Echec du traitement
1 résultat(s) dans 1 fichier(s) — 4 entrée(s) lue(s)
```

La première colonne est la date, la deuxième `fichier:ligne`, puis le texte. Le bilan (nombre de résultats,
lignes non reconnues...) est écrit à part, sur la **sortie d'erreur**.

**3. Obtenir un verdict.**

```
./sentinelle pre-analyse profiles/java-logback.json app.log
```

```
[KO]  aucune-erreur          1 entrée trouvée, aucune n'est permise   — Aucune entrée de niveau ERROR
[KO]  aucune-exception       1 entrée trouvée, aucune n'est permise   — Aucune exception, pile d'appels comprise
[OK]  pas-de-rafale-erreurs  aucune rafale trouvée   — Pas de 5 erreurs en 1 minute
```

---

## 3. Écrire son profil

Un profil est un fichier JSON. Le plus simple est de **partir d'un des deux exemples** de `profiles/` et de
l'adapter. Après chaque modification, lancez `check` : il liste **toutes** les erreurs avec leur chemin dans le
JSON (par exemple `rules[2].match.all[0].regex`).

### 3.1 Reconnaître les entrées

```json
{
  "version": 1,
  "name": "mon-logiciel",
  "start_line": "^(?P<date>\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}) \\[(?P<level>\\w+)\\] (?P<host>\\S+) (?P<message>.*)$",
  "fields": {"date": {"type": "date"}},
  "date_format": "%Y-%m-%d %H:%M:%S",
  "levels": ["DEBUG", "INFO", "WARN", "ERROR"],
  "unmatched": "liste",
  "rules": []
}
```

- `start_line` est une **expression régulière** qui marque le début d'une entrée. Chaque `(?P<nom>...)` crée
  un **champ** utilisable partout ailleurs. Dans du JSON, chaque `\` s'écrit `\\`.
- `fields` donne le **type** des champs : `str` (défaut), `int`, `float`, `date`, `duration`. Un champ `date`
  a besoin d'un format ; `date_format` fixe celui par défaut (directives de `strptime` : `%Y-%m-%d %H:%M:%S`,
  `%f` pour les fractions de seconde...).
- `levels` (facultatif) liste les niveaux admis ; un niveau inconnu est signalé.
- `unmatched` dit quoi faire d'une ligne qui ne correspond à rien **avant** la première entrée :
  `liste` (la garder pour le bilan, défaut), `ignore`, ou `strict` (arrêter avec le code 3).

Une valeur illisible (date impossible, nombre invalide) n'écarte jamais l'entrée : le champ est simplement
« sans valeur », et le bilan le compte.

### 3.2 Les règles d'entrée

Une règle d'entrée **sélectionne** des entrées. Elle sert de critère à `search --rule`, de source aux contrôles
et peut **extraire** de nouveaux champs.

```json
{"name": "erreur", "match": {"field": "level", "equals": "ERROR"}},
{"name": "erreur-lente",
 "match": {"all": [
   {"field": "level", "equals": "ERROR"},
   {"field": "duree", "gte": "500ms"},
   {"not": {"field": "message", "regex": "timeout", "ignore_case": true}}
 ]}},
{"name": "extraire-mesures",
 "match": {"field": "message", "regex": "duree="},
 "action": "extract",
 "fields": {
   "duree": {"source": "message", "regex": "duree=(?P<v>\\S+?)ms\\b", "type": "duration", "unit": "ms"},
   "code":  {"source": "message", "regex": "code=(?P<v>\\d+)", "type": "int"},
   "req_id": {"source": "message", "regex": "id=(?P<v>\\w+)", "type": "str"}
 }}
```

- **Conditions** (`match`) : `all` (ET), `any` (OU), `not`, et les feuilles `regex`, `contains`, `starts_with`,
  `ends_with`, `equals`, `in`, `exists`, `gt`, `gte`, `lt`, `lte`. Un seul opérateur par nœud ; `ignore_case`
  pour ignorer les majuscules.
- `"field": "_raw"` désigne **tout le texte de l'entrée**, lignes de suite comprises : c'est ce qu'il faut pour
  repérer une exception dans une pile d'appels. `_line` est la première ligne seulement.
- `"action": "extract"` crée un champ à partir d'une regex dont le groupe s'appelle toujours `v`. Le champ est
  visible par **les règles qui suivent** (l'ordre compte).
- Une règle ne voit que les champs extraits **avant** elle : placez `extract` au-dessus des règles qui s'en
  servent (ici `erreur-lente` utilise `duree`, la séquence du paragraphe suivant utilise `req_id`).
- Les durées s'écrivent avec leur unité : `500ms`, `30s`, `10min`, `2h`, `1d`.

### 3.3 Les rafales et les séquences

Ces règles regardent **plusieurs entrées** et s'appuient sur la date du log (jamais sur l'horloge de la machine).

```json
{"name": "rafale-erreurs", "kind": "window",
 "match": {"field": "level", "equals": "ERROR"},
 "count": 5, "within": "1min", "group_by": ["host"], "max_groups": 100},

{"name": "requete-sans-reponse", "kind": "sequence", "mode": "missing",
 "first": {"field": "message", "starts_with": "REQ "},
 "then":  {"field": "message", "starts_with": "RESP "},
 "correlate": ["req_id"], "within": "30s", "max_pending": 100}
```

- **Rafale** (`window`) : `count` entrées du même groupe (`group_by`) en moins de `within`.
- **Séquence** (`sequence`) : un événement `first` suivi de `then` pour la même clé (`correlate`) dans le délai
  `within`. `mode: "followed_by"` signale quand B suit A ; `mode: "missing"` signale quand B **n'est pas venu**.
- `max_groups` et `max_pending` bornent la mémoire : ce sont des garde-fous, pas des réglages de précision
  (voir « INCERTAIN » plus bas).

### 3.4 Les contrôles de la pré-analyse

La section `preanalyse` liste ce que `pre-analyse` doit vérifier. Chaque contrôle est **interdit** (`forbidden`,
ne doit pas arriver) ou **attendu** (`required`, doit arriver) et s'appuie sur une règle existante (`rule`) ou
sur une condition écrite sur place (`match`).

```json
"preanalyse": {
  "max_details": 10,
  "checks": [
    {"name": "aucune-exception", "kind": "forbidden",
     "match": {"field": "_raw", "regex": "\\b[\\w.$]+(?:Exception|Error)\\b"},
     "description": "Aucune exception, pile d'appels comprise"},
    {"name": "peu-d-erreurs-lentes", "kind": "forbidden", "rule": "erreur-lente", "max": 5},
    {"name": "requetes-repondues", "kind": "forbidden", "rule": "requete-sans-reponse"},
    {"name": "service-demarre", "kind": "required",
     "match": {"field": "message", "starts_with": "Demarrage"}},
    {"name": "activite-continue", "kind": "required",
     "match": {"field": "level", "equals": "INFO"}, "max_gap": "10min"}
  ]
}
```

| Option | Sens |
|---|---|
| `max` (forbidden, défaut 0) | nombre de cas toléré ; au-delà, KO |
| `min` (required, défaut 1) | nombre de cas minimum ; en dessous, KO |
| `max_gap` (required) | plus long silence toléré entre deux occurrences, bords de période compris |
| `description` | texte affiché à côté du verdict |

Ce qu'un contrôle **compte** dépend de sa source : les entrées retenues (règle d'entrée ou `match`), les
rafales (fenêtre), les manques (séquence `missing`) ou les suivis (séquence `followed_by`).

### 3.5 Le reste

D'autres clés (limites de mémoire d'une ligne ou d'une entrée, préréglages de `search` et de `stats`...) sont
décrites dans [`grammaire.md`](grammaire.md). Elles sont toutes facultatives.

---

## 4. Les commandes

Toutes les commandes acceptent les options de [la section 5](#5-choisir-fichiers-et-période) et de
[la section 6](#6-gros-volumes). `COMMANDE --help` donne la liste complète, avec des exemples.

### 4.1 `check` : valider un profil

```
./sentinelle check profil.json
```

Lit et valide le profil sans toucher à aucun log. Les erreurs sont toutes listées (50 au plus) avec leur
chemin et, pour un nom mal écrit, une suggestion : `(vouliez-vous dire « rafale-erreurs » ?)`. Il affiche
aussi l'**empreinte SHA-256** du profil, utile pour savoir quelle version a produit un rapport.

#### Retrouver un profil par son nom

Pour ne pas avoir à savoir où se trouve le fichier, déclarez une fois les dossiers de vos profils, par
exemple dans `~/.bashrc` (plusieurs dossiers : séparez-les par `:`) :

```
export SENTINELLE_PROFILS=/chemin/vers/profils
```

Toute commande accepte alors le **nom** du profil (le fichier sans `.json`), depuis n'importe quel dossier :
`sentinelle report java-logback app.log`. Un chemin (`profiles/exemple.json`, `./mon.json`) marche toujours.
À nom égal, le premier dossier de la variable l'emporte. `sentinelle profils` liste ce qui est trouvé, et
dit quel fichier en masque un autre.
L'ancien nom de la variable, `ANALYSEUR_LOGS_PROFILS`, est encore lu si `SENTINELLE_PROFILS` n'est pas
définie, avec un avertissement : renommez-la dans `~/.bashrc`.

### 4.2 `run` : exécuter des règles

```
./sentinelle run profil.json app-*.log
./sentinelle run profil.json app.log --rule ping-sans-pong --rule erreur --limit 20
./sentinelle run profil.json app.log --count
```

Exécute les règles du profil **sans qu'il faille connaître leur type** : une règle d'entrée liste les entrées
qu'elle retient (comme `search --rule`), une règle `window` ou `sequence` liste ses détections (comme
`anomalies`). Le résultat est groupé par règle, avec le total en pied de section. Sans `--rule`, toutes les règles
du profil sont exécutées, dans l'ordre du profil ; avec `--rule` (répétable), dans l'ordre donné. Les fichiers
sont lus une seule fois.

| Option | Effet |
|---|---|
| `--limit N` | N premiers résultats de **chaque** règle ; les totaux restent exacts |
| `--count` | seulement le nombre de résultats de chaque règle |
| `--fields A,B`, `--full` | règles d'entrée : champs affichés, ou entrée entière (pile d'appels) |
| `--details`, `--no-incomplete` | règles de fenêtre et de séquence, comme dans `anomalies` |
| `--format csv` | un seul CSV : colonnes `regle`, `type` (`entree`, `rafale`, `manque`, `suivi`...), dates, fichier et ligne, puis les champs |

À savoir : une entrée est « retenue » comme le moteur évalue la règle, alors que `search --rule` réévalue la
condition en fin de traitement ; les deux diffèrent seulement si le `match` d'une règle utilise un champ extrait
par une règle placée après elle. Avec plusieurs règles, le disque temporaire reçoit environ deux fois les
événements ; `--count` n'écrit rien pour les règles d'entrée, et une seule règle ne répartit rien.

### 4.3 `search` : chercher des entrées

```
./sentinelle search profil.json app-*.log --regex ERROR --from 2026-10-28 --to 2026-10-29
```

Le critère est facultatif ; `--regex`, `--rule` et `--match` se combinent en **ET**, plusieurs `--rule` en OU.
Sans critère, toutes les entrées sont affichées. Pour chercher dans un seul champ, passer par `--match` :
`--match '{"field": "level", "regex": "ERROR"}'`.

| Option | Effet |
|---|---|
| `--regex MOTIF` | expression régulière cherchée dans toute l'entrée (lignes de suite comprises) |
| `-i` | sans tenir compte des majuscules |
| `--rule NOM` | entrées retenues par une règle d'entrée du profil (répétable) |
| `--match JSON` | condition libre, même syntaxe que dans le profil : `'{"field":"code","gte":500}'` |
| `--fields A,B` | champs à afficher après `fichier:ligne` (défaut : la première ligne de l'entrée) |
| `--full` | l'entrée entière, pile d'appels comprise (le fichier est relu à la ligne trouvée) |
| `--limit N` | seulement les N plus anciennes : plus rapide, le reste n'est pas trié |
| `--count` | seulement le nombre de résultats |
| `--format csv` | pour un tableur : `... --format csv > resultats.csv` |

Quelques usages :

```
# La pile d'appels complète des 5 premières exceptions
./sentinelle search profil.json app-*.log --regex Exception --limit 5 --full

# Les erreurs lentes, avec seulement deux champs
./sentinelle search profil.json app-*.log --rule erreur-lente --fields host,duree

# Combien d'erreurs ?
./sentinelle search profil.json app-*.log --regex ERROR --count
```

À savoir :

- Ne rien trouver n'est **pas une erreur** : le code de sortie est 0.
- Une entrée dont la **date est illisible** ne peut pas être placée dans le temps : elle n'est pas affichée,
  mais le bilan en donne le nombre.
- Dans un terminal, si plus de 1000 résultats (100 avec `--full`) vont être affichés, l'outil demande avant :
  tout afficher, seulement les 100 premiers, ou annuler. `--yes` évite la question ; elle n'est jamais posée
  quand la sortie est redirigée.

### 4.4 `stats` : compter et résumer

```
./sentinelle stats profil.json app-*.log --count-by level,host --summary duree --by 15min
```

Une seule lecture, sans tri ni fichier temporaire.

| Option | Effet |
|---|---|
| `--count-by A,B` | combien de fois chaque valeur d'un champ texte ou entier (les plus fréquentes) |
| `--summary A,B` | min, max, moyenne et percentiles p50, p90, p95, p99 d'un champ numérique ou d'une durée |
| `--by PAS` | nombre d'entrées par tranche de temps : `15min`, `1h` (défaut), `1d` ; `none` pour s'en passer |
| `--top N` | valeurs affichées par champ (défaut 10) |
| `--format csv` | pour un tableur |

Les critères de `search` (`--regex`, `--rule`, `--match`, `--from`, `--to`) s'appliquent aussi. Les percentiles
sont exacts à 1 % près et marqués `≈` ; min, max et moyenne sont exacts. Un champ qui prend un très grand nombre
de valeurs (identifiants...) passe en comptage approché, signalé `≈ n (± e)` : les valeurs vraiment fréquentes
restent présentes.

### 4.5 `anomalies` : rafales et séquences

```
./sentinelle anomalies profil.json app-*.log
./sentinelle anomalies profil.json app-*.log --rule rafale-erreurs --details
```

Applique les règles `window` et `sequence` du profil et écrit chaque détection **dans l'ordre où elle est
constatée** :

- **rafale** : N entrées du même groupe en un temps donné ;
- **manque** : un A sans le B attendu dans le délai ;
- **suivi** : un A suivi d'un B dans le délai.

`--rule NOM` limite à certaines règles, `--details` liste toutes les lignes d'une rafale (sinon la première et la
dernière), `--count` donne seulement le nombre par règle, `--format csv` exporte.

Un **incomplet** est un A dont le délai est encore ouvert à la fin des fichiers : on ne peut pas savoir si B serait
venu. Il est affiché à part et ne compte pas comme une détection (avec `--to`, un délai qui dépasse la période
est lui aussi « incomplet », pas un manque).

### 4.6 `pre-analyse` : un verdict par contrôle

```
./sentinelle pre-analyse profil.json app-*.log
./sentinelle pre-analyse profil.json app-*.log --only aucune-exception --details 50
./sentinelle pre-analyse profil.json app-*.log --from 2026-10-28 --to 2026-10-29
```

Évalue en **une seule lecture** les contrôles de la section `preanalyse` du profil, puis écrit une ligne par
contrôle et, **seulement pour ceux qui ne sont pas OK**, le détail :

```
== Pré-analyse : java-logback ==
Période : 2026-11-02 10:00:00.123 → 2026-11-02 10:30:00.000 (2 fichier(s), 7 entrée(s))

[KO]  aucune-erreur          2 entrées trouvées, aucune n'est permise   — Aucune entrée de niveau ERROR
[KO]  aucune-exception       2 entrées trouvées, aucune n'est permise   — Aucune exception, pile d'appels comprise
[OK]  pas-de-rafale-erreurs  aucune rafale trouvée   — Pas de 5 erreurs en 1 minute

-- aucune-erreur : 2 cas, tous --
  2026-11-02 10:00:02.500  app.log:3  2026-11-02 10:00:02:500 ERROR Echec du traitement
  2026-11-02 10:00:02.500  app2.log:2  2026-11-02 10:00:02:500 ERROR Echec

-- aucune-exception : 2 cas, tous --
  2026-11-02 10:00:02.500  app.log:3  2026-11-02 10:00:02:500 ERROR Echec du traitement
  2026-11-02 10:00:02.500  app2.log:2  2026-11-02 10:00:02:500 ERROR Echec

Verdict : 2 KO, 1 OK sur 3 contrôle(s)
```

Chaque cas est la **première ligne** de l'entrée : c'est l'entrée `ERROR` qui contient l'exception, d'où les
mêmes lignes dans les deux contrôles.

Les trois verdicts :

| Verdict | Sens |
|---|---|
| `[OK]` | le contrôle est satisfait |
| `[KO]` | un « interdit » dépasse `max`, ou un « attendu » est en dessous de `min` ou a un silence trop long |
| `[INCERTAIN]` | une limite de mémoire (`max_groups`, `max_pending`) a fait perdre des cas et le verdict aurait pu changer ; augmentez cette limite dans la règle concernée et relancez |

Le détail d'un contrôle liste les **plus anciens** cas (10 par défaut, `--details N` ou `max_details`), puis
« … et N autre(s) ». Pour tout voir, utilisez `search` avec la même condition, ou l'export CSV.

À savoir :

- Pour `max_gap`, **les bords comptent** : le début de la période est `--from` (sinon la première date lue), la
  fin est `--to` (sinon la dernière date lue). Un écart exactement égal à `max_gap` est permis.
- Les entrées **sans date valide** sont comptées mais jamais listées, et exclues dès que `--from` ou `--to`
  est donné.
- Un fichier vide donne OK pour les « interdit » et KO pour les « attendu ».
- `--only NOM` (répétable) restreint à certains contrôles ; un nom inconnu est refusé avec la liste des noms.

**Exports** : `--format csv` (pour un tableur) ou `--format html` (une page autonome, sans script ni ressource
externe, à ouvrir dans un navigateur ou à envoyer), avec `-o FICHIER` pour écrire dans un fichier :

```
./sentinelle pre-analyse profil.json app-*.log --format html -o preanalyse.html
./sentinelle pre-analyse profil.json app-*.log --format csv -o preanalyse.csv
```

Les exports ajoutent la **provenance** : profil et son empreinte, commande complète, fichiers lus. Dans le CSV,
chaque contrôle a une ligne `controle` par clé : `type`, `verdict`, `cas`, `seuil`, `silences`, `incomplets`,
`sans_date`, `pertes` et `raison` (la phrase affichée à l'écran, par exemple « 2 entrées trouvées, aucune n'est
permise »).

### 4.7 `report` : tout dans un rapport

```
./sentinelle report profil.json /mnt/partage/logs --format html -o rapport.html
```

Un bilan de lecture, les statistiques (comme `stats`), le nombre d'entrées retenues par chaque règle d'entrée
du profil et les anomalies (comme `anomalies`, règles `window` et `sequence`) en une seule lecture,
en `texte`, `csv` ou `html`. Il porte lui aussi sa provenance. Les options de statistiques (`--count-by`,
`--summary`, `--by`...) et d'anomalies (`--rule`, `--details`...) s'y appliquent.

> Un rapport ou un export contient donc les **chemins** et les **arguments** de la commande, y compris une
> regex saisie : relisez-les avant de le partager.

### 4.8 `trajectoires` : positions et cônes

```
./sentinelle trajectoires profil.json radar-*.log
./sentinelle trajectoires profil.json radar-*.log --format json -o scene.json
```

Lit les **positions** d'entités (x, y, z) et les **cônes** joués depuis l'origine du repère, décrits par la
section `trajectories` du profil (grammaire : `docs/grammaire.md` §13), sur tous les fichiers triés par date.
Le résumé donne, par entité, la période, le nombre de positions, les points gardés pour l'affichage (au plus
`max_points` points réels : premier, dernier et extrêmes de chaque tranche de temps), les morceaux de
trajectoire (coupés par un silence plus long que `break_after`) et la portée ; puis les cônes par type.
Si le bilan annonce « coupure(s) ignorée(s) », `break_after` est sans doute plus court que l'intervalle entre deux
positions : l'allonger dans le profil, ou augmenter `max_points`.
`--format csv` donne une ligne par entité, `--format json` la scène complète (celle de la vue 3D). Une réponse (`cones.results`) est rattachée à son cône par l'identifiant dans la fenêtre `within` (100 ms par défaut) ; un cône sans réponse vaut « Rien trouvé ». Le résumé texte ne donne pas encore les réponses : leur bilan (réponses, tardives, orphelines, incomplètes) est dans `--format json` et dans la vue 3D.

La section ne contient aucun format de ligne : elle nomme une règle d'entrée pour les positions et une pour les
cônes, et les champs qu'elles extraient (identifiant, x, y, z ; type, azimut et élévation de début et de fin ; identifiant du cône, et pour les réponses leur règle, leur identifiant et leur valeur).
Repère : X vers l'est, Y vers le nord, Z vers le haut ; azimut en degrés depuis le nord, dans le sens horaire ;
élévation depuis l'horizontale. Exemple complet, au format de ligne inventé : `profiles/trajectoires-exemple.json`.

Pour essayer sans vrais logs : `python3 scripts/generer_scenario.py` écrit un scénario fictif de 10 minutes dans
`out/scenario/` (6 entités, une centaine de cônes de trois types) ; `--duree 8h --entites 10` donne un vrai volume.

---

## 5. Choisir fichiers et période

### Fichiers

- Plusieurs fichiers : `app1.log app2.log`, ou un joker `app-*.log`. Si votre shell ne développe pas le joker,
  l'outil le fait lui-même.
- Un **dossier** à la place des fichiers donne tous ses `*.log` (jamais les fichiers cachés) :
  `./sentinelle search profil.json logs/ --regex ERROR`.
- `--include MOTIF` change le motif dans un dossier (répétable) : `--include "*.log*"` pour des logs tournants
  (`app.log.1`...). `--recursive` descend aussi dans les sous-dossiers.
- L'ordre des fichiers n'a pas d'importance : les entrées sont triées par date sur l'ensemble.

### Période

`--from` (début, **inclus**) et `--to` (fin, **exclue**) acceptent `AAAA-MM-JJ` ou `AAAA-MM-JJ HH:MM[:SS]` :

```
--from 2026-10-28 --to 2026-10-29              # la journée du 28
--from "2026-10-28 08:00" --to "2026-10-28 12:00"
```

Les dates sont celles du log, **sans fuseau horaire**. Si le motif de votre logiciel écrit « UTC », saisissez
quand même la date telle qu'elle apparaît dans le fichier.

---

## 6. Gros volumes

| Option | Rôle |
|---|---|
| `--processes N` | processus de lecture en parallèle, **un par fichier** (0 = automatique, au plus 4 ; 1 = séquentiel). Un seul gros fichier reste lu par un seul processus |
| `--memory TAILLE` | mémoire du tri avant d'écrire sur disque : `256M`, `2G`... (défaut `512M`) |
| `--tmp-dir DOSSIER` | où écrire les fichiers temporaires du tri |

- **Dossier temporaire** : choisissez un **disque local avec de la place**, jamais un partage réseau (lent et
  fragile) ni un dossier en mémoire (`tmpfs`) ; un avertissement le signale. Un arrêt brutal (`kill -9`) peut
  laisser un dossier `analyseur-logs-*` : il est supprimé automatiquement au lancement suivant.
- **Arrêter proprement** : `Ctrl+C` annule l'analyse et nettoie les fichiers temporaires. Fermer le terminal ou
  un `kill` normal font de même.
- Ordre de grandeur mesuré (logs fictifs, mesuré sous Python 3.9 ; à refaire sous 3.12) : environ 10 Mo/s pour un fichier, jusqu'à 32 Mo/s avec
  4 fichiers lus en parallèle. Les règles qui lisent tout le texte d'une entrée (`_raw`) coûtent davantage.
- **Suivre l'avancement** : dans un terminal, la ligne de progression affiche le volume lu sur le total, le
  pourcentage, le débit moyen et, après quelques secondes, le temps restant estimé, par exemple
  `lecture : 1/4 fichier(s), 230,0 Mo/400,0 Mo (57 %), 32,1 Mo/s, reste ≈ 5 s`. Le pourcentage reste sous 100 %
  tant que tout n'est pas lu ; l'estimation est indicative. Hors terminal (sortie redirigée), rien n'est affiché.
- **Aller plus vite** : restreignez la période (`--from`/`--to`), n'appliquez que les règles utiles
  (`--rule`, `--only`), utilisez `--limit` pour `search`, et préférez `stats` (sans tri) quand vous n'avez
  besoin que de chiffres.
- Une ligne de plus de 65 536 caractères est coupée (le début est gardé) ; le bilan les compte. Les limites se
  règlent dans le profil.

---

## 7. Automatiser et garder une trace

### Codes de sortie

| Code | Sens |
|---|---|
| 0 | succès |
| 1 | `anomalies --fail-on-detection` : au moins une détection ; `pre-analyse --fail-on-ko` : au moins un contrôle KO (INCERTAIN ne compte pas) |
| 2 | profil ou option invalide, mauvais usage |
| 3 | arrêt en mode `strict` (ligne non reconnue) |
| 4 | log illisible (introuvable, droits) |
| 5 | écriture impossible (`-o`, disque ou dossier temporaire, processus de lecture, journal) |
| 70 | erreur interne : relancer avec `--debug` et signaler |
| 129, 143 | arrêt par `SIGHUP` ou `SIGTERM` (nettoyage fait) |
| 130 | `Ctrl+C` |

### Dans un script ou une tâche planifiée

```
# Échoue (code 1) si un contrôle est KO ; --quiet masque la progression et le bilan
./sentinelle pre-analyse profil.json /var/log/app/ --fail-on-ko --quiet \
    || echo "Contrôle KO : voir le rapport"

# Garder un rapport horodaté
./sentinelle pre-analyse profil.json /var/log/app/ --format html -o "preanalyse-$(date +%F).html"
```

Les résultats vont sur la **sortie standard** (redirigez avec `> fichier` ou `| less`) ; la progression et le
bilan vont sur la **sortie d'erreur**. `-o FICHIER` écrit le résultat d'un bloc : un fichier n'est jamais
laissé à moitié écrit, et un log d'entrée n'est jamais écrasé.

### Journal et reproductibilité

- `--log FICHIER` ajoute à ce fichier un journal de l'exécution : version, commande, durée et débit par fichier,
  débordements sur disque, avertissements, code de sortie.
- `--debug` donne le détail technique (à joindre à un signalement).
- Un rapport, un CSV ou une page de `pre-analyse` portent leur **provenance**. Avec la variable
  `SOURCE_DATE_EPOCH`, la date est fixée : deux exécutions identiques donnent des fichiers identiques.

---

## 8. En cas de problème

| Symptôme | Cause probable et remède |
|---|---|
| `check` refuse le profil | lisez le **chemin** du message : `rules[2].match.all[0].regex : regex invalide...`. Pour un nom mal écrit, suivez la suggestion |
| `échappement « \x » inconnu de Python 3.12`, ou une regex refusée alors qu'elle marche ailleurs | la cible est Python 3.12 : évitez `\z` (utilisez `\Z`) |
| Aucun résultat alors qu'il devrait y en avoir | vérifiez `start_line` avec `--count` sans critère : si le nombre d'entrées lues est très inférieur au nombre de lignes, le début d'entrée ne correspond pas |
| Beaucoup d'« éléments non reconnus » dans le bilan | des lignes ne correspondent à aucune entrée avant la première (`unmatched`) ou une date est illisible : comparez `date_format` à une vraie ligne |
| Une entrée n'est pas affichée par `search` | sa date est illisible : le bilan en donne le nombre |
| `N entrée(s) plus ancienne(s) que la précédente` | un fichier est dans le désordre (ou changement d'heure) ; l'outil trie quand même |
| `[INCERTAIN]` | augmentez `max_groups` (rafale) ou `max_pending` (séquence) dans la règle citée |
| `analyse interrompue ... fichiers temporaires nettoyés` | arrêt par signal ou `Ctrl+C` : relancez |
| Code 5 et message sur le dossier temporaire | donnez `--tmp-dir` sur un disque local avec plus de place |
| Très lent | regex à répétitions imbriquées comme `(\w+\s?)+` (un avertissement les signale), règles sur `_raw`, tout sur un seul fichier ; voir la section 6 |
| Les logs d'un partage Windows semblent manquer | vérifiez les droits et que le chemin existe : un log introuvable donne le code 4 |

## Limites actuelles

- Les dates n'ont **pas de fuseau horaire** : un changement d'heure peut faire paraître un fichier « dans le
  désordre », et le « UTC » d'un motif Logback n'est pas exploité.
- Les fichiers compressés (`.gz`, `.bz2`) et le suivi en direct (`tail -f`) ne sont pas encore pris en charge.
- Un seul très gros fichier est lu par un seul processus.
- Il n'y a pas encore de contrôle « au plus N par heure » dans la pré-analyse.
- L'interface (section 10) propose la recherche, les anomalies, la pré-analyse, les trajectoires et l'édition des
  règles ; les autres commandes (`run`, `stats`, `report`) ne sont encore qu'en ligne de commande.

---

## 9. Aide-mémoire

```
sentinelle check       PROFIL
sentinelle run         PROFIL FICHIERS [--rule N]... [--limit N] [--count] [--fields A,B] [--full] [--format csv]
sentinelle search      PROFIL FICHIERS [--regex M] [--rule N] [--match J] [--fields A,B] [--full] [--limit N] [--count]
sentinelle stats       PROFIL FICHIERS [--count-by A,B] [--summary A,B] [--by 15min] [--top N]
sentinelle anomalies   PROFIL FICHIERS [--rule N] [--details] [--count] [--fail-on-detection]
sentinelle pre-analyse PROFIL FICHIERS [--only N] [--details N] [--fail-on-ko] [--format csv|html] [-o F]
sentinelle report      PROFIL FICHIERS [--format texte|csv|html] [-o F]
sentinelle trajectoires PROFIL FICHIERS [--format texte|csv|json] [-o F]
sentinelle interface   [--port N] [--no-browser] [--browser CHROME] [--processes N --memory 1G --tmp-dir D]

Communes : --from D --to D · --include M --recursive · --processes N --memory 1G --tmp-dir D
           --quiet · --color / --no-color · --log F · --debug · -h
Dates    : AAAA-MM-JJ  ou  "AAAA-MM-JJ HH:MM[:SS]"   (début inclus, fin exclue, heure du log)
Durées   : 500ms  30s  10min  2h  1d
```

---

## 10. L'interface (Chrome)

```
./sentinelle interface
```

Démarre un petit serveur qui n'écoute **que sur cette machine** (127.0.0.1), protégé par une clé, sans aucune
connexion sortante, et ouvre Chrome dans sa propre fenêtre ; **Quitter** (ou Ctrl+C) l'arrête. Les onglets
**Recherche**, **Anomalies**, **Pré-analyse** et **Trajectoires** font ce que font `search`, `anomalies`,
`pre-analyse` et `trajectoires` ; l'onglet **Règles** modifie le profil (s'il est dans un dossier de
`SENTINELLE_PROFILS`, section 4.1). Les exports s'écrivent dans un dossier choisi depuis la page.

Tout le détail (démarrage sur la VM et affichage X11, chaque onglet avec une capture, exports, problèmes fréquents) :
**[guide de l'interface](guide-interface.md)**.

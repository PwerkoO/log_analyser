# Grammaire du profil JSON (version 1)

Référence de ce que le JSON a le droit de contenir. Le code n'en suppose rien d'autre : toute clé, règle ou action inconnue est refusée au chargement avec son chemin (`rules[2].match.all[0].regex`). Le JSON ne contient **aucun code** : il assemble des matchers et appelle des actions prédéfinies.

## 1. Racine du profil

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `version` | entier | oui | — | Version de la grammaire (`1`). |
| `name` | texte non vide | oui | — | Nom du profil. |
| `start_line` | regex à groupes nommés | oui | — | Testée en début de ligne (`re.match`) : marque le début d'une entrée. |
| `encoding` | texte | non | `"utf-8"` | Encodage du fichier de log (ex. `"cp1252"`). Octets invalides remplacés (`errors="replace"`). Avec `utf-8`, un BOM en tête du log est retiré ; le profil JSON est lu en `utf-8-sig`. |
| `fields` | objet `nom -> définition de type` | non | groupes en texte | Type des groupes de `start_line` (§3) ; chaque clé doit être un groupe nommé de `start_line`. |
| `timestamp_field` | nom de champ | non | `"date"` s'il existe | Horodatage des fenêtres et séquences. Doit être de type `date`. |
| `date_format` | format `strptime` | non | — | Format par défaut des champs `date` sans `format`. Pas de `%z` en v1. |
| `level_field` | nom de champ | non | `"level"` s'il existe | Champ qui porte le niveau. |
| `levels` | liste de textes, non vide, sans doublon | non | — | Niveaux admis (comparaison sensible à la casse : `error` n'est pas `ERROR`). |
| `unmatched` | `"strict"` \| `"liste"` \| `"ignore"` | non | `"liste"` | Traitement des éléments non reconnus (§6). |
| `unmatched_limit` | entier ≥ 1 | non | `1000` | Éléments gardés en mode `liste`. |
| `max_entry_lines` | entier ≥ 1 | non | `1000` | Plafond de lignes d'une entrée multi-lignes ; au-delà, troncature (attribut `tronquee` de l'entrée) : les lignes suivantes sont lues mais non gardées. Borne la mémoire. |
| `max_line_length` | entier ≥ 1 | non | `65536` | Longueur maximale d'une ligne, **en caractères** (pas en octets). Au-delà, le début est gardé et la fin est lue puis jetée, sans changer la numérotation des lignes ; l'entrée est marquée `tronquee`, et le bilan compte les lignes coupées. Borne la mémoire d'une ligne géante (zone d'octets NUL, JSON minifié, fin de ligne `\r` seule). |
| `max_entry_length` | entier ≥ 1 | non | `1048576` | Caractères gardés au plus par entrée, toutes lignes confondues : au-delà, les lignes de suite ne sont plus gardées (entrée `tronquee`, comme avec `max_entry_lines`). Doit être ≥ `max_line_length` (relevé automatiquement si seul `max_line_length` est augmenté). |
| `max_key_length` | entier ≥ 1 | non | `200` | Longueur d'une valeur **texte** de clé `group_by` / `correlate` : au-delà, elle est coupée (et comptée dans le bilan). Deux clés qui ne diffèrent qu'après ce seuil sont confondues. Les entiers, flottants et dates ne sont pas touchés. |
| `rules` | liste (peut être vide) | oui | — | Règles évaluées dans l'ordre. |
| `search` | objet | non | — | Préréglage de la sous-commande `search` ; seule clé : `fields` (liste de champs affichés, §11). |
| `stats` | objet | non | — | Préréglage de la sous-commande `stats` : `count_by`, `summary`, `by`, `top`, `max_keys`, `max_buckets` (§11). Aucun critère de sélection. |
| `preanalyse` | objet | non | — | Contrôles « interdit » / « attendu » de la sous-commande `pre-analyse` (§12). |

Règles générales :
- Toute clé inconnue est refusée, à tous les niveaux. Une clé en double dans le JSON est refusée (`object_pairs_hook`).
- Lecture avec `newline="\n"` : seul `\n` coupe les lignes (numéros de ligne identiques à `grep -n`). Après la coupure, un `\r` final est retiré (CRLF) ; un `\r` interne est conservé. Une dernière ligne sans `\n` est une ligne normale.
- Un groupe nommé de `start_line` ne commence pas par `_` : ce préfixe est réservé aux pseudo-champs `_raw` (texte complet de l'entrée, lignes jointes par `\n`), `_line` (première ligne) et `_lineno` (numéro de la première ligne).
- Une ligne qui ne correspond pas à `start_line` est la suite de l'entrée précédente.

## 2. Matchers

Un nœud est un objet qui contient **exactement un** opérateur :
- `{"all": [nœud, …]}` et `{"any": [nœud, …]}` : liste non vide ;
- `{"not": nœud}`.

Une feuille a un seul opérateur, plus `field` (sinon la cible est `_raw`) et `ignore_case` (booléen, défaut `false`, opérateurs de texte seulement) :

| Opérateur | Valeur | Sémantique |
|---|---|---|
| `regex` | texte | `re.search` sur la cible, compilée au chargement. |
| `contains` | texte | Sous-chaîne. |
| `starts_with` / `ends_with` | texte | Début / fin de la valeur. |
| `equals` | scalaire | Égalité sur la valeur typée. |
| `gt` `gte` `lt` `lte` | nombre ou durée (`"500ms"`) | Champs `int`, `float` ou `duration` uniquement. |
| `in` | liste non vide de scalaires | Appartenance. |
| `exists` | booléen | Champ présent et non `null`. |

Un champ absent ou `null` donne `false` pour la feuille (et `true` sous un `not`). Au chargement, un littéral de type incohérent avec le champ est refusé. `ignore_case` est refusé sur un champ ou un littéral non texte. Pas de `not_equals` (écrire `not` + `equals`). Pas de comparaison de dates dans les matchers en v1 (filtrage par période via `--from` / `--to` de la CLI, sous-commande `search`).

## 3. Champs typés et action `extract`

Définition de type : `{"type": "str"|"int"|"float"|"date"|"duration", …}`.
- `date` : option `format` (`strptime`).
- `duration` : option `unit` (`ms`, `s`, `min`, `h` ; défaut `s`) ; stockée en secondes.
- `float` : option `decimal` (`"."` par défaut, ou `","`) ; option `exponent` (booléen, défaut `false`) : admet un exposant, `1.0E-4` ou `-2.5e3`, comme les écrit Java pour les très petits ou très grands nombres. Sans elle, une valeur avec exposant est invalide.

Une règle d'entrée a un `match` et une `action` **facultative** : sans `action`, elle sélectionne et compte les entrées (détection simple, ex. `erreur-lente`). Action `extract` (seule action de la v1) :

```json
"action": "extract",
"fields": {"duration": {"source": "message", "regex": "(?P<v>\\d+)ms", "type": "duration", "unit": "ms"}}
```

- `source` : champ lu (défaut `_raw`). `regex` : un groupe nommé `v`, ou un seul groupe, sinon erreur au chargement. Pas de correspondance : le champ est absent.
- `float` avec `decimal` `","` : `0,5` est valide, `1.5` est invalide (la déclaration est stricte).
- Valeur trouvée mais invalide : le champ vaut `null` et le compteur `invalides[champ]` augmente. L'entrée n'est jamais rejetée à cause d'un champ extrait.
- Une correspondance écrase la valeur d'une règle précédente (même nom, même type), y compris par `null` si elle est invalide ; sans correspondance, ou si le groupe `v` n'est pas capturé, ou si la source est absente, le champ reste **absent** et l'ancienne valeur est conservée. Les `invalides` d'`extract` s'ajoutent à ceux des groupes de `start_line`.
- Les champs extraits sont visibles des règles suivantes. Redéfinir un champ de `start_line`, ou extraire un même nom avec deux types, est refusé.

## 4. Fenêtres de temps

```json
{"name": "rafale-erreurs", "kind": "window",
 "match": {"field": "level", "equals": "ERROR"},
 "count": 5, "within": "1min", "group_by": ["host"], "max_groups": 10000}
```

- `kind` : `"entry"` (défaut), `"window"` ou `"sequence"`.
- Durées : `^\d+(\.\d+)?(ms|s|min|h|d)$`, unité obligatoire.
- Base de temps : `timestamp_field`, jamais l'horloge système. Entrée sans horodatage valide : ignorée par la fenêtre et comptée.
- État : une `deque(maxlen=count)` d'horodatages par groupe, purgée des valeurs plus vieilles que `t - within`. Détection quand `len == count` ; la deque est ensuite vidée (pas de recouvrement).
- Au plus `max_groups` groupes (défaut 10000) ; le groupe inactif le plus ancien est évincé (évictions comptées).
- Plafond d'état : `count × max_groups` ne doit pas dépasser 10 000 000 entrées gardées (≈ 1,3 Go), ni la somme sur toutes les fenêtres du profil ; sinon le profil est refusé au chargement (`rules[i].max_groups`, ou `rules[i].count` si `max_groups` est absent), avec le conseil de réduire l'un des deux.
- Bornes incluses : avec `within` de 60 s, deux entrées à exactement 60 s d'écart restent dans la même fenêtre (purge des valeurs strictement plus vieilles que `t - within`).
- Une entrée dont un champ de `group_by` est absent ou `null` est exclue de la règle et comptée dans `sans_cle` (comme pour `correlate`, §5).
- Désordre : les événements arrivent triés par date sur l'ensemble des fichiers (`ordre`), donc l'horodatage ne recule jamais pour la fenêtre ; une entrée écrite en retard est replacée à sa date. Les entrées en retard dans leur fichier sont comptées dans « désordre ».

## 5. Séquences

```json
{"name": "requete-sans-reponse", "kind": "sequence", "mode": "missing",
 "first": {"field": "message", "starts_with": "REQ"},
 "then":  {"field": "message", "starts_with": "RESP"},
 "correlate": ["req_id"], "within": "30s", "max_pending": 10000}
```

- `mode` : `"followed_by"` (détection quand B suit A dans le délai) ou `"missing"` (détection quand le délai expire sans B).
- `correlate` : champs communs à A et B (peut être vide). B solde le plus ancien A de même clé (FIFO). À chaque entrée, on purge d'abord les A expirés, puis l'entrée est testée comme B, puis comme A. Borne incluse : un B à exactement `within` après A solde A. Une entrée dont un champ de `correlate` est absent ou `null` n'est ni A ni B et est comptée à part (`sans_cle`).
- État : files FIFO par clé et file globale triée par échéance ; purge à chaque entrée horodatée. Plafond `max_pending` (défaut 10000) : le plus ancien A est retiré et signalé « débordement ».
- Fin de flux : en mode `missing`, un A dont l'échéance (`t_A + within`) est antérieure à la dernière date lue est un **manque** ; sinon le A est **« incomplet »**, affiché à part et sans compter comme détection (on ne sait pas si B serait venu). Avec `--to`, la dernière date est ramenée à la veille de `--to`. En mode `followed_by`, un A sans suite n'est pas une anomalie et n'est pas signalé.
- La « dernière date lue » est celle de la date valide la plus récente de **toutes** les entrées des fichiers, y compris celles qu'aucune règle ne retient : une date aberrante dans le futur transforme les incomplets en manques. Avec `--from`, un A antérieur à la période n'est pas vu, et son B est compté comme « B sans A ».
- Ordre : les expirations se font à chaque événement du flux trié, toutes règles confondues (un A expire quand un événement est strictement postérieur à son échéance) ; les manques sortent donc dans l'ordre chronologique. À horodatage égal, l'ordre est celui du flux : numéro de fichier (chemin absolu trié), puis ligne ; un B de même seconde que A mais placé avant lui ne le solde pas (conseil : millisecondes `%f` dans le profil).
- Chaînes A→B→C : hors v1.

## 6. Éléments non reconnus (`unmatched`)

Est non reconnu :
- une ligne orpheline avant la première entrée (y compris une ligne vide ou blanche : en mode `strict`, un fichier qui commence par une ligne vide s'arrête) ;
- une entrée dont le `timestamp_field` est invalide ;
- une entrée dont le niveau n'est pas dans `levels`.

Une entrée qu'aucune règle ne sélectionne n'est **pas** non reconnue.

| Mode | Effet |
|---|---|
| `strict` | Arrêt au premier élément non reconnu (`fichier:ligne : raison`), code de sortie 3. |
| `liste` | Garde les `unmatched_limit` premiers (ligne, raison, extrait de 200 caractères max) et compte le total. |
| `ignore` | Comptage seul. |

Une entrée à la fois à date et niveau invalides compte pour **un seul** élément, de raison « date ». Une entrée à date ou niveau invalide, gardée en `liste` ou `ignore`, passe par les règles d'entrée mais pas par les fenêtres ni les séquences.

## 7. Codes de sortie

| Code | Sens |
|---|---|
| 0 | Succès. |
| 1 | `anomalies --fail-on-detection` : au moins une détection (rafale, suivi ou manque ; les incomplets ne comptent pas) ; `pre-analyse --fail-on-ko` : au moins un contrôle KO (INCERTAIN ne compte pas). Les codes d'erreur (2, 3, 4, 5, 70, 129, 130, 143) restent prioritaires. |
| 2 | Configuration invalide, mauvais usage de la ligne de commande, ou `--log` qui désigne un log analysé, le fichier `-o` ou le profil. |
| 3 | Arrêt en mode `strict`. |
| 4 | Log illisible (introuvable, dossier, droits, erreur d'entrée-sortie). |
| 5 | Écriture et ressources : écriture impossible du rapport (`report -o` : dossier introuvable, droits, disque plein) ; fichier temporaire du tri illisible ou abîmé, dossier temporaire inutilisable, disque plein (`ErreurTri`, avec une suggestion `--tmp-dir`) ; processus de lecture démarré mal, mort ou muet (suggestion `--processes 1`) ; journal `--log` impossible à ouvrir. Avant la version 0.9.0, ces cas donnaient 4. |
| 70 | Erreur interne inattendue (bug, mémoire épuisée) : message court sur la sortie d'erreur, jamais de trace ; `--debug` (toutes les commandes) affiche le détail technique. |
| 129, 143 | Arrêt par `SIGHUP` (fermeture du terminal) ou `SIGTERM` (`kill`) : dossier temporaire nettoyé, processus de lecture arrêtés (code 128 + numéro du signal). |
| 130 | Interruption (Ctrl+C) : analyse annulée, dossier temporaire nettoyé. |

Sortie fermée par le lecteur (`analyseur_logs search … | head`) : code 0, sans trace.

## 8. Erreurs de validation

Format : `profil.json: <chemin> : <message>`. Toutes les erreurs sont collectées (50 au plus) avant la sortie, sans trace Python. Une clé inconnue propose la clé proche (`difflib`).

| Chemin | Cas |
|---|---|
| `(fichier)` | Introuvable, JSON mal formé (ligne et colonne), racine non objet, clé en double. |
| `version`, `name`, `start_line`, `rules` | Absent ou mauvais type ; `version` différente de 1. |
| `start_line` | Regex invalide, aucun groupe nommé, groupe préfixé `_`. |
| `fields.<nom>`, `.type`, `.format` | Clé qui n'est pas un groupe de `start_line` ; type inconnu ; format `strptime` invalide. |
| `date_format` | Format `strptime` invalide ou contenant `%z` (fuseaux hors v1). |
| `timestamp_field`, `level_field` | Champ inexistant ; `timestamp_field` non `date`. |
| `unmatched_limit`, `max_entry_lines`, `max_line_length`, `max_entry_length`, `max_key_length` | Entier < 1 ; `max_entry_length` < `max_line_length` (si les deux sont donnés). |
| `levels` | Vide ou doublons. |
| `unmatched`, `encoding` | Valeur hors liste ; encodage inconnu. |
| `rules[i].name` | Absent ou en double. |
| `rules[i].kind` / `.action` | Inconnu ; action sur une fenêtre ou une séquence. |
| `rules[i].match…` | Nœud vide, deux opérateurs, opérateur inconnu (chemin `rules[i].match.<opérateur>`), liste vide, `not` avec une liste, regex invalide, littéral incohérent, `ignore_case` sur du non-texte, champ jamais défini. |
| `rules[i].fields.<nom>…` | Regex invalide ou mauvais nombre de groupes, unité inconnue, conflit de champ ou de type. |
| `rules[i].within` / `.count` | Durée mal formée ou nulle ; `count` < 2 ou non entier (booléens refusés). |
| `rules[i].group_by[j]`, `.correlate[j]` | Champ inconnu. |
| `rules[i].first` / `.then` / `.mode` | Absent ou invalide. |
| `rules[i].max_groups` / `.max_pending` | Entier < 1. |
| `rules[i].max_groups`, `rules[i].count`, `rules` | `count × max_groups` au-dessus de 10 000 000 pour une fenêtre ; même plafond dépassé par la somme de plusieurs fenêtres (chemin `rules`). |
| `search`, `search.<clé>`, `search.fields[j]` | Objet attendu ; clé inconnue ; champ inconnu ; `_raw` refusé (non affichable, utiliser `_line`) ; doublon. |
| `stats`, `stats.<clé>`, `stats.count_by[j]`, `stats.summary[j]` | Objet attendu ; clé inconnue ; champ inconnu ; pseudo-champ ; doublon ; type refusé (`count_by` : str, int ; `summary` : int, float, duration ; une date se règle avec `by`). |
| `stats.by` | Durée mal formée, nulle ou de plus de 366 jours ; profil sans horodatage. `null` supprime la série. |
| `stats.top`, `.max_keys`, `.max_buckets` | Entier < 1 ; `max_keys` < `top`. |
| `preanalyse`, `preanalyse.<clé>`, `preanalyse.max_details` | Objet attendu ; clé inconnue ; entier < 1. |
| `preanalyse.checks` | Absent, pas une liste, ou liste vide. |
| `preanalyse.checks[i]`, `.name`, `.kind` | Pas un objet ; ni `rule` ni `match`, ou les deux ; nom absent, vide ou en double ; `kind` hors `forbidden` / `required`. |
| `preanalyse.checks[i].rule` | Règle inconnue (avec suggestion). |
| `preanalyse.checks[i].match…` | Mêmes erreurs que `rules[i].match`, les champs visibles étant ceux de la fin du pipeline (champs extraits compris). |
| `preanalyse.checks[i].max`, `.min`, `.max_gap` | Entier invalide (`max` ≥ 0, `min` ≥ 1) ; `max` sur un `required` ou `min` sur un `forbidden` ; `max_gap` sur un `forbidden`, sur une règle de fenêtre ou de séquence, d'une durée mal formée ou nulle, ou sans horodatage. |

## 9. Mémoire

Lecture ligne par ligne (générateur), une seule entrée en cours : au plus `max_entry_lines` lignes et `max_entry_length` caractères gardés, chaque ligne coupée à `max_line_length` caractères (la fin d'une ligne coupée est lue par morceaux de 64 Ko et jetée : la mémoire d'une ligne est bornée quelle que soit sa taille, et les numéros de ligne restent ceux de `grep -n`). Fenêtres bornées par `max_groups × count` (plafond de 10⁷ entrées gardées, voir §4), séquences par `max_pending`, mode `liste` par `unmatched_limit`, `stats` par `max_keys` valeurs par champ, `max_buckets` cases de série et ~3 500 cases d'histogramme par champ résumé (jamais l'ensemble des valeurs), `search --limit N` par un tas de N+1 événements par fichier, `search --count` par rien du tout (ni tri ni fichier temporaire). Les valeurs texte des clés `group_by` / `correlate` sont coupées à `max_key_length`.

Les détections d'une rafale ne gardent que leur première et leur dernière entrée (`Detection.nombre` donne le total) : `anomalies` écrit au fil de l'eau et peut tout afficher (`--details`), alors que `report` garde ses détections en mémoire (`max_detections` par règle) et limite `--details` à 100 lignes par rafale (les 99 premières et la dernière, « … et N autres » entre les deux ; le total reste exact).

Le tampon de tri s'adapte à la taille réelle des événements (un événement sur 256 est mesuré avec `sys.getsizeof`) : des clés ou des champs plus gros que l'estimation de 250 octets font déborder le tampon plus tôt (jamais sous 1 000 événements), pour que `--memory` reste respecté. Le dossier temporaire (`--tmp-dir`) est diagnostiqué à la première écriture : en mémoire (tmpfs), sur un partage réseau (cifs, nfs, drvfs, 9p, fuse...) ou avec moins de 1 Go libre, un avertissement est ajouté au bilan.

Toutes les regex sont compilées au chargement. `_raw` n'est construit que s'il est demandé. Le module `re` ne protège pas des regex catastrophiques (ReDoS) : une heuristique (`regex_lentes`) avertit, sans jamais refuser, quand une répétition non bornée contient une autre répétition non bornée (`(\w+\s?)+`) ; `check` l'affiche (code 0), les analyses l'ajoutent au bilan. Les alternatives qui se recouvrent, comme `(a|aa)+`, ne sont pas repérées. Limite connue restante : un fichier modifié ou une regex pathologique que l'heuristique ne voit pas peut encore figer un processus (Ctrl+C l'arrête : voir les codes de sortie).

## 10. Exemple complet

Voir `profiles/exemple.json`. Les logs fictifs et profils de test qui l'illustrent sont dans `tests/fixtures/` (voir son `README.md` et `attentes.json`).

## 11. Précisions de validation (modules `config` et `validation`)

Comportements du chargement qui complètent les §1 à §8.

**Fichier.** Fichier ordinaire (ni dossier, ni FIFO) de 1 Mo au plus, en UTF-8 (BOM toléré), non vide. JSON standard : `NaN`, `Infinity`, clés en double et imbrication excessive sont refusés. Chemin d'erreur `(fichier)`.

**Regex.** Compilées avec le `re` de Python. Les avertissements de `re` (`DeprecationWarning`, `FutureWarning`) sont des erreurs. La cible est Python 3.12 : groupe atomique `(?>…)` et quantificateurs possessifs (`*+`, `++`, `?+`, `{n,m}+`) sont admis ; un échappement de lettre inconnu de 3.12 est refusé, même si un Python plus récent l'accepte (ex. `\z`, 3.14). Lettres admises après `\` : `A b B d D s S w W Z a f n r t v x u U N`.

**Formats de date.** Directives admises : `a A b B d f H I j m M p S U w W y Y G u V %`. Refusés : `%z` et `%Z` (fuseaux hors v1), `%c` `%x` `%X` (dépendent de la locale), un `%` final, un format vide ou inutilisable (vérifié par un aller-retour `strftime` / `strptime`).

**Champs.**
- Un champ `date` exige un `format` ou, à défaut, le `date_format` de la racine.
- Les options sont réservées à leur type : `format` à `date`, `unit` à `duration`, `decimal` à `float`.
- `unit` d'un champ : `ms`, `s`, `min`, `h` (les durées de `within` acceptent aussi `d`).
- `timestamp_field` et `level_field` désignent des groupes de `start_line` ; `levels` exige un `level_field` de type `str`.
- Un horodatage est implicite seulement si le groupe `date` est déclaré de type `date`. Une fenêtre ou une séquence sans horodatage est refusée (chemin `rules[i].kind`).

**Extraction.** `fields` est non vide et exige `action: "extract"`. Le nom d'un champ extrait est un identifiant sans `_` initial. La `source` est un champ de type `str`. Un champ n'est visible qu'aux règles **suivantes** : l'utiliser avant (même dans la règle qui l'extrait) est refusé.

**Matchers.** Profondeur maximale : 64 niveaux. `all`, `any` et `not` refusent `field` et `ignore_case`. Un opérateur de texte exige un champ `str`. `gt` `gte` `lt` `lte` : un entier pour un champ `int`, un nombre pour `float`, un nombre (secondes) ou une durée (`"500ms"`) pour `duration`. `ignore_case` n'est valable que sur un champ `str`, avec un opérateur de texte, `equals` ou `in`.

**Fenêtres et séquences.** `group_by` et `correlate` : champs connus, sans doublon, pseudo-champs (`_raw`, `_line`, `_lineno`) interdits (la clé garderait le texte de l'entrée).

**Modèle et messages.** Le `Profil` chargé est immuable (`champs` et `types_debut` en lecture seule). Les valeurs fautives citées dans les messages sont tronquées à 60 caractères.

**Lecture (module `parser`).**
- Découpage : seul `\n` coupe une ligne ; un seul `\r` final est retiré ; le test `start_line` est un `re.match` en début de ligne. Les octets invalides deviennent U+FFFD (une ligne qui n'est plus reconnue par `start_line` à cause d'eux est une suite). Un BOM n'est retiré qu'en tête de fichier : un BOM au milieu (fichiers concaténés) laisse la ligne en suite.
- Typage des groupes de `start_line` : `int` et `float` sont stricts (chiffres ASCII, 64 caractères au plus pour avoir le même résultat sur tous les Python, signe permis, ni `_`, ni espace, ni exposant, ni `nan` / `inf` ; un nombre trop grand pour un flottant est invalide) ; `duration` en secondes ; `date` par `strptime` (sans année dans le format, `strptime` retient 1900 : un 29 février ne se lit pas). Même conversion que l'action `extract`. Les directives de noms (`%a` `%b` `%p`…) dépendent de la locale du processus (C par défaut) : un log en français (`janv.`) est « date invalide » tant que la locale n'est pas celle du log.
- Un groupe optionnel non capturé vaut `None` sans être compté invalide, sauf `timestamp_field` : une entrée sans horodatage est non reconnue (raison « date »).
- Une ligne vide après la dernière ligne d'une entrée est une suite de cette entrée (elle compte dans `nb_lignes` et `max_entry_lines`) ; seule une ligne vide **avant** la première entrée est orpheline.
- En mode `strict`, l'entrée fautive est comptée dans `entrees` (lue) mais n'est pas produite.
- Désordre : le parser compte les entrées dont l'horodatage valide est plus ancien que le plus récent déjà vu (diagnostic ; le tri est fait par le module `ordre`).
- Un fichier illisible lève une erreur de lecture (code de sortie 4) ; le profil seul est en cause pour le code 2.

**Évaluation des matchers (module `matchers`).**
- Un nœud validé est compilé une fois en fonction `Entree -> bool` (fermetures emboîtées) ; l'arbre n'est jamais interprété par entrée. Un champ absent ou `null` rend la feuille fausse (vraie sous `not`), sauf `exists: false`, vrai dans ce cas. Une chaîne vide n'est pas `null` : `exists` y est vrai.
- `ignore_case` suit `re.IGNORECASE`, comme l'opérateur `regex` (ni `lower()`, ni `casefold()` : `ß` ne devient pas `ss`) et ne copie pas le texte (hors les derniers caractères pour `ends_with`). Le repli de casse est celui de `re`, caractère par caractère : `ſ` correspond à `s`, `K` (Kelvin) à `k`, `İ` (I majuscule pointé) à `i`.
- Les enfants d'un `all` / `any` sont évalués **dans l'ordre du profil**, avec court-circuit : mettre en premier le test le moins coûteux ou le plus sélectif (un champ ordinaire avant une regex sur `_raw`).
- `_raw` est le texte des lignes **gardées** : un motif situé au-delà de `max_entry_lines`, de `max_entry_length` ou de la coupe d'une ligne (`max_line_length`) ne correspond pas. Sans `(?m)`, `^` et `$` portent sur l'entrée entière.
- `exists` sur un pseudo-champ (`_raw`, `_line`, `_lineno`) est toujours vrai.

**Moteur (module `moteur`).**
- Pour chaque entrée, les règles sont évaluées **dans l'ordre du profil**, règles d'entrée, fenêtres et séquences entrelacées ; **toutes** les règles d'entrée sont évaluées (pas de « première gagnante »). Une règle avec action compte comme sélectionnée dès que son `match` est vrai, même si rien n'est extrait. Les entrées à date ou niveau invalides passent par les règles d'entrée mais n'émettent aucun événement.
- Les fenêtres et séquences produisent des **événements** `(t, fichier, lineno, regle, role, cle)` ; `t` : microsecondes entières depuis 1970 (datetime naïf, aucun fuseau) ; `fichier` : index du fichier dans l'analyse ; `lineno` : première ligne de l'entrée ; `regle` : index dans `profil.rules` ; `role` : 0 pour une fenêtre, bit 1 = `first` et bit 2 = `then` pour une séquence (3 = les deux, un seul événement) ; `cle` : valeurs de `group_by` / `correlate` (une date devient des microsecondes). `(t, fichier, lineno, regle)` est unique : c'est la clé de tri du futur module `ordre`.
- Sans `sortie` (aucun consommateur d'événements), les fenêtres et séquences ne sont pas évaluées.
- Compteurs dans `Statistiques` : `selections` (par règle d'entrée), `sans_cle`, `evenements`, `invalides`. L'annulation rend `Resultat(stats, complet=False)` avec les compteurs partiels ; `ArretStrict` et `ErreurLecture` restent des exceptions (passer `stats=` pour en lire les compteurs partiels). Un `Moteur` sert un seul fichier et un seul thread.

**Plusieurs fichiers (modules `ordre`, `suites`, `parallele`).**
- Les fichiers sont numérotés par **chemin absolu trié** (le numéro départage deux événements de même heure : le même ensemble donne toujours la même analyse). Un fichier donné plusieurs fois (même fichier, lien) n'est gardé qu'une fois, avec un avertissement. Aucun fichier n'est ignoré : un fichier introuvable ou illisible arrête tout (`ErreurLecture`, code 4), et si plusieurs fichiers échouent c'est l'erreur du plus petit numéro qui est rendue, en séquentiel comme en parallèle.
- Les événements de tous les fichiers sont fusionnés en **un flux trié par `(t, fichier, lineno, regle)`** : les fichiers peuvent se chevaucher ou arriver dans le désordre, et une entrée écrite en retard est prise en compte. Les `windows` et `sequences` consomment ce flux ; le « désordre » du parser reste un diagnostic.
- Mémoire bornée : les événements d'un fichier sont triés par blocs (tampon dont la taille dépend du budget `memoire`, 512 Mo par défaut, partagé entre les processus) ; au-delà, des suites triées sont écrites dans un dossier temporaire privé (dossier du système ou option), supprimé à la fin même en cas d'erreur ou d'annulation (sauf `SIGKILL`). Prévoir environ 50 octets de disque par événement écrit. Un fichier presque trié tenant en mémoire n'écrit rien.
- Lecture parallèle : par défaut `min(fichiers, processeurs, 4)` processus (méthode « spawn »), chacun recharge le profil depuis son texte ; repli séquentiel avec avertissement si `multiprocessing` est indisponible. Résultat identique au mode séquentiel. Annulation coopérative (consultée toutes les 4096 entrées) : une lecture bloquée sur le réseau n'est pas interrompue.
- `Analyse` s'utilise dans un `with` : `lire()` (lecture et tri par fichier, rend un `Bilan` avec statistiques par fichier et totales, intervalle de temps de chaque fichier) puis `evenements()` (flux trié, **à consommer une seule fois**). Après une annulation, `complet` est faux : ne pas produire les « incomplets » de fin de flux.

**Recherche (modules `recherche` et `config.valider_selection`, sous-commande `search`).**
- Le critère (`match`, `rules`, `fields`) se valide contre le profil avec `valider_selection` : mêmes règles et mêmes chemins que le JSON, source « recherche ». La CLI traduit les chemins en options (`--regex`, `-i`, `--match…`, `--rule[j]`, `--fields[j]`).
- `match` : même grammaire que `rules[].match`. `rules` : noms de règles d'entrée (`kind` `entry`) ; plusieurs noms se combinent en OU, puis en ET avec `match`. Une règle choisie est réévaluée sur l'entrée complète, avec les champs de fin de pipeline. Sans `match` ni `rules`, toutes les entrées sont candidates.
- `fields` : champs connus, sans doublon, `_raw` refusé. À défaut, avec des règles choisies (`rules`) : les champs qu'elles extraient, dans l'ordre, puis `_line` (`search.fields` n'est pas repris : il peut nommer les champs d'une autre règle, vides sur ces entrées) ; sans règle choisie : `search.fields` de la racine, à défaut `_line` (première ligne de l'entrée).
- Le profil doit avoir un horodatage (`timestamp_field`) : sans lui, la recherche est refusée. Une entrée retenue sans date valide n'est pas affichée : elle est comptée dans `Statistiques.sans_date` (bilan). Une entrée à niveau invalide mais à date valide est retenue.
- Tri par `(t, fichier, lineno)` avec le tri d'`ordre` ; l'étape de collecte ne garde rien en mémoire. Fenêtres et séquences ne sont pas évaluées pendant une recherche.
- `--limit N` : les N plus anciens. Si N+1 tient dans le tampon de tri, un tas borné (`Limiteur`) garde les N+1 plus anciens de chaque fichier (le +1 sert à annoncer « limite atteinte ») ; sinon le tri habituel s'applique et la sortie est coupée. `Statistiques.evenements` compte toutes les entrées trouvées.
- `--full` : l'entrée complète (pile d'appels...) n'est pas transportée par le tri : `relecture.Relecteur` relit chaque fichier à `fichier:ligne`, uniquement pour les résultats affichés, avec un index de points de reprise (un par mégaoctet, construit à la première relecture du fichier) ; l'entrée s'arrête au début de l'entrée suivante ou à `max_entry_lines` / `max_entry_length` (mention « tronquée »), avec les mêmes coupes de ligne que le parser. Un fichier modifié depuis la recherche donne une erreur claire (code 4). Texte : en-tête `date  fichier:ligne` puis l'entrée indentée (tabulations = 4 espaces, caractères de contrôle remplacés) ; CSV : colonne `entree`. Incompatible avec `--count`.
- Confirmation (module `interaction`) : seulement si la sortie standard **et** l'entrée standard sont des terminaux. `search` : une fois la lecture terminée, on connaît le nombre exact de résultats ; au-delà de 1000 (100 avec `--full`), question sur la sortie d'erreur : `t` tout, `p` les 100 premiers (les plus anciens), `a` annuler (défaut, aussi sur Entrée ou fin de fichier ; Ctrl+C interrompt : code 130). `anomalies` : le nombre de détections n'est pas connu d'avance ; question unique après les 1000 premières (défaut : arrêter, bilan partiel). `--yes` / `-y` supprime la question ; `--count`, `--limit` (sous le seuil) et toute sortie redirigée aussi. Annuler n'est pas une erreur : code 0.
- Un dossier donné à la place des fichiers (toutes les commandes d'analyse) est remplacé par ses fichiers dont le nom correspond à `--include` (`*.log` par défaut ; répétable ; sans tenir compte des majuscules), dans l'ordre alphabétique, sans fichiers ni dossiers cachés ; ses sous-dossiers seulement avec `--recursive`. Un fichier donné explicitement n'est jamais filtré. Les liens symboliques vers des dossiers ne sont pas suivis et un lien cassé est ignoré. Dossier illisible ou sans fichier voulu : code 4, avec le motif utilisé.
- Le tampon de tri compte environ 100 octets de plus par champ affiché (`ordre.OCTETS_PAR_CHAMP`). `Analyse(recherche=DemandeRecherche(…))` puis `trouvailles()` rendent les résultats décodés ; `lire()` ne s'appelle qu'une fois par analyse (`RuntimeError` sinon).

**Anomalies (modules `windows`, `sequences`, `anomalies`, `detection`, sous-commande `anomalies`).**
- `Detecteur` reçoit les événements de `Analyse.evenements()` (flux trié) et rend des `Detection` (`rafale`, `suivi`, `manque`, `incomplet`) dans l'ordre où elles sont constatées, sans rien retrier ni garder. Les logiques `Fenetre` et `Sequence` sont pures et testées seules.
- Fenêtre : état `OrderedDict` clé → entrées, rangé par activité ; un groupe inactif depuis plus de `within` est retiré sans bruit ; au-delà de `max_groups`, le groupe le moins actif est évincé (comptage partiel perdu, compté et signalé dans le bilan avec le conseil d'augmenter `max_groups`).
- Séquence : `OrderedDict` des A en attente (ordre d'insertion = ordre des échéances, `within` fixe par règle : pas de tas) et une file FIFO par clé ; au-delà de `max_pending`, le plus ancien A est abandonné (compté, conseil d'augmenter `max_pending`) ; un B sans A en attente est compté. Une entrée à la fois A et B est testée comme B puis comme A.
- `Statistiques.horodatage_max` (date valide la plus récente lue, agrégée par `ordre`) donne la fin de flux : un manque se distingue d'un incomplet.
- `FiltreMulti(regles, depuis, jusqua)` (transmis aux processus) limite les événements produits, donc triés sur disque : seules les règles choisies par `--rule` et la période `[--from, --to[` comptent.
- Affichage : première et dernière entrée d'une rafale (toutes avec `--details`), date de fin en heure seule si c'est le même jour ; la fin d'un manque est la fin du délai. CSV : `type,regle,debut,fin,duree_s,cle,nb_entrees,fichier_debut,ligne_debut,fichier_fin,ligne_fin` (+ `entrees` avec `--details`).

**Statistiques (clé racine `stats`, module `stats`, `config.valider_stats`).**
- Clés (toutes facultatives) : `count_by` (champs `str` ou `int`, comptés par valeur), `summary` (champs `int`, `float` ou `duration` : n, min, max, moyenne, percentiles), `by` (pas de la série, ex. `"1h"` ; `null` pas de série ; défaut `1h` si le profil a un horodatage), `top` (défaut 10), `max_keys` (valeurs distinctes gardées par champ avant approximation, défaut 10000, ≥ `top`), `max_buckets` (cases de la série, défaut 100000). Un champ extrait par n'importe quelle règle est utilisable (la collecte suit toutes les règles).
- Les options de la ligne de commande l'emportent sur la clé du profil, qui l'emporte sur les défauts. Aucun critère de sélection dans le profil.
- Un comptage ne dépend pas de l'ordre : `stats` n'utilise ni le tri externe ni les événements. Chaque fichier a son `Agregat`, fusionné dans l'ordre des numéros de fichier (même résultat en séquentiel et en parallèle).
- `count_by` : compteurs exacts jusqu'à `max_keys` valeurs distinctes, puis algorithme de Misra-Gries : les valeurs de fréquence supérieure à n/(max_keys+1) restent présentes, chaque compte affiché est un minorant à `erreur_max` près (affiché « ≈ n (± e) »). Valeur absente ou invalide : comptée à part (« sans valeur »). Texte tronqué à 200 caractères.
- `summary` : n, min, max, somme et moyenne exacts ; percentiles p50, p90, p95, p99 par histogramme logarithmique, erreur relative ≤ 1 %, bornés par min et max (affichés « ≈ »).
- Série : cases alignées sur 1970 en heure naïve (`1h` et `1d` tombent sur les heures et minuits du log) ; une entrée à 10:00:00 pile appartient à la case 10:00. Trous remplis de zéros jusqu'à 2000 cases, sinon série creuse (une date aberrante ne fait pas exploser l'affichage) ; au-delà de `max_buckets`, les entrées des nouvelles cases sont comptées à part.
- Entrées comptées : celles que le critère retient. Sans date valide : comptées dans `count_by` et `summary`, pas dans la série, avec mention ; exclues dès que `--from` ou `--to` est donné.

**Rapport (modules `synthese`, `rendu_html`, `report`, sous-commande `report`).**
- Une seule lecture : `Analyse(stats=..., filtre=FiltreMulti(règles d'anomalies))` remplit l'agrégat de statistiques et produit les événements des seules règles choisies ; `Detecteur.flux` lit ensuite le flux trié. `Synthese` réunit bilan, statistiques et détections (au plus `--max-detections` par règle, total exact, renvoi vers `anomalies --format csv`).
- Options : celles de `stats` pour les statistiques (`--by none` supprime la série ; `stats --format csv` donne le CSV long, sans les sections d'anomalies) (`--count-by`, `--summary`, `--by`, `--top`, `--max-keys`, `--max-buckets`), `--rule` pour les règles d'anomalies (jamais une règle d'entrée), `--from` / `--to` pour les deux, `--no-incomplete`, `--details`, `--format texte|csv|html`, `-o`. Pas de critère de recherche (`--regex`, `--match`) : `--rule` y désigne les anomalies.
- CSV : celui de `stats` (`section,champ,cle,valeur,erreur_max`) plus la section `regle_entree` (champ = règle d'entrée, cle = `selections`, valeur = entrées retenues), les sections `anomalie_total` (champ = règle, cle = `detections` ou `incomplets`) et `anomalie` (cle = `début;fin;clé;fichier:ligne…`, valeur = genre).
- HTML : un seul fichier, CSS en ligne, SVG en ligne, aucun JavaScript, aucun attribut construit à partir du log, politique de sécurité de contenu `default-src 'none'`. Tout texte du log passe par une seule fonction (caractères de contrôle et marques bidirectionnelles remplacés, puis `html.escape`). Les tableaux de plus de 200 lignes sont repliés (`<details>`).
- `-o` : écriture dans un temporaire du même dossier (droits d'un fichier ordinaire, `chmod` refusé toléré), puis `os.replace` (sans `fsync` ; les droits d'un fichier existant sont remplacés, un lien symbolique est remplacé et non suivi) : le fichier n'est jamais à moitié écrit, le temporaire est supprimé en cas d'erreur ; une erreur d'écriture donne le code 5.
- Provenance du rapport (`report` seulement ; `search`, `stats` et `anomalies` gardent des sorties sans en-tête, leur traçabilité passe par `--log`) : version de l'outil et de Python, date de génération (ISO 8601 avec décalage ; `SOURCE_DATE_EPOCH`, si défini, la fixe en UTC pour des rapports reproductibles), profil donné et son empreinte SHA-256 (celle des octets exacts du fichier, comparable à `sha256sum profil.json` ; `check` l'affiche aussi), version de grammaire, dossier courant, commande, fichiers lus (chemin absolu, taille, date de modification ; pas d'empreinte des logs). Texte : bloc « == Provenance == » avant le bilan. CSV : lignes `provenance` juste après l'en-tête, mêmes 5 colonnes (`champ` vide pour les valeurs simples, `fichier` ou `fichier_modifie` pour les fichiers). HTML : section « Provenance » en fin de page et `<meta name="generator">`. Le rapport révèle donc les chemins absolus et les arguments de la commande (y compris une regex saisie) : à garder en tête avant de le transmettre.
- `--version` affiche `sentinelle X.Y.Z (Python …, grammaire de profil N)`. `--log FICHIER` (toutes les commandes) ajoute à ce fichier, en UTF-8, un journal : début (version, pid, dossier), commande, empreinte du profil, fichiers, durée et débit par fichier, suites écrites sur disque, durée des phases, avertissements, erreurs, code de sortie. `--debug` passe au niveau DEBUG et, sans `--log`, écrit le journal sur la sortie d'erreur (hors erreurs, déjà affichées) ; il ajoute la trace aux erreurs internes. `--log` ne peut pas désigner un log analysé (dossiers élargis compris), le fichier `-o` ou le profil (code 2) ; s'il ne peut pas être ouvert : code 5.

## 12. Pré-analyse (`preanalyse`)

Section racine facultative : un ensemble de contrôles que la sous-commande `pre-analyse` évalue en une seule lecture, avec un verdict par contrôle. La section est validée par `config` (`Profil.preanalyse`, `None` si elle est absente) et évaluée par `sentinelle pre-analyse` (modules `preanalyse` et `verification`).

Verdict d'un contrôle : `forbidden` est KO si le nombre de cas dépasse `max` ; `required` est KO si le nombre de cas est inférieur à `min` ou s'il y a au moins un silence de plus de `max_gap`. Le verdict est **INCERTAIN** quand une fenêtre a évincé des groupes (`max_groups`) ou une séquence a débordé (`max_pending`) et que cela a pu changer le résultat ; il ne fait pas échouer `--fail-on-ko`. Pour `max_gap`, les bords comptent : le début de la période est `--from` (sinon la première date lue), la fin est `--to` moins une microseconde (sinon la dernière date lue). Un écart exactement égal à `max_gap` est permis. Les entrées sans date valide sont comptées mais jamais listées, et exclues dès que `--from` ou `--to` est donné.

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `checks` | liste non vide | oui | — | Contrôles, dans l'ordre d'affichage. |
| `max_details` | entier ≥ 1 | non | `10` | Cas listés au plus par contrôle KO. |

Chaque contrôle (`checks[i]`) :

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `name` | texte non vide, unique parmi les contrôles | oui | — | Nom du contrôle. |
| `kind` | `"forbidden"` \| `"required"` | oui | — | `forbidden` : ne doit pas arriver ; `required` : doit arriver. |
| `description` | texte | non | `""` | Affichée à côté du verdict. |
| `rule` **ou** `match` | nom de règle \| matcher | un des deux | — | `rule` : règle existante, de n'importe quel `kind`. `match` : matcher d'entrée en ligne (grammaire du §2). |
| `max` | entier ≥ 0 | non | `0` | `forbidden` seulement : KO si le nombre de cas dépasse `max`. |
| `min` | entier ≥ 1 | non | `1` | `required` seulement : KO si le nombre de cas est inférieur à `min`. |
| `max_gap` | durée | non | — | `required` seulement, sur une règle d'entrée ou un `match` : KO si deux occurrences successives, ou un bord de période, sont séparées de plus de `max_gap`. Exige un horodatage. |

Ce que compte un contrôle : les entrées sélectionnées (règle d'entrée ou `match`), les rafales (fenêtre), les manques (séquence `missing`) ou les suivis (séquence `followed_by`).

Exemple (`profiles/java-logback.json`) :

```json
"preanalyse": {
  "max_details": 10,
  "checks": [
    {"name": "aucune-erreur", "kind": "forbidden", "rule": "erreur"},
    {"name": "pas-de-rafale-erreurs", "kind": "forbidden", "rule": "rafale-erreurs"},
    {"name": "activite-continue", "kind": "required",
     "match": {"field": "level", "equals": "INFO"}, "max_gap": "10min"}
  ]
}
```

## 13. Trajectoires et cônes (`trajectories`)

Section racine facultative : des entités dont les entrées donnent une position (x, y, z), et des cônes partant de l'origine du repère, pour la vue 3D de l'interface et la commande `trajectoires`. Elle ne décrit aucun format de ligne : elle désigne des **règles d'entrée** du profil et les **champs** qu'elles extraient (action `extract`, §3). Pour un autre format de log, on change les regex des règles, pas cette section. Exige un `timestamp_field` (une position sans date ne se place pas dans le temps).

Repère : X vers l'est, Y vers le nord, Z vers le haut, origine (0, 0, 0) au centre. Les angles des cônes sont en **degrés** : azimut compté depuis le nord (+Y) dans le sens horaire (90 = est), élévation depuis l'horizontale (0) jusqu'à la verticale (90). Un secteur dont l'azimut de fin est plus petit que celui de début passe par le nord (350 → 20).

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `unit` | `"m"` \| `"km"` | non | `"km"` | Unité des coordonnées et de la portée des cônes. |
| `max_points` | entier ≥ 100 | non | `20000` | Points gardés au plus par entité pour l'affichage (réduction, voir plus bas). |
| `max_entities` | entier ≥ 1 | non | `100` | Entités suivies au plus ; les suivantes sont comptées, jamais gardées. |
| `max_cones` | entier ≥ 1 | non | `100000` | Cônes gardés au plus ; les suivants sont comptés. |
| `positions` | objet | oui | — | Règle et champs des positions (ci-dessous). |
| `cones` | objet | non | — | Règle et champs des cônes (ci-dessous). |

`max_points × max_entities` ne peut dépasser 5 000 000 (mémoire de la réduction) : refusé au chargement.

`positions` :

| Clé | Type | Obligatoire | Rôle |
|---|---|---|---|
| `rule` | nom d'une règle d'entrée | oui | Entrées qui portent une position. |
| `entity` | champ `str` ou `int`, ou liste non vide de tels champs | oui | Identifiant de l'entité (une entité par entrée). Une liste joint les valeurs dans l'ordre : `["site", "application", "entite"]` donne « A.B.C ». Une valeur absente rend la position incomplète. |
| `entity_separator` | texte | non | Entre les valeurs d'une liste `entity` (défaut `"."`). |
| `x`, `y` | champ `int` ou `float` | oui | Coordonnées. |
| `z` | champ `int` ou `float` | non | Altitude ; sans `z`, les trajectoires sont à plat (z = 0). |
| `break_after` | durée | non | Silence d'une entité au-delà duquel sa trajectoire est coupée (pas de trait entre les deux morceaux). |

`cones` :

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `rule` | nom d'une règle d'entrée | oui | — | Entrées qui jouent un cône. |
| `azimuth_start`, `azimuth_end` | champ `int` ou `float` | oui | — | Azimut de début et de fin, en degrés. |
| `elevation_start`, `elevation_end` | champ `int` ou `float` | oui | — | Élévation de début et de fin, en degrés. |
| `range` | nombre > 0 | oui | — | Portée des cônes, dans l'unité `unit` (ex. `300`). |
| `display` | durée | non | `"1s"` | Durée d'affichage d'un cône pendant la lecture (temps du log). |
| `type` | champ `str` ou `int` | non | — | Type du cône (filtre et couleur dans l'interface). |
| `types` | objet `valeur -> {"label", "color"}` | non | — | Libellé et couleur (`"#rrggbb"`) de types connus ; exige `type`. Un type lu mais absent de `types` est gardé, sans couleur imposée. |
| `id` | champ `str` ou `int` | non | — | Identifiant du cône : y rattache sa réponse (`results`). Un cône sans id n'a jamais de réponse. |
| `results` | objet | non | — | Réponse d'un cône joué (ci-dessous) ; exige `id`. |

`cones.results` : une ligne de réponse qui porte l'id du cône et un résultat (par exemple un code de 1 à 7). Il n'y a pas toujours de réponse : un cône sans réponse dans la fenêtre vaut « rien trouvé ».

| Clé | Type | Obligatoire | Défaut | Rôle |
|---|---|---|---|---|
| `rule` | nom d'une règle d'entrée | oui | — | Entrées qui portent une réponse (peut être la règle des cônes ou une autre). |
| `id` | champ `str` ou `int` | oui | — | Id du cône auquel la réponse se rattache (comparé en texte à `cones.id`). |
| `value` | champ `str` ou `int` | oui | — | Résultat de la réponse. |
| `within` | durée | non | `"100ms"` | Fenêtre de réponse après le cône. |
| `values` | objet `valeur -> {"label", "color"}` | non | — | Libellé et couleur des résultats connus ; une valeur lue mais absente est gardée, sans couleur imposée. |
| `none` | `{"label", "color"}` | non | `"Rien trouvé"` | Libellé et couleur d'un cône sans réponse. |

Rattachement, dans l'ordre des dates : la réponse va au cône **en attente** qui porte le même id (le plus récent si un id est réutilisé). Arrivée dans `within`, c'est son résultat ; arrivée plus tard mais tant que le cône est affiché (`display`), elle est rattachée et marquée **tardive** ; sinon, ou pour un id inconnu ou un cône déjà répondu, elle est **orpheline** (comptée). Une réponse sans id ou sans valeur est **incomplète** (comptée) ; si `rule` est la règle des cônes, une ligne sans valeur est un cône sans réponse sur la ligne, pas une réponse incomplète. Les champs `id` et `value` doivent être lus par la règle `rule` (et `cones.id` par la règle des cônes) : un champ d'une autre règle est accepté au chargement mais reste vide, et toutes les réponses sont alors incomplètes. Seuls les cônes des dernières max(`within`, `display`) restent en attente : mémoire bornée.

Une position dont l'identifiant ou une coordonnée lue est absent ou invalide (`null`, §3) est ignorée et comptée (« positions incomplètes ») ; de même pour un cône (« cônes incomplets »). Les entrées sont lues dans l'ordre des dates sur l'ensemble des fichiers (tri global, désordre rattrapé), avec `--from` / `--to`.

Réduction : pour chaque entité, des cases de temps dont on garde le premier point, le dernier et les extrêmes de x, y et z (toujours des **points réels**, jamais des moyennes) ; quand une entité dépasse `max_points`, la largeur des cases double et les cases voisines fusionnent. La réduction garde les coupures (`break_after`), sauf si elles sont si nombreuses qu'elles dépassent `max_points` à elles seules (`break_after` plus court que la période des positions) : les `max_points ÷ 16` premiers morceaux restent séparés, la suite est tracée d'un seul trait et le bilan annonce « coupure(s) ignorée(s) ». Mémoire bornée quel que soit le volume lu.

Exemple (`profiles/trajectoires-exemple.json`, format de ligne inventé) :

```json
"trajectories": {
  "unit": "km",
  "positions": {"rule": "position", "entity": "objet", "x": "x", "y": "y", "z": "z", "break_after": "5s"},
  "cones": {
    "rule": "cone", "type": "type_cone",
    "azimuth_start": "az_debut", "azimuth_end": "az_fin",
    "elevation_start": "el_debut", "elevation_end": "el_fin",
    "range": 300, "display": "1s",
    "types": {"suivi": {"label": "Suivi", "color": "#ffb547"}}
  }
}
```

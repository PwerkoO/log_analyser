# Architecture

Un log traverse le code dans cet ordre :

```
profil JSON -> config -> matchers, actions
fichiers    -> parser -> moteur -> ordre / suites (tri par date) -> windows, sequences -> rendus
                                   parallele (un processus par fichier)
```

La CLI et l'interface web appellent les mêmes modules et ne contiennent aucune logique d'analyse. Tout est dans
`src/analyseur_logs/`.

## Profil

| Module | Rôle |
|---|---|
| `config` | lecture du JSON et **point d'entrée unique** : le reste du code importe d'ici |
| `modele` | constantes de la grammaire, erreurs, règles et matchers (dataclasses immuables) |
| `validation` | `_Validateur` : contrôle chaque clé, erreurs avec leur chemin dans le JSON |
| `valeurs` | conversion des types : durées, dates, flottants |
| `regex_lentes` | avertit sur les regex à risque de lenteur extrême, ne refuse jamais |
| `profils` | retrouve un profil par son nom (`SENTINELLE_PROFILS`) |
| `edition_profil` | réécrit le tableau `rules`, avec copie `.bak` ; seul un profil trouvé par son nom s'écrit |
| `en_clair` | raconte les règles en français (onglet Règles) |

## Lecture et analyse

| Module | Rôle |
|---|---|
| `parser` | découpe un fichier en entrées, en flux, multi-lignes compris |
| `matchers`, `actions` | conditions compilées en fonctions ; comportements prédéfinis |
| `moteur` | applique les règles à chaque entrée, émet des événements ; un `Moteur` par fichier et par thread |
| `ordre` | `Analyse` : plusieurs fichiers, tri global par date, annulation, progression |
| `suites`, `parallele` | tri externe sur disque ; un processus par fichier |
| `windows`, `sequences`, `detection`, `anomalies` | fenêtres et séquences sur le flux trié, état borné |
| `recherche`, `execution`, `sections` | commandes `search` et `run` |
| `stats`, `synthese` | comptages bornés et fusionnables ; rapport complet |
| `preanalyse`, `verification` | contrôles « interdit » / « attendu », verdicts OK / KO / INCERTAIN |
| `trajectoires` | positions par entité et cônes, réduits à `max_points` |

`execution` et `preanalyse` ne dépendent ni d'`ordre` ni d'`anomalies` : c'est `ordre` qui les appelle.

## Sorties et ligne de commande

| Module | Rôle |
|---|---|
| `cli`, `aide`, `interaction`, `demandes` | commandes, aide en français, confirmations, critères saisis |
| `report`, `rendu_html`, `relecture`, `provenance` | texte, CSV, HTML ; entrée complète ; de quoi refaire un rapport |
| `erreurs`, `journal`, `signaux` | codes de sortie ; `--log` et `--debug` ; arrêt propre sur SIGTERM et SIGHUP |

## Interface web

| Module | Rôle |
|---|---|
| `serveur`, `securite_web` | seul module réseau, sur `127.0.0.1` ; clé, `Host`, `Origin`, CSP |
| `api`, `vues_json` | routes (listées en tête d'`api`) et réponses JSON |
| `travaux`, `pagination` | une analyse à la fois, dans un thread ; résultats sur disque lus par pages |
| `inventaire`, `export_fichier` | fichiers choisis ; export jamais par-dessus un fichier |
| `navigateur` | lancement de Chrome |
| `statique/` | page écrite à la main, sans bibliothèque ; lue une fois au démarrage du serveur |

## Outils (`scripts/`)

`check.py` (toutes les vérifications), `essai_navigateur.py` et `cdp.py` (page dans un vrai Chrome),
`construire_pyz.py` (livraison), `generer_fixtures.py` et `generer_scenario.py` (logs fictifs).

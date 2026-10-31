# Auto : stats-report

Branche `auto/stats-report`, depuis `main`. Chantier autonome : l'utilisateur n'a pas été consulté pendant son déroulement.

## Idée
Deux sous-commandes. `stats` : comptages par champ extrait, résumés numériques, série par pas de temps et top N, sur tous les fichiers, en mémoire bornée. `report` : rapport texte, CSV et HTML autonome regroupant bilan, stats et anomalies.

## Plan (un commit par étape)
Lot A, `stats` complet :
1. Journal (ce fichier).
2. `stats.py` : `Frequences` (exact puis Misra-Gries), `Resume` (histogramme logarithmique), `Serie`, `Agregat` fusionnables + `tests/test_stats.py`.
3. `config` : clé racine `stats`, `Profil.stats`, `valider_stats` + tests ; docs grammaire et règles JSON.
4. `DemandeStats` / `CalculStats.etape` (critère, période, sans date) + tests avec le moteur.
5. `ordre` et `parallele` : `Analyse(stats=...)`, agrégat par fichier fusionné au fil de l'eau + tests séquentiel = parallèle.
6. `report.py` : rendu texte et CSV long des stats + tests.
7. `cli` : sous-commande `stats` + tests.

Lot B, `report` : synthèse (bilan + stats + anomalies), rendu texte et CSV, puis HTML autonome (`rendu_html.py`, fixture hostile), `-o` atomique, `--max-detections`. Puis mesures sous 3.9.24 et documentation.

## Décisions prises à la place de l'utilisateur
| Décision | Raison | Réversible ? |
|---|---|---|
| Une entrée sans date valide compte dans `count_by` et `summary`, pas dans la série, avec mention ; exclue avec `--from` / `--to` | Comme `search` et `anomalies` | Oui |
| Forte cardinalité : exact jusqu'à `max_keys`, puis Misra-Gries affiché « ≈ n (± e) », partout y compris le CSV | Mémoire bornée sur 11 Go, approximation visible | Oui |
| Percentiles p50/p90/p95/p99 par histogramme logarithmique à 1 %, marqués « ≈ », bornés par min et max ; n, min, max, moyenne exacts | Borné, fusionnable d'un fichier à l'autre | Oui |
| Série par défaut `1h` s'il y a un horodatage, `--by none` pour la retirer ; zéros jusqu'à 2000 cases, sinon série creuse mentionnée | La fiche demande « par heure » ; sortie bornée | Oui |
| **Pas de `--split` ni de clé `split` en v1** (écart avec l'architecte) | Hors du backlog (« comptages par champ, par heure, top N ») ; multiplicateur de mémoire | Oui, ajout compatible |
| `stats` accepte `--regex -i --in --rule --match` (parseur partagé) ; `report` n'a pas de critère en v1 (`--rule` = règles d'anomalies) | Un seul sens par option | Oui |
| Clé racine facultative `stats` : `count_by`, `summary`, `by`, `top`, `max_keys`, `max_buckets` (sans critère) | Comme `search.fields` : tout en JSON | Oui |
| CSV de `stats` en format long unique `section,champ,cle,valeur,erreur_max` | Un fichier, facile à filtrer | Partiellement (colonnes figées) |
| HTML sans JavaScript, CSP stricte, SVG en ligne, échappement strict | Réseau fermé, contenu des logs non fiable | Oui |
| `report --max-detections 1000` par règle, total exact, renvoi vers `anomalies --format csv` | Sortie bornée | Oui |
| `count_by` : `str` et `int` seulement ; `float` et `duration` dans `summary` ; date refusée | Cardinalités absurdes évitées | Oui |
| Priorité si le temps manque : HTML d'abord laissé de côté, puis CSV de `report`, jamais `stats` | Un `stats` complet vaut mieux que deux commandes à moitié faites | — |

Aucun point bloquant.

## Points laissés de côté
- `--split` (série découpée par un champ), moyennes par heure (ticket « Traces »).
- Affichage d'une série creuse (intervalle de plus de 2000 cases) : jusqu'à `max_buckets` lignes (100 000 par défaut) en texte, CSV et HTML ; à plafonner si cela gêne en pratique.
- `Resume` avec des entiers colossaux (somme au-delà de 1e308) : `OverflowError` possible ; le parser ne plafonne que la longueur des nombres (64 caractères).
- `report -o` : pas de `fsync` avant `os.replace` (durabilité après un arrêt brutal sur partage) ; documenté.

## Résultats
- Lot A (`stats`) et lot B (`report` texte, CSV, HTML) livrés ; 968 tests sous 3.9.24.
- Mesures sous 3.9.24 (2 logs fictifs de 100 Mo, 2,2 M d'entrées) : `stats` 25 s en séquentiel, 14 s à 2 processus, 16-18 Mo ; ~2 M de valeurs distinctes : 12 s, 21 Mo ; `report` HTML complet : 43 s, 29 Mo, page de 180 Ko.
- Relecture du `gardien` : aucun bloquant ; corrigés : sortie standard à encodage étroit (trace `UnicodeEncodeError`), libellés de cases sous la seconde, message d'erreur de `-o` (cite la cible), `chmod` refusé toléré, pas de série limité à 366 jours, case avant la date minimale, documentation.

## Risques
- Fusion de Misra-Gries entre fichiers et processus : la borne d'erreur doit rester vraie après fusion.
- Histogramme : zéro, négatifs, NaN et infini ; percentile borné par [min, max].
- CSV ouvert dans un tableur (formules), HTML (échappement, CSP), `-o` atomique sur partage réseau.

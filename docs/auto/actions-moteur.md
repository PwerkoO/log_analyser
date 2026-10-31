# Auto : actions-moteur

Branche `auto/actions-moteur`, depuis `main`. Chantier autonome : l'utilisateur n'a pas été consulté pendant son déroulement.

## Idée
Écrire `actions.py` (registre des actions prédéfinies, action `extract`) et `moteur.py` (pipeline : pour chaque entrée du parser, évaluer les règles dans l'ordre du profil avec les matchers compilés, appliquer l'action de la règle sélectionnée, compter les sélections, produire des événements compacts pour les fenêtres et séquences, sans les implémenter). Vérification de bout en bout avec les 14 logs fictifs : les compteurs `selections`, `invalides` et `sans_cle` de `attentes.json` doivent être retrouvés.

## Plan (un commit par étape)
1. Journal de conception (ce fichier).
2. `actions.py` + `tests/test_actions.py` : parité avec `config.ACTIONS`, sémantique d'`extract`.
3. `Statistiques` (`selections`, `sans_cle`, `evenements`) + `moteur.py` + `tests/test_moteur.py` ; `test_matchers.py` abandonne `_extraire_pour_test` au profit du moteur.
4. `analyser_fichier`, `Resultat`, annulation et progression, avec tests.
5. Benchmark hors dépôt (scratchpad), chiffres au BACKLOG ; documentation (grammaire §3, §4, §11, BACKLOG, CLAUDE.md).

## Décisions prises à la place de l'utilisateur
| Décision | Raison | Réversible ? |
|---|---|---|
| Q1 Même champ extrait par plusieurs règles : une correspondance écrase (y compris par `None` si invalide), sans correspondance l'ancienne valeur reste | Grammaire §3 : « pas de correspondance : champ absent » | Oui |
| Q2 `group_by` absent ou `None` dans une fenêtre : entrée exclue, comptée dans `sans_cle` (à ajouter au §4) | Même traitement que `correlate` (§5) ; un groupe `None` commun fausserait les rafales | Oui |
| Q3 `selections`, `sans_cle`, `evenements` dans `Statistiques` | Un seul objet de compteurs par fichier, lisible pendant le flux (progression, GUI) | Oui |
| Q4 Horodatage des événements : entier en microsecondes depuis 1970, calculé sur le datetime naïf (jamais `timestamp()`) | Sérialisable sans perte, comparaison rapide dans `heapq.merge` | Oui avant `ordre`, plus coûteux après |
| Q5 Règles multi-entrées évaluées **dans l'ordre strict de `profil.rules`** (écart avec l'architecte) | Grammaire §1/§11 : un champ n'est visible qu'aux règles suivantes ; sinon une fenêtre verrait un champ ré-extrait par une règle placée après elle | Oui |
| Q6 Annulation : `Resultat(stats, complet=False)` avec compteurs partiels, sans exception | Un résultat normal pour le thread de l'interface ; `ArretStrict` et `ErreurLecture` restent des exceptions | Oui |
| Q7 Groupe `v` optionnel non capturé : champ absent | Règle « pas de correspondance : absent » | Oui |
| Annexe : une valeur `date` dans la clé d'un événement est normalisée en microsecondes | La clé ne contient ainsi que des scalaires sérialisables | Oui |

Aucun point bloquant.

## Points laissés de côté
- Les fenêtres et séquences elles-mêmes (`windows`, `sequences`) et le tri multi-fichiers (`ordre`) : tickets suivants.
- Marquage « partiel » des événements déjà émis en cas d'annulation : à traiter avec `ordre`.

## Risques
- Calcul de `t` (fuseau, 1900, microsecondes) ; unicité de la clé de tri `(t, fichier, lineno, regle)` ; parité `ACTIONS` / `EXECUTEURS` ; `extract` sans construire `raw` inutilement ; entrées à date ou niveau invalides sans événement ; fermeture du fichier à l'annulation ; coût de la boucle par entrée (11 Go).

## Résultats
- `selections`, `invalides` (via `extract`) et `sans_cle` de `attentes.json` retrouvés sur les 14 logs, sans écart ; 489 tests en 3,8 s.
- Benchmark (log fictif de 100 Mo, hors dépôt, `extract` sur chaque entrée) : parser seul 47 Mo/s ; moteur sans sortie 17 Mo/s ; avec événements 14 Mo/s (76 753 événements) ; pic mémoire 41 Mo. L'objectif de 25 Mo/s proposé par l'architecte n'est pas atteint sur ce cas défavorable ; pistes au BACKLOG.
- Relecture (`gardien`) : aucun bloquant ; cadence modulo, cache d'horodatage unique, test sans patch de `Statistiques` corrigés (commit `ac63799`).

# Chantier autonome : revue d'architecture et de qualité (2026-12-22)

Branche `auto/revue-architecture`, **créée depuis `auto/annexes-interface`** (et non depuis `main`) : la revue
porte sur le dernier état du code, qui n'est pas encore sur `main`. Fusion à faire après celle
d'`auto/annexes-interface` dans `interface-preanalyse`.

## Demande
« Lance architecte en opus et fais-lui faire une revue d'architecture et de qualité de code. Corrige ce qu'il te
dit et échange avec lui jusqu'à ce qu'il confirme. »

## Constats de l'architecte (premier passage)
Aucun bloquant (réseau, dépendances, `innerHTML`, mémoire, API 3.12, `serveur.py` vérifiés). Treize points
« à corriger » :

1. Avertissements écrits deux fois (avant le bilan, puis dans le bilan).
2. Codes de sortie et `classer_erreur` dans `travaux` (couche web), recopiés dans `cli`.
3. Préambule recopié dans `cli.py` (`--from`/`--to`, `-o` sur un log, `_fichiers` appelé deux fois).
4. Deux `bornes_periode` de sens différent (`demandes`, `verification`).
5. Fonctions `_privées` de `report` utilisées par quatre modules.
6. `--rule[%d]` en dur dans `execution.regles_voulues`.
7. Types et opérateurs ordonnés recopiés hors de `config`.
8. Trois copies de « vouliez-vous dire ».
9. Lancement de Chrome écrit dans la CLI.
10. L'interface n'a ni `--tmp-dir`, ni `--memory`, ni `--processes`.
11. Duplications dans `api.py`.
12. Synthèse de pré-analyse construite deux fois.
13. Imports morts, docstrings périmées.

## Résultat
Treize points corrigés (un commit par sujet), puis une seconde relecture de l'architecte : 13 confirmés, deux
défauts introduits par les corrections (dépendance `verification` -> `report`, docstring fausse) et deux
remarques (avertissements de lecture invisibles dans la page Pré-analyse, `--tmp-dir` absent découvert trop tard),
corrigés. Troisième relecture : tout confirmé, revue close. 1815 tests OK sous 3.12.7, `essai_navigateur.py`
20 constats OK. Suggestions appliquées en plus : import de `re._parser` sous garde, BOM écrite `"\ufeff"`,
ordre des groupes d'aide pour `run`, `trajectoires` et `interface`.

Changement visible pour l'utilisateur :
- un avertissement (profil, fichier donné deux fois) n'apparaît plus qu'une fois ;
- l'onglet Règles ne propose plus `equals` / `in` sur un champ date (la validation les refusait déjà) ;
- `interface` accepte `--processes`, `--memory`, `--tmp-dir` ;
- règle inconnue dans Anomalies : suggestion « vouliez-vous dire » ; contrôle inconnu : message aligné sur
  celui des règles.

## Décisions
| Décision | Raison | Réversible ? |
|---|---|---|
| Branche créée depuis `auto/annexes-interface` | la revue porte sur le dernier code, absent de `main` | oui |
| `synthese_preanalyse` dans `verification` | `report` importe `synthese` (cycle) | oui |
| `cles_des_regles`, `date_a_millisecondes` dans `config`, `noms_fichiers_courts` dans `ordre` | `verification` (logique) ne doit pas dépendre de `report` (rendu) | oui |
| Pré-analyse : avertissements transmis directement, après la lecture | sa page ne montre pas le bilan | oui |
| Messages de l'interface sans nom d'option | les options se donnent au lancement, pas dans la page | oui |
| Tests écrits directement, sans l'agent `testeur` ; pas de passe du `gardien` | l'architecte a relu trois fois le diff, point par point | — |

## Points laissés de côté
Notés au BACKLOG (M22) : `colonnesParDefaut` dans le JS, triple validation du profil par `trajectoires`,
arguments positionnels de `construire_synthese`, `_confirmer_affichage`, typage de `_section_multi`,
`microsecondes_de`. Limite connue du test d'imports : un nom cité seulement dans un commentaire compte comme
utilisé.

## Risques
- Refactorisations sans changement de comportement voulu : la suite de tests et `scripts/essai_navigateur.py`
  servent de filet ; rien n'a été essayé sur la VM.

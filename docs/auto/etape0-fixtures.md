# Auto : etape0-fixtures

Branche `auto/etape0-fixtures`, depuis `main`. Chantier autonome : l'utilisateur n'a pas été consulté pendant son déroulement.

## Idée
Terminer l'Étape 0 du `BACKLOG.md` : un profil d'exemple conforme à `docs/grammaire.md`, des logs fictifs à octets exacts, des profils de test (valides et invalides) et un fichier d'attentes chiffrées que les futurs tests de `config`, `parser`, `windows` et `sequences` liront. Données et doc uniquement, hormis un script générateur et son test.

## Plan (un commit par étape)
1. Journal de conception (ce fichier).
2. `.gitattributes` : fixtures conservées octet pour octet.
3. `profiles/exemple.json`.
4. `scripts/generer_fixtures.py` (+ `--verifier`) et `tests/test_fixtures.py`.
5. Logs fictifs `tests/fixtures/*.log`, `attentes.json`, `README.md`.
6. Profils `tests/fixtures/profils/*.json`.
7. Relecture (`gardien`), puis documentation : grammaire (§3, §4, §5, §6, §8), BACKLOG, `docs/idee.md`.

## Décisions prises à la place de l'utilisateur
| Décision | Raison | Réversible ? |
|---|---|---|
| Q1 Fixtures produites par `scripts/generer_fixtures.py` (octets exacts, option `--verifier`), fichiers générés commités, test `tests/test_fixtures.py` | Seul moyen fiable de garantir BOM, `\r` isolé, dernière ligne sans `\n` | Oui |
| Q2 Une règle `entry` peut ne pas avoir d'`action` (sélection / détection) | Sans cela, `erreur-lente` est inexprimable en v1 ; aucun profil n'existe encore | Oui (rendre `action` obligatoire plus tard serait non rétrocompatible) |
| Q3 `within` des séquences : borne incluse | Même convention que les fenêtres | Oui |
| Q4 Lecture avec `newline="\n"` : seul `\n` coupe, un `\r` final est retiré, un `\r` interne est gardé | Cohérent avec §1 ; numéros de ligne comme `grep -n` | Oui |
| Q5 Ligne vide ou blanche avant la première entrée : orpheline | Aucun cas particulier | Oui |
| Q6 `levels` sensible à la casse | Même défaut que `ignore_case: false` | Oui |
| Q7 `float` avec `decimal: ","` et valeur `1.5` : invalide (`null`) | `decimal` est une déclaration stricte | Oui |
| Q8 Entrée sans champ de `correlate` (absent ou `null`) : ni A ni B, comptée à part | Même logique que les matchers | Oui |
| Q9 `attentes.json` + `README.md` court | « Tout en JSON », lisible par les tests | Oui |
| Q10 BOM UTF-8 retiré (log si `encoding` vaut `utf-8`, profil en `utf-8-sig`) ; fixtures `encodage_bom.log` et `valide_bom.json` | Fichiers produits sous Windows | Oui |
| Q11 `max_entry_lines` à 200 dans `exemple.json` | Entrée géante de ~130 Ko | Oui |
| Q12 « Incomplet » en fin de fichier seulement en mode `missing` | Un A sans suite n'est pas une anomalie en `followed_by` | Oui |

Aucun point bloquant.

## Points laissés de côté
- Évictions (`max_groups`) et débordements (`max_pending`) : testés plus tard par des profils variantes en mémoire, pas par fixture.
- Cas « introuvable » du fichier de profil : testé par un chemin inexistant, sans fixture.

## Risques
- Attentes calculées à la main : une erreur fausserait les futurs tests. Parade : relecture par le `gardien`, confrontation dès le parser.
- Éditeurs Windows (saut de ligne final ajouté, espaces de fin retirés, CRLF converti) : parade `.gitattributes` et `--verifier`.
- `.gitignore` ignore `*.log` sauf `tests/fixtures/*.log` : tous les `.log` restent à plat.
- Le script reste du code : syntaxe 3.9, aucune heure ni aléatoire, aucune logique de parsing.

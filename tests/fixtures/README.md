# Fixtures de tests

Logs et profils **fictifs**. Ne pas les éditer à la main : ils sont produits octet pour octet par `scripts/generer_fixtures.py` (`python3 scripts/generer_fixtures.py`, puis `--verifier` pour contrôler). `.gitattributes` empêche git d'en convertir les fins de ligne.

`attentes.json` donne les chiffres attendus (généré par le même script). Pour les logs, le profil est `profiles/exemple.json` ; une clé absente d'un compteur vaut 0.

## Logs (`*.log`, à plat : `.gitignore` laisse passer `tests/fixtures/*.log` seulement)
| Fichier | Cas couvert |
|---|---|
| `vide` | 0 octet |
| `simple` | entrées d'une ligne, tous niveaux, message vide, bornes de `erreur-lente` (499 / 500 ms), exclusion « timeout » |
| `multilignes` | piles d'appels, ligne vide dans une entrée, ligne datée mais indentée (suite) |
| `sans_fin_ligne` | dernière ligne sans `\n` |
| `crlf` | fins de ligne `\r\n`, `\r` isolé dans un message, dernière ligne sans terminateur |
| `orphelines` | lignes vides ou blanches et bannière avant la première entrée |
| `dates_invalides` | mois 13, 29 février, heure 24, minute 60, année 0 ; date mal formée = suite |
| `niveaux` | niveau hors liste, casse différente, niveau vide = suite |
| `valeurs_invalides` | valeurs extraites invalides, absentes, limites (entier géant, virgule / point) |
| `rafale` | fenêtre : borne à 60 s, 61 s, plusieurs hôtes, pas de recouvrement, horodatage qui recule |
| `sequence` | A/B appariés, B hors délai, B sans A, A sans clé, borne à 30 s, A en attente en fin de fichier |
| `entree_geante` | 1403 lignes, `max_entry_lines` = 200 : une entrée juste à la limite, une tronquée à 201, une à 1000 lignes, une ligne de 64 Ko |
| `encodage` | octets non UTF-8, UTF-8 tronqué, octet nul |
| `encodage_bom` | BOM UTF-8 en tête |

## Profils (`profils/*.json`)
- `valide_*` : profils valides (minimal, sans règle, avec BOM).
- Les autres : un profil de base valide avec **une seule** mutation ; `attentes.json` donne le chemin d'erreur attendu (`chemin`). Les tests vérifient que ce chemin figure parmi les erreurs, sans imposer leur nombre exact (cascades possibles), sauf `erreurs_multiples` (3) et `erreurs_plafond` (50). Cascades connues : `start_line_sans_groupe` supprime les groupes que `fields`, `match`, `group_by` et `correlate` utilisent ; `regle_kind_inconnu` et `regle_action_inconnue` gardent les clés propres au `kind` ou à l'action d'origine.
- Unités dans `attentes.json` : `debuts`, `taille_entrees` et `messages` (par ligne de début) sont en numéros de **ligne** ; `avec_remplacement` est en numéros d'**entrée** (1 = première entrée).
- Le cas « fichier introuvable » se teste avec un chemin inexistant.

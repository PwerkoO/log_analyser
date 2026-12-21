# Chantier autonome : annexes de l'interface (nuit du 2026-12-22)

Branche `auto/annexes-interface`, **créée depuis `interface-preanalyse`** (et non depuis `main`, contrairement au
skill) : les commits à relire et l'interface à documenter n'existent pas encore sur `main`. Fusion à faire dans
`interface-preanalyse` (`git merge auto/annexes-interface`), qui reste à fusionner dans `main` après l'essai VM.

## Demande
« gardien sur les commits 111fb17..299dba4, puis annexes 3, 4, 2 et 1 du plan (statiques chargés au démarrage,
avertissements au lancement de l'interface, scripts/essai_navigateur.py, docs/guide-interface.md avec captures),
puis 6 (BACKLOG et doc) ».

## Plan (architecte, un commit par étape)
0. Relecture du gardien sur 111fb17..299dba4 : aucun bloquant ; suggestions appliquées (nom de profil avant
   chemin, `O_NOFOLLOW`, test d'échec d'écriture en cours d'export).
1. Serveur : statiques lus une fois au démarrage (`charger_statiques`, `StatiqueManquant`) ; message
   « installation incomplète » (code 70) sans trace ni port pris.
2. `avertissement_python` (3.12 attendu, 3.13+ averti, jamais refusé) et `raison_sans_profil` (variable absente,
   dossier introuvable, aucun profil), réutilisée par `commande_profils`.
3. `Api.avertissements`, clé `avertissements` de `/api/etat`, affichage au terminal au lancement de `interface`.
4. Bandeau d'avertissements dans la page (`textContent`).
5. `scripts/cdp.py` : client WebSocket et DevTools (stdlib, 127.0.0.1), avec tests sans Chrome.
6. `scripts/essai_navigateur.py` : interface et Chrome sans fenêtre dans un dossier temporaire, profils copiés,
   scénarios par onglet, constats, captures, codes 0 / 1 / 2.
7. `--captures-doc` : petit lot de captures dans `docs/captures/`, test de taille.
8. `docs/guide-interface.md`, §10 du guide utilisateur réduit à un résumé et un lien.
9. BACKLOG et doc.

## Décisions prises à la place de l'utilisateur (décideur)
| Décision | Raison | Réversible ? |
|---|---|---|
| Pas d'option pour relire les statiques sur disque | un seul chemin de chargement ; relancer suffit | oui |
| Pas de détection d'un dépôt modifié | le filet 404 « relancez » couvre le cas | oui |
| Avertissement Python pour `interface` seulement | demandé ainsi ; le refus < 3.12 vaut déjà partout | oui |
| Python 3.13+ averti, pas refusé | CLAUDE.md : refus sous 3.12 seulement | oui |
| Avertissements aussi dans la page (bandeau) | sur la VM, le terminal n'est pas toujours visible | oui |
| Avertir sur `ANALYSEUR_LOGS_PROFILS` dans les 3 cas, en disant la conséquence | onglet Règles muet sinon | oui |
| Essai navigateur piloté par les ids existants + test statique des ids | le plus simple, sans toucher au HTML | oui |
| Interface lancée depuis `src`, `--pyz` en option | quotidien / vérification de la livraison | oui |
| Le scénario Règles enregistre vraiment, sur une copie des profils | cœur de l'onglet ; `profiles/` jamais écrit (empreintes) | oui |
| Trajectoires : Canvas 2D accepté | la VM et WSL tournent en Canvas 2D | oui |
| Captures commitées dans `docs/captures/`, plafonnées et testées | doc lisible ; binaires dans l'historique, d'où les plafonds | oui (`git rm`) |
| §10 déplacé dans le nouveau guide (résumé + lien) | une seule source | oui |

## Points laissés de côté
- Annexe 6 (doc) faite en partie : BACKLOG, CLAUDE.md, règle python ; le passage de l'agent `docs` n'a pas été fait.
- Captures : celle de l'export montre l'avertissement « dossier temporaire en mémoire (tmpfs) » de WSL (sans gravité ;
  à refaire avec un `--tmp-dir` sur disque si gênant).
- Dossier `screenshot/` non suivi à la racine : ni commité, ni supprimé, ni ignoré (à l'utilisateur de décider).
- Seconde relecture du gardien après ses corrections non faite (corrections limitées à `scripts/` et au guide).
- `commande_profils` ne réutilise pas `raison_sans_profil` (textes voisins, sortie différente : liste des dossiers).

## Résultat
| Commit | Contenu |
|---|---|
| 1d41441 | suggestions de la relecture des commits du soir (nom avant chemin, `O_NOFOLLOW`, test d'échec d'écriture) |
| fb94060 | statiques lus une fois au démarrage, « installation incomplète » (code 70) |
| 831c9ad | avertissements au lancement et en bandeau (Python, `ANALYSEUR_LOGS_PROFILS`) |
| 2d7a8be | `scripts/cdp.py`, `scripts/essai_navigateur.py`, tests sans Chrome |
| 9e005c8 | captures du guide (`docs/captures/`, 6 PNG, 955 Ko) |
| 3d2ad3d | `docs/guide-interface.md`, §10 réduit, guide et captures dans `dist/essai-vm/` |
| a858f53 | BACKLOG, CLAUDE.md, règle python |
| f164ad3 | corrections de la relecture du gardien (tubes fermés, délai de démarrage, tests de lancement) |

Vérifications : `scripts/check.py` vert (1797 tests, Python 3.12.7) ; `scripts/essai_navigateur.py` : 20 constats OK,
trois passages de suite (Chrome 159 sans fenêtre, WSL, Canvas 2D). Rien n'est essayé sur la VM.

Fusion : `git switch interface-preanalyse && git merge auto/annexes-interface` (relire avant :
`git diff interface-preanalyse...auto/annexes-interface`).

## Risques
- Scénarios du navigateur instables si les attentes sont trop courtes : attentes par sondage, jamais de délai fixe.
- Captures : données fictives seulement, aucun chemin personnel visible.
- Tout est essayé sous WSL (Chrome sans fenêtre), pas sur la VM.

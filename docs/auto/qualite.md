# Mise à niveau, lots 2 à 8 (mode autonome, 2026-12-26)

Idée : corriger les bugs B1 à B10 de l'audit validé le 2026-12-26, puis la structure et la documentation. Un commit
par sujet ; pour un bug, un test qui échoue avant la correction.

## Décisions prises à la place de l'utilisateur

| Décision | Raison | Réversible ? |
|---|---|---|
| B4 : une entité qui dépasse `max_points` à cause de ses coupures garde les `max_points // 16` premiers morceaux ; la suite est raccordée en un seul, et c'est signalé | La mémoire bornée n'est pas négociable. Avec 16, la fin garde au moins la moitié des points. Une entité qui tenait dans la limite ne change pas | Oui |
| B3 : dans un export, un octet non UTF-8 d'un nom de fichier devient `?` | L'export doit s'ouvrir partout ; la CLI fait déjà ainsi sur la sortie standard. Le chemin qui sert à ouvrir le fichier n'est jamais modifié | Oui |
| S3 : ne pas regrouper les paramètres d'`Analyse` et de `traiter_fichier` | Options nommées, exclusivité déjà contrôlée : beaucoup d'appelants touchés pour un gain modeste | Oui |
| S1 : découper `config.py` en `modele`, `validation` et `config`, par déplacement pur | Prévu au backlog (M3) ; les imports existants restent valables | Oui |

## Laissé de côté (noté au backlog)

- Ligne unique de plusieurs Go sans fin de ligne : toujours pas annulable (B2).
- Ctrl+C pendant le lancement d'un processus fils (B10 ne traite que SIGTERM et SIGHUP).
- Découpage de `cli.py` (S2) et style du JavaScript (S4) : le risque dépasse le gain, comme annoncé dans le plan.

## Livré

B1 à B10, S1 et la documentation (`CLAUDE.md` court, `docs/architecture.md`, `docs/decisions.md`, README). En plus :
une attente sans fin possible quand le démarrage des processus fils échoue (`parallele.executer`), et `--pyz` avec un
chemin relatif dans l'essai Chrome.

Test existant modifié : `test_trop_de_segments` figeait le dépassement de `max_points` (B4) ; il vérifie maintenant la
borne. Relecture `gardien` : aucun bloquant ; ses deux remarques sont couvertes par des tests.

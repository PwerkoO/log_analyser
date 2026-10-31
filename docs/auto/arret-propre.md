# Auto : arrêt propre et nettoyage

Branche `auto/arret-propre`. Tickets du BACKLOG (section « Audit du code ») : C1, I1, I2, M12.

## Idée
Quel que soit l'arrêt (Ctrl+C, `SIGTERM`, `SIGHUP` à la coupure de MobaXterm, bug, fils bloqué), l'outil rend la main dans un délai borné, ne laisse pas de dossier `analyseur-logs-*` (ou le supprime au lancement suivant) et n'affiche jamais de trace brute. Aucune clé de profil nouvelle.

## Plan (un commit par étape)
1. CLI : filet d'erreurs internes (I2) : `CODE_INTERNE = 70`, option `--debug` sur chaque sous-commande, `check` protégé, `MemoryError` à message dédié, codes dans l'aide.
2. Suites : avertir si le dossier temporaire reste (M12) : `DossierSession.fermer()` rend un message, `Analyse(avertir=)`.
3. Suites : fichier `pid` (pid, début du processus lu dans `/proc`, hôte) et `purger_orphelins` appelé au début de `Analyse.lire()` (C1, partie 1).
4. CLI : `signaux.py` (`ArretSignal(BaseException)`), `SIGTERM`/`SIGHUP` -> nettoyage normal, codes 128 + n (C1, partie 2).
5. Parallèle : `ctx.Process` explicites, délai de grâce puis `terminate()` puis `kill()`, fils qui ignorent `SIGINT`/`SIGHUP` et surveillent `getppid()` (I1).
6. Docs : BACKLOG, tableau des codes de `docs/grammaire.md`.

Tests : `test_signaux.py` (dans le processus et sous-processus + FIFO), `test_suites.py`, `test_ordre.py`, `test_parallele.py`, `test_cli.py`. Exécution aussi sous Python 3.9.24.

## Décisions prises à la place de l'utilisateur
| # | Décision | Raison | Réversible ? |
|---|---|---|---|
| 1 | Code de sortie après signal : 128 + n (129, 143) | Convention des shells, cohérent avec 130 | Oui |
| 2 | Délai de grâce 3 s, `terminate()`, 1 s, `kill()` ; constantes de module | Le plus simple | Oui |
| 3 | Purge automatique au début de `Analyse.lire()`, signalée dans le bilan ; pas de commande `clean` | C1 le demande ; `--tmp-dir` partagé possible | Oui |
| 4 | Dossier sans `pid` supprimé s'il a plus de 24 h et appartient à l'utilisateur | Couvre les orphelins existants sans toucher un dossier en création | Oui |
| 5 | Second signal pendant le nettoyage ignoré | Un nettoyage interrompu recrée des orphelins | Oui |
| 6 | `--debug` sur chaque sous-commande, pas de variable d'environnement | Demande d'I2 ; I11 le reprendra | Oui |
| 7 | Pas de fichier de trace sans `--debug` | Hors périmètre (`--log` = I11) | Oui |
| 8 | Fils : ignorent `SIGHUP`/`SIGINT`, `SIGTERM` par défaut, surveillent `getppid()` | Un seul point de décision : le parent | Oui |
| 9 | `MemoryError` : code 70, message dédié | Pas de trace brute ; code distinct = M16 | Oui |
| 10 | Message M12 : chemin + « sera retiré au prochain lancement », jamais de `rm` | Renvoie à la purge automatique | Oui |

## Points laissés de côté
- Commande `analyseur-logs clean`.
- `--log` / journal (I11), révision des codes de sortie (M16).

## Risques (à relire)
- `signal.signal` seulement dans le thread principal : installation dans la CLI, jamais dans `Analyse` (future GUI en thread, annulation par `Event`).
- `ArretSignal` ne doit être avalé par aucun `except BaseException` / `except:`.
- Réécriture de `parallele` : ordre des résultats, exceptions picklables, fils mort sans message (jamais d'attente infinie), mode `spawn`, 3.9.
- Purge : ne jamais supprimer un dossier vivant, d'un autre hôte, ni sans le préfixe `analyseur-logs-`.
- Fils en état D sur partage gelé, `rmtree` bloquant avec second signal ignoré : à documenter.

## Livré
Six commits sur `auto/arret-propre` : filet d'erreurs internes (code 70, `--debug`), avertissement si le dossier temporaire reste, fichier `pid` et purge des orphelins, `signaux.py`, `parallele` à processus explicites avec délai de grâce, corrections de la relecture du `gardien` (aucun bloquant). 1097 tests, sous Python 3.14 et sous 3.9.24.

## Reste / à vérifier
- Un fils tué de l'extérieur (OOM) pendant l'envoi d'un très gros résultat peut laisser un message partiel dans la file des résultats : la lecture du parent pourrait alors bloquer (remède : un `Pipe` par fils et `connection.wait`). Après un `terminate()` du parent lui-même, ce cas est écarté.
- Fils en état D (partage Windows gelé) : ni `terminate()` ni `kill()` n'aboutissent ; l'avertissement « impossible à arrêter » est affiché. À vérifier sur la VM.
- Lignes d'appel `Analyse(...)` de `cli.py` un peu longues (cosmétique).

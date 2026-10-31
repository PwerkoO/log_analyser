# Analyseur de logs

Outil en ligne de commande, Python 3.9 sans dépendance, qui analyse de gros fichiers `.log` selon des règles de parsing décrites en JSON. Projet en cours de réalisation (sous-commandes `check` et `search` disponibles) : voir `docs/idee.md`, `BACKLOG.md` et `CLAUDE.md`.

Utilisation sans installation : `./analyseur-logs <commande> ...` (par exemple `./analyseur-logs check profiles/exemple.json`), ou `PYTHONPATH=src python3 -m analyseur_logs ...`.

import sys

from analyseur_logs.cli import main

if __name__ == "__main__":  # garde indispensable : un processus fils (spawn) réimporte ce module
    sys.exit(main())

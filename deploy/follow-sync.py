#!/usr/bin/env python3
"""Affiche en direct les logs d'un pod de synchronisation, jusqu'à sa suppression (synchro
réussie) ou son arrêt. Sans SSH : flux de logs de l'API RunPod.

Usage :
  ./follow-sync.py [POD_ID] [--env FICHIER]

Sans POD_ID : le plus récent des pods nommés SYNC_POD_NAME (comfy-volume-sync). Ctrl+C arrête
le suivi, pas le pod. Code de sortie : 1 si la synchro est incomplète.
"""
import argparse
import sys

import lib


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pod_id", nargs="?", help="défaut : le dernier pod comfy-volume-sync")
    parser.add_argument("--env", default=lib.DEFAULT_ENV_FILE, help="fichier d'environnement")
    args = parser.parse_args()

    env = lib.setup(args.env)
    pod = lib.find_pod(env, args.pod_id)
    if not pod:
        what = f"Pod {args.pod_id} introuvable" if args.pod_id else \
            f"Aucun pod {env.get('SYNC_POD_NAME', 'comfy-volume-sync')} en cours"
        sys.exit(f"!! {what} (déjà supprimé ?). Journal des synchros : /runpod-volume/logs/")
    sys.exit(1 if lib.follow(env, pod["id"]) == "failure" else 0)


if __name__ == "__main__":
    main()

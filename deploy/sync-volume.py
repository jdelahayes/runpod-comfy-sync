#!/usr/bin/env python3
"""Crée un pod CPU (sans GPU) qui remplit le volume RunPod avec les profils demandés, puis
s'arrête ou se supprime tout seul (ON_SUCCESS, ON_FAILURE).

Usage :
  ./sync-volume.py [PROFIL[,PROFIL...]] [--env FICHIER] [--update] [--follow] [--dry-run]

Sans profil en argument : COMFY_PROFILES du fichier d'environnement. --env : un autre fichier
que deploy/.env, par exemple celui de runpod-comfy-blackwell (mêmes noms de variables).
Volume : SYNC_VOLUME_ID, sinon VOLUME_ID (volume global ou network volume), sinon le seul
volume du compte. Datacenters : SYNC_DATA_CENTER_IDS (conseillé : le débit vers Hugging Face
en dépend). Bibliothèque standard uniquement (API REST v2 de RunPod).
"""
import argparse
import json
import sys

import lib


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("profiles", nargs="?", help="défaut : COMFY_PROFILES du fichier d'environnement")
    parser.add_argument("--env", default=lib.DEFAULT_ENV_FILE, help="fichier d'environnement")
    parser.add_argument("--update", action="store_true",
                        help="met aussi à jour ce qui a changé à la source (sync --update)")
    parser.add_argument("--follow", action="store_true",
                        help="affiche ensuite les logs du pod en direct, jusqu'à sa fin (comme follow-sync.py)")
    parser.add_argument("--dry-run", action="store_true", help="affiche la requête sans créer le pod")
    parser.add_argument("--force", action="store_true",
                        help="crée le pod même si un autre pod de synchronisation tourne déjà")
    args = parser.parse_args()

    env = lib.setup(args.env)
    profiles = args.profiles or env.get("COMFY_PROFILES")
    if not profiles:
        sys.exit(f"!! Aucun profil : en argument, ou COMFY_PROFILES dans {env.path}")
    mounts, volume_label = lib.volume_mounts(env)

    flavor = env.get("SYNC_CPU_FLAVOR", "cpu3c")
    vcpus = int(env.get("SYNC_VCPU", "8"))
    disk = int(env.get("SYNC_CONTAINER_DISK_GB", "80"))
    machine = lib.check_machine(env, flavor, vcpus, disk)
    if not args.dry_run:
        lib.check_no_running_pod(env, args.force)

    sync_args = " ".join(filter(None, [env.get("SYNC_ARGS"), "--update" if args.update else ""]))
    variables = {k: v for k, v in lib.pod_env(env, profiles, sync_args).items() if v}
    body = lib.create_pod(env, variables, flavor, vcpus, disk, mounts)
    template_id = env.get("SYNC_TEMPLATE_ID")

    print(f">> Pod CPU de synchronisation : {profiles}" + (f" ({sync_args})" if sync_args else ""))
    print(f"   {machine} ; volume {volume_label}" + (f" ; template {template_id}" if template_id else "")
          + f" ; datacenter : {', '.join(body.get('dataCenterIds', [])) or 'au choix de RunPod (SYNC_DATA_CENTER_IDS)'}")
    if args.dry_run:
        print(json.dumps({**body, "env": {k: v for k, v in variables.items()}}, ensure_ascii=False, indent=1))
        return
    pod = lib.api(env, "POST", "/pods", body) or {}
    pod_id = pod.get("id", "?")
    print(f">> Pod {pod_id} créé ({pod.get('dataCenterId') or 'datacenter choisi par RunPod'}).")
    print(f"   En fin de synchro : {variables['ON_SUCCESS']} si tout est installé, "
          f"{variables['ON_FAILURE']} sinon. Journal sur le volume : /runpod-volume/logs/sync-*.log")
    if args.follow:
        sys.exit(1 if lib.follow(env, pod_id) == "failure" else 0)
    print(f"   Suivi : ./follow-sync.py {pod_id}" + (f" --env {args.env}" if str(args.env) != str(lib.DEFAULT_ENV_FILE) else "")
          + ", ou l'onglet Logs du pod dans la console RunPod.")


if __name__ == "__main__":
    main()

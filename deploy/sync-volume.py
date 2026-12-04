#!/usr/bin/env python3
"""Crée un pod CPU (sans GPU) qui remplit le volume RunPod avec les profils demandés, puis
s'arrête ou se supprime tout seul (ON_SUCCESS, ON_FAILURE).

Usage :
  ./sync-volume.py [PROFIL[,PROFIL...]] [--env FICHIER] [--update]

Sans profil en argument : COMFY_PROFILES du fichier d'environnement. --env : un autre fichier
que deploy/.env, par exemple celui de runpod-comfy-blackwell (mêmes noms de variables).
Bibliothèque standard + runpodctl uniquement.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEPLOY_DIR = Path(__file__).resolve().parent
DEFAULT_IMAGE = "ghcr.io/jdelahayes/runpod-comfy-sync:latest"


def read_env(path):
    if not path.is_file():
        sys.exit(f"!! {path} introuvable. Copie deploy/env.example vers deploy/.env et complète-le.")
    pairs = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        pairs[key.strip()] = value
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("profiles", nargs="?", help="défaut : COMFY_PROFILES du fichier d'environnement")
    parser.add_argument("--env", type=Path, default=DEPLOY_DIR / ".env", help="fichier d'environnement")
    parser.add_argument("--update", action="store_true",
                        help="met aussi à jour ce qui a changé à la source (sync --update)")
    args = parser.parse_args()

    env = read_env(args.env)
    get = lambda key, default="": env.get(key) or default  # noqa: E731
    if shutil.which("runpodctl") is None:
        sys.exit("!! runpodctl introuvable. Installe-le : https://github.com/runpod/runpodctl")
    for key in ("RUNPOD_API_KEY", "VOLUME_ID"):
        if not get(key):
            sys.exit(f"!! {key} manquant dans {args.env}")
    profiles = args.profiles or get("COMFY_PROFILES")
    if not profiles:
        sys.exit(f"!! Aucun profil : en argument, ou COMFY_PROFILES dans {args.env}")

    sync_args = " ".join(filter(None, [get("SYNC_ARGS"), "--update" if args.update else ""]))
    # Les tokens ne sont jamais passés en clair : secrets RunPod (ceux de runpod-comfy-blackwell,
    # créés par son deploy/10-create-or-update-secrets.py), substitués au démarrage du pod.
    pod_env = {
        "COMFY_PROFILES": profiles,
        "COMFY_PROFILES_CONFIG": get("COMFY_PROFILES_CONFIG"),
        "COMFY_PROFILES_URL": get("COMFY_PROFILES_URL"),
        "COMFYUI_PROFILES_REF": get("COMFYUI_PROFILES_REF"),
        "ON_SUCCESS": get("ON_SUCCESS", "terminate"),
        "ON_FAILURE": get("ON_FAILURE", "stop"),
        "SYNC_ARGS": sync_args,
        "HF_TOKEN": "{{ RUNPOD_SECRET_hf_token }}",
        "CIVITAI_TOKEN": "{{ RUNPOD_SECRET_civitai_token }}",
        "GDRIVE_ZIP_PASSWORD": "{{ RUNPOD_SECRET_gdrive_zip_password }}",
    }
    pod_env = {k: v for k, v in pod_env.items() if v}

    cmd = ["runpodctl", "pod", "create",
           "--compute-type", "CPU",
           "--name", get("SYNC_POD_NAME", "comfy-volume-sync"),
           "--image", get("SYNC_IMAGE", DEFAULT_IMAGE),
           "--container-disk-in-gb", get("SYNC_CONTAINER_DISK_GB", "80"),
           "--network-volume-id", get("VOLUME_ID"),
           "--volume-mount-path", get("VOLUME_MOUNT_PATH", "/runpod-volume"),
           "--ports", "22/tcp",
           "--env", json.dumps(pod_env),
           "-o", "json"]
    if get("DATA_CENTER_ID"):
        cmd += ["--data-center-ids", get("DATA_CENTER_ID")]

    print(f">> Pod CPU de synchronisation : {profiles}" + (f" ({sync_args})" if sync_args else ""))
    result = subprocess.run(cmd, capture_output=True, text=True,
                            env={**os.environ, "RUNPOD_API_KEY": get("RUNPOD_API_KEY")})
    if result.returncode != 0:
        sys.exit(f"!! Échec de runpodctl pod create :\n{result.stderr or result.stdout}")
    pod = json.loads(result.stdout)
    pod_id = pod.get("id", "?")
    print(f">> Pod {pod_id} créé ({pod.get('machine', {}).get('dataCenterId', '') or 'datacenter du volume'}).")
    print(f"   Suivi : onglet Logs du pod dans la console RunPod, ou ssh root@... (runpodctl pod get {pod_id}).")
    print("   Journal complet sur le volume : /runpod-volume/logs/sync-*.log")
    print(f"   En fin de synchro : {pod_env['ON_SUCCESS']} si tout est installé, {pod_env['ON_FAILURE']} sinon.")


if __name__ == "__main__":
    main()

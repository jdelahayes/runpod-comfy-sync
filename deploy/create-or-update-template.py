#!/usr/bin/env python3
"""Crée le template RunPod de l'image de synchronisation, ou le met à jour s'il existe déjà
(SYNC_TEMPLATE_ID, sinon recherché par nom parmi tes templates). Depuis la console RunPod :
Deploy -> CPU, ce template, le volume global, puis COMFY_PROFILES à renseigner si besoin.

Usage :
  ./create-or-update-template.py [--env FICHIER]

Le template reprend les variables du fichier d'environnement (COMFY_PROFILES, ON_SUCCESS...),
modifiables à chaque déploiement ; les tokens viennent des secrets RunPod. Le volume n'en fait
pas partie (un template ne monte pas de volume réseau ou global) : il se choisit au déploiement.
L'ID du template est enregistré dans ce fichier (SYNC_TEMPLATE_ID), puis utilisé par
sync-volume.py.
"""
import argparse
import json
import sys

import lib


def find_template_id(env, name):
    templates = (lib.api(env, "GET", "/templates") or {}).get("templates") or []
    for template in templates:
        if template.get("name") == name and not template.get("public"):
            return template["id"]
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", default=lib.DEFAULT_ENV_FILE, help="fichier d'environnement")
    args = parser.parse_args()

    env = lib.setup(args.env)
    name = env.get("SYNC_TEMPLATE_NAME", "comfy-volume-sync")
    body = {
        "name": name,
        "image": env.get("SYNC_IMAGE", lib.DEFAULT_IMAGE),
        "category": "CPU",
        "disk": int(env.get("SYNC_CONTAINER_DISK_GB", "80")),
        "ports": ["22/tcp"],
        "env": lib.pod_env(env),
        "startSsh": True,
        "startJupyter": False,
    }

    template_id = env.get("SYNC_TEMPLATE_ID")
    if not template_id:
        print(f">> Recherche d'un template existant nommé '{name}'...")
        template_id = find_template_id(env, name)

    if template_id:
        print(f">> Mise à jour du template {name} ({template_id})")
        out = lib.api(env, "PATCH", f"/templates/{template_id}", body)
    else:
        print(f">> Aucun template '{name}' trouvé : création")
        out = lib.api(env, "POST", "/templates", {**body, "serverless": False, "public": False})
    print(json.dumps({k: (out or {}).get(k) for k in ("id", "name", "image", "disk", "ports")},
                     ensure_ascii=False))

    new_id = (out or {}).get("id") or template_id
    if not new_id:
        sys.exit(f"!! ID du template introuvable dans la réponse : reporte-le dans {env.path} "
                 "(SYNC_TEMPLATE_ID=...).")
    if new_id != env.get("SYNC_TEMPLATE_ID"):
        env.save("SYNC_TEMPLATE_ID", new_id)
        print(f">> SYNC_TEMPLATE_ID={new_id} enregistré dans {env.path}")
    print(">> Utilisable via ./sync-volume.py, ou dans la console RunPod : Deploy -> CPU, template "
          f"'{name}', avec le volume global monté sur {env.get('VOLUME_MOUNT_PATH', lib.DEFAULT_MOUNT_PATH)}.")


if __name__ == "__main__":
    main()

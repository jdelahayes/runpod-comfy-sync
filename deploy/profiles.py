#!/usr/bin/env python3
"""Liste, détaille ou désinstalle les profils du volume, depuis un petit pod CPU éphémère : le
fichier de profils et le manifeste de comfyui-profiles sont sur le volume, la commande tourne
donc sur un pod qui le monte, puis le pod se supprime. Sortie affichée en direct.

Usage :
  ./profiles.py list                                  # profils, taille, état sur le volume
  ./profiles.py show PROFIL[,PROFIL...]               # contenu et ce qui est déjà installé
  ./profiles.py uninstall PROFIL[,...] --dry-run      # ce qui serait supprimé
  ./profiles.py uninstall PROFIL[,...] [--with-extends] [--yes]
  ./profiles.py orphans                               # installé par le gestionnaire, plus déclaré
Options communes : --env FICHIER, --no-follow, --force.

uninstall supprime du volume les modèles, workflows et custom nodes des profils, sauf ceux
encore utilisés par un autre profil installé ou non installés par le gestionnaire (voir
comfyui-profiles). Compter environ une minute avant la sortie : création du pod et
téléchargement de l'image.
"""
import argparse
import json
import sys

import lib


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--env", default=lib.DEFAULT_ENV_FILE, help="fichier d'environnement")
    common.add_argument("--no-follow", action="store_true", help="crée le pod sans afficher ses logs")
    common.add_argument("--force", action="store_true",
                        help="crée le pod même si un autre pod de synchronisation tourne déjà")
    common.add_argument("--dry-run-pod", action="store_true", help=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", parents=[common], help="profils et leur état sur le volume")
    show = sub.add_parser("show", parents=[common], help="contenu d'un profil et ce qui est installé")
    show.add_argument("profiles")
    uninstall = sub.add_parser("uninstall", parents=[common], help="supprime les fichiers des profils du volume")
    uninstall.add_argument("profiles")
    uninstall.add_argument("--with-extends", action="store_true",
                           help="aussi les profils dont ils héritent")
    uninstall.add_argument("--dry-run", action="store_true", help="affiche ce qui serait supprimé")
    uninstall.add_argument("--yes", "-y", action="store_true", help="sans demander de confirmation")
    sub.add_parser("orphans", parents=[common], help="installé par le gestionnaire, déclaré par aucun profil")
    args = parser.parse_args()

    command = [args.command]
    if args.command in ("show", "uninstall"):
        # Une variante peut s'écrire "krea2-raw[int8, bf16]" : sans espace, la commande reste un
        # seul mot pour le pod.
        command.append(args.profiles.replace(" ", ""))
    if args.command == "uninstall":
        command += [flag for flag, on in (("--with-extends", args.with_extends),
                                          ("--dry-run", args.dry_run)) if on]
        if not args.dry_run and not args.yes and not args.dry_run_pod:
            answer = input(f"Supprimer du volume les fichiers de {args.profiles}"
                           + (" et des profils dont ils héritent" if args.with_extends else "")
                           + " ? (conseil : --dry-run d'abord) [y/N] ")
            if answer.strip().lower() != "y":
                sys.exit("Annulé.")

    env = lib.setup(args.env)
    mounts, volume_label = lib.volume_mounts(env)
    # Petit pod : rien à télécharger, juste la commande sur le volume.
    flavor = env.get("SYNC_CPU_FLAVOR", "cpu3c")
    vcpus = int(env.get("PROFILES_VCPU", "2"))
    disk = int(env.get("PROFILES_CONTAINER_DISK_GB", "10"))
    machine = lib.check_machine(env, flavor, vcpus, disk)
    if not args.dry_run_pod:
        lib.check_no_running_pod(env, args.force)

    variables = lib.pod_env(env, sync_args="")
    # COMFY_PROFILES gardé : list marque les profils installés au démarrage du pod ComfyUI, et
    # uninstall prévient qu'ils y seront réinstallés. Le journal reste sur le volume : le pod est
    # supprimé même en cas d'échec.
    variables.update(PROFILES_COMMAND=" ".join(command), ON_SUCCESS="terminate",
                     ON_FAILURE=env.get("PROFILES_ON_FAILURE", "terminate"))
    variables = {k: v for k, v in variables.items() if v}
    body = lib.create_pod(env, variables, flavor, vcpus, disk, mounts)

    print(f">> comfy_profiles.py {variables['PROFILES_COMMAND']} sur le volume {volume_label} ({machine})")
    if args.dry_run_pod:
        print(json.dumps(body, ensure_ascii=False, indent=1))
        return
    pod = lib.api(env, "POST", "/pods", body) or {}
    pod_id = pod.get("id", "?")
    print(f">> Pod {pod_id} créé : sortie dans environ une minute (démarrage du pod).")
    if args.no_follow:
        print(f"   Suivi : ./follow-sync.py {pod_id}, ou /runpod-volume/logs/{args.command}-*.log")
        return
    sys.exit(1 if lib.follow(env, pod_id) == "failure" else 0)


if __name__ == "__main__":
    main()

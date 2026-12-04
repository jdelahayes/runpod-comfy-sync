#!/usr/bin/env bash
# Point d'entrée du pod de synchronisation : installe sur le volume global ce qui manque pour les
# profils de COMFY_PROFILES (modèles, custom nodes, workflows), puis arrête ou supprime le pod
# (ON_SUCCESS, ON_FAILURE). Journal complet sur le volume : /runpod-volume/logs/sync-*.log.
#
# Les chemins sont exactement ceux du pod ComfyUI (runpod-comfy-blackwell) : /workspace/ComfyUI
# avec models/ et user/ liés au volume, custom nodes dans /runpod-volume/custom_nodes. Le
# manifeste de comfyui-profiles (user/__comfy_profiles/installed.json) note des chemins absolus :
# ce qui est installé ici est ainsi reconnu par le pod ComfyUI comme installé par le gestionnaire
# (mise à jour, désinstallation).
set -euo pipefail

COMFY_HOME="${COMFY_HOME:-/workspace/ComfyUI}"
MODELS_VOLUME_DIR="${MODELS_VOLUME_DIR:-/runpod-volume/models}"
MOUNT_POINT="$(dirname "$MODELS_VOLUME_DIR")"
COMFY_PROFILES_SEED="${COMFY_PROFILES_SEED:-/opt/scripts/profiles.json}"
COMFY_PROFILES_URL="${COMFY_PROFILES_URL:-https://github.com/jdelahayes/comfyui-profiles-repo/raw/refs/heads/main/profiles.json}"
PLUGIN_DIR=/opt/comfyui-profiles
ON_SUCCESS="${ON_SUCCESS:-terminate}"
ON_FAILURE="${ON_FAILURE:-stop}"
export COMFY_HOME COMFY_PROFILES_SEED COMFY_PROFILES_URL

# --- SSH (pattern standard RunPod) : suivre la synchro ou la relancer à la main ---
setup_ssh() {
  mkdir -p /var/run/sshd ~/.ssh
  chmod 700 ~/.ssh
  if [[ -n "${PUBLIC_KEY:-}" ]]; then
    echo "$PUBLIC_KEY" >> ~/.ssh/authorized_keys
    chmod 600 ~/.ssh/authorized_keys
  fi
  ssh-keygen -A >/dev/null
  /usr/sbin/sshd
}

# --- Même arborescence que le pod ComfyUI ---
# models/ et user/ (profils édités dans le panneau, manifeste) sont des liens vers le volume ;
# custom_nodes/ reste local : les liens que le gestionnaire y crée ne servent qu'à ce conteneur,
# le pod ComfyUI recrée les siens.
link_volume_dirs() {
  mkdir -p "$MODELS_VOLUME_DIR" "${MOUNT_POINT}/user" "${COMFY_HOME}/custom_nodes"
  ln -sfn "$MODELS_VOLUME_DIR" "${COMFY_HOME}/models"
  ln -sfn "${MOUNT_POINT}/user" "${COMFY_HOME}/user"
  export COMFY_PROFILES_NODES_STORE="${COMFY_PROFILES_NODES_STORE:-${MOUNT_POINT}/custom_nodes}"
  # Téléchargements Hugging Face sur le disque du conteneur : écrits une seule fois sur le volume.
  # Un fichier trop gros pour ce disque (CONTAINER_DISK_GB) passe par models/.staging.
  export COMFY_PROFILES_HF_STAGING="${COMFY_PROFILES_HF_STAGING:-/workspace/.hf-staging}"
  # Mode haute performance de Xet coupé par défaut : avec plusieurs téléchargements à la fois, il
  # dépasse la RAM d'un petit pod CPU (2 Go par vCPU en cpu3c) et le système tue les
  # téléchargements (code -9). Un réglage enregistré depuis le panneau Profils prime sur cette
  # variable ; comfyui-profiles >= 0.15.7 relance alors sans ce mode un téléchargement tué.
  export HF_XET_HIGH_PERFORMANCE="${HF_XET_HIGH_PERFORMANCE:-0}"
}

# --- comfyui-profiles, cloné sur le disque du conteneur (pas sur le volume : ni git ni chmod à
# contourner, et la copie du pod ComfyUI n'est pas touchée) ---
install_profiles_plugin() {
  local repo="${COMFYUI_PROFILES_REPO:-https://github.com/jdelahayes/comfyui-profiles.git}"
  local ref="${COMFYUI_PROFILES_REF:-latest}"
  if [[ "$ref" == latest ]]; then
    ref=$(timeout 30 git ls-remote --tags --refs "$repo" 'v*' \
            | sed 's|.*refs/tags/||' | sort -V | tail -n 1) || true
  fi
  if [[ -z "$ref" ]]; then
    echo "!! comfyui-profiles : aucune version trouvée sur ${repo} (GitHub injoignable ?)."
    return 1
  fi
  rm -rf "$PLUGIN_DIR"
  if ! timeout 120 git -c advice.detachedHead=false clone -q --depth 1 --branch "$ref" "$repo" "$PLUGIN_DIR"; then
    echo "!! Échec du clone de comfyui-profiles (${ref})."
    return 1
  fi
  echo ">> comfyui-profiles ${ref} : $(git -C "$PLUGIN_DIR" log -1 --format='%h %s')"
  mkdir -p /opt/scripts
  printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$(command -v python)" "${PLUGIN_DIR}/comfy_profiles.py" \
    > /opt/scripts/comfy_profiles.py
  chmod +x /opt/scripts/comfy_profiles.py
}

# --- Modèle de profils (COMFY_PROFILES_SEED), comme sur le pod ComfyUI ---
# Téléchargé depuis COMFY_PROFILES_URL et validé ; copie de secours sur le volume
# (cache/profiles.json), partagée avec le pod ComfyUI. Copies en Python : le volume refuse chmod.
fetch_profiles_seed() {
  mkdir -p "$(dirname "$COMFY_PROFILES_SEED")"
  echo ">> Récupération des profils : ${COMFY_PROFILES_URL}"
  python - "$COMFY_PROFILES_URL" "$COMFY_PROFILES_SEED" "${MOUNT_POINT}/cache/profiles.json" <<'PY'
import json, os, shutil, sys, urllib.request
url, seed, cache = sys.argv[1:4]
try:
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = resp.read()
    json.loads(data)
except Exception as e:
    print(f">> {url} : {e}")
    if os.path.isfile(cache):
        print(f">> Échec du téléchargement : copie du volume utilisée ({cache}).")
        shutil.copyfile(cache, seed)
    else:
        print(">> Échec du téléchargement et aucune copie sur le volume : pas de modèle de profils.")
    sys.exit()
with open(seed, "wb") as f:
    f.write(data)
os.makedirs(os.path.dirname(cache), exist_ok=True)
shutil.copyfile(seed, cache)
PY
}

# Variables visibles dans les sessions SSH (lues par pam_env), pour relancer la synchro à la main.
persist_env() {
  for var in HF_TOKEN CIVITAI_TOKEN GDRIVE_ZIP_PASSWORD COMFY_HOME MODELS_VOLUME_DIR \
             COMFY_PROFILES COMFY_PROFILES_CONFIG COMFY_PROFILES_SEED COMFY_PROFILES_URL \
             COMFY_PROFILES_NODES_STORE COMFY_PROFILES_HF_STAGING COMFY_PROFILES_SKIP_DEPS \
             HF_HUB_DISABLE_XET HF_XET_HIGH_PERFORMANCE; do
    if [[ -n "${!var:-}" ]]; then
      sed -i "/^${var}=/d" /etc/environment
      echo "${var}=${!var}" >> /etc/environment
    fi
  done
}

# --- Fin : arrêt (stop) ou suppression (terminate) du pod par l'API RunPod ---
# RUNPOD_API_KEY et RUNPOD_POD_ID sont injectés par RunPod dans chaque pod (clé limitée au pod).
# idle : le pod reste allumé (SSH, logs), et facturé.
finish() {
  local action="$1"
  case "$action" in
    idle) echo ">> Pod laissé allumé (idle) : pense à l'arrêter."; exec sleep infinity ;;
    stop|terminate) ;;
    *) echo "!! Action de fin inconnue : ${action} (stop, terminate ou idle) : pod laissé allumé."
       exec sleep infinity ;;
  esac
  if [[ -z "${RUNPOD_POD_ID:-}" || -z "${RUNPOD_API_KEY:-}" ]]; then
    echo ">> Hors RunPod (RUNPOD_POD_ID ou RUNPOD_API_KEY absent) : rien à arrêter."
    exit 0
  fi
  echo ">> ${action} du pod ${RUNPOD_POD_ID}"
  if ! python - "$action" <<'PY'
import json, os, sys, urllib.error, urllib.request
action, pod = sys.argv[1], os.environ["RUNPOD_POD_ID"]
# API REST v2 : POST /v2/pods/{id}/action, {"action": "stop" | "terminate"}.
req = urllib.request.Request(
    f"https://api.runpod.io/v2/pods/{pod}/action", method="POST",
    data=json.dumps({"action": action}).encode(), headers={
    "Authorization": f"Bearer {os.environ['RUNPOD_API_KEY']}",
    "Content-Type": "application/json",
    # Cloudflare (devant l'API RunPod) rejette le User-Agent par défaut de urllib.
    "User-Agent": "runpod-comfy-sync"})
try:
    urllib.request.urlopen(req, timeout=30).close()
except urllib.error.HTTPError as e:
    sys.exit(f"!! API RunPod : HTTP {e.code} {e.read().decode(errors='replace')[:300]}")
except OSError as e:
    sys.exit(f"!! API RunPod : {e}")
PY
  then
    echo "!! ${action} impossible : pod laissé allumé, à arrêter depuis la console RunPod."
  fi
  # Le pod s'arrête de l'extérieur : on attend sans relancer quoi que ce soit.
  exec sleep infinity
}

echo ">> Image runpod-comfy-sync ${IMAGE_VERSION:-dev}"
setup_ssh

# Une commande explicite (ex: `docker run image bash`) prend le pas sur la synchro.
if [[ "$#" -gt 0 ]]; then
  exec "$@"
fi

if [[ ! -d "$MOUNT_POINT" ]]; then
  echo "!! Aucun volume monté sur ${MOUNT_POINT} : rien à remplir."
  finish "$ON_FAILURE"
fi
# PROFILES_COMMAND : une autre commande de comfy_profiles.py que sync, sur le volume, ex. "list",
# "show minimax-h3-all", "uninstall krea2-turbo --dry-run", "orphans" (deploy/profiles.py). Lu
# avec read : ni expansion ni glob (les crochets des variantes restent tels quels).
command=()
if [[ -n "${PROFILES_COMMAND:-}" ]]; then
  read -r -a command <<< "$PROFILES_COMMAND"
  case "${command[0]}" in
    list|show|uninstall|orphans|where) ;;
    *) echo "!! PROFILES_COMMAND : ${command[0]} non prise en charge (list, show, uninstall, orphans, where)."
       finish "$ON_FAILURE" ;;
  esac
elif [[ -z "${COMFY_PROFILES:-}" ]]; then
  echo "!! COMFY_PROFILES vide : aucun profil à installer."
  finish "$ON_FAILURE"
fi

link_volume_dirs
install_profiles_plugin || finish "$ON_FAILURE"
fetch_profiles_seed
persist_env

mkdir -p "${MOUNT_POINT}/logs"
if [[ "${#command[@]}" -gt 0 ]]; then
  log="${MOUNT_POINT}/logs/${command[0]}-$(date -u +%Y%m%d-%H%M%S).log"
  echo ">> comfy_profiles.py ${PROFILES_COMMAND} (journal : ${log})"
  if /opt/scripts/comfy_profiles.py "${command[@]}" 2>&1 | tee "$log"; then
    echo ">> Commande terminée : ${PROFILES_COMMAND}"
    finish "$ON_SUCCESS"
  else
    echo "!! Échec de la commande : ${PROFILES_COMMAND} (voir ci-dessus ou ${log})."
    finish "$ON_FAILURE"
  fi
fi
log="${MOUNT_POINT}/logs/sync-$(date -u +%Y%m%d-%H%M%S).log"
echo ">> Synchronisation des profils : ${COMFY_PROFILES} (journal : ${log})"
# SYNC_ARGS : options de plus pour sync, ex. "--update" ou "--jobs 4".
# shellcheck disable=SC2086
if /opt/scripts/comfy_profiles.py sync ${SYNC_ARGS:-} 2>&1 | tee "$log"; then
  echo ">> Volume à jour pour ${COMFY_PROFILES}."
  finish "$ON_SUCCESS"
else
  echo "!! Synchronisation incomplète (voir ci-dessus ou ${log})."
  finish "$ON_FAILURE"
fi

"""Utilitaires partagés par les scripts deploy/*.py : fichier d'environnement et API REST v2 de
RunPod (https://api.runpod.io/v2). Bibliothèque standard uniquement : ni runpodctl ni dépendance
à installer (runpodctl 2.x appelle encore rest.runpod.io/v1, qui n'existe plus)."""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEPLOY_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_FILE = DEPLOY_DIR / ".env"
DEFAULT_IMAGE = "ghcr.io/jdelahayes/runpod-comfy-sync:latest"
DEFAULT_MOUNT_PATH = "/runpod-volume"
API = "https://api.runpod.io/v2"


class Env:
    """Fichier d'environnement (deploy/.env, ou celui de runpod-comfy-blackwell : mêmes noms)."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_file():
            sys.exit(f"!! {self.path} introuvable. Copie deploy/env.example vers deploy/.env et complète-le.")
        self.values = {}
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            self.values[key.strip()] = value

    def get(self, key, default=""):
        return self.values.get(key) or default

    def require(self, key, hint=None):
        value = self.get(key)
        if not value:
            sys.exit(f"!! {hint or f'{key} manquant dans {self.path}'}")
        return value

    def save(self, key, value):
        """Ajoute ou met à jour KEY=value, en conservant le reste du fichier."""
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
        # r+ puis truncate plutôt que le mode w : sous Windows, ouvrir en mode w un fichier caché
        # existant est refusé, et un partage Samba marque .env comme caché.
        with self.path.open("r+", encoding="utf-8", newline="") as f:
            f.write("\n".join(lines) + "\n")
            f.truncate()
        self.values[key] = value


def setup(env_file):
    env = Env(env_file)
    env.require("RUNPOD_API_KEY")
    return env


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def api(env, method, path, body=None, check=True):
    """Appel de l'API REST v2. Retourne le JSON de la réponse (None si vide). En cas d'erreur :
    quitte le script, ou lève ApiError avec check=False."""
    req = urllib.request.Request(
        API + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {env.require('RUNPOD_API_KEY')}",
                 "Content-Type": "application/json",
                 # Cloudflare (devant l'API RunPod) rejette le User-Agent par défaut de urllib.
                 "User-Agent": "runpod-comfy-sync-deploy"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        try:
            err = json.loads(detail)
            detail = "; ".join(filter(None, [err.get("detail"), *err.get("errors", [])])) or detail
        except (json.JSONDecodeError, AttributeError):
            pass
        if not check:
            raise ApiError(e.code, detail) from None
        sys.exit(f"!! API RunPod : {method} {path} -> HTTP {e.code} : {detail}")
    except OSError as e:
        if not check:
            raise ApiError(None, str(e)) from None
        sys.exit(f"!! API RunPod injoignable ({method} {path}) : {e}")
    return json.loads(data) if data else None


def volume_mounts(env):
    """Montage du volume à remplir, d'après SYNC_VOLUME_ID, sinon VOLUME_ID : volume global
    (mounts.global) ou network volume (mounts.network, même datacenter que le pod). Sans ID, le
    seul volume du compte s'il n'y en a qu'un."""
    path = env.get("VOLUME_MOUNT_PATH", DEFAULT_MOUNT_PATH)
    volume_id = env.get("SYNC_VOLUME_ID") or env.get("VOLUME_ID")
    if volume_id:
        for kind, key in (("global", "global-volumes"), ("network", "network-volumes")):
            try:
                volume = api(env, "GET", f"/{key}/{volume_id}", check=False)
            except ApiError as e:
                if e.status == 404:
                    continue
                sys.exit(f"!! API RunPod : volume {volume_id} : {e}")
            return {kind: [{"volumeId": volume_id, "path": path}]}, f"{kind} {volume.get('name', volume_id)}"
    volumes = [("global", v) for v in api(env, "GET", "/global-volumes").get("globalVolumes", [])]
    volumes += [("network", v) for v in api(env, "GET", "/network-volumes").get("networkVolumes", [])]
    listing = "\n".join(f"   - {v['id']} : {v.get('name', '')} ({kind})" for kind, v in volumes) or "   (aucun)"
    if volume_id or len(volumes) != 1:
        sys.exit(f"!! {'Volume ' + volume_id + ' introuvable' if volume_id else 'Aucun volume indiqué'}"
                 f" : renseigne SYNC_VOLUME_ID dans {env.path}. Volumes du compte :\n{listing}")
    kind, volume = volumes[0]
    return {kind: [{"volumeId": volume["id"], "path": path}]}, f"{kind} {volume.get('name', volume['id'])}"


def pod_env(env, profiles=None, sync_args=None):
    """Variables du pod de synchronisation. Les tokens ne sont jamais passés en clair : secrets
    RunPod (ceux de runpod-comfy-blackwell, créés par son deploy/10-create-or-update-secrets.py),
    substitués au démarrage du pod. Les valeurs vides prennent le défaut de entrypoint.sh."""
    return {
        "COMFY_PROFILES": env.get("COMFY_PROFILES") if profiles is None else profiles,
        "COMFY_PROFILES_CONFIG": env.get("COMFY_PROFILES_CONFIG"),
        "COMFY_PROFILES_URL": env.get("COMFY_PROFILES_URL"),
        "COMFYUI_PROFILES_REF": env.get("COMFYUI_PROFILES_REF"),
        "ON_SUCCESS": env.get("ON_SUCCESS", "terminate"),
        "ON_FAILURE": env.get("ON_FAILURE", "stop"),
        "SYNC_ARGS": env.get("SYNC_ARGS") if sync_args is None else sync_args,
        "HF_TOKEN": "{{ RUNPOD_SECRET_hf_token }}",
        "CIVITAI_TOKEN": "{{ RUNPOD_SECRET_civitai_token }}",
        "GDRIVE_ZIP_PASSWORD": "{{ RUNPOD_SECRET_gdrive_zip_password }}",
    }

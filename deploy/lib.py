"""Utilitaires partagés par les scripts deploy/*.py : fichier d'environnement et API REST v2 de
RunPod (https://api.runpod.io/v2). Bibliothèque standard uniquement : ni runpodctl ni dépendance
à installer (runpodctl 2.x appelle encore rest.runpod.io/v1, qui n'existe plus)."""
import json
import sys
import time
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


def find_pod(env, pod_id=None):
    """Le pod demandé, sinon le plus récent nommé SYNC_POD_NAME. None s'il n'existe pas."""
    if pod_id:
        try:
            return api(env, "GET", f"/pods/{pod_id}", check=False)
        except ApiError as e:
            if e.status == 404:
                return None
            sys.exit(f"!! API RunPod : pod {pod_id} : {e}")
    name = env.get("SYNC_POD_NAME", "comfy-volume-sync")
    pods = [p for p in (api(env, "GET", "/pods") or {}).get("pods") or [] if p.get("name") == name]
    return max(pods, key=lambda p: p.get("createdAt") or "", default=None)


STATUS_EVERY = 15


def follow(env, pod_id):
    """Affiche en direct les logs du conteneur du pod (API v2, Server-Sent Events) jusqu'à sa fin :
    supprimé (synchro réussie, ON_SUCCESS=terminate) ou arrêté. Reprend après une coupure sans
    répéter de ligne (Last-Event-ID). Ctrl+C arrête le suivi, pas le pod."""
    tty = sys.stdout.isatty()
    last_id = None
    outcome = None

    def ended():
        pod = find_pod(env, pod_id)
        return pod is None or pod.get("status") in ("EXITED", "TERMINATED", "ERROR")

    print(f">> Suivi des logs du pod {pod_id} (Ctrl+C : arrête le suivi, pas le pod)", flush=True)
    try:
        while True:
            pod = find_pod(env, pod_id)
            status = pod.get("status") if pod else None
            if status is None or status in ("EXITED", "TERMINATED", "ERROR"):
                break
            if status != "RUNNING":  # image en cours de téléchargement : pas encore de logs
                time.sleep(5)
                continue
            headers = {"Authorization": f"Bearer {env.require('RUNPOD_API_KEY')}",
                       "Accept": "text/event-stream", "User-Agent": "runpod-comfy-sync-deploy"}
            if last_id:
                headers["Last-Event-ID"] = last_id
            query = "" if last_id else "&tail=5000"
            req = urllib.request.Request(f"{API}/pods/{pod_id}/logs?source=container{query}",
                                         headers=headers)
            # Le flux reste ouvert (keep-alive) même après la suppression du pod : délai de
            # lecture court, et état du pod revérifié toutes les STATUS_EVERY secondes.
            checked = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    for raw in resp:
                        if time.monotonic() - checked > STATUS_EVERY:
                            checked = time.monotonic()
                            if ended():
                                break
                        line = raw.decode(errors="replace").rstrip("\n")
                        if line.startswith("id:"):
                            last_id = line[3:].strip()
                        elif line.startswith("data:"):
                            try:
                                text = json.loads(line[5:]).get("line", "")
                            except json.JSONDecodeError:
                                continue
                            # Barre de progression : mises à jour séparées par \r. Dans un
                            # terminal, elles se superposent ; sinon, seule la dernière compte.
                            if not tty:
                                text = [p for p in text.split("\r") if p.strip()][-1:] or [""]
                                text = text[0]
                            print(text, flush=True)
                            if text.startswith((">> Volume à jour", ">> Commande terminée")):
                                outcome = "success"
                            elif text.startswith(("!! Synchronisation incomplète", "!! Échec de la commande")):
                                outcome = "failure"
                            if "laissé allumé" in text:  # ON_*=idle, ou arrêt impossible
                                raise StopIteration
            except (urllib.error.URLError, OSError):
                pass  # coupure, ou pod supprimé pendant le flux : on regarde son statut
            time.sleep(2)
    except StopIteration:
        print(f">> Pod {pod_id} laissé allumé : pense à le supprimer.")
        return outcome
    except KeyboardInterrupt:
        print(f"\n>> Suivi arrêté ; le pod {pod_id} continue.")
        return None
    pod = find_pod(env, pod_id)
    if pod is None:
        print(f">> Pod {pod_id} supprimé" + (" : terminé sans erreur." if outcome == "success" else "."))
    else:
        print(f">> Pod {pod_id} : {pod.get('status')}"
              + (" (en échec, journal sur le volume : /runpod-volume/logs/)" if outcome == "failure" else ""))
    return outcome


def check_machine(env, flavor, vcpus, disk):
    """Le disque du conteneur d'un pod CPU est limité par vCPU (catalogue RunPod). Retourne une
    description de la machine, prix compris."""
    cpus = (api(env, "GET", "/catalog/cpus") or {}).get("cpus") or []
    spec = next((c for c in cpus if c.get("id") == flavor), None)
    if not spec:
        sys.exit(f"!! Type de CPU inconnu : {flavor} (possibles : {', '.join(c['id'] for c in cpus)})")
    if vcpus & (vcpus - 1) or not spec["vcpu"]["min"] <= vcpus <= spec["vcpu"]["max"]:
        sys.exit(f"!! {flavor} : {vcpus} vCPU impossible (puissance de 2 entre "
                 f"{spec['vcpu']['min']} et {spec['vcpu']['max']})")
    limit = spec.get("maxContainerDiskGbPerVcpu", 0) * vcpus
    if limit and disk > limit:
        sys.exit(f"!! {flavor} × {vcpus} vCPU : disque limité à {limit} Go ({disk} demandés). "
                 f"Augmente SYNC_VCPU ou baisse SYNC_CONTAINER_DISK_GB (les fichiers Hugging Face "
                 f"trop gros passent alors par le volume).")
    price = spec.get("price", {}).get("securePerVcpu")
    return f"{flavor} × {vcpus} vCPU, {disk} Go" + (f", ~{price * vcpus:.2f} $/h" if price else "")


def check_no_running_pod(env, force=False):
    """Deux pods sur le même volume écriraient tous deux le manifeste de comfyui-profiles : le
    dernier écrit efface les changements de l'autre. Refuse, sauf force."""
    pod = find_pod(env)
    if pod and pod.get("status") not in ("EXITED", "TERMINATED") and not force:
        sys.exit(f"!! Le pod {pod['id']} ({pod.get('name')}, {pod.get('status')}) travaille déjà sur le "
                 f"volume : attends sa fin (./follow-sync.py {pod['id']}), ou --force.")


def create_pod(env, variables, flavor, vcpus, disk, mounts):
    """Corps de la création d'un pod CPU de synchronisation (POST /v2/pods)."""
    body = {
        "name": env.get("SYNC_POD_NAME", "comfy-volume-sync"),
        "cpu": {"id": flavor, "vcpuCount": vcpus},
        "disk": disk,
        "mounts": mounts,
        "env": variables,
    }
    # Avec un template (create-or-update-template.py) : l'image et les ports viennent de lui.
    template_id = env.get("SYNC_TEMPLATE_ID")
    if template_id:
        body["templateId"] = template_id
    else:
        body.update(image=env.get("SYNC_IMAGE", DEFAULT_IMAGE), ports=["22/tcp"],
                    startSsh=True, startJupyter=False)
    centers = data_center_ids(env)
    if centers:
        body["dataCenterIds"] = centers
    return body


def data_center_ids(env):
    """SYNC_DATA_CENTER_IDS (séparés par des virgules) : datacenters où placer le pod. Un volume
    global n'en impose aucun, et RunPod peut choisir un datacenter mal relié à Hugging Face
    (EU-CZ-1 : quelques Mo/s, contre plusieurs centaines à US-NE-1). Vérifiés dans le catalogue."""
    wanted = [d.strip() for d in env.get("SYNC_DATA_CENTER_IDS").split(",") if d.strip()]
    if not wanted:
        return []
    known = {d["id"] for d in (api(env, "GET", "/catalog/datacenters") or {}).get("dataCenters") or []}
    unknown = [d for d in wanted if d not in known]
    if unknown:
        sys.exit(f"!! SYNC_DATA_CENTER_IDS : {', '.join(unknown)} inconnu(s). Datacenters : "
                 f"{', '.join(sorted(known))}")
    return wanted

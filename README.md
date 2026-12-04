# runpod-comfy-sync

Image légère (Python + git, ~400 Mo, sans CUDA, sans PyTorch, sans ComfyUI) qui remplit le
**volume global RunPod** du pod ComfyUI ([runpod-comfy-blackwell](https://github.com/jdelahayes/runpod-comfy-blackwell))
avec les profils de `COMFY_PROFILES` : modèles, custom nodes et workflows, depuis un **pod CPU**,
bien moins cher qu'un pod GPU pour des heures de téléchargement. Une fois la synchro finie, le
pod se supprime (ou s'arrête) tout seul.

```
pod CPU runpod-comfy-sync ──(comfyui-profiles sync --no-deps)──► /runpod-volume
                                                                   models/ custom_nodes/ user/
pod GPU runpod-comfy-blackwell ──(démarrage : sync)──► dépendances Python, liens custom_nodes/
```

## Ce que fait le pod

1. Clone [comfyui-profiles](https://github.com/jdelahayes/comfyui-profiles) (`COMFYUI_PROFILES_REF`,
   défaut : dernier tag, **v0.15.6 minimum**, v0.15.7 conseillée) sur le disque du conteneur.
2. Récupère le modèle de profils (`COMFY_PROFILES_URL`), comme le pod ComfyUI ; le fichier édité
   dans le panneau Profils (`user/__comfy_profiles/profiles.json` sur le volume) reste prioritaire.
3. Lance `comfy_profiles.py sync` avec les **mêmes chemins** que le pod ComfyUI
   (`/workspace/ComfyUI/models` et `user` liés au volume, custom nodes dans
   `/runpod-volume/custom_nodes`) : le manifeste de comfyui-profiles, qui note des chemins
   absolus, reconnaît ensuite tout comme installé par le gestionnaire (mise à jour,
   désinstallation depuis le panneau).
4. Sans les dépendances Python (`COMFY_PROFILES_SKIP_DEPS=1`) : `requirements.txt`, `install.py`
   et la section `pip` des profils s'installent dans le Python de ComfyUI, au démarrage suivant du
   pod GPU (quelques minutes, sans téléchargement de modèle).
5. Écrit le journal dans `/runpod-volume/logs/sync-<date>.log`, puis `ON_SUCCESS` ou `ON_FAILURE`.

Hugging Face télécharge sur le disque du conteneur (`/workspace/.hf-staging`) quand le fichier y
tient avec 5 Go de marge, puis copie une seule fois sur le volume ; sinon par `models/.staging`.

## Lancer une synchro

```bash
cd deploy
cp env.example .env   # puis RUNPOD_API_KEY, SYNC_VOLUME_ID, COMFY_PROFILES
./sync-volume.py
./sync-volume.py --dry-run                         # requête affichée, pod non créé
./sync-volume.py --follow                          # puis logs du pod en direct, jusqu'à sa fin
./follow-sync.py [POD_ID]                         # suivre un pod déjà lancé (défaut : le dernier)
./sync-volume.py "minimax-h3-all[int8]"            # autres profils que COMFY_PROFILES
./sync-volume.py --env ../../runpod-comfy-blackwell/deploy/.env   # même .env que le pod GPU
```

Les scripts appellent directement l'API REST v2 de RunPod (`api.runpod.io/v2`), sans
`runpodctl`. Le volume (`SYNC_VOLUME_ID`, sinon `VOLUME_ID`) peut être un volume global ou un
network volume ; un ID inconnu affiche la liste des volumes du compte. Pod CPU : `SYNC_CPU_FLAVOR`
(`cpu3c`) × `SYNC_VCPU` (8) ; le disque du conteneur est limité par vCPU (10 Go par vCPU en
`cpu3`), d'où 8 vCPU pour 80 Go.

**Datacenter** : `SYNC_DATA_CENTER_IDS` (ex. `US-NE-1`, ou `US-NE-1,US-KS-2`) limite le placement
du pod à ces datacenters. Un volume global n'en impose aucun, et le débit vers Hugging Face en
dépend énormément : plusieurs centaines de Mo/s à US-NE-1, quelques Mo/s à EU-CZ-1 (où Xet se
bloquait). Vide : au choix de RunPod.

Les tokens viennent des secrets RunPod `hf_token`, `civitai_token` et `gdrive_zip_password`
(ceux de runpod-comfy-blackwell, créés par son `deploy/10-create-or-update-secrets.py`).

### Lister, détailler, désinstaller des profils

```bash
./profiles.py list                                   # profils, taille, état sur le volume
./profiles.py show "minimax-h3-all[int8]"            # contenu et ce qui est déjà installé
./profiles.py uninstall "krea2-turbo[int8]" --dry-run  # ce qui serait supprimé
./profiles.py uninstall "krea2-turbo[int8]"          # supprime (confirmation, ou --yes)
./profiles.py orphans                                # installé par le gestionnaire, plus déclaré
```

Le fichier de profils et le manifeste sont sur le volume : la commande tourne sur un petit pod
CPU (`cpu3c` × 2, 10 Go, ~0,06 $/h, `PROFILES_VCPU`) qui le monte, affiche sa sortie en direct
puis se supprime, même en cas d'échec (journal : `/runpod-volume/logs/<commande>-*.log`).
Compter environ une minute avant la sortie. `uninstall` ne supprime que ce que le gestionnaire
a installé et qu'aucun autre profil installé n'utilise ; un profil de `COMFY_PROFILES` sera
réinstallé au prochain démarrage du pod ComfyUI. Comme `sync-volume.py`, refuse de démarrer
si un autre pod de synchronisation tourne (`--force` pour passer outre). Image 1.0.3 minimum
(`PROFILES_COMMAND`).

### Template RunPod

```bash
./create-or-update-template.py            # ou --env ../../runpod-comfy-blackwell/deploy/.env
```

Crée le template `comfy-volume-sync` (`SYNC_TEMPLATE_NAME`), ou le met à jour : image, disque de
80 Go, SSH et les variables du fichier d'environnement (tokens par les secrets RunPod). Un
template ne monte pas de volume global : il se choisit au déploiement (`sync-volume.py` le monte
sur `/runpod-volume`). Son ID est enregistré (`SYNC_TEMPLATE_ID`) ; `sync-volume.py`
crée ensuite ses pods depuis lui. Depuis la console RunPod : *Deploy* → *CPU*, ce template, le
volume global, et `COMFY_PROFILES` à ajuster dans les variables.

**Ne lance pas la synchro pendant qu'un pod ComfyUI synchronise le même volume** : deux `sync`
simultanés téléchargeraient les mêmes fichiers.

## Variables d'environnement

| Variable | Rôle | Défaut |
|---|---|---|
| `COMFY_PROFILES` | profils à installer, séparés par des virgules (obligatoire) | — |
| `HF_TOKEN`, `CIVITAI_TOKEN`, `GDRIVE_ZIP_PASSWORD` | tokens (secrets RunPod) | — |
| `COMFY_PROFILES_CONFIG`, `COMFY_PROFILES_URL` | fichier de profils imposé, URL du modèle | comme le pod ComfyUI |
| `COMFYUI_PROFILES_REF` | version de comfyui-profiles (tag ou branche) | dernier tag `vX.Y.Z` |
| `SYNC_ARGS` | options de plus pour `sync`, ex. `--update`, `--jobs 4` | — |
| `ON_SUCCESS` | fin réussie : `terminate` (supprimé), `stop` (arrêté), `idle` (laissé allumé) | `terminate` |
| `ON_FAILURE` | fin en échec (même valeurs) | `stop` |
| `HF_HUB_DISABLE_XET` | `1` : Hugging Face en HTTP, sans Xet | — |
| `HF_XET_HIGH_PERFORMANCE` | `1` : mode haute performance de Xet, gourmand en RAM (sauf réglage enregistré dans le panneau Profils, qui prime) | `0` |
| `PROFILES_COMMAND` | une autre commande que `sync` : `list`, `show P`, `uninstall P [--dry-run]`, `orphans`, `where` (`COMFY_PROFILES` n'est alors pas obligatoire) | — |
| `PUBLIC_KEY` | clé SSH (injectée par RunPod) | — |

`stop` et `terminate` passent par l'API RunPod avec `RUNPOD_API_KEY` et `RUNPOD_POD_ID`, injectés
par RunPod dans chaque pod. Un pod arrêté garde son disque, facturé ; un pod supprimé, plus rien.

`follow-sync.py` (et `--follow`) lit le flux de logs de l'API RunPod, sans SSH : il reprend après
une coupure, s'arrête quand le pod est supprimé ou arrêté, et sort en erreur (code 1) si la
synchro est incomplète. Ctrl+C arrête le suivi, pas le pod.

Sur le pod (SSH), pour suivre ou relancer à la main :

```bash
tail -f /runpod-volume/logs/sync-*.log
/opt/scripts/comfy_profiles.py sync "minimax-h3-all[int8]"
```

Une commande passée au conteneur (`docker run … runpod-comfy-sync bash`) remplace la synchro.

## Image

`.github/workflows/build-push.yml` publie `ghcr.io/jdelahayes/runpod-comfy-sync` : `:latest` et
`:sha-<commit>` à chaque push sur `main`, `:X.Y.Z` et `:X.Y` pour un tag `vX.Y.Z`
(`git tag v1.0.0 && git push origin v1.0.0`). En local : `./build.sh`.

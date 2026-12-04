# syntax=docker/dockerfile:1.7
#
# runpod-comfy-sync
# Image légère (sans GPU, sans ComfyUI, sans PyTorch) qui remplit le volume global RunPod avec
# les profils de COMFY_PROFILES (modèles, custom nodes, workflows), depuis un pod CPU bien moins
# cher qu'un pod GPU. Les dépendances Python des custom nodes (requirements.txt, install.py,
# section pip) ne sont pas installées ici : le pod ComfyUI (runpod-comfy-blackwell) s'en charge
# à son démarrage, dans son propre Python.
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    COMFY_HOME=/workspace/ComfyUI \
    MODELS_VOLUME_DIR=/runpod-volume/models \
    COMFY_PROFILES_SEED=/opt/scripts/profiles.json \
    COMFY_PROFILES_SKIP_DEPS=1

# git : custom nodes clonés depuis GitHub ; openssh-server : suivre ou relancer la synchro à la
# main sur le pod (SSH standard RunPod, clé PUBLIC_KEY).
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git openssh-server procps \
    && rm -rf /var/lib/apt/lists/*

# Ce dont comfy_profiles.py a besoin pour sync, hors ComfyUI : huggingface_hub (+ hf_xet) et tqdm
# pour Hugging Face, pyzipper pour les zips chiffrés des custom nodes "gdrive".
RUN pip install --no-cache-dir "huggingface_hub[hf_xet]" tqdm pyzipper \
    && find /usr/local/lib -type d -name "__pycache__" -prune -exec rm -rf {} +

# Sur un volume global RunPod, les fichiers n'appartiennent pas à root : sans cette exception,
# git refuse de travailler dans les dépôts du volume ("detected dubious ownership").
RUN git config --system --add safe.directory '*'

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# Version de l'image (tag git vX.Y.Z sans le v, sinon sha-<commit>), affichée au démarrage.
ARG IMAGE_VERSION=dev
ENV IMAGE_VERSION=${IMAGE_VERSION}

EXPOSE 22

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

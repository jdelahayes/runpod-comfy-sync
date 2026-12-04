#!/usr/bin/env bash
# Construit l'image de synchronisation en local.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

IMAGE_NAME="${IMAGE_NAME:-runpod-comfy-sync}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
REGISTRY="${REGISTRY:-}"
# Version affichée au démarrage du pod : tag git (sans le v) s'il pointe sur HEAD, sinon dev-<commit>.
if [[ -z "${IMAGE_VERSION:-}" ]]; then
  IMAGE_VERSION="$(git describe --tags --exact-match 2>/dev/null || echo "dev-$(git rev-parse --short HEAD 2>/dev/null || echo local)")"
  IMAGE_VERSION="${IMAGE_VERSION#v}"
fi

FULL_TAG="${IMAGE_NAME}:${IMAGE_TAG}"
[[ -n "$REGISTRY" ]] && FULL_TAG="${REGISTRY}/${FULL_TAG}"

echo ">> Build ${FULL_TAG} ${IMAGE_VERSION}"
docker buildx build \
  --platform linux/amd64 \
  --build-arg "IMAGE_VERSION=${IMAGE_VERSION}" \
  --tag "${FULL_TAG}" \
  --load \
  .

echo
docker images "${IMAGE_NAME}" --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}"

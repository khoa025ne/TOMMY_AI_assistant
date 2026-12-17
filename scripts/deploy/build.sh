#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: build.sh [--tag tommy-api:1.2.0-rc.1] [--platform linux/amd64]
Builds the multi-stage Linux Docker image from the reviewed repository using frozen uv.lock.
EOF
}

TAG="tommy-api:rc-local"
PLATFORM="linux/amd64"
VERSION="1.2.0-rc.1"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --tag) TAG="$2"; shift 2 ;;
    --platform) PLATFORM="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

REV="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
CREATED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

echo "[build] Building ${TAG} (${PLATFORM}, rev=${REV})..."
docker build \
  --platform "${PLATFORM}" \
  --build-arg "TOMMY_VERSION=${VERSION}" \
  --build-arg "TOMMY_REVISION=${REV}" \
  --build-arg "TOMMY_CREATED=${CREATED}" \
  -t "${TAG}" .

docker image inspect "${TAG}" --format 'ImageID={{.Id}} Size={{.Size}} Arch={{.Architecture}} OS={{.Os}}'

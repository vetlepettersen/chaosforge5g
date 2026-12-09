#!/usr/bin/env bash
# Prepares everything the offline experiment needs. No Kubernetes cluster needed.
#  1. kubeconform (schema validator) in ./bin, if not installed
#  2. The Open5GS Helm chart rendered to plain manifests: data/rendered/open5gs.yaml
#  3. Chaos Mesh CRDs converted to JSON schemas: schemas/chaos-mesh.org/*.json
#  4. The NF catalogue: data/nf_catalogue.txt / .json
# Requires: helm (v3.8+), python3 with pyyaml, curl, internet access.
set -euo pipefail
cd "$(dirname "$0")/.."

NS="${FIVEG_NAMESPACE:-open5gs}"
OPEN5GS_CHART="${OPEN5GS_CHART:-oci://registry-1.docker.io/gradiant/open5gs}"
OPEN5GS_CHART_VERSION="${OPEN5GS_CHART_VERSION:-2.2.0}"
CHAOS_MESH_VERSION="${CHAOS_MESH_VERSION:-2.8.8}"
KUBECONFORM_VERSION="${KUBECONFORM_VERSION:-v0.8.0}"
VALUES_URL="${VALUES_URL:-https://gradiant.github.io/5g-charts/docs/open5gs-ueransim-gnb/5gSA-values.yaml}"

need() { command -v "$1" >/dev/null || { echo "Missing tool: $1"; exit 1; }; }
need helm; need python3; need curl

echo "== 1. kubeconform"
if command -v kubeconform >/dev/null; then
  echo "using $(command -v kubeconform)"
elif [ -x bin/kubeconform ]; then
  echo "using bin/kubeconform"
else
  OS=$(uname -s | tr '[:upper:]' '[:lower:]')          # linux | darwin
  ARCH=$(uname -m); case "$ARCH" in x86_64) ARCH=amd64;; aarch64|arm64) ARCH=arm64;; esac
  mkdir -p bin
  curl -sSL "https://github.com/yannh/kubeconform/releases/download/${KUBECONFORM_VERSION}/kubeconform-${OS}-${ARCH}.tar.gz" \
    | tar xz -C bin kubeconform
  echo "installed bin/kubeconform"
fi

echo "== 2. Render Open5GS chart $OPEN5GS_CHART_VERSION"
mkdir -p data/rendered
helm template open5gs "$OPEN5GS_CHART" \
  --version "$OPEN5GS_CHART_VERSION" -n "$NS" --values "$VALUES_URL" \
  > data/rendered/open5gs.yaml
echo "$(grep -c '^kind:' data/rendered/open5gs.yaml) objects in data/rendered/open5gs.yaml"

echo "== 3. Chaos Mesh $CHAOS_MESH_VERSION CRDs -> JSON schemas"
mkdir -p schemas
curl -sSL -o schemas/chaos-mesh-crd.yaml \
  "https://raw.githubusercontent.com/chaos-mesh/chaos-mesh/v${CHAOS_MESH_VERSION}/manifests/crd.yaml"
python3 setup/crd2jsonschema.py schemas/chaos-mesh-crd.yaml schemas

echo "== 4. NF catalogue"
python3 setup/build_catalogue.py

echo "== 5. Self-test: a known-good and a known-bad Chaos Mesh resource"
python3 chaosforge.py selftest
echo "Done. Next: python3 chaosforge.py generate --condition C0"

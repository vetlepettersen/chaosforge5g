#!/usr/bin/env python3
"""Convert Kubernetes CRDs (e.g. Chaos Mesh's crd.yaml) into JSON schemas that
kubeconform can use.

Usage: crd2jsonschema.py <crd.yaml> <output dir>
Writes <output dir>/<group>/<kind-lowercase>_<version>.json, the layout kubeconform
expects with  -schema-location '<dir>/{{ .Group }}/{{ .ResourceKind }}_{{ .ResourceAPIVersion }}.json'

Objects that list their properties are made strict (additionalProperties: false),
so invented or misspelt fields are rejected, unless the CRD marks them with
x-kubernetes-preserve-unknown-fields.
"""
import json
import sys
from pathlib import Path

import yaml


def convert(node):
    if isinstance(node, list):
        return [convert(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k in ("x-kubernetes-preserve-unknown-fields", "x-kubernetes-int-or-string",
                 "x-kubernetes-embedded-resource", "x-kubernetes-list-type",
                 "x-kubernetes-list-map-keys", "x-kubernetes-map-type",
                 "x-kubernetes-validations", "nullable"):
            continue
        out[k] = convert(v)
    if node.get("x-kubernetes-int-or-string"):
        out.pop("type", None)
        out.pop("anyOf", None)
        out["type"] = ["integer", "string"]
    if node.get("nullable") and "type" in out:
        t = out["type"]
        out["type"] = (t if isinstance(t, list) else [t]) + ["null"]
    if ("properties" in out and "additionalProperties" not in out
            and not node.get("x-kubernetes-preserve-unknown-fields")):
        out["additionalProperties"] = False
    return out


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    n = 0
    for doc in yaml.safe_load_all(src.read_text()):
        if not doc or doc.get("kind") != "CustomResourceDefinition":
            continue
        spec = doc["spec"]
        group, kind = spec["group"], spec["names"]["kind"]
        for ver in spec.get("versions", []):
            schema = (ver.get("schema") or {}).get("openAPIV3Schema")
            if not schema:
                continue
            js = convert(schema)
            # apiVersion/kind/metadata are checked by kubeconform itself; keep them permissive
            props = js.setdefault("properties", {})
            props["apiVersion"] = {"type": "string", "enum": [f"{group}/{ver['name']}"]}
            props["kind"] = {"type": "string", "enum": [kind]}
            props["metadata"] = {"type": "object"}
            js["$schema"] = "http://json-schema.org/draft-07/schema#"
            out = dst / group / f"{kind.lower()}_{ver['name']}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(js, indent=1))
            n += 1
    print(f"Wrote {n} schemas to {dst}")


if __name__ == "__main__":
    main()

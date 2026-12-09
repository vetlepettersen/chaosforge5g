#!/usr/bin/env python3
"""Build the NF catalogue from the rendered Open5GS Helm chart (no cluster needed).

Reads data/rendered/open5gs.yaml and writes
  data/nf_catalogue.json  (full, used by the validator)
  data/nf_catalogue.txt   (compact text, used in the grounded prompt)
Each workload (Deployment/StatefulSet/DaemonSet) stands for the pods it creates:
its pod-template labels are the labels those pods will carry.
"""
import json
import os
from pathlib import Path

import yaml

NS = os.environ.get("FIVEG_NAMESPACE", "open5gs")
DATA = Path(__file__).resolve().parent.parent / "data"
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
SKIP_LABELS = {"helm.sh/chart", "app.kubernetes.io/managed-by", "app.kubernetes.io/version"}


def main():
    docs = [d for d in yaml.safe_load_all((DATA / "rendered" / "open5gs.yaml").read_text())
            if isinstance(d, dict) and d.get("kind")]
    workloads, others = [], {}
    for d in docs:
        kind, name = d["kind"], d["metadata"]["name"]
        if kind in WORKLOADS:
            tpl = d["spec"]["template"]
            conts = tpl["spec"].get("containers", [])
            workloads.append({
                "kind": kind, "name": name,
                "labels": tpl.get("metadata", {}).get("labels", {}),
                "containers": [c["name"] for c in conts],
                "ports": sorted({f"{p.get('containerPort')}/{p.get('protocol', 'TCP')}"
                                 for c in conts for p in c.get("ports", [])}),
            })
        else:
            others.setdefault(kind, []).append(name)
    (DATA / "nf_catalogue.json").write_text(json.dumps(
        {"namespace": NS, "workloads": workloads, "objects": others}, indent=2))
    lines = [f"Namespace: {NS}",
             "Workloads (the pods they create carry these labels) "
             "- kind/name | pod labels | containers | ports:"]
    for w in workloads:
        labels = ", ".join(f"{k}={v}" for k, v in w["labels"].items() if k not in SKIP_LABELS)
        lines.append(f"- {w['kind']}/{w['name']} | {labels} | {', '.join(w['containers'])} | "
                     f"{', '.join(w['ports'])}")
    for kind in sorted(others):
        lines.append(f"{kind}: {', '.join(sorted(others[kind]))}")
    (DATA / "nf_catalogue.txt").write_text("\n".join(lines) + "\n")
    print(f"Catalogue: {len(workloads)} workloads, "
          f"{sum(len(v) for v in others.values())} other objects -> data/nf_catalogue.txt")


if __name__ == "__main__":
    main()

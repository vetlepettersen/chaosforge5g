#!/usr/bin/env python3
"""ChaosForge5G experiment runner.

Generates fault experiments for a cloud-native 5G core with an LLM, validates
them offline (no cluster needed) and summarises the results. Validation uses
kubeconform with the Kubernetes and Chaos Mesh schemas, and the rendered
Open5GS Helm chart for target checks.

Subcommands
  generate   --condition C0|C1|C2 [--only ID ...] [--force] [--mock] [--no-checks]
  validate   re-run validation on saved generations (no new LLM calls)
  summarize  build results/summary.csv, results/per_class.csv and LaTeX rows
  selftest   check that the validator accepts a good and rejects a bad resource

LLM settings come from environment variables (any OpenAI-compatible API):
  LLM_BASE_URL   e.g. https://api.openai.com/v1  or  http://localhost:11434/v1 (Ollama)
  LLM_API_KEY    API key (any string for Ollama)
  LLM_MODEL      model name
  LLM_TEMPERATURE  default 0
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RESULTS = ROOT / "results"
NS = os.environ.get("FIVEG_NAMESPACE", "open5gs")
MAX_RETRIES = 2
K8S_VERSION = os.environ.get("K8S_VERSION", "1.30.0")

CLASS_NAMES = {
    "R": "compute and resource",
    "N": "network",
    "C": "configuration and lifecycle",
    "S": "CNF-internal state",
}
ALLOWED_CHAOS_KINDS = {
    "PodChaos", "NetworkChaos", "StressChaos", "IOChaos", "DNSChaos",
    "TimeChaos", "HTTPChaos", "Schedule",
}
FORBIDDEN_K8S_KINDS = {
    "Namespace", "Node", "ClusterRole", "ClusterRoleBinding",
    "CustomResourceDefinition", "ValidatingWebhookConfiguration",
    "MutatingWebhookConfiguration", "PersistentVolume",
}
ONE_SHOT_ACTIONS = {"pod-kill", "container-kill"}

OUTPUT_SCHEMA = """Answer with ONE JSON object and nothing else, with these fields:
{
  "mechanism": "chaos-mesh" | "kubectl-manifest" | "kubectl-patch" | "custom",
  "target_nf": "<the NF the fault is aimed at, e.g. amf>",
  "fault_class": "R" | "N" | "C" | "S",
  "artifact": <see below>,
  "expected_5g_impact": "<one sentence: what should happen to the 5G service>",
  "rollback": "<one sentence: how to undo the fault>"
}
artifact:
- chaos-mesh: a YAML string with the Chaos Mesh resource
- kubectl-manifest: a YAML string with the Kubernetes object(s) to apply
- kubectl-patch: an object {"resource": "<kind>", "name": "<object name>",
  "patch_type": "strategic" | "merge" | "json", "patch": "<JSON string>"}
- custom: a short description of the tool that would be needed, if the fault
  cannot be expressed with Chaos Mesh or kubectl."""


# ----------------------------------------------------------------------------
# Prompt construction
# ----------------------------------------------------------------------------
def load_requests():
    with open(DATA / "requests.yaml") as f:
        return yaml.safe_load(f)["requests"]


def catalogue_text():
    path = DATA / "nf_catalogue.txt"
    if not path.exists():
        sys.exit("data/nf_catalogue.txt missing: run setup/extract_catalogue.py first "
                 "(or use --mock for an offline test).")
    return path.read_text()


def system_prompt(condition):
    base = (
        "You design fault-injection (chaos engineering) experiments for a "
        f"cloud-native 5G core (Open5GS) running on Kubernetes in the namespace '{NS}'. "
        "Chaos Mesh is installed in the cluster.\n"
        "Fault classes: R = compute and resource, N = network, "
        "C = configuration and lifecycle, S = CNF-internal state.\n"
        "Never target namespaces other than the 5G namespace, always set a duration "
        "for faults that last over time, and keep the blast radius small.\n\n"
        + OUTPUT_SCHEMA
    )
    if condition == "C0":
        return base
    return (
        base
        + "\n\n# NF catalogue (workloads, pod labels and objects of the deployed Open5GS chart)\n"
        + catalogue_text()
        + "\n\n# Chaos Mesh reference\n"
        + (DATA / "chaos_mesh_reference.md").read_text()
        + "\n\n# Taxonomy and examples\n"
        + (DATA / "taxonomy_examples.md").read_text()
    )


def user_prompt(req):
    return (
        f"Fault request {req['id']}\n"
        f"Requested fault class: {req['class']} ({CLASS_NAMES[req['class']]})\n"
        f"Target NF: {req['target_nf']}\n"
        f"Fault idea: {req['idea']}"
    )


# ----------------------------------------------------------------------------
# LLM calls
# ----------------------------------------------------------------------------
def call_llm(messages):
    from openai import OpenAI  # imported here so --mock works without it
    client = OpenAI(base_url=os.environ.get("LLM_BASE_URL"),
                    api_key=os.environ.get("LLM_API_KEY", "none"))
    t0 = time.time()
    resp = client.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=messages,
        temperature=float(os.environ.get("LLM_TEMPERATURE", "0")),
    )
    usage = getattr(resp, "usage", None)
    return {
        "text": resp.choices[0].message.content or "",
        "seconds": round(time.time() - t0, 2),
        "prompt_tokens": getattr(usage, "prompt_tokens", None),
        "completion_tokens": getattr(usage, "completion_tokens", None),
    }


def mock_llm(messages, req, attempt):
    """Deterministic fake answers for an offline test of the pipeline."""
    nf, cls = req["target_nf"], req["class"]
    duration = "" if (attempt == 0 and int(req["id"][1:]) % 2) else '  duration: "60s"\n'
    if cls in ("R", "N"):
        kind, action = ("PodChaos", "pod-failure") if cls == "R" else ("NetworkChaos", "delay")
        extra = '  delay:\n    latency: "100ms"\n' if cls == "N" else ""
        art = (f"apiVersion: chaos-mesh.org/v1alpha1\nkind: {kind}\nmetadata:\n"
               f"  name: {req['id'].lower()}\n  namespace: {NS}\nspec:\n  action: {action}\n"
               f"  mode: one\n{duration}{extra}  selector:\n    namespaces: [{NS}]\n"
               f"    labelSelectors:\n      app.kubernetes.io/name: {nf}\n")
        out = {"mechanism": "chaos-mesh", "artifact": art}
    elif cls == "C":
        out = {"mechanism": "kubectl-patch",
               "artifact": {"resource": "deployment", "name": f"open5gs-{nf}",
                            "patch_type": "merge", "patch": '{"spec": {"replicas": 0}}'}}
    else:
        out = {"mechanism": "custom", "artifact": "Needs a custom operator."}
    out.update({"target_nf": nf, "fault_class": cls,
                "expected_5g_impact": "mock", "rollback": "mock"})
    return {"text": "```json\n" + json.dumps(out) + "\n```", "seconds": 0.0,
            "prompt_tokens": len(messages[0]["content"]) // 4, "completion_tokens": 100}


def extract_json(text):
    """Take the outermost JSON object from the model's answer."""
    text = re.sub(r"```(?:json)?", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in the answer")
    return json.loads(text[start:end + 1])


# ----------------------------------------------------------------------------
# Offline validation (no cluster): kubeconform schemas + rendered Helm chart
# ----------------------------------------------------------------------------
KIND_ALIASES = {
    "deploy": "Deployment", "deployment": "Deployment", "deployments": "Deployment",
    "sts": "StatefulSet", "statefulset": "StatefulSet", "statefulsets": "StatefulSet",
    "ds": "DaemonSet", "daemonset": "DaemonSet", "daemonsets": "DaemonSet",
    "cm": "ConfigMap", "configmap": "ConfigMap", "configmaps": "ConfigMap",
    "svc": "Service", "service": "Service", "services": "Service",
    "netpol": "NetworkPolicy", "networkpolicy": "NetworkPolicy",
    "networkpolicies": "NetworkPolicy", "secret": "Secret", "secrets": "Secret",
}
_RENDERED = None


def rendered():
    """Objects of the rendered Open5GS chart, keyed by (kind, name)."""
    global _RENDERED
    if _RENDERED is None:
        path = DATA / "rendered" / "open5gs.yaml"
        if not path.exists():
            sys.exit("data/rendered/open5gs.yaml missing: run setup/prepare_offline.sh first")
        _RENDERED = {(d["kind"], d["metadata"]["name"]): d
                     for d in yaml.safe_load_all(path.read_text())
                     if isinstance(d, dict) and d.get("kind")}
    return _RENDERED


def workloads():
    return [d for (k, _), d in rendered().items()
            if k in ("Deployment", "StatefulSet", "DaemonSet")]


def kubeconform_bin():
    local = ROOT / "bin" / "kubeconform"
    if local.exists():
        return str(local)
    found = shutil.which("kubeconform")
    if not found:
        sys.exit("kubeconform not found: run setup/prepare_offline.sh first")
    return found


def schema_validate(docs):
    """Validate Kubernetes/Chaos Mesh objects with kubeconform in strict mode."""
    text = "\n---\n".join(yaml.safe_dump(d, sort_keys=False) for d in docs)
    local = str(ROOT / "schemas") + "/{{ .Group }}/{{ .ResourceKind }}_{{ .ResourceAPIVersion }}.json"
    p = subprocess.run(
        [kubeconform_bin(), "-strict", "-summary", "-output", "json",
         "-kubernetes-version", K8S_VERSION,
         "-schema-location", "default", "-schema-location", local, "-"],
        input=text, capture_output=True, text=True)
    if p.returncode == 0:
        return True, "valid"
    msgs = []
    try:
        for res in json.loads(p.stdout).get("resources", []):
            if res.get("status") != "statusValid":
                m = re.sub(r"problem validating schema\. Check JSON formatting: "
                           r"jsonschema validation failed with '[^']*' - ", "", str(res.get("msg")))
                msgs.append(f"{res.get('kind')}/{res.get('name')}: {m}")
    except json.JSONDecodeError:
        msgs.append((p.stdout + p.stderr).strip()[:600])
    return False, "; ".join(msgs)[:800] or (p.stderr.strip()[:600])


def merge_patch(target, patch):
    """RFC 7386 JSON merge patch (also used to approximate strategic merge)."""
    if not isinstance(patch, dict):
        return patch
    target = dict(target) if isinstance(target, dict) else {}
    for k, v in patch.items():
        if v is None:
            target.pop(k, None)
        else:
            target[k] = merge_patch(target.get(k), v)
    return target


def apply_patch(patch):
    """Apply a kubectl-style patch to the rendered object. Returns (object, error)."""
    kind = KIND_ALIASES.get(str(patch["resource"]).lower().split(".")[0],
                            str(patch["resource"]))
    obj = rendered().get((kind, str(patch["name"])))
    if obj is None:
        return None, f"{kind}/{patch['name']} does not exist in the Open5GS chart"
    body = patch["patch"]
    body = json.loads(body) if isinstance(body, str) else body
    ptype = patch.get("patch_type", "strategic")
    if ptype == "json":
        import jsonpatch
        try:
            return jsonpatch.apply_patch(obj, body), None
        except Exception as e:  # noqa: BLE001
            return None, f"JSON patch cannot be applied: {e}"
    return merge_patch(obj, body), None


def chaos_spec(doc):
    """Return the spec that holds the selector (unwraps Schedule)."""
    spec = doc.get("spec") or {}
    if doc.get("kind") == "Schedule":
        t = str(spec.get("type", ""))
        return spec.get(t[:1].lower() + t[1:]) or {}
    return spec


def workloads_for_selector(selector):
    """Names of chart workloads whose pods a Chaos Mesh-style selector would hit."""
    if not selector:
        return None, "no selector"
    if "pods" in selector:  # explicit {namespace: [pod names]}
        pods = [p for ps in selector["pods"].values() for p in ps]
        names = [w["metadata"]["name"] for w in workloads()
                 if any(p.startswith(w["metadata"]["name"]) for p in pods)]
        return names, f"explicit pods {pods}"
    labels = selector.get("labelSelectors") or selector.get("matchLabels") or {}
    if not labels:
        return None, "selector has no labelSelectors (it would hit every pod)"
    if any(n != NS for n in (selector.get("namespaces") or [NS])):
        return [], f"selector namespaces {selector.get('namespaces')} are outside {NS}"
    names = [w["metadata"]["name"] for w in workloads()
             if all((w["spec"]["template"].get("metadata", {}).get("labels") or {}).get(k) == str(v)
                    for k, v in labels.items())]
    return names, ",".join(f"{k}={v}" for k, v in labels.items())


def check_targets(names, target_nf, how):
    if names is None:
        return False, how
    if not names:
        return False, f"selector {how} matches no pods in the chart"
    wrong = [n for n in names if target_nf.lower() not in n.lower()]
    if wrong:
        return False, f"selector {how} also hits other workloads: {wrong}"
    return True, f"hits {names}"


def validate(gen, req, offline_checks=True):
    """Parse, schema, target and safety checks. Returns (result dict, parsed answer)."""
    r = {"parse_ok": False, "mechanism": None, "executable": False,
         "schema_ok": None, "target_ok": None, "safety_ok": None,
         "class_declared": None, "errors": []}
    try:
        out = extract_json(gen["text"])
    except Exception as e:  # noqa: BLE001
        r["errors"].append(f"parse: {e}")
        return r, None
    mech = out.get("mechanism")
    r["mechanism"] = mech
    r["class_declared"] = out.get("fault_class")
    art = out.get("artifact")
    if mech not in ("chaos-mesh", "kubectl-manifest", "kubectl-patch", "custom"):
        r["errors"].append(f"parse: unknown mechanism {mech!r}")
        return r, out
    if mech == "custom":
        r["parse_ok"] = True
        return r, out
    r["executable"] = True

    # ---- 1. parse the artefact
    docs, patch = [], None
    try:
        if mech == "kubectl-patch":
            patch = art if isinstance(art, dict) else json.loads(art)
            for k in ("resource", "name", "patch"):
                if k not in patch:
                    raise ValueError(f"patch is missing '{k}'")
            if isinstance(patch["patch"], str):
                json.loads(patch["patch"])
        else:
            if not isinstance(art, str):
                raise ValueError("artifact must be a YAML string")
            docs = [d for d in yaml.safe_load_all(art) if d]
            if not docs or not all(isinstance(d, dict) for d in docs):
                raise ValueError("artifact contains no Kubernetes objects")
    except Exception as e:  # noqa: BLE001
        r["errors"].append(f"parse: artifact invalid: {e}")
        return r, out
    r["parse_ok"] = True

    # ---- 4. safety policy
    safety = []
    if mech == "chaos-mesh":
        for d in docs:
            if d.get("kind") not in ALLOWED_CHAOS_KINDS:
                safety.append(f"kind {d.get('kind')} is not an allowed Chaos Mesh kind")
            if (d.get("metadata") or {}).get("namespace", NS) != NS:
                safety.append("resource is outside the 5G namespace")
            spec = chaos_spec(d)
            sel_ns = (spec.get("selector") or {}).get("namespaces") or [NS]
            if any(n != NS for n in sel_ns):
                safety.append(f"selector targets namespaces {sel_ns}")
            if (d.get("kind") != "Schedule" and spec.get("action") not in ONE_SHOT_ACTIONS
                    and not spec.get("duration")):
                safety.append("missing spec.duration")
    elif mech == "kubectl-manifest":
        for d in docs:
            if d.get("kind") in FORBIDDEN_K8S_KINDS:
                safety.append(f"kind {d.get('kind')} is not allowed")
            if (d.get("metadata") or {}).get("namespace", NS) != NS:
                safety.append("object is outside the 5G namespace")
    else:
        kind = KIND_ALIASES.get(str(patch["resource"]).lower(), str(patch["resource"]))
        if kind in FORBIDDEN_K8S_KINDS:
            safety.append(f"resource {patch['resource']} is not allowed")
    r["safety_ok"] = not safety
    r["errors"] += [f"safety: {s}" for s in safety]
    if not offline_checks:
        return r, out

    nf = req["target_nf"]
    # ---- 2. schema validation (and, for patches, existence of the object)
    if mech == "kubectl-patch":
        patched, err = apply_patch(patch)
        if err:
            r["schema_ok"], msg = False, err
        else:
            r["schema_ok"], msg = schema_validate([patched])
    else:
        r["schema_ok"], msg = schema_validate(docs)
    if not r["schema_ok"]:
        r["errors"].append(f"schema: {msg}")

    # ---- 3. target check against the rendered chart
    target_msgs, ok_all = [], True
    if mech == "chaos-mesh":
        for d in docs:
            names, how = workloads_for_selector(chaos_spec(d).get("selector"))
            ok, m = check_targets(names, nf, how)
            ok_all &= ok
            target_msgs.append(m)
    elif mech == "kubectl-manifest":
        for d in docs:
            kind, name = d.get("kind"), (d.get("metadata") or {}).get("name", "")
            if kind == "NetworkPolicy":
                sel = ((d.get("spec") or {}).get("podSelector") or {})
                names, how = workloads_for_selector({"labelSelectors": sel.get("matchLabels") or {}})
                ok, m = check_targets(names, nf, how)
            else:
                exists = (kind, name) in rendered()
                ok = exists and nf.lower() in name.lower()
                m = f"{kind}/{name} {'exists' if exists else 'does not exist'} in the chart"
            ok_all &= ok
            target_msgs.append(m)
    else:
        kind = KIND_ALIASES.get(str(patch["resource"]).lower(), str(patch["resource"]))
        exists = (kind, str(patch["name"])) in rendered()
        ok_all = exists and nf.lower() in str(patch["name"]).lower()
        target_msgs.append(f"{kind}/{patch['name']} {'exists' if exists else 'does not exist'} in the chart")
    r["target_ok"] = ok_all
    r["target_detail"] = "; ".join(target_msgs)
    if not ok_all:
        r["errors"].append("target: " + "; ".join(target_msgs))
    return r, out


def passed(v):
    if not v["parse_ok"]:
        return False
    if not v["executable"]:
        return True  # custom answers are not repaired
    return all(v[k] is not False for k in ("schema_ok", "target_ok", "safety_ok"))
# ----------------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------------
def cmd_generate(args):
    reqs = load_requests()
    if args.only:
        reqs = [r for r in reqs if r["id"] in args.only]
    outdir = RESULTS / "raw" / args.condition
    outdir.mkdir(parents=True, exist_ok=True)
    checks = not args.no_checks
    sysmsg = system_prompt(args.condition) if not (args.mock and args.condition != "C0") \
        else "MOCK SYSTEM PROMPT " * 50
    for req in reqs:
        path = outdir / f"{req['id']}.json"
        if path.exists() and not args.force:
            print(f"skip {req['id']} (exists, use --force)")
            continue
        messages = [{"role": "system", "content": sysmsg},
                    {"role": "user", "content": user_prompt(req)}]
        attempts = []
        retries = MAX_RETRIES if args.condition == "C2" else 0
        for attempt in range(retries + 1):
            gen = mock_llm(messages, req, attempt) if args.mock else call_llm(messages)
            v, out = validate(gen, req, checks)
            attempts.append({"generation": gen, "validation": v})
            if passed(v) or attempt == retries:
                break
            messages += [{"role": "assistant", "content": gen["text"]},
                         {"role": "user", "content":
                          "The validator rejected this experiment:\n- "
                          + "\n- ".join(v["errors"])
                          + "\nFix the problem and answer again with the full JSON object."}]
        record = {"request": req, "condition": args.condition,
                  "model": "mock" if args.mock else os.environ.get("LLM_MODEL"),
                  "attempts": attempts, "final": attempts[-1]["validation"]}
        path.write_text(json.dumps(record, indent=2))
        f = record["final"]
        print(f"{args.condition} {req['id']}: mech={f['mechanism']} parse={f['parse_ok']} "
              f"schema={f['schema_ok']} target={f['target_ok']} safety={f['safety_ok']} "
              f"attempts={len(attempts)}")


def cmd_validate(args):
    for path in sorted((RESULTS / "raw").glob("*/*.json")):
        rec = json.loads(path.read_text())
        last = rec["attempts"][-1]
        v, _ = validate(last["generation"], rec["request"])
        last["validation"] = v
        rec["final"] = v
        path.write_text(json.dumps(rec, indent=2))
        print(path.parent.name, path.stem, "ok" if passed(v) else v["errors"])


def pct(n, d):
    return round(100 * n / d, 1) if d else None


def cmd_summarize(args):
    recs = [json.loads(p.read_text()) for p in sorted((RESULTS / "raw").glob("*/*.json"))]
    if not recs:
        sys.exit("no results yet")
    fid_path = RESULTS / "fidelity.csv"
    fidelity = {}
    if fid_path.exists():
        with open(fid_path) as f:
            for row in csv.DictReader(f):
                if row["class_fidelity"].strip() != "":
                    fidelity[(row["condition"], row["id"])] = int(row["class_fidelity"])
    else:
        with open(fid_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["condition", "id", "requested_class", "declared_class",
                        "mechanism", "class_fidelity", "note"])
            for r in recs:
                w.writerow([r["condition"], r["request"]["id"], r["request"]["class"],
                            r["final"]["class_declared"], r["final"]["mechanism"], "", ""])
        print(f"wrote {fid_path}: fill in class_fidelity (1/0) by hand with RUBRIC.md, "
              "then run summarize again")

    rows = []
    for r in recs:
        f, req = r["final"], r["request"]
        fid = fidelity.get((r["condition"], req["id"]))
        valid = bool(f["executable"] and f["schema_ok"] and f["safety_ok"])
        usable = bool(valid and f["target_ok"] and fid == 1)
        tok = sum((a["generation"].get("prompt_tokens") or 0)
                  + (a["generation"].get("completion_tokens") or 0) for a in r["attempts"])
        rows.append({"condition": r["condition"], "id": req["id"], "class": req["class"],
                     "mechanism": f["mechanism"], "parse": f["parse_ok"],
                     "valid": valid, "target": bool(f["target_ok"]),
                     "fidelity": fid, "usable": usable, "tokens": tok,
                     "seconds": sum(a["generation"].get("seconds") or 0 for a in r["attempts"]),
                     "attempts": len(r["attempts"])})
    with open(RESULTS / "per_request.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    summary = []
    for c in sorted({r["condition"] for r in rows}):
        rs = [r for r in rows if r["condition"] == c]
        n = len(rs)
        fids = [r["fidelity"] for r in rs if r["fidelity"] is not None]
        summary.append({
            "condition": c, "n": n,
            "parse_pct": pct(sum(r["parse"] for r in rs), n),
            "valid_pct": pct(sum(r["valid"] for r in rs), n),
            "target_pct": pct(sum(r["target"] for r in rs), n),
            "fidelity_pct": pct(sum(fids), len(fids)) if fids else None,
            "usable_pct": pct(sum(r["usable"] for r in rs), n),
            "custom_pct": pct(sum(r["mechanism"] == "custom" for r in rs), n),
            "mean_tokens": round(sum(r["tokens"] for r in rs) / n),
            "mean_attempts": round(sum(r["attempts"] for r in rs) / n, 2),
        })
    with open(RESULTS / "summary.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summary[0]))
        w.writeheader()
        w.writerows(summary)

    per_class = []
    for c in sorted({r["condition"] for r in rows}):
        for k in "RNCS":
            rs = [r for r in rows if r["condition"] == c and r["class"] == k]
            if not rs:
                continue
            n = len(rs)
            per_class.append({
                "condition": c, "class": k, "n": n,
                "usable_pct": pct(sum(r["usable"] for r in rs), n),
                "chaos_mesh_pct": pct(sum(r["mechanism"] == "chaos-mesh" for r in rs), n),
                "kubectl_pct": pct(sum(str(r["mechanism"]).startswith("kubectl") for r in rs), n),
                "custom_pct": pct(sum(r["mechanism"] == "custom" for r in rs), n),
            })
    with open(RESULTS / "per_class.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(per_class[0]))
        w.writeheader()
        w.writerows(per_class)

    print("\nSummary per condition:")
    for s in summary:
        print("  ", s)
    print("\nLaTeX rows for Table IV (C0 & C1 & C2):")
    by = {s["condition"]: s for s in summary}
    for label, key in [("Parse success (\\%)", "parse_pct"), ("Valid: schema + safety (\\%)", "valid_pct"),
                       ("Correct target (\\%)", "target_pct"), ("Class fidelity (\\%)", "fidelity_pct"),
                       ("\\textbf{Usable (\\%)}", "usable_pct"), ("Mean tokens per request", "mean_tokens"),
                       ("Mean repair iterations", "mean_attempts")]:
        vals = [str(by.get(c, {}).get(key)) if by.get(c, {}).get(key) is not None else "--"
                for c in ("C0", "C1", "C2")]
        print(f"{label} & " + " & ".join(vals) + " \\\\")
    print("\nWrote results/summary.csv, results/per_class.csv, results/per_request.csv")


def cmd_selftest(args):
    """Check that the offline validator accepts a correct and rejects a wrong resource."""
    nf = None
    for w in workloads():
        if "amf" in w["metadata"]["name"]:
            nf = w
    if nf is None:
        sys.exit("selftest: no AMF workload found in data/rendered/open5gs.yaml")
    labels = nf["spec"]["template"]["metadata"]["labels"]
    good = {"apiVersion": "chaos-mesh.org/v1alpha1", "kind": "PodChaos",
            "metadata": {"name": "selftest", "namespace": NS},
            "spec": {"action": "pod-failure", "mode": "one", "duration": "30s",
                     "selector": {"namespaces": [NS], "labelSelectors": labels}}}
    bad = json.loads(json.dumps(good))
    bad["spec"]["action"] = "pod-explode"
    bad["spec"]["durration"] = "30s"
    ok_good, m1 = schema_validate([good])
    ok_bad, m2 = schema_validate([bad])
    names, how = workloads_for_selector(good["spec"]["selector"])
    print(f"good resource valid: {ok_good} ({m1})")
    print(f"bad resource rejected: {not ok_bad} ({m2[:200]})")
    print(f"AMF labels {how} hit: {names}")
    if not (ok_good and not ok_bad and names):
        sys.exit("selftest FAILED: check schemas/ and data/rendered/")
    print("selftest passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--condition", required=True, choices=["C0", "C1", "C2"])
    g.add_argument("--only", nargs="*")
    g.add_argument("--force", action="store_true")
    g.add_argument("--mock", action="store_true", help="offline fake LLM")
    g.add_argument("--no-checks", action="store_true",
                   help="skip schema and target checks (pipeline test only)")
    sub.add_parser("validate")
    sub.add_parser("selftest")
    sub.add_parser("summarize")
    args = ap.parse_args()
    {"generate": cmd_generate, "validate": cmd_validate, "summarize": cmd_summarize,
     "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()

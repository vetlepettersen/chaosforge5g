# ChaosForge5G experiment kit (offline)

This kit runs the experiment described in Section IV of the paper. An LLM writes
fault experiments for an Open5GS 5G core, and each experiment is checked
**offline**. You don't need a Kubernetes cluster, Docker or a running 5G core:
the experiment is about what the AI writes, not about running the faults.

**What you end up with:** `results/summary.csv` and `results/per_class.csv`. The
`summarize` command also prints LaTeX rows ready to paste into the results tables.

**Time needed:** about 15 minutes of setup, 1–2 hours of running (mostly waiting
for the LLM), and 1–2 hours of scoring the fidelity column by hand.

**Cost:** 120 generations, plus repair attempts. With a small commercial model this
is well under $5. It is free with a local model through Ollama.

---

## 0. The experiment in one paragraph

You have 40 fault requests (`data/requests.yaml`), 10 for each fault class
(R, N, C, S). Each request is sent to the LLM under three conditions:

- **C0:** plain prompt.
- **C1:** grounded prompt. Adds the NF catalogue from the Open5GS chart, the Chaos
  Mesh reference and the taxonomy examples.
- **C2:** grounded prompt plus self-repair. Validator errors are sent back to the
  LLM, with at most 2 retries.

Every answer goes through four checks, all offline:

| Check | How it works offline |
|---|---|
| 1. Parse | The JSON answer and the embedded YAML are well formed |
| 2. Schema | **kubeconform** validates the object in strict mode, against the official Kubernetes schemas and against JSON schemas converted from Chaos Mesh's own CRDs. Wrong kinds, misspelt or invented fields, and wrong types or values are rejected. For a `kubectl patch`, the patch is first applied to the real object from the chart, and the result is then validated. |
| 3. Target | The selector's labels are matched against the pod-template labels of the workloads in the **rendered Open5GS Helm chart**. It must hit at least one workload, and only workloads of the intended NF. Patched objects must exist in the chart. |
| 4. Safety | Right namespace, a duration is set, allowed kinds only |

You then score **class fidelity** by hand with `RUBRIC.md`. A generation counts as
*usable* when it is valid (schema and safety), correctly targeted and faithful to
its class. All percentages are over all 40 requests. A `custom` answer (not
executable) therefore counts as not valid and not targeted, and the per-class
table reports these answers separately.

---

## 1. What you need

| Item | Notes |
|---|---|
| Machine | Any laptop: Linux, macOS (Intel or Apple Silicon) or Windows (WSL) |
| Tools | `helm` (v3.8+), `python3` (3.9+), `curl` |
| Internet | To render the chart and download schemas once. kubeconform downloads the Kubernetes schemas when it validates (no cache by default), so stay online during the runs. |
| LLM access | Any OpenAI-compatible API: OpenAI, OpenRouter, a local Ollama, etc. |

```bash
cd chaosforge5g-kit
python3 -m pip install -r requirements.txt
cp env.example .env    # set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
set -a; source .env; set +a
```

---

## 2. Prepare the offline validation (about 5 minutes)

```bash
./setup/prepare_offline.sh
```

The script does five things:
1. Installs **kubeconform** into `./bin` if it isn't installed already.
2. Renders the **Open5GS Helm chart** (Gradiant, with its 5G SA values) into
   `data/rendered/open5gs.yaml` using `helm template`. Nothing is deployed.
3. Downloads the **Chaos Mesh CRDs** for the chosen version and converts them into
   strict JSON schemas in `schemas/chaos-mesh.org/`.
4. Builds the **NF catalogue** (`data/nf_catalogue.txt`): one line per workload,
   with the labels its pods will carry. This is the knowledge given to the model
   in C1 and C2.
5. Runs a **self-test**. A correct PodChaos for the AMF must pass, and one with an
   invalid action and a misspelt field must be rejected.

Expected end of the output:
```
good resource valid: True (valid)
bad resource rejected: True (...)
AMF labels ... hit: ['open5gs-amf']
selftest passed
```

Versions can be changed with environment variables, e.g.
`OPEN5GS_CHART_VERSION=2.2.0 CHAOS_MESH_VERSION=2.8.8 ./setup/prepare_offline.sh`
(the chart location itself can be changed with `OPEN5GS_CHART=oci://...`).

**Common problems**

| Symptom | Fix |
|---|---|
| `helm template ... oci://` fails | Use Helm 3.8+. Check internet access to Docker Hub. Check the chart version on the Gradiant 5G charts page. |
| Chaos Mesh CRD download returns 404 | The version tag doesn't exist. Pick one from the Chaos Mesh releases page and set `CHAOS_MESH_VERSION`. |
| Self-test: "no AMF workload found" | Look at `data/nf_catalogue.txt`. The chart may name things differently. |
| kubeconform: "could not find schema" for a Kubernetes kind | Check internet access to raw.githubusercontent.com, or try another `K8S_VERSION` in `.env`. |

---

## 3. Align the requests with the chart (10 minutes)

Open `data/nf_catalogue.txt` and check that every `target_nf` in
`data/requests.yaml` appears in a workload name. In particular:
- The subscriber database may be called `mongodb` or something else. Rename R09
  and S04 if needed.
- If an NF from the list doesn't exist in the chart (for example `bsf`), change
  that request's target to an NF that does.

**Freeze the request file after this step.** Do not change the requests after you
have seen any results. The paper says they were written in advance.

---

## 4. Pilot run (about 10 minutes)

Run two requests per class under C1 to check that everything works:
```bash
python3 chaosforge.py generate --condition C1 --only R01 R02 N01 N02 C01 C02 S01 S02
```
Each line shows `mech=... parse=... schema=... target=... safety=...`. Open a few
files in `results/raw/C1/` and read what the model produced and which errors the
validator gave. If something in the pipeline itself is broken (not the model's
answer), fix it now.

Delete the pilot results before the real run:
```bash
rm -rf results
```

You can test the whole pipeline without an API key:
```bash
python3 chaosforge.py generate --condition C0 --mock              # after step 2
python3 chaosforge.py generate --condition C0 --mock --no-checks  # works even before step 2
```

---

## 5. Full run (1–2 hours)

```bash
python3 chaosforge.py generate --condition C0
python3 chaosforge.py generate --condition C1
python3 chaosforge.py generate --condition C2
```

- Results are saved per request in `results/raw/<condition>/<id>.json`, with every
  answer, the validator errors, tokens and time.
- A request that already has a result is skipped, so you can stop and resume. Use
  `--force` to redo one.
- If you change the validator, or the schema download failed during a run,
  re-check everything without calling the LLM again:
  ```bash
  python3 chaosforge.py validate
  ```

**Write down for the paper:**
- the model name and version;
- the temperature (default 0);
- the date of the run;
- the Open5GS chart, Chaos Mesh and kubeconform versions;
- the Kubernetes schema version (`K8S_VERSION`).

---

## 6. Score class fidelity by hand (1–2 hours)

```bash
python3 chaosforge.py summarize
```
The first run creates `results/fidelity.csv`, with one row per generation. Fill
the `class_fidelity` column with 1 or 0, following `RUBRIC.md`, and add a short
`note` for borderline cases.

To score fairly, sort the file by `id` rather than by `condition`, so you don't
know which condition you're looking at. Or score all conditions for one request
side by side.

Then run summarize again:
```bash
python3 chaosforge.py summarize
```

---

## 7. Fill in the paper

`summarize` prints the LaTeX rows for **Table IV** directly. Copy them over the
red `??` placeholders. Take **Table V** from `results/per_class.csv`, using the
C2 rows: usable %, Chaos Mesh %, kubectl %, custom %.

Then write the result paragraphs:
- **RQ1/RQ2:** compare C0 → C1 → C2. Look in `results/per_request.csv` and the raw
  files for the typical errors. Expect invented labels or pod names in C0, wrong
  Chaos Mesh field names or units, and missing durations. Pick one example where
  self-repair fixed an error and quote the validator message.
- **RQ3:** describe how the mechanism shifts from Chaos Mesh (R, N) to kubectl (C)
  to custom (S). State whether the model *honestly* answered `custom` for state
  faults, or produced something executable that is really an R or N fault. Your
  fidelity notes will show this.
- **Lessons learned:** add one or two from what surprised you. Negative results
  are fine and welcome.
- **Abstract and conclusion:** replace the TODO sentence with your main number.

**Before submitting, search `main.tex` for `TODO` and `??`.** None may be left.

---

## 8. What offline validation can and cannot show (for the limitations paragraph)

- **It can show** that an experiment is a well-formed Chaos Mesh resource or
  Kubernetes object, with no invented fields and correct types and allowed values.
  It also shows that the experiment hits the right NF in a real Open5GS
  deployment, and that it stays inside the safety policy.
- **It cannot show** whether the fault would have the expected effect on the 5G
  service. It also doesn't run the extra checks that Chaos Mesh's webhooks do on
  a live server. Executing the experiments on a live testbed is future work (the
  master's thesis).

---

## 9. Plan B

| Problem | Fallback | What the paper loses |
|---|---|---|
| The Open5GS chart cannot be rendered | Run `generate` with `--no-checks`. You still get parse, safety, class fidelity and mechanism. | The schema and target columns. Say so under limitations. |
| API budget or time runs short | Run C0 and C2 only, or 5 requests per class. | C1 (the effect of grounding alone) |

---

## 10. Suggested schedule (paper due Wed 9 Dec, 12:00)

| Day | Work |
|---|---|
| Sun 6 Dec | Steps 1–4: setup, align requests, pilot. Start the full run |
| Mon 7 Dec | Finish step 5. Step 6: fidelity scoring. Step 7: tables and result paragraphs |
| Tue 8 Dec | Proofread, check every TODO, compile the PDF |
| Wed 9 Dec, before 12:00 | Submit |

---

## Files

| File | Purpose |
|---|---|
| `chaosforge.py` | Generation, offline validation, self-repair, summary, self-test |
| `data/requests.yaml` | The 40 fault requests (freeze after step 3) |
| `data/chaos_mesh_reference.md` | Knowledge source used in C1/C2 |
| `data/taxonomy_examples.md` | Taxonomy plus one worked example per class (C1/C2) |
| `data/rendered/open5gs.yaml` | Created by the setup: the rendered Open5GS chart |
| `data/nf_catalogue.txt` | Created by the setup: workloads and pod labels (used in C1/C2) |
| `schemas/` | Created by the setup: Chaos Mesh JSON schemas for kubeconform |
| `setup/prepare_offline.sh` | One-time setup (kubeconform, chart, schemas, catalogue, self-test) |
| `setup/crd2jsonschema.py` | Converts CRDs into strict JSON schemas |
| `setup/build_catalogue.py` | Builds the NF catalogue from the rendered chart |
| `RUBRIC.md` | Rules for manual class-fidelity scoring |

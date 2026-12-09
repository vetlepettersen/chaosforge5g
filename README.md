# ChaosForge5G

Code, inputs and results for the paper **"ChaosForge5G: Can LLM Agents Design
Fault-Injection Experiments for Cloud-Native 5G Cores? A Preliminary Study"**
(V. Pettersen, DIN6005, Dongguk University, 2026).

ChaosForge5G is an LLM agent that turns a fault idea written in plain language
into a fault-injection experiment for an Open5GS 5G core running on Kubernetes.
The LLM is given knowledge about the deployment, and every experiment it writes
is checked offline (parse, schema, target, safety). If a check fails, the error
is sent back to the LLM for repair. No cluster is needed: all checks run
against the rendered Helm chart.

## Repository contents

| Path | What it is |
|---|---|
| `chaosforge.py` | Generation, offline validation, self-repair loop and summary (`generate`, `validate`, `summarize`, `selftest`) |
| `setup/prepare_offline.sh` | Downloads kubeconform, renders the Open5GS Helm chart, converts the Chaos Mesh CRDs to JSON schemas and builds the NF catalogue |
| `setup/build_catalogue.py`, `setup/crd2jsonschema.py` | Helpers used by the setup script |
| `data/requests.yaml` | The 40 fault requests (10 per fault class), fixed before the experiment |
| `data/chaos_mesh_reference.md`, `data/taxonomy_examples.md` | Knowledge added to the prompt in conditions C1 and C2 |
| `RUBRIC.md` | Rules used to judge class fidelity by hand |
| `results/` | Results from the run reported in the paper |
| `docs/SETUP.md` | Step-by-step guide to running the experiment |

## Experiment in short

Each request is run under three conditions:

- **C0** plain prompt (baseline)
- **C1** plus knowledge (NF catalogue, Chaos Mesh reference, taxonomy examples)
- **C2** C1 plus self-repair (validator errors sent back, at most 2 retries)

Setup used in the paper: `gpt-5.4-mini` at temperature 0, Gradiant Open5GS
Helm chart 2.2.0 (14 workloads), Chaos Mesh 2.8.8 schemas, kubeconform v0.8.0,
Kubernetes 1.30.

| | C0 | C1 | C2 |
|---|---|---|---|
| Usable experiments | 7.5% | 70.0% | 72.5% |
| Correct target | 25.0% | 75.0% | 75.0% |
| Mean attempts | 1.0 | 1.0 | 1.0 |

## Reproducing

```bash
pip install -r requirements.txt          # also needs helm (v3.8+) and curl
bash setup/prepare_offline.sh            # renders the chart, builds schemas and catalogue
cp env.example .env                      # add your LLM endpoint, key and model
set -a; source .env; set +a
python3 chaosforge.py generate --condition C0
python3 chaosforge.py generate --condition C1
python3 chaosforge.py generate --condition C2
python3 chaosforge.py summarize           # writes results/fidelity.csv to score by hand
python3 chaosforge.py summarize           # run again after scoring
```

See `docs/SETUP.md` for details. Results can vary slightly between runs even at
temperature 0.

## Use of AI

The scripts, the knowledge files, the fault requests and the rubric were
written with the help of the AI assistant Claude (Anthropic). The class-fidelity
scores in `results/fidelity.csv` were suggested by the assistant and checked by
the author against every generated experiment.

# Results

| File | Contents |
|---|---|
| `per_class.csv` | Usable rate and chosen mechanism per condition and fault class (Table III in the paper) |
| `review_sheet.csv` | Every generated experiment (120): condition, request, mechanism, what it does and the expected 5G impact |
| `fidelity.csv` | Class-fidelity score (1/0) per generation, with notes on every 0 and on notable cases |

Running `python chaosforge.py summarize` on the raw generations in `raw/`
recreates `summary.csv`, `per_class.csv` and `per_request.csv`.

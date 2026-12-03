"""Benchmarks for the independent daily cohort (protocol `bench-v1`).

Every benchmark projects a target from the same last accepted anchor and issuance session as the `indep-v1`
forecast it is paired with, and is scored by the same function. A benchmark never reads bars: its target is a
function of the frozen forecast row and, for the draws, a seed. Simulated rows live outside the production registers.
"""

import hashlib
import json
import random
from statistics import median

from . import independent as ind
from .registry import ROOT, require

CONFIG_PATH = ind.SIM_DIR / "bench_v1_config.json"
FINAL_LABELS = ("hit", "near_miss", "direction_incorrect", "miss", "ambiguous")
UNFINISHED = ("open", "incomplete_data")
LABELS = FINAL_LABELS + UNFINISHED
DETERMINISTIC_FIELDS = """protocol_version benchmark role sim_id issuance_date issuance_position reference_position horizon
target_position target_date label actual_date actual_type session_error config_sha256 cohort_config_sha256
row_sha256""".split()
REPLICATE_FIELDS = ["replicate", "seed_text", "pairs", "model_hits", "draw_hits", "difference", "finalized_draw_windows",
                    *LABELS]
PERCENTILES = (5, 25, 75, 95)


def load_config(path=CONFIG_PATH):
    """The frozen benchmark configuration and its digest. The cohort configuration must be the frozen indep-v1 one."""
    raw = path.read_bytes()
    config = json.loads(raw)
    require(config["protocol"] == "bench-v1" and config["status"] == "frozen", "bench-v1 must be frozen before it runs")
    require(config["cohort_protocol"] == "indep-v1" and config["reference_point"] == "last_accepted_anchor_position",
            "Unsupported bench-v1 cohort")
    for name, spec in config["benchmarks"].items():
        require(spec["role"] in ("single_interval", "full_cycle_reference"), f"{name}: unknown role")
    draws = config["benchmarks"]["seeded_draws"]
    require(draws["min_sessions"] <= draws["max_sessions"] and draws["replicates"] >= 1 and draws["inclusive"] is True,
            "The draw range must be a non-empty inclusive range")
    return config, hashlib.sha256(raw).hexdigest()


def paired_benchmarks(config):
    """Deterministic single-interval benchmarks, paired with the model. The full-cycle references are never paired."""
    return [name for name, spec in config["benchmarks"].items() if spec["role"] == "single_interval"
            and spec["kind"] != "uniform_horizon"]


def full_cycle(config):
    return [name for name, spec in config["benchmarks"].items() if spec["role"] == "full_cycle_reference"]


def reference_position(row, calendar, cohort):
    """The last accepted anchor's position. The issuance is its confirmation session, which the forecast row must agree with."""
    position = int(row["issuance_position"]) - cohort["confirmation_sessions"]
    require(row["training_anchors"].split(";")[-1].split(":")[0] == calendar[position].isoformat(),
            f"{row['sim_id']}: the last training anchor is not the reference anchor")
    return position


def horizon(spec, row, rng=None):
    """Sessions after the reference anchor. Fixed and nominal horizons use the frozen row only, draws use the seeded generator."""
    if spec["kind"] == "fixed_horizon":
        return spec["sessions"]
    if spec["kind"] == "alternate_nominal":
        return spec["short_sessions"] if row["next_label"] == "short" else spec["long_sessions"]
    require(spec["kind"] == "uniform_horizon" and rng is not None, f"{spec['kind']}: needs a seeded generator")
    return rng.randint(spec["min_sessions"], spec["max_sessions"])


def score_target(row, target, bars, calendar, cohort, cache=None):
    """Score a benchmark target with the same function and cohort configuration as the model."""
    key = (row["issuance_position"], target)
    if cache is not None and key in cache:
        return cache[key]
    stub = {"sim_id": row["sim_id"], "issuance_position": row["issuance_position"], "target_position": str(target),
            "target_date": calendar[target].isoformat() if target < len(calendar) else ""}
    out = ind.score(stub, bars, calendar, cohort)
    if cache is not None:
        cache[key] = out
    return out


def deterministic_rows(name, spec, frozen, bars, calendar, cohort, config_sha, cohort_sha):
    rows = []
    for row in frozen:
        reference = reference_position(row, calendar, cohort)
        steps = horizon(spec, row)
        out = score_target(row, reference + steps, bars, calendar, cohort)
        record = {"protocol_version": "bench-v1", "benchmark": name, "role": spec["role"], "sim_id": row["sim_id"],
                  "issuance_date": row["issuance_date"], "issuance_position": row["issuance_position"],
                  "reference_position": str(reference), "horizon": str(steps), "target_position": str(reference + steps),
                  "target_date": out["target_date"], "label": out["label"], "actual_date": out["actual_date"],
                  "actual_type": out["actual_type"], "session_error": out["session_error"], "config_sha256": config_sha,
                  "cohort_config_sha256": cohort_sha}
        record["row_sha256"] = ind.digest(record)
        rows.append(record)
    return rows


def finalized(label):
    return label in FINAL_LABELS


def pair(model_labels, other_labels):
    """Indices of the issuances finalized for both. Exactly these are compared."""
    return [i for i, (a, b) in enumerate(zip(model_labels, other_labels)) if finalized(a) and finalized(b)]


def paired_hits(model_labels, other_labels):
    """The shared denominator and both hit counts, on exactly the issuances finalized for both."""
    paired = pair(model_labels, other_labels)
    return len(paired), sum(model_labels[i] == "hit" for i in paired), sum(other_labels[i] == "hit" for i in paired)


def drop_reason(model_label, other_label):
    """Why an issuance leaves a pairing: the model's window is unfinished, else the benchmark's. None when it is paired."""
    if not finalized(model_label):
        return f"model_{model_label}"
    return None if finalized(other_label) else f"draw_{other_label}"


def replicates(frozen, model_outcomes, bars, calendar, cohort, config):
    """Seeded replicates: one row each, with both hit counts and the shared denominator on the paired issuances.

    Also returns, per issuance, how many replicates paired it and how many dropped it for each reason.
    """
    spec = config["benchmarks"]["seeded_draws"]
    references = [reference_position(row, calendar, cohort) for row in frozen]
    model = [out["label"] for out in model_outcomes]
    cache, rows = {}, []
    drops = [{"paired": 0} for _ in frozen]
    for replicate in range(spec["replicates"]):
        seed_text = spec["seed_text"].format(master_seed=spec["master_seed"], replicate=replicate)
        rng = random.Random(seed_text)
        labels = [score_target(row, ref + horizon(spec, row, rng), bars, calendar, cohort, cache)["label"]
                  for row, ref in zip(frozen, references)]
        pairs, model_hits, draw_hits = paired_hits(model, labels)
        for tally, m, d in zip(drops, model, labels):
            reason = drop_reason(m, d) or "paired"
            tally[reason] = tally.get(reason, 0) + 1
        counts = {label: labels.count(label) for label in LABELS}
        rows.append({"replicate": str(replicate), "seed_text": seed_text, "pairs": str(pairs),
                     "model_hits": str(model_hits), "draw_hits": str(draw_hits),
                     "difference": f"{(model_hits - draw_hits) / pairs:.6f}" if pairs else "",
                     "finalized_draw_windows": str(sum(finalized(label) for label in labels)),
                     **{label: str(count) for label, count in counts.items()}})
    return rows, [{"sim_id": row["sim_id"], "model_label": out["label"], **tally}
                  for row, out, tally in zip(frozen, model_outcomes, drops)]


def percentile(values, q):
    """Linear interpolation between order statistics, the method of numpy's default."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def primary_summary(rows):
    """The paired hit-rate difference across replicates. Replicates without pairs are counted and omitted from the rate summaries."""
    with_pairs = [row for row in rows if int(row["pairs"]) > 0]
    differences = [(int(r["model_hits"]) - int(r["draw_hits"])) / int(r["pairs"]) for r in with_pairs]
    summary = {"replicates": len(rows), "with_pairs": len(with_pairs), "without_pairs": len(rows) - len(with_pairs)}
    if differences:
        denominators = [int(r["pairs"]) for r in with_pairs]
        summary.update(median=median(differences), **{f"p{q:02d}": percentile(differences, q) for q in PERCENTILES},
                       at_or_below_zero=sum(d <= 0 for d in differences) / len(differences),
                       below_zero=sum(d < 0 for d in differences), equal_zero=sum(d == 0 for d in differences),
                       above_zero=sum(d > 0 for d in differences), denominator_min=min(denominators),
                       denominator_median=median(denominators), denominator_max=max(denominators))
    return summary


def paired_table(model_outcomes, benchmark_rows):
    """Model and benchmark on exactly the issuances finalized for both, with the issuances dropped and why."""
    model = [out["label"] for out in model_outcomes]
    other = [row["label"] for row in benchmark_rows]
    paired = pair(model, other)
    dropped = [(benchmark_rows[i]["sim_id"], model[i] if not finalized(model[i]) else "", other[i] if not finalized(other[i]) else "")
               for i in range(len(model)) if i not in paired]

    def errors(outcomes, key):
        return [int(outcomes[i][key]) for i in paired if outcomes[i]["label"] in ("hit", "near_miss")]
    return {"pairs": len(paired), "model": {label: sum(model[i] == label for i in paired) for label in FINAL_LABELS},
            "benchmark": {label: sum(other[i] == label for i in paired) for label in FINAL_LABELS},
            "model_errors": errors(model_outcomes, "session_error"), "benchmark_errors": errors(benchmark_rows, "session_error"),
            "dropped": dropped}


def error_summary(errors):
    """Signed session errors of matched lows, actual minus target. Negative means the low came before the target."""
    return {"matched": len(errors), "mean_signed": sum(errors) / len(errors) if errors else None,
            "mean_abs": sum(abs(e) for e in errors) / len(errors) if errors else None,
            "before": sum(e < 0 for e in errors), "on": sum(e == 0 for e in errors), "after": sum(e > 0 for e in errors)}


def label_counts(labels):
    return {label: labels.count(label) for label in LABELS}


def run(bars, calendar, cohort, cohort_sha, config, config_sha):
    """Replay the cohort, then every benchmark. Returns frozen forecasts, model outcomes, deterministic rows, replicates and per-issuance draw drops."""
    frozen, scored, _, _ = ind.run(bars, calendar, cohort, cohort_sha)
    deterministic = {name: deterministic_rows(name, spec, frozen, bars, calendar, cohort, config_sha, cohort_sha)
                     for name, spec in config["benchmarks"].items() if spec["kind"] != "uniform_horizon"}
    rows, drops = replicates(frozen, scored, bars, calendar, cohort, config)
    return frozen, scored, deterministic, rows, drops

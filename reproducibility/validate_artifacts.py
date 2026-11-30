#!/usr/bin/env python3
"""Deeply validate Causal Evidence Audit artifacts using the standard library."""

import argparse
import hashlib
import json
from pathlib import Path

from archive_v0_1_0 import causal_audit_core as historical
from causal_audit_core import (
    MODELS,
    MAX_ITEMS_PER_FAMILY,
    REGIMES,
    BENCHMARKS,
    SCORING_VERSION,
    benchmark_protocol,
    inference_sources,
    score_generation,
    summarize,
)


HERE = Path(__file__).resolve().parent


class ValidationError(ValueError):
    """Raised when a committed or reproduced artifact is inconsistent."""


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def load_json(path):
    require(path.is_file(), f"missing file: {path}")
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def load_jsonl(path):
    require(path.is_file(), f"missing file: {path}")
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_manifest(root, manifest):
    schema = manifest.get("schema_version")
    require(schema in {1, 2}, "unsupported manifest schema")
    if schema == 1:
        conditions = historical.CONDITIONS
        source_dir = HERE / "archive_v0_1_0"
        source_names = {"causal_audit_core.py", "run_causal_grounding_pilot.py"}
    else:
        benchmark = manifest.get("benchmark")
        require(benchmark in BENCHMARKS, "unsupported benchmark")
        require(manifest.get("scoring_version") == SCORING_VERSION, "unsupported scoring version")
        conditions = benchmark_protocol(benchmark)[2]
        source_dir = HERE
        source_names = set(inference_sources(benchmark))
    model_specs = manifest.get("models")
    require(isinstance(model_specs, dict) and model_specs, "manifest has no models")
    require(set(model_specs).issubset(MODELS), "manifest has an unknown model")
    for model, specification in model_specs.items():
        require(
            specification == MODELS[model],
            f"model repository or revision mismatch for {model}",
        )
    require(manifest.get("regimes") == list(REGIMES), "regime manifest mismatch")
    require(
        manifest.get("conditions") == list(conditions),
        "condition manifest mismatch",
    )
    require(
        manifest.get("decoder")
        == {"strategy": "greedy", "temperature": 0.0, "max_tokens": 96},
        "decoder manifest mismatch",
    )

    expected_artifacts = {
        "benchmark.json",
        *(f"{model}_responses.jsonl" for model in model_specs),
        "summary.json",
    }
    artifact_hashes = manifest.get("artifact_sha256")
    require(
        isinstance(artifact_hashes, dict)
        and set(artifact_hashes) == expected_artifacts,
        "manifest artifact checksum set mismatch",
    )
    for name, expected_hash in artifact_hashes.items():
        path = root / name
        require(path.is_file(), f"manifest artifact is missing: {path}")
        require(
            sha256_file(path) == expected_hash,
            f"artifact checksum mismatch: {path}",
        )
    source_hashes = manifest.get("source_sha256")
    require(
        isinstance(source_hashes, dict)
        and set(source_hashes) == source_names,
        "manifest source checksum set mismatch",
    )
    for name, expected_hash in source_hashes.items():
        path = source_dir / name
        require(path.is_file(), f"manifest source is missing: {path}")
        require(
            sha256_file(path) == expected_hash,
            f"source checksum mismatch: {path}",
        )
    return list(model_specs)


def validate_artifact_directory(root):
    root = root.resolve()
    manifest = load_json(root / "run_manifest.json")
    models = validate_manifest(root, manifest)
    legacy = manifest["schema_version"] == 1
    if legacy:
        build_items, spec, conditions = historical.build_items, historical.condition_spec, historical.CONDITIONS
    else:
        build_items, spec, conditions = benchmark_protocol(manifest["benchmark"])
    n_per_family = manifest.get("n_per_family")
    require(isinstance(n_per_family, int), "manifest n_per_family must be an integer")

    benchmark = load_json(root / "benchmark.json")
    generated_benchmark = build_items(n_per_family)
    require(
        benchmark == generated_benchmark,
        "benchmark.json does not match the benchmark generator",
    )
    item_by_id = {item["id"]: item for item in benchmark}
    require(
        len(item_by_id) == len(benchmark),
        "benchmark item IDs must be unique",
    )

    rows = []
    for model in models:
        model_rows = load_jsonl(root / f"{model}_responses.jsonl")
        expected_count = len(benchmark) * len(REGIMES) * len(conditions)
        require(
            len(model_rows) == expected_count,
            f"{model} must contain {expected_count} generations",
        )
        observed = {
            (row.get("item_id"), row.get("regime"), row.get("condition"))
            for row in model_rows
        }
        expected = {
            (item_id, regime, condition)
            for item_id in item_by_id
            for regime in REGIMES
            for condition in conditions
        }
        require(observed == expected, f"{model} has missing or duplicate conditions")

        for row in model_rows:
            item = item_by_id[row["item_id"]]
            args = model, row["regime"], item, row["condition"], row["raw"]
            recomputed = historical.score_generation(*args) if legacy else score_generation(*args, spec=spec)
            require(
                row == recomputed,
                f"stored row differs from recomputed row: "
                f"{model}/{row['regime']}/{row['item_id']}/{row['condition']}",
            )
        rows.extend(model_rows)

    expected_generation_count = len(rows)
    require(
        manifest.get("generation_count") == expected_generation_count,
        "manifest generation count mismatch",
    )
    committed_summary = load_json(root / "summary.json")
    recomputed_summary = historical.summarize(rows, benchmark) if legacy else summarize(rows, benchmark, conditions)
    require(
        committed_summary == recomputed_summary,
        "summary.json differs from metrics recomputed from raw generations",
    )
    print(
        f"Validated {len(benchmark)} benchmark items, "
        f"{len(rows)} raw generations, every stored score, all checksums, "
        f"and {len(committed_summary)} recomputed model/regime summaries in {root}."
    )
    return {
        "manifest": manifest,
        "benchmark": benchmark,
        "rows": rows,
        "summary": committed_summary,
    }


def rescore_pilot(archived):
    require(archived["manifest"]["schema_version"] == 1, "expected the archived pilot")
    items = {item["id"]: item for item in archived["benchmark"]}
    rescored = []
    changes = []
    for original in archived["rows"]:
        row = score_generation(
            original["model"], original["regime"], items[original["item_id"]],
            original["condition"], original["raw"],
        )
        rescored.append(row)
        fields = {
            key: {"old": original[key], "new": row[key]}
            for key in row if original[key] != row[key]
        }
        if fields:
            changes.append({
                "model": row["model"], "regime": row["regime"], "item_id": row["item_id"],
                "condition": row["condition"], "fields": fields,
            })
    return rescored, {
        "analysis": "rescoring archived generations",
        "scoring_version": SCORING_VERSION,
        "generation_count": len(rescored),
        "input_sha256": archived["manifest"]["artifact_sha256"],
        "scorer_sha256": sha256_file(HERE / "causal_audit_core.py"),
        "changed_rows": changes,
        "summary": summarize(rescored, archived["benchmark"]),
    }


def compare_artifacts(reference, candidate):
    if reference["manifest"]["schema_version"] == 1 and candidate["manifest"]["schema_version"] == 2:
        require(candidate["manifest"]["benchmark"] == "pilot", "cannot compare different benchmarks")
        rows, analysis = rescore_pilot(reference)
        reference = {**reference, "rows": rows, "summary": analysis["summary"]}
    require(
        reference["benchmark"] == candidate["benchmark"],
        "candidate benchmark differs from the reference benchmark",
    )
    require(
        reference["summary"] == candidate["summary"],
        "candidate metrics differ from the reference metrics",
    )
    key = lambda row: (
        row["model"], row["regime"], row["item_id"], row["condition"]
    )
    reference_rows = {key(row): row for row in reference["rows"]}
    candidate_rows = {key(row): row for row in candidate["rows"]}
    require(
        set(reference_rows) == set(candidate_rows),
        "candidate generation keys differ from the reference",
    )
    raw_differences = sum(
        reference_rows[row_key]["raw"] != candidate_rows[row_key]["raw"]
        for row_key in reference_rows
    )
    scored_differences = sum(
        any(
            reference_rows[row_key][field] != candidate_rows[row_key][field]
            for field in reference_rows[row_key]
            if field != "raw"
        )
        for row_key in reference_rows
    )
    print(
        "Candidate reproduces the reference benchmark and all aggregate metrics; "
        f"raw text differs in {raw_differences}/{len(reference_rows)} rows and "
        f"parsed/scored fields differ in {scored_differences}/{len(reference_rows)} rows."
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact-dir", type=Path, default=HERE)
    parser.add_argument("--reference-dir", type=Path)
    parser.add_argument("--full-benchmark", choices=BENCHMARKS,
                        help="require the complete published model and item grid for this benchmark")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check-rescore", type=Path)
    group.add_argument("--write-rescore", type=Path)
    args = parser.parse_args()
    candidate = validate_artifact_directory(args.artifact_dir)
    if args.full_benchmark:
        manifest = candidate["manifest"]
        require(manifest.get("benchmark", "pilot") == args.full_benchmark, "wrong published benchmark")
        require(set(manifest["models"]) == set(MODELS), "published run must contain all models")
        require(manifest["n_per_family"] == MAX_ITEMS_PER_FAMILY, "published run must contain all items")
    if args.check_rescore or args.write_rescore:
        _, analysis = rescore_pilot(candidate)
        if args.write_rescore:
            args.write_rescore.write_text(json.dumps(analysis, indent=2) + "\n", encoding="utf-8")
        else:
            require(analysis == load_json(args.check_rescore), "rescored pilot differs from archived raw outputs")
        print(f"Rescored {analysis['generation_count']} archived generations; {len(analysis['changed_rows'])} rows changed.")
    if args.reference_dir:
        reference = validate_artifact_directory(args.reference_dir)
        compare_artifacts(reference, candidate)


if __name__ == "__main__":
    main()

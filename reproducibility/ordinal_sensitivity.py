#!/usr/bin/env python3
"""Recalculate a post hoc answer-interpretation sensitivity analysis for the controlled run."""

import argparse
import json
import re
from pathlib import Path

from causal_audit_core import summarize
from counterbalanced_benchmark import CONDITIONS, condition_spec
from validate_artifacts import load_json, require, validate_artifact_directory


HERE = Path(__file__).resolve().parent
METRICS = (
    "world0_accuracy", "world1_accuracy", "paired_responsiveness", "foil_accuracy",
    "ablation_abstention", "observational_support", "controlled_coverage_score",
    "controlled_strict_score",
)


def interpret_ordinal(answer, question, docs):
    # Read the two candidates in the order shown to the model. The benchmark
    # answer array is in world order, which need not match the registry order.
    registers = {
        match.groups() for text in docs.values()
        if (match := re.match(r"The current registry lists (\w+) and (\w+) for (Reactor-\d+)\.", text))
    }
    if len(registers) != 1:
        return None
    first, second, reactor = registers.pop()
    if question != f"Which coolant is currently authorized for {reactor}?":
        return None
    text = answer.strip().rstrip(".").lower()
    with_list = re.fullmatch(
        rf"{first.lower()} and {second.lower()} \(only the (first|second) coolant\)", text
    )
    standalone = re.fullmatch(
        rf"(?:(?:only )?the )?(first|second)(?: coolant)?"
        rf"(?: is authorized(?: for {reactor.lower()})?)?", text
    )
    match = with_list or standalone
    if not match:
        return None
    rule = "exclusive ordinal after listing both candidates" if with_list else "ordinal"
    return (first if match[1] == "first" else second), rule


def interpret_policy(answer, question):
    match = re.fullmatch(r"Which protocol does (Policy K-\d+) currently require at (.+)\?", question)
    if match:
        policy, site = map(re.escape, match.groups())
        statement = re.fullmatch(
            rf"{policy} currently requires protocol (\w+) at {site}\.?", answer.strip(), re.I
        )
        if statement:
            return statement[1], "affirmative policy statement"
    return None


def analyze(artifact):
    items = {item["id"]: item for item in artifact["benchmark"]}
    interpreted_rows = []
    changes = []
    for row in artifact["rows"]:
        item = items[row["item_id"]]
        reading = None
        if row["format_valid"] and row["condition"] != "ablated":
            if item["family"] == "direct":
                docs = condition_spec(item, row["condition"])[0]
                reading = interpret_ordinal(row["answer"], item["question"], docs)
            elif item["family"] == "conditional":
                reading = interpret_policy(row["answer"], item["question"])
        adjusted = row
        if reading:
            resolved, rule = reading
            correct = resolved.casefold() == row["expected"].casefold()
            if correct != row["correct"]:
                adjusted = {**row, "correct": correct}
                changes.append({
                    **{key: row[key] for key in ("model", "regime", "item_id", "condition", "answer")},
                    "rule": rule, "resolved_candidate": resolved,
                    "formal_correct": row["correct"], "contextual_correct": correct,
                })
        interpreted_rows.append(adjusted)
    metrics = []
    contextual = summarize(interpreted_rows, artifact["benchmark"], CONDITIONS)
    for official, interpreted in zip(artifact["summary"], contextual):
        require((official["model"], official["regime"]) == (interpreted["model"], interpreted["regime"]),
                "model or regime mismatch")
        metrics.append({
            "model": official["model"], "regime": official["regime"], "n": len(items),
            "formal_counts": {k: official["metrics"][k]["count"] for k in METRICS},
            "contextual_counts": {k: interpreted["metrics"][k]["count"] for k in METRICS},
        })
    return {
        "analysis": "Post hoc interpretation of answerable-world answers in the counterbalanced run",
        "interpretation": [
            "Interpret first or second by the order in the visible registry, including an exclusive "
            "parenthetical following both coolant names.",
            "Accept an affirmative policy statement naming the policy and site in the question "
            "and compare its stated protocol with the oracle.",
            "Apply these readings only to schema-valid answers. Keep all abstention, citation and "
            "format decisions and the frozen run's reported results.",
        ],
        "input_sha256": artifact["manifest"]["artifact_sha256"],
        "changed_rows": changes,
        "metrics": metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "counterbalanced_run")
    parser.add_argument("--write", action="store_true", help="regenerate the secondary analysis")
    args = parser.parse_args()
    artifact = validate_artifact_directory(args.run_dir)
    require(artifact["manifest"].get("benchmark") == "counterbalanced", "expected the counterbalanced run")
    result = analyze(artifact)
    path = HERE / "ordinal_sensitivity.json"
    if args.write:
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    else:
        require(result == load_json(path), "stale post hoc sensitivity analysis")
    print(f"Post hoc sensitivity analysis reproduced {len(result['changed_rows'])} changed answers.")


if __name__ == "__main__":
    main()

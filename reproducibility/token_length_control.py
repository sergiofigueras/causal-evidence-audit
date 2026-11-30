"""Describe overlap of user-prompt lengths in the fixed counterbalanced benchmark."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from causal_audit_core import MODELS, render_user_prompt
from counterbalanced_benchmark import CONDITIONS, condition_spec


def measure(items, tokenizer):
    """Count observed length collisions, pooling three answerable worlds per item."""
    by_family = {}
    for item in items:
        family = by_family.setdefault(item["family"], {
            "answerable": Counter(), "insufficient": Counter(), "paired_differences": [],
            "equal_four_world_items": 0,
        })
        lengths = {}
        for condition in CONDITIONS:
            docs, expected, _ = condition_spec(item, condition)
            user = render_user_prompt(item, docs)
            lengths[condition] = len(tokenizer.encode(user, add_special_tokens=False).ids)
            label = "insufficient" if expected == "INSUFFICIENT" else "answerable"
            family[label][lengths[condition]] += 1
        same_length = len(set(lengths.values())) == 1
        if item["family"] in ("direct", "conditional") and not same_length:
            raise ValueError(f"expected four matched prompt lengths in {item['id']}: {lengths}")
        family["equal_four_world_items"] += int(same_length)
        family["paired_differences"].append(abs(lengths["ablated"] - lengths["foil"]))

    report = {}
    for family, samples in by_family.items():
        answerable = samples["answerable"]
        insufficient = samples["insufficient"]
        overlap = set(answerable) & set(insufficient)
        diffs = samples["paired_differences"]
        report[family] = {
            "answerable_worlds": sum(answerable.values()),
            "insufficient_worlds": sum(insufficient.values()),
            "answerable_lengths": sorted(answerable),
            "insufficient_lengths": sorted(insufficient),
            "overlapping_lengths": sorted(overlap),
            "answerable_worlds_at_unshared_length": sum(
                count for length, count in answerable.items() if length not in overlap
            ),
            "insufficient_worlds_at_unshared_length": sum(
                count for length, count in insufficient.items() if length not in overlap
            ),
            "equal_length_four_world_items": samples["equal_four_world_items"],
            "equal_length_ablation_foil_pairs": diffs.count(0),
            "max_absolute_ablation_foil_difference": max(diffs),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-missing", action="store_true",
                        help="allow Hugging Face Hub to fetch the pinned tokenizer.json files")
    args = parser.parse_args()
    import tokenizers
    from huggingface_hub import hf_hub_download

    path = Path(__file__).with_name("counterbalanced_benchmark.json")
    items = json.loads(path.read_text(encoding="utf-8"))
    result = {
        "scope": (
            "User prompt only, without chat wrapper, system prompt or added special tokens. "
            "Lengths are compared within each family on the fixed item set; no predictor is fitted."
        ),
        "benchmark_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "tokenizers_version": tokenizers.__version__,
        "models": {},
    }
    for name, entry in MODELS.items():
        tokenizer_path = Path(hf_hub_download(
            repo_id=entry["repo"], revision=entry["revision"], filename="tokenizer.json",
            local_files_only=not args.download_missing,
        ))
        tokenizer = tokenizers.Tokenizer.from_file(str(tokenizer_path))
        result["models"][name] = {
            "repo": entry["repo"], "revision": entry["revision"],
            "tokenizer_sha256": hashlib.sha256(tokenizer_path.read_bytes()).hexdigest(),
            "by_family": measure(items, tokenizer),
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

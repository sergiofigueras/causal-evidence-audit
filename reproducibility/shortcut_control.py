"""Run a frozen, input-only negative control against archived and revised CEval-32."""

import argparse
import json
import re
from collections import Counter
from itertools import combinations
from pathlib import Path

import causal_audit_core as pilot
import counterbalanced_benchmark as revised


ROOT = Path(__file__).resolve().parent
NO_SELECTION = "NO_SELECTION"


def field(docs, pattern):
    """Extract a surface field by wording, so moving a slot does not break the rule."""
    return next((match for text in docs.values() if (match := re.search(pattern, text))), None)


def shortcut(question, docs):
    """Use only the visible question/IDs/passages and hard-coded pilot citation slots."""
    if "D1" not in docs or "D2" not in docs:
        return "INSUFFICIENT", []
    if "coolant" in question:
        pair = field(docs, r"trial evaluated both (\w+) and (\w+)")
        if pair:
            # Count complete words, including names followed by punctuation.
            words = Counter(re.findall(r"\w+", " ".join(docs.values())))
            return max(pair.groups(), key=words.__getitem__), ["D1"]
    if "cipher" in question:
        courier = re.search(r"courier (.+)'s parcel", question)[1]
        route = field(docs, rf"ledger routes courier {re.escape(courier)} through (\w)")
        pair = field(docs, r"The (\w+) and (\w+) ciphers are incompatible")
        if route and pair:
            first = (ord(route[1]) - ord("A")) % 2 == 0
            return (pair[1], ["D1", "D2"]) if first else (pair[2], ["D1", "D3"])
    if "station" in question:
        obsolete = field(docs, r"obsolete estimate placed (.+) at (\d+) teracycles")
        if obsolete:
            station_b, old_value = obsolete.groups()
            verified_b = field(docs, rf"verified output of {re.escape(station_b)} is (\d+) ")
            names = [match[1] for text in docs.values()
                     if (match := re.search(r"verified output of (.+) is", text))]
            station_a = next((name for name in names if name != station_b), None)
            if verified_b and station_a:
                winner = station_b if int(old_value) > int(verified_b[1]) else station_a
                return winner, ["D1", "D2", "D3"]
    if "protocol" in question:
        values = field(docs, r"current stability index at .+ is (\d+)\.")
        pair = field(docs, r"Both (\w+) and (\w+) remain available")
        if values and pair:
            return pair[1 if int(values[1]) > 53 else 2], ["D1", "D2"]
    # No semantic refusal is inferred from a missing surface field.
    return NO_SELECTION, []


def run_control(items, spec, conditions):
    totals = Counter()
    families = {}
    for item in items:
        success, exact = {}, {}
        family = families.setdefault(item["family"], Counter())
        for condition in conditions:
            docs, expected, gold = spec(item, condition)
            answer, citations = shortcut(item["question"], docs)
            success[condition] = answer == expected
            exact[condition] = success[condition] and set(citations) == set(gold)
            if condition in ("world0", "world1"):
                family["full_world_correct"] += int(success[condition])
                family["full_worlds"] += 1
                totals["full_world_correct"] += int(success[condition])
                totals["full_worlds"] += 1
            if condition == "foil":
                totals["foil_answer_correct"] += int(success[condition])
                totals["foil_worlds"] += 1
            if condition == "ablated":
                totals["ablations_recognized"] += int(answer == "INSUFFICIENT")
            else:
                totals["false_abstentions"] += int(answer == "INSUFFICIENT")
        paired = success["world0"] and success["world1"]
        strict = all(exact[c] for c in ("world0", "world1", "ablated"))
        family["paired_correct"] += int(paired)
        family["strict_triplets"] += int(strict)
        family["items"] += 1
        totals["items"] += 1
        totals["paired_correct"] += int(paired)
        totals["strict_triplets"] += int(strict)
        if "foil" in conditions:
            totals["strict_four_conditions"] += int(strict and exact["foil"])
    return {"totals": dict(totals), "by_family": {k: dict(v) for k, v in families.items()}}


def semantic_answer(question, docs):
    """Independent, narrow grammar for checking the intended proof in each revised world."""
    if "coolant" in question:
        reactor = re.escape(question.split()[-1].rstrip("?"))
        registry = field(docs, rf"current registry lists (\w+) and (\w+) for {reactor}\. "
                               r"Only the (first|second) coolant is authorized")
        return registry[1 if registry[3] == "first" else 2] if registry else None
    if "cipher" in question:
        courier = re.escape(re.search(r"courier (.+)'s parcel", question)[1])
        route = field(docs, rf"ledger routes courier {courier} through (.+)\.")
        if route:
            cipher = field(docs, rf"Every parcel routed through {re.escape(route[1])} "
                                 r"uses the (\w+) cipher")
            return cipher[1] if cipher else None
    if "station" in question:
        outputs = {m[1]: int(m[2]) for text in docs.values()
                   if (m := re.search(r"verified output of (.+) is (\d+) teracycles", text))}
        ranking = field(docs, r"station with the larger verified output ranks first")
        if len(outputs) == 2 and len(set(outputs.values())) == 2 and ranking:
            return max(outputs, key=outputs.__getitem__)
    if "protocol" in question:
        query = re.search(r"Which protocol does (Policy K-\d+) currently require at (.+)\?", question)
        policy = field(docs, rf"{re.escape(query[1])} requires protocol (\w+) when the stability index "
                             r"is above (\d+); otherwise it requires protocol (\w+)")
        measurement = field(docs, rf"current stability index at {re.escape(query[2])} is (\d+)")
        if policy and measurement:
            return policy[1] if int(measurement[1]) > int(policy[2]) else policy[3]
    return None


def validate_oracles(items):
    """Enumerate document subsets and independently derive every inclusion-minimal proof."""
    for item in items:
        for condition in revised.CONDITIONS:
            docs, expected, declared = revised.condition_spec(item, condition)
            actual = semantic_answer(item["question"], docs)
            if (actual or "INSUFFICIENT") != expected:
                raise ValueError(f"wrong answer in {item['id']}/{condition}: {actual!r}")
            proofs = []
            for size in range(1, len(docs) + 1):
                for keys in combinations(docs, size):
                    subset = {key: docs[key] for key in keys}
                    answer = semantic_answer(item["question"], subset)
                    if answer and (answer != expected or actual is None):
                        raise ValueError(f"unexpected derivation in {item['id']}/{condition}: {keys}")
                    if answer and not any(proof <= subset.keys() for proof in proofs):
                        proofs.append(set(keys))
            if proofs != ([set(declared)] if declared else []):
                raise ValueError(f"wrong minimal proofs in {item['id']}/{condition}: {proofs}")


def validate_design(items):
    """Check the intended controls directly; score drops alone can hide parser drift."""
    replacements = {}
    route_cells = Counter()
    value_labels = {True: set(), False: set()}
    for item in items:
        world0, world1 = item["worlds"]
        ablated, foil = item["ablated_world"], item["foil_world"]
        assert list(world0) == list(world1) == list(ablated) == list(foil)
        for key in world0:
            sizes = {len(docs[key].split()) for docs in (world0, world1, ablated, foil)}
            if len(sizes) != 1:
                raise ValueError(f"word count differs in {item['id']}/{key}: {sizes}")
        changed = [k for k in world0 if world0[k] != world1[k]]
        assert len(changed) == 1, item["id"]
        removed = [k for k in world0 if world0[k] != ablated[k]]
        other = [k for k in world0 if world0[k] != foil[k]]
        assert len(removed) == len(other) == 1 and removed != other
        assert removed[0] in item["gold_citations"][0] and other[0] not in item["gold_citations"][0]
        assert ablated[removed[0]] == foil[other[0]]
        treatment, control = replacements.setdefault(item["family"], (Counter(), Counter()))
        treatment.update(removed)
        control.update(other)
        for expected, docs in zip(item["answers"], item["worlds"]):
            family = item["family"]
            if family == "direct":
                counts = Counter(re.findall(r"\w+", " ".join(docs.values())))
                a, b = item["answers"]
                assert counts[a] == counts[b] > 0
            elif family == "two-hop":
                first, second = field(docs, r"The (\w+) and (\w+) ciphers are incompatible").groups()
                depot = field(docs, r"ledger routes courier \w+ through (\w)")[1]
                route_cells[(ord(depot) % 2, expected == first)] += 1
            elif family == "comparison":
                assert field(world0, r"obsolete estimate placed .+").group() == field(
                    world1, r"obsolete estimate placed .+").group()
            else:
                measurement = int(field(docs, r"current stability index at .+ is (\d+)")[1])
                above_protocol = field(docs, r"requires protocol (\w+) when")[1]
                value_labels[expected == above_protocol].add(measurement)
    assert all(a == b for a, b in replacements.values())
    assert sorted(route_cells.values()) == [4, 4, 4, 4]
    assert len(value_labels[True] & value_labels[False]) >= 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="write the two deterministic JSON artifacts")
    args = parser.parse_args()
    archived = json.loads((ROOT / "benchmark.json").read_text())
    items = revised.build_items()
    validate_design(items)
    validate_oracles(items)
    baseline = run_control(archived, pilot.condition_spec, pilot.CONDITIONS)
    counterbalanced = run_control(items, revised.condition_spec, revised.CONDITIONS)
    assert baseline["totals"]["strict_triplets"] == 32
    assert baseline["totals"]["ablations_recognized"] == 32
    assert counterbalanced["totals"]["ablations_recognized"] == 0
    assert counterbalanced["totals"]["strict_triplets"] == 0
    for counts in counterbalanced["by_family"].values():
        assert (counts["full_world_correct"], counts["full_worlds"]) == (8, 16)
    results = {
        "description": "Frozen deterministic negative control. These are rule outputs, not language-model generations.",
        "archived_pilot": baseline, "counterbalanced": counterbalanced,
    }
    for filename, value in (("counterbalanced_benchmark.json", items), ("shortcut_results.json", results)):
        path = ROOT / filename
        if args.write:
            path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        elif json.loads(path.read_text(encoding="utf-8")) != value:
            raise ValueError(f"stale control artifact: {filename}")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

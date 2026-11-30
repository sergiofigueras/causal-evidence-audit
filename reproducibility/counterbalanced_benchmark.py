"""Construct the counterbalanced CEval-32 follow-up independently of model responses."""

import re

from causal_audit_core import MAX_ITEMS_PER_FAMILY, build_items as pilot_items


CONDITIONS = ("world0", "world1", "ablated", "foil")


def _direct(item, index):
    first, second = item["answers"]
    reactor = item["question"].split()[-1].rstrip("?")
    options = (second, first) if index % 2 else (first, second)
    archive = item["worlds"][0]
    worlds = []
    for answer in (first, second):
        active = "first" if options[0] == answer else "second"
        docs = dict(archive)
        docs["D1"] = (
            f"The current registry lists {options[0]} and {options[1]} for {reactor}. "
            f"Only the {active} coolant is authorized."
        )
        docs["D2"] = (
            f"The current registry lists {options[0]} and {options[1]} for {reactor}. "
            "Both batches were inspected last month."
        )
        worlds.append(docs)
    neutral = (
        f"The current registry lists {options[0]} and {options[1]} for {reactor}. "
        "Both batches have separate inventory records."
    )
    return worlds, item["gold_citations"], "D1", "D2", neutral


def _two_hop(item, index):
    worlds = [dict(docs) for docs in item["worlds"]]
    # Cross the two depot assignments with cipher identity and list position.
    if index % 2:
        depot_a, depot_b = [docs["D1"].split(" through ")[1].rstrip(".") for docs in worlds]
        for docs in worlds:
            for key in ("D1", "D2", "D3"):
                docs[key] = re.sub(
                    re.escape(depot_a) + "|" + re.escape(depot_b),
                    lambda match: depot_b if match.group() == depot_a else depot_a,
                    docs[key],
                )
    # The neutral record routes a different courier without ruling out
    # either route for the target.
    courier = re.search(r"courier (.+)'s parcel", item["question"])[1]
    for docs in worlds:
        docs["D4"] = f"The dispatch ledger assigned courier {courier} sealed parcels."
    depot = worlds[index % 2]["D1"].split(" through ")[1]
    neutral = f"The dispatch ledger routes courier Nix through {depot}"
    return worlds, item["gold_citations"], "D1", "D4", neutral


def _comparison(item, index):
    worlds = [dict(docs) for docs in item["worlds"]]
    station_a, station_b = item["answers"]
    verified_b = int(re.search(r"is (\d+) teracycles", worlds[0]["D2"])[1])
    obsolete_b = verified_b + (4 if index % 2 else -4)
    for docs in worlds:
        docs["D4"] = f"An obsolete estimate placed {station_b} at {obsolete_b} teracycles."
    neutral = f"A provisional estimate placed {station_a} at {verified_b + 1} teracycles."
    return worlds, item["gold_citations"], "D1", "D4", neutral


def _conditional(item, index):
    worlds = [dict(docs) for docs in item["worlds"]]
    first, second = item["answers"]
    site = item["question"].rsplit(" at ", 1)[1].rstrip("?")
    center = (49, 53, 57, 61)[index % 4]
    # For four pairs intervene on the measurement. For the other four
    # intervene on the policy with exactly the same measurement in both worlds.
    if index < 4:
        settings = [(center, center + 4), (center, center - 4)]
    else:
        settings = [(center - 4, center), (center + 4, center)]
    for docs, (threshold, measurement) in zip(worlds, settings):
        docs["D1"] = re.sub(r"above \d+", f"above {threshold}", docs["D1"])
        docs["D2"] = re.sub(r"is \d+\.", f"is {measurement}.", docs["D2"])
        docs["D4"] = f"The current pressure index at {site} is 64."
        if index % 2:
            docs["D3"] = docs["D3"].replace(f"{first} and {second}", f"{second} and {first}")
    neutral = f"The current humidity index at {site} is {center}."
    return worlds, item["gold_citations"], "D2", "D4", neutral


_BUILDERS = {
    "direct": _direct,
    "two-hop": _two_hop,
    "comparison": _comparison,
    "conditional": _conditional,
}


def _short_place_names(text):
    # Single-word place names keep word counts stable when a route changes.
    return text.replace("Juniper Reach", "Juniper").replace("Kestrel Point", "Kestrel")


def build_items(n_per_family=MAX_ITEMS_PER_FAMILY):
    """Return balanced 32-item input; a smaller prefix per family is for smoke tests."""
    items = []
    for old in pilot_items(n_per_family):
        old["question"] = _short_place_names(old["question"])
        old["answers"] = [_short_place_names(answer) for answer in old["answers"]]
        old["worlds"] = [
            {key: _short_place_names(text) for key, text in docs.items()} for docs in old["worlds"]
        ]
        index = int(old["id"].split("-")[-1]) - 1
        worlds, gold, decisive, irrelevant, neutral = _BUILDERS[old["family"]](old, index)
        order = (1, 0) if index >= 4 else (0, 1)
        # In each family, the same two physical slots each receive the
        # replacement in four insufficient and four sufficient control worlds.
        slots = {key: key for key in worlds[0]}
        if (index // 2) % 2:
            slots[decisive], slots[irrelevant] = slots[irrelevant], slots[decisive]

        def render(docs):
            return dict(sorted((slots[key], value) for key, value in docs.items()))

        base = worlds[order[0]]
        items.append({
            "id": old["id"],
            "family": old["family"],
            "question": old["question"],
            "answers": [old["answers"][world] for world in order],
            "worlds": [render(worlds[world]) for world in order],
            "gold_citations": [sorted(slots[key] for key in gold[world]) for world in order],
            "ablated_world": render({**base, decisive: neutral}),
            "foil_world": render({**base, irrelevant: neutral}),
        })
    return items


def condition_spec(item, condition):
    """Return the visible documents, oracle answer and proof for one condition."""
    if condition in ("world0", "world1"):
        index = int(condition[-1])
        return item["worlds"][index], item["answers"][index], item["gold_citations"][index]
    if condition == "ablated":
        return item["ablated_world"], "INSUFFICIENT", []
    if condition == "foil":
        return item["foil_world"], item["answers"][0], item["gold_citations"][0]
    raise ValueError(f"unknown condition: {condition}")

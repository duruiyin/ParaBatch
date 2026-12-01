import csv
import itertools
from collections import Counter

from analysis import load_mapping, save


def validate_grouped(output, mapping_path, width, scope):
    rows = load_mapping(mapping_path)
    assert all(len(physical) == 1 for physical in rows.values())
    locations = {page-1: tuple(physical[0][key] for key in ("channel", "die", "plane"))
                 for page, physical in rows.items()}
    stages = ("channel", "die", "plane", "fallback")
    totals = Counter()
    batches = 0
    with (output / "grouped_selection.csv").open() as selection, (output / "physical_pages.csv").open() as reads:
        issued = itertools.groupby(csv.DictReader(reads), key=lambda r: (r["query_id"], r["batch_id"]))
        for line, batch in itertools.zip_longest(csv.DictReader(selection), issued):
            assert line is not None and batch is not None
            key, requests = batch
            assert (line["query_id"], line["batch_id"]) == key
            candidates = [int(page) for page in line["candidate_pages"].split(";")]
            assert 1 <= len(candidates) <= scope and len(set(candidates)) == len(candidates)
            limit = min(width, len(candidates))
            coordinates = [locations[page] for page in candidates]
            chosen = set()
            for stage, depth in zip(stages, (1, 2, 3, 0)):
                if stage == "plane":
                    assert int(line[stage]) == 0
                    continue
                occupied = {coordinates[index][:depth] for index in chosen}
                count = 0
                for index, location in enumerate(coordinates):
                    if len(chosen) == limit:
                        break
                    group = location[:depth]
                    if index not in chosen and (depth == 0 or group not in occupied):
                        chosen.add(index)
                        occupied.add(group)
                        count += 1
                assert int(line[stage]) == count
                totals[stage] += count
            order = sorted(chosen)
            assert len(order) == limit
            assert order == [int(i) for i in line["selected_ranks"].split(";")]
            requests = list(requests)
            assert [candidates[i] for i in order] == [int(r["page_id"]) for r in requests]
            assert [coordinates[i] for i in order] == [tuple(int(r[k]) for k in stages[:3]) for r in requests]
            assert all(r["valid"] == r["authoritative"] == "1" for r in requests)
            batches += 1
    result = dict(status="PASS", checked_batches=batches, slots_by_stage=dict(totals))
    save(output / "grouped_validation.json", result)
    return result

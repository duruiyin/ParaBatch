import csv
import itertools
from collections import Counter
from pathlib import Path

from analysis import load_mapping, save


def validate_topology(out, mapping_path, mode, scope):
    mapping = load_mapping(mapping_path)
    assert all(len(rows) == 1 for rows in mapping.values())
    locations = {page - 1: tuple(rows[0][key] for key in ("channel", "die", "plane"))
                 for page, rows in mapping.items()}
    totals = Counter()
    used_in_batches = Counter()
    stages = ("channel", "die", "plane", "fallback")
    depths = (1, 2, 3, 0) if mode in ("multilevel_top50", "grouped_top50") else (1, 0)
    batches = 0
    with (out / "topology_selection.csv").open() as selections, (out / "physical_pages.csv").open() as physical:
        groups = itertools.groupby(csv.DictReader(physical),
                                   key=lambda r: (r["query_id"], r["batch_id"]))
        for row, group in itertools.zip_longest(csv.DictReader(selections), groups):
            assert row is not None and group is not None
            key, issued = group
            assert (row["query_id"], row["batch_id"]) == key
            candidates = [int(x) for x in row["candidate_nodes"].split(";")]
            assert 1 <= len(candidates) <= scope and len(set(candidates)) == len(candidates)
            coords = [locations[node // 6] for node in candidates]
            width = min(len(candidates), 8)
            chosen = set()
            stage_counts = Counter()
            for depth in (1, 2, 0):
                if len(chosen) == width:
                    break
                used = {coords[rank][:depth] for rank in chosen} if depth else set()
                for rank, coord in enumerate(coords):
                    if rank in chosen or (depth and coord[:depth] in used):
                        continue
                    chosen.add(rank)
                    stage_counts[depth] += 1
                    used.add(coord[:depth])
                    if len(chosen) == width:
                        break
            assert len(chosen) == width
            ranks = sorted(chosen)
            assert ranks == [int(x) for x in row["selected_ranks"].split(";")]
            assert [candidates[r] for r in ranks] == [int(r["node_id"]) for r in issued]
            for stage, depth in zip(stages, (1, 2, 3, 0)):
                assert int(row[stage]) == stage_counts[depth]
                totals[stage] += stage_counts[depth]
                used_in_batches[stage] += bool(stage_counts[depth])
            batches += 1
    result = dict(status="PASS", checked_batches=batches,
                  slots_by_stage=dict(totals), batches_using_stage=dict(used_in_batches))
    save(out / "topology_validation.json", result)
    return result


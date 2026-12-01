# ParaBatch

Code accompanying *ParaBatch: Unlocking SSD Internal Parallelism in Graph-based ANN Search*.

ParaBatch selects candidates for batched SSD reads in graph-based approximate nearest neighbor (ANN) search. It uses the physical channel and die of each candidate page to reduce contention among requests in the same batch. This repository contains patches for DiskANN, Starling, and MARGO, a FEMU patch for physical mapping and I/O counters, and a SIFT100K smoke test.

## Paper methods and code

| Paper method | Selection rule | Patches |
| --- | --- | --- |
| **ParaBatch-ch** · §3.2, single-level greedy candidate selection (GCS) | Start with the highest-ranked batch. For each channel-conflicting slot, probe later candidates and use the first one whose channel is free in the current batch. Keep the original candidate if no replacement is found within the probe limit. | [DiskANN](patches/DiskANN/channel.patch), [Starling](patches/Starling/channel.patch), [MARGO](patches/MARGO/channel.patch) |
| **ParaBatch-die** · §3.2, single-level GCS | Apply the same replacement rule at the physical die level. A die is identified by its channel and local die ID. | [DiskANN](patches/DiskANN/die.patch), [Starling](patches/Starling/die.patch), [MARGO](patches/MARGO/die.patch) |
| **ParaBatch-multi** · §3.3, hierarchical candidate selection (HCS) | Scan a bounded prefix of ranked candidates. Fill the batch with candidates on newly encountered channels first, then candidates on newly encountered dies, then remaining candidates. Submit the selected candidates in their original rank order. The implementation is `select_grouped_topology_batch()`. | [DiskANN](patches/DiskANN/multilevel.patch), [Starling](patches/Starling/multilevel.patch), [MARGO](patches/MARGO/multilevel.patch) |

DiskANN integrates selection in `src/pq_flash_index.cpp` (`cached_beam_search()`). Starling and MARGO integrate it in `src/page_search.cpp`. For the physical mapping in §4, the [FEMU patch](patches/FEMU/working-tree-vs-base.patch) exposes NAND locations and counters. The smoke test uses [mapping.py](mapping.py) to combine filesystem extents with FEMU mappings and export each index page's channel, die, and plane.

Each strategy patch applies to a pinned upstream revision and is built separately. See [provenance.json](provenance.json) for upstream revisions and archived source hashes.

## Run the SIFT100K smoke test

Follow the [build and run guide](reproduce/README.md). The test requires an x86-64 Linux host with KVM, FEMU built from the pinned revision, a prepared Linux guest image, and the matching SIFT100K inputs and indexes. The guide specifies the expected environment, commands, and input manifests. The guest image and prebuilt indexes are external prerequisites.

For each of DiskANN, Starling, and MARGO, the test runs the baseline and all three ParaBatch variants in a FEMU guest. It uses the first 20 SIFT100K queries with `L=200`, `W=8`, `K=50`, and 4 KiB logical and NAND pages. The single-level runs use unlimited replacement probes. HCS uses a candidate scope of 20. The baseline uses the channel build with ParaBatch selection disabled.

The test checks batch selection, logical and physical I/O counts, NAND reads, and mapping stability. The included acceptance records cover four configurations per system. [DiskANN](reproduce/acceptance-20261201.json) · [Starling](reproduce/acceptance-starling-20261201.json) · [MARGO](reproduce/acceptance-margo-20261201.json)

**Evaluation coverage.** The included reproduction workflow covers the SIFT100K smoke test. The paper's full evaluation uses additional workloads, experiment settings, and parameter sweeps. Those runs and the data and scripts needed to regenerate the paper figures are outside the scope of this package.

## Source and licensing

See [upstream-notices/](upstream-notices/) for upstream license and copyright notices and [RELEASE-RIGHTS.md](RELEASE-RIGHTS.md) for the publication status of the patches and scripts in this candidate package.

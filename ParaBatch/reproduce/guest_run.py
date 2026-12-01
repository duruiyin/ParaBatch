import sys
from pathlib import Path
from types import SimpleNamespace

strategy, condition, algorithm = sys.argv[1:]
root = Path(__file__).resolve().parent
variant = 'channel' if strategy == 'baseline' else strategy
sys.path.insert(0, str(root / 'runners' / variant))
import runner

index = root / 'ssd/index'
diskann = algorithm == 'DiskANN'
entry = 'apps/search_disk_index' if diskann else 'tests/search_disk_index'
runner.execute(SimpleNamespace(
    algorithm=algorithm, W=8, queries=20, scope=20 if strategy=='grouped' else None,
    binary=root / 'builds' / variant / 'build' / entry,
    index_prefix=str(index / 'sift100k') if diskann else str(index) + '/',
    disk_index=index / ('sift100k_disk.index' if diskann else '_disk.index'),
    base=root / 'inputs/sift100k_base.fbin', query=root / 'small_inputs/sift100k_query.fbin',
    gt=root / 'small_inputs/sift100k_gt100.bin', mapping=root / 'before/logical_to_physical.csv',
    output=root / 'runs' / strategy,
), condition, True, 0)

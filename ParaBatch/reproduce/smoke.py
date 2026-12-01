"""Build ANN variants and run the four SIFT100K checks on one private FEMU."""
import argparse
import csv
import hashlib
import itertools
import json
from pathlib import Path
import shlex
import struct
import tarfile
import sys
from datetime import datetime
from getpass import getpass

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE / 'legacy'))
import femu_support as femu

MODES = {'baseline': 'baseline', 'channel': 'avoid_unlimited',
         'die': 'avoid_unlimited', 'grouped': 'grouped_top50'}
ARCHIVE_SHA = '9238c3d84c87951d91c6b3fb713fdcd1884f85aef155b3c6c622664d4b55bf6d'


def read(path):
    return json.loads(path.read_text())


def audit(folder, strategy, mapping, algorithm):
    metric = read(folder / 'metrics.json')
    command = read(folder / 'command.json')
    assert metric['completed_queries'] == 20 and metric['diagnostic']
    assert metric['actual_nand_page_reads'] == metric['total_logical_requests'] == metric['total_physical_page_requests']
    retries = metric['retry_totals']['retry_count']
    slots = metric['batch_metrics']['actual_slots']
    assert bool(command['avoid_enabled']) == (strategy != 'baseline')
    with (folder / 'batch_metrics_raw.csv').open() as stream:
        batches = list(csv.DictReader(stream))
    assert len(batches) == metric['completed_batches'] and sum(int(b['actual_slots']) for b in batches) == slots
    assert all(1 <= int(b['actual_slots']) <= 8 for b in batches)
    if strategy != 'grouped':
        assert 'CONFLICT_CANDIDATE_SCOPE' not in command['env']
        assert retries == sum(sum(map(int, b['slot_retries'].split(';'))) for b in batches)
        assert command['retry_max'] == ('not_applicable' if strategy == 'baseline' else 'unlimited')
        if strategy == 'baseline':
            assert not any(metric['retry_totals'].values())
        else:
            assert metric['retry_validation']['status'] == 'PASS'
        tries = slots + retries
    else:
        assert command['env']['CONFLICT_CANDIDATE_SCOPE'] == '20'
        validation = metric['topology_validation' if algorithm == 'DiskANN' else 'grouped_validation']
        assert validation['status'] == 'PASS'
        assert validation['slots_by_stage'].get('plane', 0) == 0
        with mapping.open() as stream:
            channels = {int(r['file_page']) - 1: int(r['channel']) for r in csv.DictReader(stream)}
        tries = 0
        trace_name = 'topology_selection.csv' if algorithm == 'DiskANN' else 'grouped_selection.csv'
        with (folder / trace_name).open() as stream:
            for batch, row in itertools.zip_longest(batches, csv.DictReader(stream)):
                assert batch and row
                assert all(batch[k] == row[k] for k in ('query_id', 'batch_id'))
                column = 'candidate_nodes' if algorithm == 'DiskANN' else 'candidate_pages'
                candidates = list(map(int, row[column].split(';')))
                width = int(batch['actual_slots'])
                assert width == min(8, len(candidates)) and len(candidates) <= 20 and int(row['plane']) == 0
                seen = set()
                for visits, node in enumerate(candidates, 1):
                    seen.add(channels[node // 6 if algorithm == 'DiskANN' else node])
                    if len(seen) == width:
                        break
                assert visits == int(batch['grouped_candidate_visits'])
                tries += visits
    return dict(status='PASS', queries=20, batches=len(batches), slots=slots, slot_tries=tries,
                nand_pages=metric['actual_nand_page_reads'], candidate_scope=20 if strategy=='grouped' else None)


def main(args):
    algorithm = args.algorithm
    diskann = algorithm == 'DiskANN'
    graph_name = 'sift100k_disk.index' if diskann else '_disk.index'
    entry = 'apps/search_disk_index' if diskann else 'tests/search_disk_index'
    legacy = HERE / 'legacy' if diskann else HERE / 'legacy' / algorithm
    manifest = read(HERE / 'sift100k-inputs.json' if diskann else legacy / 'manifest.json')
    revision = '78256bbab4685e1774e78d331e081a153be26823' if diskann else manifest['upstream']['commit']
    patch_dir = REPO / 'patches' / algorithm
    femu.R = args.output.resolve()
    femu.R.mkdir(parents=True, exist_ok=False)
    femu.QEMU = args.qemu.resolve(strict=True)
    femu.CFG[algorithm] = (args.port, graph_name, f'build/{entry}')
    session = datetime.now().strftime('%Y%m%dT%H%M%S')
    femu.G = f'/home/femu/paraann_smoke_{algorithm.lower()}_{session}'
    archive_sha = femu.sha(args.upstream_archive)
    if not diskann:
        assert args.archive_sha256 and archive_sha == args.archive_sha256
    elif archive_sha != ARCHIVE_SHA:
        expected = {}
        for line in (HERE/'diskann-upstream-files.sha256').read_text().splitlines():
            digest, name = line.split(' ', 1)
            expected[name] = digest
        with tarfile.open(args.upstream_archive, 'r:gz') as archive:
            actual = {}
            for member in archive:
                if member.isdir():
                    continue
                assert member.isfile() and member.name.startswith('source/')
                name = member.name[len('source/'):]
                assert name in expected and name not in actual
                actual[name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
        assert actual == expected
    inputs = manifest['inputs']
    layout = manifest['index']
    for directory, hashes in (('inputs', inputs), (f'{algorithm}/layout', layout)):
        assert {name: femu.sha(args.index / directory / name) for name in hashes} == hashes
    femu.save(femu.R/'build-inputs.json', dict(
        algorithm=algorithm, upstream_commit=revision, upstream_archive_sha256=archive_sha,
        patches={p.name:femu.sha(p) for p in patch_dir.glob('*.patch')},
        femu_sha256=femu.sha(femu.QEMU), inputs=inputs, index=layout,
    ))
    femu.sudo(['true'])
    result = {}
    print('BOOTING', flush=True)
    with femu.VM(algorithm, args.image.resolve(strict=True), session, 'no_superpage') as vm:
        run = lambda command, root=False: femu.run(vm.c, command, root=root)
        g = femu.G
        assert b'FEMU BLACKBOX' in run('cat /sys/block/nvme0n1/device/model').upper()
        assert int(run('cat /sys/block/nvme0n1/size')) == 134217728
        topology = struct.unpack('<IHH6I4Q', run('nvme admin-passthru /dev/nvme0 --opcode=0xe6 --cdw10=9 -r -b -l64', True))
        assert topology[0] == 0x544f504f and topology[3:9] == (512,8,8,4,4,1)
        assert topology[10:] == (0,80000,1250)
        assert not run('wipefs -n /dev/nvme0n1', True).strip()
        assert not run('findmnt -rn -S /dev/nvme0n1 || true', True).strip()
        femu.save(vm.root/'blank_device.json',dict(topology=topology, no_signatures=True))
        run(f'test ! -e {g} && mkdir -p {g}/inputs {g}/layout {g}/patches')
        def upload(folder, paths):
            run(f'mkdir -p {folder}')
            femu.upload(vm, folder, [(p,p.name) for p in paths])
        upload(g,[HERE/'guest_run.py',HERE/'build-diskann.sh',HERE/'legacy/make_prefix.py',REPO/'mapping.py',args.upstream_archive])
        upload(f'{g}/patches',sorted(patch_dir.glob('*.patch')))
        for v in ('channel','die','grouped'):
            upload(f'{g}/runners/{v}',sorted((legacy/v).glob('*.py')))
        upload(f'{g}/inputs',[args.index/'inputs'/name for name in inputs])
        upload(f'{g}/layout',[args.index/algorithm/'layout'/name for name in layout])
        run(f'mkfs.ext4 -F -E lazy_itable_init=0,lazy_journal_init=0 /dev/nvme0n1 > {g}/mkfs.log 2>&1'
            f' && mkdir {g}/ssd && mount -o noatime /dev/nvme0n1 {g}/ssd'
            f' && chown femu:femu {g}/ssd && echo 2 > /sys/block/nvme0n1/queue/nomerges', True)
        run(f'mkdir {g}/ssd/index && cp {g}/layout/* {g}/ssd/index/ && sync')
        assert run(f'cd {g}/layout && sha256sum *') == run(f'cd {g}/ssd/index && sha256sum *')
        run(f'mount -o remount,ro {g}/ssd',True)
        graph=f'{g}/ssd/index/{graph_name}'
        mount=run(f'findmnt -rn -o SOURCE,TARGET,FSTYPE,OPTIONS --target {graph}').decode()
        assert mount.startswith('/dev/nvme0n1 ') and 'ro,' in mount
        femu.save(vm.root/'mount_proof.json',dict(mount=mount.strip(),graph=graph))
        run(f'python3 {g}/mapping.py {graph} {g}/before 4096',True)
        femu.collect(vm,f'{g}/before',vm.root/'before')
        run(f'python3 {g}/make_prefix.py {g}/inputs {g}/small_inputs 20')
        print('BUILDING', algorithm, flush=True)
        try:
            run(f'bash {g}/build-diskann.sh {g}/{shlex.quote(args.upstream_archive.name)} {g}/builds {g}/patches {algorithm}')
        finally:
            with vm.c.open_sftp() as client:
                for v in ('channel', 'die', 'grouped'):
                    out = vm.root / 'builds' / v
                    out.mkdir(parents=True)
                    for name in ('configure.log', 'build.log', 'binary.sha256', 'source-inputs.sha256', 'linked-libraries.txt'):
                        try:
                            client.get(f'{g}/builds/{v}/{name}', str(out / name))
                        except FileNotFoundError:
                            continue
        assert all((vm.root / 'builds' / v / 'binary.sha256').is_file() for v in ('channel', 'die', 'grouped'))
        (vm.root/'guest-toolchain.txt').write_bytes(run('cmake --version; c++ --version; python3 --version; nvme version; uname -sr'))
        for strategy, condition in MODES.items():
            print('MEASURING',strategy,flush=True)
            remote=f'{g}/runs/{strategy}/{condition}/diagnostic_20'
            local=vm.root/'runs'/strategy
            local.mkdir(parents=True)
            try:
                femu.stream(vm,f'python3 -u {g}/guest_run.py {strategy} {condition} {algorithm}',local/'runner.log','no_superpage')
            finally:
                femu.collect(vm,remote,local/'evidence')
            folder,=list((local/'evidence').glob('attempt_*'))
            assert read(folder/'validation.json')['status']=='PASS'
            result[strategy]=audit(folder,strategy,vm.root/'before/logical_to_physical.csv',algorithm)
            femu.save(local/'audit.json',result[strategy])
        run(f'python3 {g}/mapping.py {graph} {g}/after 4096',True)
        femu.collect(vm,f'{g}/after',vm.root/'after')
        for filename in ('topology_info.bin','fiemap.json','physical_map.csv','logical_to_physical.csv'):
            assert femu.sha(vm.root/'before'/filename) == femu.sha(vm.root/'after'/filename)
    assert read(vm.root/'shutdown_proof.json')['status']=='STOPPED'
    femu.save(femu.R/'acceptance.json',dict(status='PASS',algorithm=algorithm,session=str(vm.root),mapping_stable=True,
              dedicated_vm_stopped=True,results=result))
    print('PASS',json.dumps(result),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('qemu','image','index','upstream-archive','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--algorithm', choices=('DiskANN','Starling','MARGO'), default='DiskANN')
    parser.add_argument('--archive-sha256')
    parser.add_argument('--port',type=int,default=19438)
    parser.add_argument('--credentials-stdin',action='store_true')
    args=parser.parse_args()
    read_credentials = input if args.credentials_stdin else getpass
    femu.PW.update(host=read_credentials('' if args.credentials_stdin else 'Host sudo password: '),
                   guest=read_credentials('' if args.credentials_stdin else 'Guest password: '))
    main(args)

"""Dedicated FEMU lifecycle and counters from the verified 4 KiB experiment."""
import datetime
import hashlib
import logging
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tarfile
import time

import paramiko

logging.getLogger('paramiko').setLevel(logging.CRITICAL)

R = Path(__file__).resolve().parent
G: str
QEMU: Path
CFG = {
    "DiskANN": (19438, "sift100k_disk.index", "build/apps/search_disk_index"),
    "Starling": (19393, "_disk.index", "build/tests/search_disk_index"),
}
MODES = {"no_superpage": (1, 0, 0)}
PW = {}

def save(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n');tmp.replace(path)

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()

def log(*args):print(datetime.datetime.now().astimezone().isoformat(),*args,flush=True)

def sudo(argv):
    p=subprocess.run(['sudo','-S','-p','']+list(map(str,argv)),input=(PW['host']+'\n').encode(),capture_output=True)
    if p.returncode:raise RuntimeError((argv,p.returncode,p.stderr.decode(errors='replace')[-3000:]))
    return p.stdout

def connect(port):
    assert port in [v[0] for v in CFG.values()]
    c=paramiko.SSHClient();c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect('127.0.0.1',port=port,username='femu',password=PW['guest'],allow_agent=False,look_for_keys=False,timeout=5,banner_timeout=8)
    c.get_transport().set_keepalive(15);return c

def run(c,command,root=False,timeout=2400):
    if root:command='sudo -S -p "" sh -c '+shlex.quote('set -eu; '+command)
    i,o,e=c.exec_command(command,timeout=timeout)
    if root:i.write(PW['guest']+'\n');i.flush()
    data=o.read();err=e.read();rc=o.channel.recv_exit_status()
    if rc:raise RuntimeError((command,rc,data[-2500:].decode(errors='replace'),err[-2500:].decode(errors='replace')))
    return data

class VM:
    def __init__(self,algo,base,session,mode=None):
        self.algo=algo;self.port=CFG[algo][0];self.base=base;self.session=session;self.mode=mode
        self.root=R/'sessions'/session/algo/(mode or 'builder');self.root.mkdir(parents=True,exist_ok=False)
        self.vm=self.root/'vm';self.vm.mkdir();self.c=None;self.pid=None;self.proc=None
    def __enter__(self):
        with socket.socket() as sock:sock.bind(('127.0.0.1',self.port))
        self.base_sha=sha(self.base)
        overlay=self.vm/'os.qcow2'
        subprocess.run(['qemu-img','create','-q','-f','qcow2','-F','qcow2','-b',str(self.base),str(overlay)],check=True)
        self.name='EXP121-SIFT100K-'+self.algo+'-'+self.session+'-'+(self.mode or 'builder')
        argv=[str(QEMU),'-name',self.name,'-enable-kvm','-cpu','host','-smp','4','-m','4G',
          '-device','virtio-scsi-pci,id=scsi0','-device','scsi-hd,drive=hd0','-drive',f'file={overlay},if=none,aio=native,cache=none,format=qcow2,id=hd0']
        if self.mode:
            dev = 'femu,devsz_mb=65536,namespaces=1,femu_mode=1,secsz=512,secs_per_pg=8,pgs_per_blk=256,blks_per_pl=688,pls_per_lun=4,superpage_npages=1,enable_multiplane_read=0,enable_multiplane_align=0,enable_multiplane_trace=0,placement_mode=1,luns_per_ch=4,nchs=8,pg_rd_lat=80000,pg_wr_lat=200000,blk_er_lat=2000000,ch_xfer_lat=1250,gc_thres_pcent=75,gc_thres_pcent_high=95'
            argv+=['-device',dev]
        argv+=['-net',f'user,hostfwd=tcp:127.0.0.1:{self.port}-:22','-net','nic,model=virtio','-display','none','-serial',f'file:{self.vm}/serial.log','-monitor','none','-qmp','unix:qmp.sock,server,nowait','-pidfile',str(self.vm/'qemu.pid')]
        assert '/dev/' not in ' '.join(argv)
        self.argv=argv;save(self.vm/'command.json',argv)
        self.logfile=(self.vm/'qemu.log').open('ab')
        env={k:v for k,v in os.environ.items() if not k.startswith('FEMU_')}
        self.proc=subprocess.Popen(['sudo','-S','-p','']+argv,stdin=subprocess.PIPE,stdout=self.logfile,stderr=subprocess.STDOUT,cwd=self.vm,env=env,start_new_session=True)
        self.proc.stdin.write((PW['host']+'\n').encode());self.proc.stdin.close()
        try:
            for _ in range(100):
                if self.proc.poll() is not None:raise RuntimeError('Private QEMU exited: '+str(self.vm/'qemu.log'))
                try:self.c=connect(self.port);break
                except Exception:time.sleep(2)
            if not self.c:raise TimeoutError('Private VM boot')
            self.pid=int(sudo(['cat',self.vm/'qemu.pid']))
            actual=[v.decode() for v in sudo(['cat',f'/proc/{self.pid}/cmdline']).split(b'\0') if v]
            assert actual==argv
            save(self.root/'instance_identity.json',dict(pid=self.pid,port=self.port,name=self.name,command=actual,base=str(self.base),base_sha256=self.base_sha,no_passthrough=True))
            return self
        except Exception:self.__exit__(None,None,None);raise
    def __exit__(self,*args):
        if self.c:
            try:
                i,o,e=self.c.exec_command('sudo -S -p "" systemctl poweroff');i.write(PW['guest']+'\n');i.flush()
            except Exception:pass
            self.c.close()
        if self.proc:
            for _ in range(150):
                if self.proc.poll() is not None:break
                time.sleep(1)
            if self.proc.poll() is None:
                if self.pid is None and (self.vm/'qemu.pid').exists():self.pid=int(sudo(['cat',self.vm/'qemu.pid']))
                if self.pid:
                    expected = tuple(arg.encode() for arg in self.argv)
                    code = (
                        'import os, signal, sys; '
                        f'p={self.pid}; path=f"/proc/{self.pid}/cmdline"; '
                        'os.path.exists(path) or sys.exit(0); '
                        'raw=open(path,"rb").read(); raw or sys.exit(0); '
                        f'assert tuple(raw.rstrip(bytes(1)).split(bytes(1))) == {expected!r}; '
                        'os.kill(p, signal.SIGTERM)'
                    )
                    sudo(['python3','-c',code]);self.proc.wait(timeout=30)
            assert self.proc.poll() is not None
            self.logfile.close()
        assert sha(self.base)==self.base_sha,'Read-only backing image changed'
        save(self.root/'shutdown_proof.json',dict(status='STOPPED',backing_unchanged=True,dedicated_instance_only=True))

def upload(vm,remote,files):
    s=vm.c.open_sftp()
    try:
        for local,name in files:s.put(str(local),remote+'/'+name)
    finally:s.close()

def collect(vm,remote,dest):
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    i,o,e=vm.c.exec_command('tar -czf - -C '+shlex.quote(remote)+' .',timeout=3600)
    archive=dest/'guest_evidence.tgz'
    with archive.open('wb') as f:
        for b in iter(lambda:o.read(1048576),b''):f.write(b)
    rc=o.channel.recv_exit_status();err=e.read();assert rc==0,err
    with tarfile.open(archive) as t:
        for m in t.getmembers():
            p=(dest/m.name).resolve();assert p==dest.resolve() or dest.resolve() in p.parents
            assert not m.issym() and not m.islnk()
        t.extractall(dest)
    # Retain raw files without a duplicate compressed copy on the result disk.
    archive.unlink()

def ftl_stats(vm):
    raw=sudo(['cat',vm.vm/'planeann_ftl_stats.log']).decode()
    return raw,{k.strip():v.strip() for k,v in re.findall(r'^([^:\n]+):\s*([^\n]+)',raw,re.M)}

def stream(vm,command,dest,mode):
    command='sudo -S -p "" sh -c '+shlex.quote('set -eu; '+command)
    i,o,e=vm.c.exec_command(command,timeout=14400);i.write(PW['guest']+'\n');i.flush()
    with Path(dest).open('wb', buffering=0) as f:
        while True:
            b=o.readline()
            if not b:break
            if isinstance(b,str):b=b.encode()
            f.write(b)
            if b.startswith(b'DEVICE_SNAPSHOT '):
                request=json.loads(b[len(b'DEVICE_SNAPSHOT '):]);target=request['output'];assert target.startswith(G+'/') and '..' not in target
                raw,c=ftl_stats(vm)
                assert int(c['User Read Pages'])==request['expected_mapped_pages']==request['expected_host_reads'],(c,request)
                assert all(int(c[k])==0 for k in ['GC Read Pages','GC Write Pages','User Write Pages','Erase Blocks'])
                assert int(c['MP Read Enabled'])==MODES[mode][1] and int(c['MP Align Enabled'])==MODES[mode][2]
                assert int(c['User Read Rounds'])==int(c['User Read Pages'])-3*int(c['MP Read Groups']),c
                if mode=='no_superpage':assert int(c['MP Read Groups'])==0
                if mode=='superpage_aligned':assert int(c['MP Read Groups'])==request['expected_host_reads'] and int(c['MP Fallback Groups'])==0,c
                result=dict(status='PASS',actual_nand_page_reads=int(c['User Read Pages']),counters=c,source='dedicated FEMU actual counters reset after warmup',hardware_mode=mode)
                code='from pathlib import Path; p=Path('+repr(target)+'); (p/"device_io_validation.json").write_text('+repr(json.dumps(result))+'); (p/"device_ftl_stats.txt").write_text('+repr(raw)+'); (p/"device_snapshot_captured").write_text("captured")'
                run(vm.c,'python3 -c '+shlex.quote(code),True)
            elif not b.startswith(b'QUERY '):log(vm.algo,mode,b.decode(errors='replace').strip())
        f.flush()
    err=e.read();rc=o.channel.recv_exit_status()
    if rc:raise RuntimeError(('guest runner failed',rc,err.decode(errors='replace')[-3000:],str(dest)))

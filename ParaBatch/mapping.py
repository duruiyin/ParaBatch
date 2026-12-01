import os, sys, json, struct, fcntl, subprocess, csv, math
from pathlib import Path
disk, out, logical_bytes = sys.argv[1:]
logical_bytes = int(logical_bytes)
out = Path(out); out.mkdir(parents=True, exist_ok=True)
def admin(sub, length, start=0, count=0):
    cmd=['nvme','admin-passthru','/dev/nvme0','--opcode=0xe6','--cdw10='+str(sub),'-r','-b','-l'+str(length)]
    if count: cmd += ['--cdw12='+str(start & 0xffffffff),'--cdw13='+str(start >> 32),'--cdw14='+str(count)]
    p=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
    if len(p.stdout)!=length: raise RuntimeError((len(p.stdout),length,p.stderr))
    return p.stdout
info=admin(9,64)
(out/'topology_info.bin').write_bytes(info)
v=struct.unpack('<IHH6I4Q',info)
assert v[0]==0x544f504f and v[3:9]==(512,8,8,4,4,1),v
(out/'topology.json').write_text(json.dumps(dict(zip(['magic','version','header_bytes','sector_bytes','sectors_per_page','channels','dies_per_channel','planes_per_die','placement_mode','total_lpn','mapping_epoch','page_read_latency_ns','channel_transfer_latency_ns'],v)),indent=2))
physical_bytes=v[3]*v[4]
assert physical_bytes==4096 and logical_bytes==4096
fd=os.open(disk,os.O_RDONLY)
extents=[]; start=0
while True:
    buf=bytearray(32+56*256)
    struct.pack_into('<QQIIII',buf,0,start,0xffffffffffffffff-start,1,0,256,0)
    fcntl.ioctl(fd,0xc020660b,buf,True)
    n=struct.unpack_from('<QQIIII',buf)[3]
    if not n: break
    last=False
    for i in range(n):
        e=struct.unpack_from('<QQQQQIIII',buf,32+56*i)
        logical, physical, length=e[:3]; flags=e[5]
        assert not flags & (2|4|0x800),e
        extents.append((logical,physical,length,flags))
        start=logical+length;last=bool(flags&1)
    if last: break
os.close(fd)
(out/'fiemap.json').write_text(json.dumps(extents,indent=2))
lpns=set()
for _,p,n,_ in extents: lpns.update(range(p//physical_bytes,math.ceil((p+n)/physical_bytes)))
mapping={}; sorted_lpns=sorted(lpns); idx=0
while idx<len(sorted_lpns):
    first=sorted_lpns[idx]; count=1
    while idx+count<len(sorted_lpns) and sorted_lpns[idx+count]==first+count and count<1024: count+=1
    raw=admin(10,32+32*count,first,count)
    (out/('map_%d.bin'%first)).write_bytes(raw)
    hdr=struct.unpack_from('<IHHIIQQ',raw)
    assert hdr[3]==count and hdr[0]==0x544f504f,hdr
    for j in range(count):
        rec=struct.unpack_from('<QQ4H2I',raw,32+j*32)
        assert rec[5]==1,rec
        mapping[rec[0]]=rec
    idx+=count
with (out/'physical_map.csv').open('w') as f:
    w=csv.writer(f,lineterminator="\n");w.writerow(['lpn','ppa','channel','die','plane','valid','block','page']);w.writerows(mapping.values())
size=os.path.getsize(disk)
with (out/'logical_to_physical.csv').open('w') as f:
    w=csv.writer(f,lineterminator="\n");w.writerow(['file_page','request_byte_offset','lpn','ppa','channel','die','plane','block','page'])
    for offset in range(logical_bytes,size,logical_bytes):
        req_lpns=set(); covered=0
        for logical,p,n,_ in extents:
            a=max(offset,logical); b=min(offset+logical_bytes,logical+n)
            if a<b:
                pa=p+a-logical;pb=p+b-logical;covered+=b-a
                req_lpns.update(range(pa//physical_bytes,math.ceil(pb/physical_bytes)))
        assert covered==logical_bytes,(offset,covered)
        for lpn in sorted(req_lpns):
            r=mapping[lpn];w.writerow([offset//logical_bytes,offset,lpn,r[1],r[2],r[3],r[4],r[6],r[7]])
print('mapping pages',size//logical_bytes-1,'physical lpns',len(mapping),'epoch',v[10])

assert admin(9,64)==info, "Physical mapping changed while captured"

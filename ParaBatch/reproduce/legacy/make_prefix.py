"""Produce matching query and GT prefixes; GT stores all IDs followed by distances."""
import sys,struct,json,hashlib
from pathlib import Path
source,destination=map(Path,sys.argv[1:3]);count=int(sys.argv[3]);assert count>=10
destination.mkdir(exist_ok=False)
for name in ['sift100k_query.fbin','sift100k_gt100.bin']:
 b=(source/name).read_bytes();n,k=struct.unpack_from('<II',b);assert 10<=count<=n
 if 'gt' in name:
  assert len(b)==8+n*k*8
  out=struct.pack('<II',count,k)+b[8:8+count*k*4]+b[8+n*k*4:8+n*k*4+count*k*4]
 else:
  assert len(b)==8+n*k*4
  out=struct.pack('<II',count,k)+b[8:8+count*k*4]
 (destination/name).write_bytes(out)
print('Created matching query and GT prefix',count)

"""Streaming physical-batch validation and reproducible latency statistics."""
import csv,struct,json,math,statistics,itertools
from collections import Counter,defaultdict
from pathlib import Path

LEVELS=('channel','die','plane')
def readcsv(path):
 with Path(path).open(newline='') as f:return list(csv.DictReader(f))
def save(path,data):Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
def latency_summary(values):
 v=sorted(values);assert v and all(math.isfinite(x) and x>0 for x in v)
 r=dict(count=len(v),mean_us=statistics.mean(v),min_us=v[0],max_us=v[-1],quantile_method='nearest_rank: sorted[ceil(p*N)-1]')
 for name,p in [('p50',.5),('p90',.9),('p95',.95),('p99',.99),('p999',.999)]:r[name+'_us']=v[math.ceil(p*len(v))-1]
 return r

def profiles(path):
 with Path(path).open('rb') as f:
  h=f.read(24);assert len(h)==24 and h[:8]==b'PAGEBT2\0' and struct.unpack_from('<II',h,8)==(2,4096)
  while True:
   b=f.read(24)
   if not b:return
   assert len(b)==24
   q,bid,w,n,np=struct.unpack('<QIIII',b);raw=f.read(np*4);assert len(raw)==np*4
   yield (q,bid),dict(width=w,requests=n,pages=struct.unpack('<'+'I'*np,raw))

def load_mapping(path):
 m=defaultdict(list)
 for r in readcsv(path):m[int(r['file_page'])].append({k:int(v) for k,v in r.items()})
 return m

def compatible(page,others,mapping):
 mine=[r['channel'] for r in mapping[page+1]]
 used={r['channel'] for p in others for r in mapping[p+1]}
 return len(set(mine))==len(mine) and not set(mine)&used

def channel_load(pages,mapping):
 counts=[0]*8
 for page in pages:
  assert len(mapping[page+1])==1
  for row in mapping[page+1]:counts[row['channel']]+=1
 return counts

def channel_score(load):return max(load),sum(n*n for n in load)

def audit_channel_batch(final_pages,decisions,mapping,enabled):
 current=list(final_pages)
 def old(d):return int(d.get('original_page',d.get('old_page')))
 def new(d):
  if d.get('reason',d.get('outcome'))=='replaced':return int(d.get('replacement_page',d.get('new_page')))
  return old(d)
 for dec in reversed(decisions):
  slot=int(dec['slot']);assert current[slot]==new(dec)
  current[slot]=old(dec)
 initial_score=channel_score(channel_load(current,mapping))
 byslot={int(d['slot']):d for d in decisions};assert len(byslot)==len(decisions)
 assert list(byslot)==sorted(byslot)
 for slot in range(len(current)):
  triggered=enabled and not compatible(current[slot],current[:slot],mapping)
  assert triggered==(slot in byslot),'missing or spurious channel decision'
  if not triggered:continue
  dec=byslot[slot];assert old(dec)==current[slot]
  others=[p for i,p in enumerate(current) if i!=slot]
  assert others==[int(p) for p in dec['other_selected_pages'].split(';') if p],'decision-time selections mismatch'
  if new(dec)!=old(dec):assert compatible(new(dec),others,mapping)
  current[slot]=new(dec)
 assert current==list(final_pages)
 final_score=channel_score(channel_load(current,mapping));assert final_score<=initial_score
 return dict(channel_initial_peak=initial_score[0],channel_initial_square_sum=initial_score[1],
             channel_accepted_replacements=sum(new(d)!=old(d) for d in decisions))

def analyze(d,mapping_path=None,algorithm=None,width=4):
 d=Path(d);mapping=load_mapping(mapping_path) if mapping_path else None
 stats=readcsv(d/'query_stats.csv');n=len(stats);assert [int(r['query_id']) for r in stats]==list(range(n))
 command=json.loads((d/'command.json').read_text())
 enabled=command['avoid_enabled'] and command['condition'] not in ('multilevel_top50','grouped_top50')
 perq=[dict(query_id=q,completed_batches=0,logical_requests=0,physical_requests=0,partial_batches=0) for q in range(n)]
 ag={k:dict(conflicted=0,degree_sum=0,units_sum=0,degree_bins=[0]*4,unit_bins=[0]*4) for k in LEVELS}
 outcome=Counter();physical_rows=0;batch_count=0;successful_decisions=0
 decision_path=d/'replacement_decisions.csv'
 def decision_groups():
  if not decision_path.exists():return
  with decision_path.open(newline='') as f:
   for key,g in itertools.groupby(csv.DictReader(f),lambda r:(int(r['query_id']),int(r['batch_id']))):yield key,list(g)
 dit=iter(decision_groups());pending=next(dit,None)
 fields=['query_id','batch_id','requested_width','logical_request_count','physical_page_request_count']+[f'{l}_{x}' for l in LEVELS for x in ('max_conflict_degree','conflicting_units')]+[f'channel_{c}_requests' for c in range(8)]+['channel_peak','channel_square_sum','channel_peak_lower_bound','channel_peak_gap','channel_initial_peak','channel_initial_square_sum','channel_accepted_replacements']
 pairfields=['query_id','batch_id','level','unit','physical_request_count','nodes','page_ids','ppas']
 with (d/'physical_pages.csv').open(newline='') as tf,(d/'per_batch.csv').open('w',newline='') as bf,(d/'conflict_members.csv').open('w',newline='') as cf:
  bw=csv.DictWriter(bf,fieldnames=fields);bw.writeheader();cw=csv.DictWriter(cf,fieldnames=pairfields);cw.writeheader()
  groups=itertools.groupby(csv.DictReader(tf),lambda r:(int(r['query_id']),int(r['batch_id'])))
  for prof,item in itertools.zip_longest(profiles(d/'page_batches.bin'),groups):
   assert prof is not None and item is not None,'profile/trace length mismatch'
   key,meta=prof;tkey,g=item;assert key==tkey
   assert meta['width']==width and 1<=meta['requests']<=width, 'W batch contract violated'
   q,bid=key;assert 0<=q<n and bid==perq[q]['completed_batches'];rows=list(g)
   assert len(rows)==meta['requests'] and all(int(r['valid'])==int(r['authoritative'])==1 for r in rows)
   if algorithm=='DiskANN':
    req=defaultdict(list)
    for r in rows:req[int(r['logical_request_index'])].append(r)
    assert sorted(req)==list(range(meta['requests']))
    page_counts=Counter()
    for rr in req.values():
     ps={int(r['page_id']) for r in rr};assert len(ps)==1;page_counts[next(iter(ps))+1]+=1
   else:
    page_counts=Counter(int(r['page_id'])+1 for r in rows if int(r['physical_request_index'])==0)
    assert len(page_counts)==meta['requests'] and all(v==1 for v in page_counts.values())
   assert page_counts==Counter(meta['pages']),'profile pages disagree'
   for r in rows:
    assert int(r['query_id'])==q and int(r['batch_id'])==bid and int(r['requested_width'])==meta['width'] and int(r['logical_request_count'])==meta['requests']
    page=int(r['page_id']);idx=int(r['physical_request_index'])
    if algorithm=='DiskANN':assert int(r['node_id'])//6==page
    if mapping:
     actual=mapping[page+1][idx]
     assert all(int(r[k])==actual[k] for k in ('lpn','ppa','channel','die','plane'))
   batch=dict(query_id=q,batch_id=bid,requested_width=meta['width'],logical_request_count=meta['requests'],physical_page_request_count=len(rows))
   for li,l in enumerate(LEVELS,1):
    members=defaultdict(list)
    for r in rows:members[tuple(int(r[k]) for k in LEVELS[:li])].append(r)
    degree=max(map(len,members.values()))-1;units=sum(len(g)>=2 for g in members.values())
    batch[f'{l}_max_conflict_degree']=degree;batch[f'{l}_conflicting_units']=units
    a=ag[l];a['conflicted']+=int(degree>0);a['degree_sum']+=degree;a['units_sum']+=units;a['degree_bins'][min(degree,3)]+=1;a['unit_bins'][min(units,3)]+=1
    for u,rr in members.items():
     if len(rr)>1:cw.writerow(dict(query_id=q,batch_id=bid,level=l,unit='/'.join(map(str,u)),physical_request_count=len(rr),nodes=';'.join(r['node_id'] for r in rr),page_ids=';'.join(r['page_id'] for r in rr),ppas=';'.join(r['ppa'] for r in rr)))
   load=Counter(int(r['channel']) for r in rows)
   batch.update({f'channel_{c}_requests':load[c] for c in range(8)})
   batch.update(channel_peak=max(load.values()),channel_square_sum=sum(v*v for v in load.values()),channel_peak_lower_bound=math.ceil(len(rows)/8))
   batch['channel_peak_gap']=batch['channel_peak']-batch['channel_peak_lower_bound']
   decisions=pending[1] if pending and pending[0]==key else []
   batch.update(audit_channel_batch([p-1 for p in meta['pages']],decisions,mapping,enabled))
   bw.writerow(batch);batch_count+=1;physical_rows+=len(rows)
   z=perq[q];z['completed_batches']+=1;z['logical_requests']+=meta['requests'];z['physical_requests']+=len(rows);z['partial_batches']+=int(meta['requests']<meta['width'])
   if pending:
    assert pending[0]>=key,'unmatched earlier decision'
    if pending[0]==key:
     for dec in pending[1]:
      reason=dec.get('reason',dec.get('outcome'));assert reason in ('replaced','no_compatible_candidate');outcome[reason]+=1
      if mapping:
       old=int(dec.get('original_page',dec.get('old_page')))
       if 'other_selected_pages' in dec:
        others=[int(x) for x in dec['other_selected_pages'].split(';') if x]
        assert not compatible(old,others[:int(dec['slot'])],mapping),'slot must still conflict with current earlier selections'
        assert not compatible(old,others,mapping)
        if reason=='replaced':
         new=int(dec.get('replacement_page',dec.get('new_page')));assert new!=old and compatible(new,others,mapping)
         if algorithm!='DiskANN':assert new not in others
       elif reason=='replaced':
        new=int(dec['new_page']);newnode=int(dec['new_node'])
        assert any(int(r['node_id'])==newnode and int(r['page_id'])==new for r in rows)
        others=[int(r['page_id']) for r in rows if int(r['page_id'])!=new]
        assert compatible(new,others,mapping)
        olddie={(r['channel'],r['die']) for r in mapping[old+1]}
        assert len(olddie)<len(mapping[old+1]) or any((r['channel'],r['die']) in olddie for p in others for r in mapping[p+1])
      successful_decisions+=int(reason=='replaced')
     pending=next(dit,None)
 assert pending is None
 for q,s in enumerate(stats):
  z=perq[q];assert z['completed_batches']==int(s['n_hops']) and z['logical_requests']==int(s.get('logical_requests',s.get('io_pages')))
 with (d/'query_work.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(perq[0]));w.writeheader();w.writerows(perq)
 summary=dict(queries_with_batches=n,completed_batch_count=batch_count,average_batches_per_query=batch_count/n,physical_page_requests=physical_rows,partial_batches=sum(r['partial_batches'] for r in perq),levels={},replacement_outcomes=dict(outcome),successful_replacements_verified=successful_decisions,mapping_verified=mapping is not None)
 for l,a in ag.items():
  summary['levels'][l]=dict(batches_with_conflict=a['conflicted'],conflict_batch_fraction=a['conflicted']/batch_count,zero_conflict_batch_fraction=1-a['conflicted']/batch_count,mean_max_conflict_degree=a['degree_sum']/batch_count,mean_conflicting_units=a['units_sum']/batch_count,max_conflict_degree_bins=a['degree_bins'],conflicting_units_bins=a['unit_bins'])
 save(d/'conflict_summary.json',summary)
 return summary

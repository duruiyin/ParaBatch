"""Reconcile THIS diagnostic's eligible probes, conflicting slots, batches and queries."""
import csv,itertools
from collections import defaultdict,Counter
from pathlib import Path
from analysis import readcsv,load_mapping,compatible,save
COUNTERS=('retry_count','conflict_slot_count','replacement_count','fallback_count',
          'retry_limit_stop_count','candidate_exhausted_count','zero_probe_fallback_count')
OBSERVED=('max_slot_retry_observed',)
def verify_retry(directory,mapping_path,retry_max,algorithm):
 d=Path(directory);mapping=load_mapping(mapping_path);stats=readcsv(d/'query_stats.csv')
 counts=[Counter() for _ in stats];batches=defaultdict(Counter);slots={}
 for row in readcsv(d/'retry_slots.csv'):
  q,b,s=(int(row[k]) for k in ('query_id','batch_id','slot'));key=(q,b,s)
  assert key not in slots and 0<=q<len(stats)
  assert row['retry_max']==retry_max
  probes=int(row['slot_retry_count']);replaced=row['outcome']=='replaced'
  assert row['outcome'] in ('replaced','fallback')
  assert probes>=int(replaced)
  cap=int(retry_max) if retry_max in ('1','2','3') else None
  assert cap is None or probes<=cap
  assert int(row['budget_reached'])==int(cap is not None and probes==cap)
  reason=row['stop_reason'];assert reason in ('replaced','retry_limit','candidate_exhausted')
  assert replaced==(reason=='replaced')
  assert int(row['candidate_loop_exhausted'])==int(reason=='candidate_exhausted')
  if reason=='retry_limit':assert cap is not None and probes==cap
  if not replaced:
   assert row['original_node']==row['final_node'] and row['original_page']==row['final_page'],'fallback lost original request'
  totals=dict(retry_count=probes,conflict_slot_count=1,replacement_count=int(replaced),fallback_count=int(not replaced),retry_limit_stop_count=int(reason=='retry_limit'),candidate_exhausted_count=int(reason=='candidate_exhausted'),zero_probe_fallback_count=int(not replaced and not probes))
  counts[q].update(totals);batches[(q,b)].update(totals)
  counts[q]['max_slot_retry_observed']=max(counts[q]['max_slot_retry_observed'],probes)
  slots[key]=row
 seen=set()
 with (d/'retry_attempts.csv').open(newline='') as f:
  for key,g in itertools.groupby(csv.DictReader(f),lambda r:tuple(int(r[k]) for k in ('query_id','batch_id','slot'))):
   assert key in slots and key not in seen;seen.add(key);slot=slots[key];found=False;probes=0
   for row in g:
    assert not found,'probing continued after success'
    probes+=1;assert int(row['probe_index'])==probes
    others=[int(v) for v in row['other_selected_pages'].split(';') if v]
    page=int(row['candidate_page']);node=int(row['candidate_node']);ok=bool(int(row['compatible']))
    assert 0<=node<100000 and page not in others if algorithm!='DiskANN' else 0<=node<100000
    if algorithm=='DiskANN':assert node//6==page
    assert ok==compatible(page,others,mapping)
    if ok:assert page==int(slot['final_page']) and node==int(slot['final_node'])
    found=ok
   assert probes==int(slot['slot_retry_count']) and found==(slot['outcome']=='replaced')
 for key,row in slots.items():assert (key in seen)==(int(row['slot_retry_count'])>0)
 for q,row in enumerate(stats):
  for k in COUNTERS+OBSERVED:assert counts[q][k]==int(row[k]),(q,k,counts[q][k],row[k])
  assert counts[q]['conflict_slot_count']==counts[q]['replacement_count']+counts[q]['fallback_count']
  assert counts[q]['fallback_count']==counts[q]['retry_limit_stop_count']+counts[q]['candidate_exhausted_count']
 # Check all decisions, including zero-probe fallback, are still in the final read batch.
 final_seen=set();batch_seen=set()
 with (d/'physical_pages.csv').open(newline='') as f:
  for key,g in itertools.groupby(csv.DictReader(f),lambda r:(int(r['query_id']),int(r['batch_id']))):
   rows=list(g);batch_seen.add(key)
   reads=[(int(r['node_id']),int(r['page_id'])) for r in rows if int(r['physical_request_index'])==0]
   for s,(node,page) in enumerate(reads):
    k=key+(s,)
    if k in slots:
     row=slots[k];assert (node,page)==(int(row['final_node']),int(row['final_page']))
     final_seen.add(k)
 assert final_seen==set(slots) and set(batches)<=batch_seen
 with (d/'batch_retry.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['query_id','batch_id']+list(COUNTERS));w.writeheader()
  for row in readcsv(d/'per_batch.csv'):
   key=(int(row['query_id']),int(row['batch_id']))
   w.writerow(dict(query_id=key[0],batch_id=key[1],**{k:batches[key][k] for k in COUNTERS}))
 result=dict(status='PASS',retry_max=retry_max,all_candidate_probes_mapping_verified=True,
   all_slots_present_in_final_batch=True,slot_batch_query_reconciled=True,
   max_slot_retry_observed=max((c['max_slot_retry_observed'] for c in counts),default=0),
   totals={k:sum(c[k] for c in counts) for k in COUNTERS},
   stop_reason_precedence='success; otherwise retry_limit only when an additional eligible candidate was blocked; otherwise candidate_exhausted (can also reach budget)')
 save(d/'retry_validation.json',result);return result

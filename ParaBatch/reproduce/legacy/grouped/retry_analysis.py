"""Streaming, independent channel retry audit; memory bounded by one W8 batch."""
import csv,itertools
from collections import Counter
from pathlib import Path
from analysis import readcsv,load_mapping,save,channel_load,channel_score
COUNTERS=('retry_count','conflict_slot_count','replacement_count','fallback_count',
          'retry_limit_stop_count','candidate_exhausted_count','zero_probe_fallback_count')
OBSERVED=('max_slot_retry_observed',)

def verify_retry(directory,mapping_path,retry_max,algorithm):
 d=Path(directory);mapping=load_mapping(mapping_path);stats=readcsv(d/'query_stats.csv')
 counts=[Counter() for _ in stats]
 footprints={page-1:tuple(sum(r['channel']==c for r in rows) for c in range(8)) for page,rows in mapping.items()}
 def grouped(file):
  with (d/file).open(newline='') as f:
   for key,rows in itertools.groupby(csv.DictReader(f),lambda r:(int(r['query_id']),int(r['batch_id']))):
    yield key,list(rows)
 sit=iter(grouped('retry_slots.csv'));sp=next(sit,None)
 ait=iter(grouped('retry_attempts.csv'));ap=next(ait,None)
 dit=iter(grouped('replacement_decisions.csv'));dp=next(dit,None)
 slot_count=probe_count=batch_count=0
 cap=int(retry_max) if retry_max in ('1','2','3') else None
 with (d/'batch_retry.csv').open('w',newline='') as out:
  writer=csv.DictWriter(out,fieldnames=['query_id','batch_id']+list(COUNTERS));writer.writeheader()
  for key,physical in grouped('physical_pages.csv'):
   q,b=key;assert 0<=q<len(stats)
   batch_count+=1;totals=Counter()
   assert sp is None or sp[0]>=key
   assert ap is None or ap[0]>=key
   assert dp is None or dp[0]>=key
   slots={}
   if sp and sp[0]==key:
    for row in sp[1]:
     s=int(row['slot']);assert s not in slots
     slots[s]=row;slot_count+=1
     assert row['retry_max']==retry_max
     probes=int(row['slot_retry_count']);replaced=row['outcome']=='replaced'
     assert row['outcome'] in ('replaced','fallback') and probes>=int(replaced)
     assert cap is None or probes<=cap
     assert int(row['budget_reached'])==int(cap is not None and probes==cap)
     reason=row['stop_reason'];assert reason in ('replaced','retry_limit','candidate_exhausted')
     assert replaced==(reason=='replaced')
     assert int(row['candidate_loop_exhausted'])==int(reason=='candidate_exhausted')
     if reason=='retry_limit':assert cap is not None and probes==cap
     if not replaced:assert (row['original_node'],row['original_page'])==(row['final_node'],row['final_page'])
     totals.update(retry_count=probes,conflict_slot_count=1,replacement_count=int(replaced),fallback_count=int(not replaced),
                   retry_limit_stop_count=int(reason=='retry_limit'),candidate_exhausted_count=int(reason=='candidate_exhausted'),
                   zero_probe_fallback_count=int(not replaced and not probes))
     counts[q]['max_slot_retry_observed']=max(counts[q]['max_slot_retry_observed'],probes)
    sp=next(sit,None)
   decisions={int(r['slot']):r for r in dp[1]} if dp and dp[0]==key else {}
   assert set(decisions)==set(slots),'probe/decision slot sets disagree'
   if dp and dp[0]==key:dp=next(dit,None)
   attempts=ap[1] if ap and ap[0]==key else []
   seen=set()
   for s,rows in itertools.groupby(attempts,lambda r:int(r['slot'])):
    assert s in slots and s not in seen;seen.add(s);slot=slots[s];found=False;probes=0
    snapshot=decisions[s]['other_selected_pages'];others=[int(v) for v in snapshot.split(';') if v]
    old=int(slot['original_page']);other_load=channel_load(others,mapping)
    before=channel_score(channel_load(others+[old],mapping));score_cache={}
    for row in rows:
     assert not found,'probing continued after first idle channel'
     probes+=1;probe_count+=1;assert int(row['probe_index'])==probes
     assert row['other_selected_pages']==snapshot,'probe differs from audited decision snapshot'
     page=int(row['candidate_page']);node=int(row['candidate_node'])
     assert int(row['original_page'])==old and 0<=node<100000
     if algorithm=='DiskANN':assert node//6==page
     else:assert page not in others
     footprint=footprints[page]
     if footprint not in score_cache:score_cache[footprint]=channel_score([n+v for n,v in zip(other_load,footprint)])
     after=score_cache[footprint]
     ok=bool(int(row['compatible']));assert ok==all(n<=1 and (n==0 or busy==0) for n,busy in zip(footprint,other_load))
     assert before==(int(row['before_peak']),int(row['before_square_sum']))
     assert after==(int(row['after_peak']),int(row['after_square_sum']))
     if ok:assert page==int(slot['final_page']) and node==int(slot['final_node'])
     found=ok
    assert probes==int(slot['slot_retry_count']) and found==(slot['outcome']=='replaced')
   if ap and ap[0]==key:ap=next(ait,None)
   for s,row in slots.items():assert (s in seen)==(int(row['slot_retry_count'])>0)
   reads=[(int(r['node_id']),int(r['page_id'])) for r in physical if int(r['physical_request_index'])==0]
   assert set(slots)<=set(range(len(reads)))
   for s,row in slots.items():assert reads[s]==(int(row['final_node']),int(row['final_page']))
   counts[q].update(totals)
   writer.writerow(dict(query_id=q,batch_id=b,**{k:totals[k] for k in COUNTERS}))
 assert sp is None and ap is None and dp is None,'orphaned retry rows'
 for q,row in enumerate(stats):
  for k in COUNTERS+OBSERVED:assert counts[q][k]==int(row[k]),(q,k,counts[q][k],row[k])
  assert counts[q]['conflict_slot_count']==counts[q]['replacement_count']+counts[q]['fallback_count']
  assert counts[q]['fallback_count']==counts[q]['retry_limit_stop_count']+counts[q]['candidate_exhausted_count']
 result=dict(status='PASS',retry_max=retry_max,avoid_level='channel',selection_rule='first_idle_channel',
             all_candidate_probes_mapping_verified=True,all_probe_channel_scores_independently_verified=True,
             all_slots_present_in_final_batch=True,slot_batch_query_reconciled=True,
             audited_slots=slot_count,audited_probes=probe_count,audited_batches=batch_count,
             memory_scope='one completed W8 batch plus per-query counters and mapping',
             max_slot_retry_observed=max((c['max_slot_retry_observed'] for c in counts),default=0),
             totals={k:sum(c[k] for c in counts) for k in COUNTERS},
             stop_reason_precedence='success; otherwise retry_limit only when an additional eligible candidate was blocked; otherwise candidate_exhausted (can also reach budget)')
 save(d/'retry_validation.json',result);return result

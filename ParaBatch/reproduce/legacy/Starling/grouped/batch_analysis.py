"""Validate measured batch I/O and both retry distributions, including all zero slots."""
import csv,hashlib,itertools,json
from pathlib import Path
from collections import Counter,defaultdict
from analysis import readcsv,save,profiles

def analyze_batches(directory,cap,diagnostic):
 d=Path(directory);stats=readcsv(d/'query_stats.csv');qtot=[Counter() for _ in stats]
 total_hist=Counter();slot_hist=Counter();batches=0;slots=0;short=0
 conflict_slots={}
 if diagnostic:
  for r in (readcsv(d/'retry_slots.csv') if (d/'retry_slots.csv').exists() else []):
   key=tuple(int(r[k]) for k in ('query_id','batch_id','slot'))
   assert key not in conflict_slots;conflict_slots[key]=int(r['slot_retry_count'])
  prof=iter(profiles(d/'page_batches.bin'))
  physical_file=(d/'physical_pages.csv').open(newline='')
  physical=iter(itertools.groupby(csv.DictReader(physical_file),lambda r:(int(r['query_id']),int(r['batch_id']))))
 fields=['query_id','batch_id','actual_slots','is_short','host_read_submitted','host_read_completed','host_read_bytes_completed','mapped_physical_page_requests','physical_count_source','batch_retry_count']
 with (d/'per_batch_io.csv').open('w',newline='') as bf,(d/'batch_slot_retry_distribution.csv').open('w',newline='') as sf:
  bw=csv.DictWriter(bf,fieldnames=fields);bw.writeheader()
  sw=csv.DictWriter(sf,fieldnames=['query_id','batch_id','retry_count','slot_frequency','actual_slot_denominator','ratio']);sw.writeheader()
  for r in readcsv(d/'batch_metrics_raw.csv'):
   q,b,n=(int(r[k]) for k in ('query_id','batch_id','actual_slots'))
   assert 0<=q<len(stats) and b==qtot[q]['batches'] and 1<=n<=8
   probes=[int(v) for v in r['slot_retries'].split(';')];assert len(probes)==n and min(probes)>=0
   assert cap not in ('1','2','3') or max(probes)<=int(cap)
   assert cap!='not_applicable' or sum(probes)==0
   submitted,completed,bytecount=(int(r[k]) for k in ('host_read_submitted','host_read_completed','host_read_bytes_completed'))
   assert submitted==completed==n and bytecount==n*4096
   retry=int(r['batch_retry_count']);assert retry==sum(probes)
   if diagnostic:
    key,meta=next(prof);assert key==(q,b) and meta['requests']==n
    pkey,pg=next(physical);pr=list(pg);assert pkey==(q,b) and len(pr)==n
    for slot,value in enumerate(probes):assert value==conflict_slots.get((q,b,slot),0)
   hist=Counter(probes);assert sum(hist.values())==n
   for retry_value in sorted(set(hist)|{0}):sw.writerow(dict(query_id=q,batch_id=b,retry_count=retry_value,slot_frequency=hist[retry_value],actual_slot_denominator=n,ratio=hist[retry_value]/n))
   bw.writerow(dict(query_id=q,batch_id=b,actual_slots=n,is_short=int(n<8),host_read_submitted=submitted,host_read_completed=completed,host_read_bytes_completed=bytecount,mapped_physical_page_requests=n,physical_count_source='verified_4KiB_request_to_one_4KiB_FTL_page;not_NAND_execution_trace',batch_retry_count=retry))
   qtot[q].update(batches=1,io=submitted,bytes=bytecount,retry=retry)
   total_hist[retry]+=1;slot_hist.update(hist);batches+=1;slots+=n;short+=n<8
 if diagnostic:
  assert next(prof,None) is None and next(physical,None) is None
  physical_file.close()
 for q,r in enumerate(stats):
  assert qtot[q]['batches']==int(r['n_hops'])
  assert qtot[q]['io']==int(r.get('logical_requests',r.get('io_pages'))),'batch/query I/O mismatch or untracked nonbatch read'
  assert qtot[q]['retry']==int(r['retry_count'])
 with (d/'batch_total_retry_distribution.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['retry_count','batch_frequency','completed_batch_denominator','ratio']);w.writeheader()
  for value in range(max(total_hist)+1):w.writerow(dict(retry_count=value,batch_frequency=total_hist[value],completed_batch_denominator=batches,ratio=total_hist[value]/batches))
 result=dict(status='PASS',completed_batches=batches,actual_slots=slots,short_batches=short,total_host_read_requests=sum(q['io'] for q in qtot),total_host_read_bytes=sum(q['bytes'] for q in qtot),query_nonbatch_io=0,slot_retry_frequencies=dict(sorted(slot_hist.items())),batch_total_retry_frequencies=dict(sorted(total_hist.items())),batch_signature=hashlib.sha256((d/'batch_metrics_raw.csv').read_bytes()).hexdigest(),diagnostic_trace_reconciled=diagnostic,slot_ratio_missing_bins='zero; exact ordered slot counts retained in batch_metrics_raw.csv',nand_execution_count='not_measured_per_batch; host_requests_and_mapped_page_requests_are_separate_concepts')
 save(d/'batch_metrics_validation.json',result);return result

"""One algorithm, complete SIFT query set, independent A/B diagnostics and 3 paired performance rounds."""
import argparse,csv,json,os,re,struct,subprocess,time,statistics,hashlib,math
from pathlib import Path
from collections import defaultdict
from retry_analysis import verify_retry, COUNTERS, OBSERVED
from analysis import analyze,readcsv,latency_summary,save
from batch_analysis import analyze_batches
from validate_topology import validate_topology

def binary(path):
 b=Path(path).read_bytes();n,k=struct.unpack_from('<II',b);return n,k,b[8:]
def signature(stats):
 keys=['query_id','n_hops','logical_requests'] if 'logical_requests' in stats[0] else ['query_id','n_hops','io_pages','visited_nodes','n_cmps']
 return [[r[k] for k in keys+list(COUNTERS+OBSERVED)] for r in stats]
def execute_new(a,mode,diagnostic,ordinal,out):
 condition=CONDITIONS[mode]; enabled=condition["avoid_enabled"]; cap=condition["retry_max"]
 out.mkdir(parents=True,exist_ok=False)
 env={k:v for k,v in os.environ.items() if not k.startswith(('DISKANN_','STARLING_','MARGO_','PAGE_BATCH_','CHANNEL_','CONTROLLED_','CONFLICT_'))}
 env['CONFLICT_CANDIDATE_SCOPE']=str(a.scope)
 env.update(OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',DISKANN_QUERY_STATS_CSV=str(out/'query_stats.csv'))
 env.update(CHANNEL_AVOID_MAPPING=str(a.mapping),CONFLICT_AVOID_LEVEL='channel',CONFLICT_SELECTION_RULE='first_idle_channel',CONFLICT_RETRY_MAX=cap,CONFLICT_AVOID_ENABLED=str(int(enabled)),CONFLICT_BATCH_METRICS=str(out/'batch_metrics_raw.csv'),CONFLICT_MEASURE_GATE=str(out/'measure_gate'))
 topology=mode in ('multilevel_top50','grouped_top50')
 if topology:
  env.update(CONFLICT_TOPOLOGY_MODE=mode,CONFLICT_SELECTION_RULE=mode)
  if diagnostic:
   env['CONFLICT_TOPOLOGY_TRACE']=str(out/'topology_selection.csv')
   env['CONFLICT_SELECTOR_TIMING']=str(out/'selector_timing.csv')
 algo=a.algorithm
 if algo in ('DiskANN','Starling'):
  pref='DISKANN' if algo=='DiskANN' else 'STARLING'
  env.update({f'{pref}_PILOT_MAPPING':str(a.mapping),f'{pref}_PILOT_AVOID':str(int(enabled)),f'{pref}_PILOT_WARMUP':'1' if algo=='DiskANN' else '0','DISKANN_QD':str(a.W)})
  if diagnostic:env.update({f'{pref}_PILOT_TRACE':str(out/'physical_pages.csv'),f'{pref}_PILOT_DECISIONS':str(out/'replacement_decisions.csv'),'PAGE_BATCH_PROFILE':str(out/'page_batches.bin')})
 else:
  env.update(DISKANN_RABFS='1',DISKANN_RABFS_REAL_TOPOLOGY='1',DISKANN_RABFS_POOL_MULTIPLIER='25',DISKANN_RABFS_ANN_WEIGHT='1',DISKANN_RABFS_RESOURCE_WEIGHT=str(float(enabled)),MARGO_PILOT_WARMUP='0',DISKANN_SSD_CHANNELS='8',DISKANN_SSD_DIES_PER_CHANNEL='4',DISKANN_SSD_PLANES_PER_DIE='4',DISKANN_SSD_PLACEMENT='channel-first')
  if diagnostic:
   env.update(MARGO_CONFLICT_TRACE=str(out/'physical_pages.csv'),MARGO_PILOT_DECISIONS=str(out/'replacement_decisions.csv'),PAGE_BATCH_PROFILE=str(out/'page_batches.bin'))
   (out/'physical_pages.csv').write_text('query_id,batch_id,requested_width,logical_request_count,node_id,page_id,physical_request_index,lpn,ppa,channel,die,plane,valid,authoritative\n')
   (out/'replacement_decisions.csv').write_text('query_id,batch_id,slot,old_node,old_page,new_node,new_page,pool_size,outcome,other_selected_pages\n')
 if diagnostic and not topology and mode!='baseline':env.update(CONFLICT_RETRY_TRACE=str(out/'retry_attempts.csv'),CONFLICT_RETRY_SLOTS=str(out/'retry_slots.csv'))
 cmd=[str(a.binary),'--data_type','float','--dist_fn','l2','--index_path_prefix',a.index_prefix,'--query_file',str(a.query),'--gt_file',str(a.gt),'-K','50','--result_path',str(out/'result'),'--num_nodes_to_cache','0','-T','1','-L','200','-W',str(a.W)]
 if algo=='DiskANN':cmd+=['--search_io_limit','4294967295']
 else:cmd+=['--mem_L','0','--use_page_search','1','--use_ratio','1.0','--disk_file_path',str(a.disk_index)]
 if algo=='MARGO':cmd+=['--max_queries',str(a.queries)]
 save(out/'command.json',dict(condition=mode,W=a.W,avoid_enabled=enabled,retry_max=cap,phase='diagnostic' if diagnostic else 'performance',round=ordinal,attempt=out.name,argv=cmd,env={k:v for k,v in env.items() if k.startswith(('DISKANN_','STARLING_','MARGO_','PAGE_BATCH_','CHANNEL_','CONFLICT_','OMP_','MKL_','OPENBLAS_'))}))
 print(time.strftime('%H:%M:%S'),algo,mode,out.name,'START',flush=True)
 t=time.perf_counter()
 with (out/'stdout.log').open('w') as f:
  p=subprocess.Popen(cmd,env=env,stdout=f,stderr=subprocess.STDOUT)
  deadline=time.monotonic()+300
  while not (out/'measure_gate.ready').exists():
   if p.poll() is not None:raise RuntimeError('binary exited before warmup gate: '+(out/'stdout.log').read_text()[-4000:])
   if time.monotonic()>deadline:p.terminate();p.wait();raise TimeoutError('warmup gate')
   time.sleep(.05)
  subprocess.run(['sudo','-n','nvme','admin-passthru','/dev/nvme0','--opcode=0xef','--cdw10=5'],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  (out/'measure_gate.release').write_text('start')
  p.wait()

 wall=time.perf_counter()-t
 save(out/'process_status.json',dict(returncode=p.returncode,process_wall_seconds=wall))
 assert p.returncode==0,(out,(out/'stdout.log').read_text()[-4000:])
 log=(out/'stdout.log').read_text()
 assert f'RETRY_CONFIG AVOID={int(enabled)} RETRY_MAX={cap} SCOPE=per_conflicting_slot_per_batch' in log
 if not diagnostic:assert not any((out/f).exists() for f in ['retry_attempts.csv','retry_slots.csv','physical_pages.csv','page_batches.bin','replacement_decisions.csv'])
 line=re.search(r'RUN_METRICS([^\n]+)',log);assert line
 native={k.lower():float(v) for k,v in re.findall(r'([A-Z0-9_]+)=([0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)',line.group(1),re.I)}
 if algo in ('MARGO','Starling'):assert native['w']==a.W and native['l']==200 and native['sector_len']==4096
 stats=readcsv(out/'query_stats.csv');assert len(stats)==a.queries and [int(r['query_id']) for r in stats]==list(range(a.queries))
 for r in stats:
  assert r['status']=='completed'
  assert int(r['query_end_ns'])>int(r['query_start_ns'])
  assert math.isclose(float(r['latency_us']),(int(r['query_end_ns'])-int(r['query_start_ns']))/1000,rel_tol=1e-12)
 rn,rk,rb=binary(out/'result_200_idx_uint32.bin');gn,gk,gb=binary(a.gt)
 assert rn==gn==a.queries and rk==50 and len(rb)==rn*rk*4
 dn,dk,db=binary(out/'result_200_dists_float.bin');assert (dn,dk)==(rn,rk) and len(db)==rn*rk*4
 assert all(math.isfinite(v) for v in struct.unpack('<'+'f'*(rn*rk),db))
 ids=struct.unpack('<'+'I'*(rn*rk),rb);truth=struct.unpack_from('<'+'I'*(gn*gk),gb)
 hits={k:0 for k in (50,20,10,5,1)}
 perquery=[]
 for q in range(rn):
  got=ids[q*rk:(q+1)*rk];assert len(set(got))==rk and all(0<=v<100000 for v in got)
  r=stats[q]
  row=dict(algorithm=algo,W=a.W,condition=mode,avoid_enabled=enabled,retry_max=cap,phase='diagnostic' if diagnostic else 'performance',round=ordinal,attempt=out.name,query_id=q,status=r['status'],query_start_ns=int(r['query_start_ns']),query_end_ns=int(r['query_end_ns']),io_requests=int(r.get('logical_requests',r.get('io_pages'))),physical_page_requests=int(r.get('logical_requests',r.get('io_pages'))),batch_count=int(r['n_hops']),latency_us=float(r['latency_us']),**{k:int(r[k]) for k in COUNTERS+OBSERVED})
  assert row['conflict_slot_count']==row['replacement_count']+row['fallback_count']
  assert row['retry_count']>=row['replacement_count']
  assert row['fallback_count']==row['retry_limit_stop_count']+row['candidate_exhausted_count']
  if cap in ('1','2','3'):assert row['max_slot_retry_observed']<=int(cap)
  if mode=='baseline':assert all(row[k]==0 for k in COUNTERS+OBSERVED)
  for k in hits:
   count=len(set(got[:k])&set(truth[q*gk:q*gk+k]));hits[k]+=count
   row[f'hits_at_{k}']=count
   row[f'recall_at_{k}_percent']=100*count/k
  perquery.append(row)
 with (out/'per_query_metrics.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(perquery[0]));w.writeheader();w.writerows(perquery)
 # Print only AFTER the benchmark process and its timed query loop have ended.
 with (out/'per_query_print.log').open('w') as printed:
  for row in perquery:
   line='QUERY '+json.dumps(row,separators=(',',':'))
   printed.write(line+'\n')
 recalls={str(k):100*v/(rn*k) for k,v in hits.items()}
 seconds=native['measure_seconds'];assert native['queries']==a.queries and seconds>0
 metrics=dict(algorithm=algo,W=a.W,condition=mode,avoid_enabled=enabled,retry_max=cap,diagnostic=diagnostic,phase='diagnostic' if diagnostic else 'performance',round=ordinal,attempt=out.name,latency_unit='us',max_slot_retry_observed=max(int(r['max_slot_retry_observed']) for r in stats),completed_queries=a.queries,measure_seconds=seconds,qps=a.queries/seconds,native_metrics=native,strict_recall_percent=recalls,retry_totals={k:sum(int(r[k]) for r in stats) for k in COUNTERS},total_physical_page_requests=sum(r['physical_page_requests'] for r in perquery),query_latency=latency_summary([float(r['latency_us']) for r in stats]),internal_latency=latency_summary([float(r.get('internal_total_us',r.get('total_us'))) for r in stats]),completed_batches=sum(int(r['n_hops']) for r in stats),total_logical_requests=sum(int(r.get('logical_requests',r.get('io_pages'))) for r in stats),process_wall_seconds=wall,results_sha256=hashlib.sha256(rb).hexdigest())
 metrics['candidate_scope']=a.scope
 metrics['selection_levels']=['channel','die']
 metrics['batch_metrics']=analyze_batches(out,cap,diagnostic)
 subprocess.run(['sudo','-n','nvme','admin-passthru','/dev/nvme0','--opcode=0xef','--cdw10=8'],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 print('DEVICE_SNAPSHOT '+json.dumps(dict(output=str(out),expected_host_reads=metrics['total_logical_requests'],expected_mapped_pages=metrics['total_physical_page_requests'])),flush=True)
 deadline=time.monotonic()+120
 while not (out/'device_snapshot_captured').exists():
  if time.monotonic()>deadline:raise TimeoutError('host NAND snapshot acknowledgement')
  time.sleep(.05)
 device=json.loads((out/'device_io_validation.json').read_text());assert device['status']=='PASS'
 metrics['actual_nand_page_reads']=device['actual_nand_page_reads']

 save(out/'metrics.json',metrics)
 if diagnostic:
  conflicts=analyze(out,a.mapping,algo,a.W);metrics['conflicts']=conflicts
  assert conflicts['physical_page_requests']==metrics['total_physical_page_requests']
  if topology:
   metrics['topology_validation']=validate_topology(out, a.mapping, mode, a.scope)
   timing=readcsv(out/'selector_timing.csv');assert len(timing)==1
   timed,total=(int(timing[0][k]) for k in ('batches','total_ns'))
   assert timed==metrics['completed_batches'] and total>0
   metrics['selector_timing']=dict(batches=timed,total_ns=total,mean_ns_per_batch=total/timed)
  save(out/'metrics.json',metrics)
 else:
  reference=successful_attempt(a.output/mode/f'diagnostic_{a.queries}')
  assert reference is not None
  assert (reference/'result_200_idx_uint32.bin').read_bytes()==(out/'result_200_idx_uint32.bin').read_bytes(),'diagnostic/performance results differ'
  assert (reference/'result_200_dists_float.bin').read_bytes()==(out/'result_200_dists_float.bin').read_bytes(),'diagnostic/performance distances differ'
  assert signature(stats)==signature(readcsv(reference/'query_stats.csv')),'diagnostic/performance work differs'
  assert (reference/'batch_metrics_raw.csv').read_bytes()==(out/'batch_metrics_raw.csv').read_bytes(),'diagnostic/performance batch work differs'
 print(time.strftime('%H:%M:%S'),algo,mode,out.name,'PASS',f'QPS={metrics["qps"]:.3f}',f'Recall20/10/5/1={recalls} retry={metrics["retry_totals"]}',flush=True)
 save(out/'validation.json',dict(status='PASS',condition=mode,W=a.W,phase=metrics['phase'],round=ordinal,attempt=out.name))
 return metrics

CONDITIONS={
 'multilevel_top50':dict(avoid_enabled=True,retry_max='unlimited'),
 'grouped_top50':dict(avoid_enabled=True,retry_max='unlimited'),
}
def successful_attempt(root):
 for p in sorted(root.glob('attempt_*'),reverse=True):
  if (p/'validation.json').exists() and json.loads((p/'validation.json').read_text()).get('status')=='PASS':return p
 return None

def execute(a,mode,diagnostic,ordinal):
 root=a.output/mode/(f'diagnostic_{a.queries}' if diagnostic else f'performance_{a.queries}_{ordinal}')
 good=successful_attempt(root)
 if good:
  print('REUSE validated',good,flush=True)
  return json.loads((good/'metrics.json').read_text())
 attempts=list(root.glob('attempt_*'));number=max([int(p.name.split('_')[-1]) for p in attempts]+[0])+1
 out=root/f'attempt_{number:03d}'
 try:return execute_new(a,mode,diagnostic,ordinal,out)
 except Exception as e:
  save(out/'validation.json',dict(status='FAILED',error=str(e)));raise

def main():
 p=argparse.ArgumentParser()
 for name in ['algorithm','index-prefix']:p.add_argument('--'+name,required=True)
 for name in ['binary','disk-index','base','query','gt','mapping','output']:p.add_argument('--'+name,type=Path,required=True)
 p.add_argument('--queries',type=int,default=10000);p.add_argument('--rounds',type=int,choices=(1,3),default=3);p.add_argument('--widths',type=int,nargs='+',default=[8]);a=p.parse_args()
 assert a.widths==[8]
 a.output.mkdir(parents=True,exist_ok=True);base_output=a.output
 bn,bd,bb=binary(a.base);qn,qd,qb=binary(a.query);gn,gk,gb=binary(a.gt)
 assert (bn,bd)==(100000,128) and len(bb)==bn*bd*4
 assert (qn,qd)==(a.queries,128) and qn==gn and len(qb)==qn*qd*4 and gk==100 and len(gb)==gn*gk*8
 manifest=dict(dataset_vectors=bn,dimensions=bd,distinct_queries=qn,groundtruth_shape=[gn,gk],files={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in [a.base,a.query,a.gt,a.disk_index,a.binary,a.mapping]},warmup_per_process=10,latency_unit='us',primary_latency='steady_clock wall time around one complete search call',widths=a.widths)
 mp=base_output/'input_manifest.json'
 if mp.exists():assert json.loads(mp.read_text())==manifest,'resume input/binary/mapping mismatch'
 else:save(mp,manifest)
 # Rotations with a fixed seed, blocked by round; both widths in the same VM/map.
 import random
 rng=random.Random(20261116);conditions=list(CONDITIONS);rng.shuffle(conditions)
 plan=[]
 for W in a.widths:
  for c in conditions:plan.append(dict(W=W,condition=c,diagnostic=True,round=0))
 for round_id in range(1,a.rounds+1):
  widths=a.widths if round_id%2 else a.widths[::-1]
  offset=(round_id-1)%len(conditions)
  order=conditions[offset:]+conditions[:offset]
  for W in widths:
   for c in order:plan.append(dict(W=W,condition=c,diagnostic=False,round=round_id))
 save(base_output/'execution_order.json',dict(seed=20261116,plan=plan))
 all_runs=[]
 for item in plan:
  a.W=item['W'];a.output=base_output/f'W{a.W}'
  all_runs.append(execute(a,item['condition'],item['diagnostic'],item['round']))
 summary={}
 for W in a.widths:
  summary[str(W)]={}
  for c in CONDITIONS:
   runs=[v for v in all_runs if v['W']==W and v['condition']==c and not v['diagnostic']]
   diagnostic=next(v for v in all_runs if v['W']==W and v['condition']==c and v['diagnostic'])
   assert len(runs)==a.rounds
   summary[str(W)][c]=dict(median_qps=statistics.median(v['qps'] for v in runs),median_round_latency_us={k:statistics.median(v['query_latency'][k] for v in runs) for k in ['mean_us','p50_us','p90_us','p95_us','p99_us','p999_us','max_us']},strict_recall_percent=runs[0]['strict_recall_percent'],diagnostic=diagnostic,runs=runs)
 save(base_output/'report.json',dict(algorithm=a.algorithm,dataset='SIFT100K',queries_per_run=a.queries,settings=dict(L=200,K=50,widths=a.widths,threads=1,cached_nodes=0,logical_page_bytes=4096,physical_page_bytes=4096,channel_transfer_latency_ns=1250,placement='channel-first',placement_mode=1,candidate_window=50,selection_rules=['multilevel_top50','grouped_top50']),summary=summary,aggregation='nearest rank in each round, then median of corresponding performance-round metrics; no pooling'))
 save(base_output/'validation.json',dict(status='PASS',completed_runs=len(all_runs),formal_query_executions=len(all_runs)*a.queries,diagnostic_runs=len(CONDITIONS),performance_runs=len(CONDITIONS)*a.rounds,results_and_work_match_diagnostics=True))
 print('ALGORITHM COMPLETE',a.algorithm,flush=True)
if __name__=='__main__':main()

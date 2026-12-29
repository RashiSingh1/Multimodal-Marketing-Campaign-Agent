"""Check a generated CSV straight from the source databases with plain SQL.

This script imports nothing from the project, so it cannot share a planner or
auditor bug. It covers eligibility, settlement, limits, caps, blocks, budgets,
and citation dates. It does not judge creative advice or prose.

Usage: python code/evaluation/source_check.py output.csv marketing_requests.csv
"""
import collections
import csv
import json
import re
import sqlite3
import sys
from pathlib import Path

D=str(next(p/'dataset' for p in Path(__file__).resolve().parents[1:3] if (p/'dataset').is_dir()))+'/'
C={n:sqlite3.connect(f'file:{D}{n}.sqlite?mode=ro',uri=True) for n in('case_scopes','delivery_report','outcome_reports','secondary_reports','ad_limits','ads','ab_tests','video_segment_metrics')}
req={r['case_id']:r for r in csv.DictReader(open(D+sys.argv[2],encoding="utf-8"))}; rows=list(csv.DictReader(open(sys.argv[1],encoding="utf-8")))
def worst(t):
    """Count every open result as a failure, only if the request authorizes that."""
    m=re.search(r'fixed (\d+)-\w+ cohort: (\d+) have been adjudicated',t); n=re.search(r'records (\d+) \w+ among the (\d+) adjudicated',t)
    ok=m and n and m[2]==n[2] and 'worst-case rate to be at or below' in t and 'can add at most one' in t
    return (int(n[1])+int(m[1])-int(m[2]),int(m[1])) if ok else None
ids=set()
for n,t in(('case_scopes','scope_id'),('delivery_report','delivery_id'),('outcome_reports','report_id'),('secondary_reports','report_id'),('ad_limits','limit_id'),('ads','ad_id'),('ab_tests','comparison_id'),('ab_tests','arm_id'),('video_segment_metrics','segment_report_id')): ids|={x[0] for x in C[n].execute(f'select {t} from {n}')}
dated={}
for n,k in(('outcome_reports','report_id'),('secondary_reports','report_id'),('ab_tests','comparison_id'),('video_segment_metrics','segment_report_id'),('ad_limits','limit_id')):
    for i,d in C[n].execute(f'select {k},min(reported_on) from {n} group by 1'): dated[i]=d
bad=[]; st=collections.Counter(); refs=0
assert [r['case_id'] for r in rows]==list(req)
for r in rows:
    q=req[r['case_id']]; a=q['as_of']; al=json.loads(r['allocations_json']); tot=0; bys=collections.Counter()
    e=lambda m: bad.append((r['case_id'],m))
    for x in json.loads(r['evidence_refs_json']):
        refs+=1
        if x['source_id'] not in ids and x['source_id']!=r['case_id']: e('ref '+x['source_id'])
        if dated.get(x['source_id'],'')>a: e('future ref '+x['source_id'])
    for x in al:
        ad,s,amt=x['ad_variant_id'],x['scope']['scope_id'],x['allocation_usd']; tot+=amt; bys[s]+=amt
        case,el,cap=C['case_scopes'].execute('select case_id,eligible,max_spend_usd from case_scopes where scope_id=?',(s,)).fetchone()
        if case!=r['case_id'] or el!=1: e('scope')
        if cap is not None and bys[s]>cap: e('scope cap')
        src,camp=C['ads'].execute('select ad_source,campaign_id from ads where ad_id=?',(ad,)).fetchone()
        if src!='campaign' or camp!=q['campaign_id']: e('ad')
        L=C['ad_limits'].execute('select max_spend_usd from ad_limits where scope_id=? and ad_id=? and effective_on<=? and reported_on<=? order by effective_on desc,reported_on desc limit 1',(s,ad,a,a)).fetchone()
        if L and L[0] is not None and amt>L[0]: e(f'ad cap {amt}>{L[0]}')
        N=De=O=0
        for (d,) in C['delivery_report'].execute('select delivery_id from delivery_report where scope_id=? and ad_id=? and delivery_date<=?',(s,ad,a)):
            o=C['outcome_reports'].execute("select count,settles_on from outcome_reports where delivery_id=? and event=? and stage='outcome' and reported_on<=? and coalesce(measurement_definition,'') not like 'Operational%' order by reported_on desc limit 1",(d,q['success_event'],a)).fetchone()
            y=C['secondary_reports'].execute('select numerator,denominator from secondary_reports where delivery_id=? and metric=? and reported_on<=? order by reported_on desc limit 1',(d,q['secondary_metric'],a)).fetchone()
            if not o or o[0] is None: e('unsettled primary')
            else: O+=o[0]
            if y and y[0] is None and (w:=worst(q['question'])) and w[1]==y[1]: N+=w[0]; De+=w[1]
            elif not y or y[0] is None: e('unsettled secondary')
            else: N+=y[0]; De+=y[1]
        lim=float(q['secondary_limit_pct'])
        if De and not (100*N/De<=lim if q['secondary_operator']=='<=' else 100*N/De>=lim): e('secondary fails')
        if O<=0: e('zero outcomes')
        m=re.search(r'at least (\d+) confirmed outcomes',q['question'])
        if m and O<int(m[1]): e('min outcomes')
    amt={x['ad_variant_id']:x['allocation_usd'] for x in al}
    if 'shared cap covers' in q['question']:
        ads=re.findall(r'ad_\d+',q['question'].split('shared cap covers')[1].split('together')[0])
        cap=max((d,float(v)) for d,v in re.findall(r'effective on (\S+) (?:is|was) \$(\d+)',q['question']) if d<=a)[1]
        if sum(amt.get(k,0) for k in ads)>cap: e('shared cap')
    if 'No partial blocks' in q['question']:
        full=all(C['ad_limits'].execute("select 1 from ad_limits where scope_id=? and ad_id=? and max_spend_usd=? and effective_on<=? and reason like 'Signed indivisible%'",(x['scope']['scope_id'],x['ad_variant_id'],x['allocation_usd'],a)).fetchone() for x in al)
        if len(al)>1 or not full: e('block')
    if abs(tot+float(r['unallocated_budget_usd'])-float(q['budget_usd']))>1e-6 or tot>float(q['budget_usd'])+1e-9: e('budget')
    st['funded']+=bool(al); st['placements']+=len(al); st['usd']+=tot
print(dict(st),'refs',refs,'violations',len(bad),collections.Counter(m.split(' ')[0]+' '+m.split(' ')[-1] if m[:3]!='ref' else 'ref' for _,m in bad))
raise SystemExit(1 if bad else 0)

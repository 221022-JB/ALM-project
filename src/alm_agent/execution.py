"""Compare visible shell calls, static call sites and logged actions, without execution."""
from collections import Counter, defaultdict
import re


def execution(base, logs, image):
    programs = {p['procedure_id'].split('.')[-1]: p['procedure_id'] for p in base['procedures']}
    if len(programs) != len(base['procedures']):
        raise ValueError("ambiguous program names")
    static = defaultdict(list)
    for i, call in enumerate(base['explicit_calls']):
        static[call['origin'], call['to']].append(i)
    runtime, actions = defaultdict(list), defaultdict(list)
    unmatched = []
    for i, row in enumerate(logs, 2):
        name = row['PROG_ID']
        owner = programs.get(name, name)
        text = row['JOB_CTNT']
        match = re.search(r'SP RUN\s*\(\s*(SP_\w+)\s*\)', text)
        if match:
            child = match[1]
            actions[owner, programs.get(child, child)].append(i)
        elif 'SP RUN' in text:
            unmatched.append(i)
        runtime[owner].append([row['JOB_STRT_DTTM'], row['JOB_END_DTTM'], i,
                               row['JOB_BASE_DT'], row['JOB_CD']])
    jobs = {}
    for owner, events in sorted(runtime.items()):
        events.sort()
        starts = [i for a,b,i,d,c in events if logs[i-2]['JOB_CTNT']=='Program start']
        ends = [i for a,b,i,d,c in events if logs[i-2]['JOB_CTNT']=='Program normal termination']
        # Prefix is a frequency hypothesis. A common suffix does not establish reuse.
        freq = {'D':'daily', 'M':'monthly'}.get(owner.split('_')[-1][0], 'unclassified')
        jobs[owner] = dict(events=events, starts=starts, ends=ends, frequency_candidate=freq,
                           matched_source=owner in programs.values(),
                           results=dict(Counter(logs[i-2]['PROCS_RSLT_CTNT']=='SUCCESS'
                                                and 'SUCCESS' or 'other' for _,_,i,_,_ in events)))
    shell = []
    for line, name in enumerate(image['calls'], 1):
        owner = programs.get(name, name)
        matches = sorted([logs[i-2]['JOB_STRT_DTTM'], i]
                         for i in jobs.get(owner, {}).get('starts', [])
                         if logs[i-2]['JOB_BASE_DT']==image['date'])
        shell.append(dict(line=line, program=owner, starts=matches))
    edges = []
    for pair in sorted(static.keys() | actions.keys()):
        parent, child = pair
        observations = []
        for i in actions[pair]:
            r = logs[i-2]
            inside = [j for j in jobs.get(child, {}).get('starts', [])
                      if logs[j-2]['JOB_BASE_DT']==r['JOB_BASE_DT'] and
                      r['JOB_STRT_DTTM'] <= logs[j-2]['JOB_STRT_DTTM'] <= r['JOB_END_DTTM']]
            observations.append([i, inside])
        edges.append(dict(parent=parent, child=child, static=static[pair], actions=observations))
    pairs = {k:programs[k.replace('_D','_M')] for k,j in jobs.items()
             if j['frequency_candidate']=='daily' and programs.get(k.replace('_D','_M')) in jobs}
    return dict(jobs=jobs, name_pairs=pairs, shell=shell, calls=edges, unmatched_actions=unmatched,
                sequence_confirmed=all(len(s['starts'])==1 for s in shell) and all(
                    a['starts'][0][0]<b['starts'][0][0] for a,b in zip(shell,shell[1:])),
                unobserved=sorted(set(programs.values()) - jobs.keys()))

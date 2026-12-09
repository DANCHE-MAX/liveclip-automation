"""Versioned quality helpers: audio-grounded times, coverage and bounded repair."""
import math
from .policy import number

VERSION='audio_grounded_v1'

def windows(duration):
    duration=number(duration)
    if duration<=0:raise ValueError('Invalid duration')
    return [(a,min(a+75,duration)) for a in range(0,math.ceil(duration),60)]

def resolve(choice,words,duration):
    if choice.get('semantic_complete') is not True:raise ValueError('Incomplete semantics')
    ids=[w['id'] for w in words]
    a,b=choice.get('first_id'),choice.get('last_id')
    if type(a)!=int or type(b)!=int or a not in ids or b not in ids or ids.index(b)<ids.index(a):
        raise ValueError('Word IDs outside selection window')
    rows=words[ids.index(a):ids.index(b)+1]
    start=max(0,number(rows[0]['start'])-.1);end=min(duration,number(rows[-1]['end'])+.15)
    if not 0<=start<end<=duration or end-start>30:raise ValueError('Candidate exceeds 30 seconds')
    return {**choice,'start':round(start,3),'end':round(end,3),'text':''.join(w['word'] for w in rows),
            'timing_method':'local_word_ids','first_words':rows[0]['word'],'last_words':rows[-1]['word']}

def choose(rows,limit=8):
    # Round robin across windows, then remove substantially duplicate excerpts.
    groups={}
    for r in rows:groups.setdefault(r['window'],[]).append(r)
    ordered=[]
    while any(groups.values()):
        for g in groups.values():
            if g:ordered.append(g.pop(0))
    result=[]
    for row in ordered:
        if any(max(0,min(row['end'],c['end'])-max(row['start'],c['start']))/min(row['end']-row['start'],c['end']-c['start'])>.5 for c in result):continue
        result.append(row)
        if len(result)==limit:break
    return result

def repair_bounds(candidate,gaps,duration):
    # At most four seconds outward. Never shrink or fabricate missing speech.
    a,b=candidate['start'],candidate['end']
    starts=[max(0,y-.04) for x,y in gaps if y-x>=.12 and a-4<=y<=a]
    ends=[min(duration,x+.08) for x,y in gaps if y-x>=.12 and b+.2<=x<=b+4]
    new_a=max(starts) if starts else a
    new_b=min(ends) if ends else b
    if new_a==a and new_b==b or not 0<new_b-new_a<=30:raise ValueError('No bounded boundary repair')
    return {**candidate,'start':round(new_a,3),'end':round(new_b,3),'repair_attempt':1}

"""Locate existing quotes in offline word timings; never call a cloud model."""
from difflib import SequenceMatcher
import math
import unicodedata


def speech_overlap(start,end,previous,gaps):
    for left,right in previous:
        a=max(start,left);b=min(end,right)
        if a<b and not any(x<=a and b<=y for x,y in gaps):return True
    return False


def normalize(text):
    digits=str.maketrans('幺一二三四五六七八九零','11234567890')
    return ''.join(c for c in text.lower().translate(digits)
                   if not c.isspace() and not unicodedata.category(c).startswith(('P','S')))


def transcript_anchor(candidate,source_text,words):
    cloud=normalize(source_text);first=normalize(candidate['first_words']);last=normalize(candidate['last_words'])
    a=cloud.find(first)
    if a<0 or cloud.find(first,a+1)>=0:raise ValueError('Source start quote not unique')
    b=cloud.find(last,max(a,a+len(first)-len(last)))
    if b<0:raise ValueError('Source end quote missing')
    b+=len(last)
    local='';owners=[]
    for i,w in enumerate(words):
        t=normalize(w['word']);local+=t;owners.extend([i]*len(t))
    mapping={}
    for block in SequenceMatcher(None,cloud,local,autojunk=False).get_matching_blocks():
        for k in range(block.size):mapping[block.a+k]=owners[block.b+k]
    matched=[i for i in range(a,b) if i in mapping]
    ratio=len(matched)/(b-a)
    if not matched or ratio<.7 or matched[0]>a+3 or matched[-1]<b-4:
        raise ValueError('Insufficient independent audio anchors for known source text')
    left=max(0,a-12);right=min(len(cloud),b+12)
    context=[i for i in range(left,right) if i in mapping]
    return {'start':words[mapping[matched[0]]]['start'],'end':words[mapping[matched[-1]]]['end'],
            'context_start':words[mapping[context[0]]]['start'],'context_end':words[mapping[context[-1]]]['end'],
            'text':cloud[left:right],'support_ratio':round(ratio,4)}


def locate_quote(quote, words, expected, radius=15):
    target=normalize(quote)
    if len(target)<4:raise ValueError('Boundary quote too short')
    chars=[];owners=[]
    for i,w in enumerate(words):
        if not all(isinstance(w.get(k),(int,float)) and math.isfinite(w[k]) for k in ('start','end')) or not 0<=w['start']<=w['end']:
            raise ValueError('Invalid local word timing')
        if w['end']<expected-radius or w['start']>expected+radius:continue
        for c in normalize(w['word']):chars.append(c);owners.append(i)
    text=''.join(chars);matches=[]
    # Exact quotes have priority. Fuzzy matches only absorb recognition spelling
    # differences, never substitute another nearby complete sentence.
    pos=text.find(target)
    while pos>=0:
        matches.append((1.,pos,pos+len(target)))
        pos=text.find(target,pos+1)
    if not matches:
        margin=max(1,int(len(target)*.2))
        for a in range(len(text)):
            for n in range(max(4,len(target)-margin),len(target)+margin+1):
                b=a+n
                if b>len(text):continue
                score=SequenceMatcher(None,target,text[a:b],autojunk=False).ratio()
                if score>=.85:matches.append((score,a,b))
    if not matches:raise ValueError('Boundary quote not supported by local audio transcript')
    matches.sort(reverse=True)
    best=matches[0]
    # Variants at the same word boundary are a single occurrence. A second
    # distinct equally plausible occurrence is unknown, not nearest-time proof.
    if any(score>=best[0]-.03 and abs(words[owners[a]]['start']-words[owners[best[1]]]['start'])>1
           for score,a,b in matches[1:]):
        raise ValueError('Boundary quote ambiguous in local audio')
    score,a,b=best;first=owners[a];last=owners[b-1]
    return {'start':words[first]['start'],'end':words[last]['end'],
            'first_word':first,'last_word':last,'score':round(score,4),'text':text[a:b], 'quote':quote}


def align_candidate(candidate,words,gaps,duration):
    locator=candidate.get('audio_locator',candidate)
    first=locate_quote(candidate['first_words'],words,locator['start'])
    last=locate_quote(candidate['last_words'],words,locator['end'])
    if last['start']<first['start'] or last['end']<first['end']:
        raise ValueError('Boundary quotes out of order')
    lead=first['start'];tail=last['end']
    forced=candidate.get('forced_alignment') is True
    first_token=next((w for w in words[first['first_word']:first['last_word']+1] if w['end']>w['start']),None)
    # DTW word onset can include the pause preceding the first phoneme. For
    # known-text alignment only, locate that measured pause inside the first
    # token, instead of equating its approximate onset with audible speech.
    minimum=.06 if forced else .12
    if forced and first_token:
        starts=[max(0,b-.04) for a,b in gaps if b-a>=minimum-1e-6 and lead-1<=b
                and a<=lead+.12 and b<=first_token['end']+.04]
    else:starts=[max(0,b-.04) for a,b in gaps if b-a>=minimum and lead-1<=b<=lead+.04]
    ends=[min(max(tail+.02,a+.5),b-.03) for a,b in gaps
          if b-a>=minimum-1e-6 and a<=tail+1 and b-.03>=tail and (forced or a>=tail-.04)]
    if not starts or not ends:raise ValueError('No observed quiet boundary surrounding complete spoken quote')
    start=max(starts);end=min(ends)
    if not 0<=start<end<=duration or end-start>30:raise ValueError('Aligned clip must be within 30 seconds')
    # The real word coverage is authoritative; a quiet interval before the last
    # word cannot shorten the clip, even if closer to the cloud locator.
    if (not forced and start>lead) or end<tail:raise ValueError('Quiet boundary would truncate spoken quote')
    return {**candidate,'start':round(start,3),'end':round(end,3),
            'alignment':{'method':'offline_words_then_observed_quiet_gap_v1','first':first,'last':last,
                         'exact_audio_boundary_review_required':True,
                         'original_start':candidate['start'],'original_end':candidate['end']}}

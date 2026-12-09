"""Experimental text-guided endpoint search, NOT word-level audio alignment.

Proposals are unverified until a newly cut clip is independently transcribed and
reviewed. An exact suffix is an additional gate, never a substitute for review.
"""
import math
from .asr_validation import normalize

def tail_state(reference, actual):
    ref, act=normalize(reference),normalize(actual)
    if len(ref)<12 or not act:raise ValueError('Insufficient transcript for boundary search')
    anchor=ref[-12:]
    if act.count(anchor)>1:raise ValueError('Ambiguous ending anchor')
    pos=act.find(anchor)
    if pos<0:return {'state':'missing_or_mismatch','anchor':anchor,'extra':'','reference_length':len(ref),'actual_length':len(act)}
    extra=act[pos+len(anchor):]
    return {'state':'extra' if extra else 'aligned','anchor':anchor,'extra':extra,'reference_length':len(ref),'actual_length':len(act)}

def propose_end(current,reference,actual,lower,upper):
    if not all(math.isfinite(x) for x in (current,lower,upper)) or not 0<=lower<=current<=upper:raise ValueError('Invalid search interval')
    state=tail_state(reference,actual)
    if state['state']=='aligned':raise ValueError('Already aligned; do not change cut')
    if state['state']=='extra':
        step=max(.15,min(5,current*len(state['extra'])/state['actual_length']))
        proposal=current-step
        if proposal<=lower:proposal=(lower+current)/2
        if not lower<proposal<current:raise ValueError('No earlier search interval')
    else:
        if upper<=current:raise ValueError('No verified upper bound to extend within')
        proposal=(current+upper)/2
    return round(proposal,3)

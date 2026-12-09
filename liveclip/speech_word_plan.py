"""Freeze semantic selections against provider word IDs, never model seconds.

The semantic node selects complete speech from the FIRST ASR. The reference is
frozen before cutting and blind second ASR. Exact tail equality is diagnostic,
not a substitute for actual audio completeness and >=90% transcript agreement.
"""
import math

def word_plan(transcript, start_word, end_word):
 words=transcript['words']
 if type(start_word) is not int or type(end_word) is not int or not 0<=start_word<end_word<=len(words):
  raise ValueError('Invalid word interval')
 chosen=words[start_word:end_word];previous=-1
 for w in chosen:
  a,b=w['start'],w['end']
  if not all(type(x) in (int,float) and math.isfinite(x) for x in (a,b)) or not 0<=a<b or a<previous or not w['text'].strip():
   raise ValueError('Invalid provider words')
  previous=b
 start,end=chosen[0]['start'],chosen[-1]['end']
 if not 0<end-start<=60:raise ValueError('Invalid or over-60s word interval')
 return {'start':start,'end':end,'reference':''.join(w['text'] for w in chosen),'word_span':[start_word,end_word],'timing_source':'provider_word_timestamps'}

def accepted(score,duration,audit):
 return (math.isfinite(score) and .9<=score<=1 and math.isfinite(duration) and 0<duration<=60
  and all(audit.get(k) is True for k in ('opening_complete','ending_complete','visual_matches','product_visible'))
  and audit.get('unwanted_adjacent_speech') is False)

def anchor_plan(transcript, first, last):
 """Resolve model's verbatim semantic quotes to actual word IDs; reject ambiguity."""
 from .asr_validation import normalize
 words=transcript['words'];parts=[normalize(w['text']) for w in words];source=''.join(parts)
 first,last=normalize(first),normalize(last)
 if not first or not last or source.count(first)!=1 or source.count(last)!=1:
  raise ValueError('Missing or ambiguous semantic quotes')
 a=source.index(first);b=source.index(last)+len(last);starts={};ends={};cursor=0
 for i,part in enumerate(parts):
  starts[cursor]=i;cursor+=len(part);ends[cursor]=i+1
 if a not in starts or b not in ends or b<=a:raise ValueError('Quote splits a provider word or is reversed')
 return word_plan(transcript,starts[a],ends[b])

def resolve_tail_quote(source, quote):
 """Recover a miscopied prefix only; an exact long unique suffix pins the SAME end.

Never repair a changed final character, ambiguous match, or >10% difference.
Returns actual FIRST-ASR text, to be frozen before any clip ASR is performed.
"""
 from .asr_validation import normalize
 from .doubao_product import similarity
 source,quote=normalize(source),normalize(quote)
 if quote and source.count(quote)==1:return quote
 for offset in range(1,len(quote)-11):
  suffix=quote[offset:]
  if source.count(suffix)!=1:continue
  end=source.index(suffix)+len(suffix);start=end-len(quote)
  if start>=0 and similarity(source[start:end],quote)>=.9:return source[start:end]
 raise ValueError('Tail quote has no unambiguous exact suffix with >=90% agreement')

def natural_handles(transcript,plan,source_duration):
 """Add short acoustic handles only in available inter-word gaps.

Provider word endpoints can be tight. These handles cannot cross an adjacent
recognized word; the unchanged frozen reference and actual clip must be reviewed
again. Not evidence of silence by itself, and never bypasses the audit.
"""
 a,b=plan['word_span'];words=transcript['words']
 exact=word_plan(transcript,a,b)
 if any(plan[k]!=exact[k] for k in ('start','end','reference')):raise ValueError('Plan differs from provider words')
 lower=words[a-1]['end']+.02 if a else 0
 upper=words[b]['start']-.04 if b<len(words) else source_duration
 start=max(min(lower,plan['start']),plan['start']-.08)
 end=min(max(upper,plan['end']),plan['end']+.40)
 if end-start>60:
  end=min(end,start+60)
  if end<plan['end']:start=plan['start'];end=min(end,start+60)
 if not 0<=start<=plan['start']<plan['end']<=end<=source_duration or end-start>60:raise ValueError('Invalid acoustic handles')
 return {**plan,'start':start,'end':end,'word_start':plan['start'],'word_end':plan['end'],'acoustic_handles':{'before':plan['start']-start,'after':end-plan['end']}}

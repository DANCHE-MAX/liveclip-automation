"""Fail closed on known local ASR hallucination/timing failures before paid work."""
import math,re
from collections import Counter
POLICY='local_asr_no_instruction_v2'
def normalize(text):return re.sub(r'[^\w\u4e00-\u9fff]','',text).lower()
def validate_alignment(result,duration=None):
    words=result.get('words',[])
    if not words:raise ValueError('ASR invalid: no recognized words')
    text=normalize(''.join(w.get('word','') for w in words))
    if any(text.count(p)>=2 for p in ('请用简体中文转写','以下是中文服装直播')):
        raise ValueError('ASR invalid: prompt_echo')
    previous=0;positive=0
    for w in words:
        a=w.get('start');b=w.get('end');word=w.get('word')
        if not isinstance(word,str) or not word.strip() or not isinstance(a,(int,float)) or not isinstance(b,(int,float)) or not math.isfinite(a) or not math.isfinite(b) or a<0 or b<a or a<previous-.1 or (duration is not None and b>duration+.1):
            raise ValueError('ASR invalid: word timing')
        if len(normalize(word))<=2 and b-a>8:raise ValueError('ASR invalid: word_duration')
        previous=a;positive+=int(b>a)
    if positive==0 or (len(words)>=20 and positive/len(words)<.4):raise ValueError('ASR invalid: zero-duration words')
    rows=[normalize(s.get('text','')) for s in result.get('segments',[])];counts=Counter(t for t in rows if len(t)>=8)
    if counts and max(counts.values())>=3 and max(counts.values())/max(1,len(rows))>=.6:raise ValueError('ASR invalid: repetition')
    # Completion coverage is extraction traversal, not continuous speech coverage.
    if duration and result.get('processed_duration') is not None and result['processed_duration']<duration-.2:
        raise ValueError('ASR invalid: incomplete coverage')
    return {'status':'verified','policy':POLICY,'word_count':len(words),'positive_duration_words':positive}

"""One candidate per checkpoint: bounded model localization/correction plus blind ASR."""
from pathlib import Path
import json,subprocess,math,base64,hashlib
import imageio_ffmpeg
from .doubao_product import call,obj,text,similarity,apply_corrections
from .doubao_text_asr import PROMPT,SCHEMA,validate
from .doubao_audio import atomic_json
from .asr_validation import normalize
from .clipping_sop import digest
from scripts.media_pipeline import probe
FF=imageio_ffmpeg.get_ffmpeg_exe()
EDITS={'type':'array','items':obj({'before':text(),'after':text(),'reason':text()})}
LOCATE=obj({'start':{'type':'number'},'end':{'type':'number'},'reason':text(),'reference_corrections':EDITS})
AUDIT=obj({'opening_complete':{'type':'boolean'},'ending_complete':{'type':'boolean'},'unwanted_adjacent_speech':{'type':'boolean'},'visual_matches':{'type':'boolean'},'product_visible':{'type':'boolean'},'reason':text(),'asr_corrections':EDITS})
LOC_SYSTEM='你是原音驱动的剪辑定位节点。只根据音频定位目标完整讲解的首尾，时间是相对此附件的秒数。不要按字数猜测。允许纠正原文的同音错字/识别错词，必须说明原音依据，不得润色、删真实话语、补造事实或改原文凑相似度。'
AUDIT_SYSTEM='你是声画审核及ASR纠错节点。必须听实际切片，检查首尾完整、没有带入相邻半句话、画面展示商品与讲解一致。允许修正独立ASR识别错字，不能删掉真实说出的额外内容、补写未出现的目标内容。所有修改必须引用原ASR并说明原音依据。'
def read(p):return json.loads(Path(p).read_text())
def audio_clip(source,dest,start,end):
 if not dest.exists():
  temp=dest.with_name(dest.stem+'.partial.wav');subprocess.run([FF,'-v','error','-y','-ss',str(start),'-i',str(source),'-t',str(end-start),'-vn','-ac','1','-ar','16000',str(temp)],check=True);temp.replace(dest)
def estimate_window(candidate,transcript):
 a,b=candidate['character_span'];cursor=0;selected=[]
 for chunk in transcript['chunks']:
  end=cursor+len(normalize(''.join(chunk['decision']['utterances'])))
  if a<end and b>cursor:selected.append((chunk,cursor,end))
  cursor=end
 if not selected:raise ValueError('No source window')
 f,lo,hi=selected[0];l,lo2,hi2=selected[-1]
 start=f['start']+(a-lo)/(hi-lo)*(f['end']-f['start']);end=l['start']+(b-lo2)/(hi2-lo2)*(l['end']-l['start'])
 return max(0,start-15),min(transcript['audio_coverage_seconds'],end+15)
def validate_bounds(s,e,duration):
 if not all(type(x) in (int,float) and math.isfinite(x) for x in (s,e)) or not 0<=s<e<=duration or e-s>60:raise ValueError('Invalid or over-60s model cut')
def review_candidate(job,candidate,transcript,out,check):
 from .speech_product_review import review
 return review(job,candidate,transcript,out,check)


def verify_result(result):
 if result['status']!='accepted':return
 if result.get('policy')=='speech_sentence_pause_v2':
  from .sentence_production import verify_result as verify_sentence
  return verify_sentence(result)
 if result.get('policy')=='doubao_speech_2_word_times_v1':
  from .speech_product_review import verify
  return verify(result)
 if digest(result['video'])!=result['sha256']:raise ValueError('Clip media changed')
 d=Path(result['evidence']);loc=read(d/'localization.json');raw=read(d/'independent_asr.json');audit=read(d/'audit.json')
 if audit!=result['audit']:raise ValueError('Audit changed')
 identity=read(d.parent/'identity.json');wa,wb=identity['window'];validate_bounds(loc['start'],loc['end'],wb-wa)
 if abs(result['start']-(wa+loc['start']))>.001 or abs(result['end']-(wa+loc['end']))>.001:raise ValueError('Cut timestamps changed')
 original=read(d.parent/'identity.json')['candidate']['text'];actual=''.join(raw['utterances'])
 if result['original_text']!=original or result['actual_transcript']!=actual:raise ValueError('Original transcript changed')
 def verified_edits(raw,proposed,applied):
  try:fixed=apply_corrections(raw,proposed)
  except ValueError:
   if applied:raise ValueError('Invalid correction was applied')
   return raw
  if applied!=proposed:raise ValueError('Valid model correction unexpectedly changed')
  return fixed
 ref=verified_edits(original,loc['reference_corrections'],result.get('reference_corrections_applied',loc['reference_corrections']))
 actual=verified_edits(actual,audit['asr_corrections'],result.get('asr_corrections_applied',audit['asr_corrections']))
 if ref!=result['corrected_reference'] or actual!=result['corrected_asr'] or abs(similarity(ref,actual)-result['similarity'])>1e-12:raise ValueError('Similarity evidence differs')
 if result['similarity']<.9 or not 0<probe(result['video'])['duration']<=60:raise ValueError('Clip gate not met')
 if not all(audit[k] is True for k in ['opening_complete','ending_complete','visual_matches','product_visible']) or audit['unwanted_adjacent_speech'] is not False:raise ValueError('Audit gate not met')
 for label in ['localization','independent_asr','audit']:
  decision=read(d/(label+'.json'));inp=read(d/(label+'_input.json'))
  audio=d.parent/'context.wav' if label=='localization' else d/'audio.wav'
  if digest(audio)!=inp['audio_sha256']:raise ValueError('Audio evidence changed')
  if label=='audit':
   images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in sorted((d/'frames').glob('*.jpg'))]
   if [hashlib.sha256(x.encode()).hexdigest() for x in images]!=inp['images']:raise ValueError('Visual evidence changed')
  if not any((r:=read(p)).get('status')=='complete' and r.get('decision')==decision and r.get('audio_sha256')==inp['audio_sha256'] and r.get('image_sha256',[])==inp['images'] and r.get('system_prompt_sha256')==hashlib.sha256(inp['system'].encode()).hexdigest() and r.get('prompt_sha256')==hashlib.sha256(inp['prompt'].encode()).hexdigest() for p in [*(d/'model_cache').glob('*.json'),*(d.parent.parent/'model_cache').glob('*.json')]):raise ValueError('Missing matching paid receipt')

"""Explicit single-source sentence/pause pilot; no automatic delivery or queue change."""
import argparse,base64,difflib,hashlib,json,subprocess
from contextlib import nullcontext
from .execution_recovery import enabled,media_operation
from pathlib import Path
from .sentence_pause import *
from .doubao_audio import atomic_json
from .speech_transcription import transcribe,recognize,verify_receipt
from .clipping_sop import digest
from .product_review import FF,audio_clip
from .workflow_locks import hold_resources,check_control
from scripts.media_pipeline import probe

def read(p):return json.loads(Path(p).read_text())
def freeze(path,value):
 path=Path(path)
 if path.exists():
  if read(path)!=value:raise ValueError('Frozen input changed: '+str(path))
 else:atomic_json(path,value)

def guarded_audio(source,dest,start,end,check,strict):
 if strict and enabled():
  return media_operation(dest.with_suffix('.recovery.json'),{'source_sha256':digest(source),'start':start,'end':end},lambda:audio_clip(source,dest,start,end),check)
 return audio_clip(source,dest,start,end)

def quiet_gaps(audio,out,check):
 receipt=Path(out)/'quiet_gaps.json';sha=digest(audio)
 if receipt.exists():
  r=read(receipt)
  if r['audio_sha256']!=sha:raise ValueError('Silence audio changed')
  return r['gaps']
 check();r=subprocess.run([FF,'-hide_banner','-nostats','-i',str(audio),'-af','silencedetect=noise=-35dB:d=0.12','-f','null','-'],capture_output=True,text=True,check=True)
 import re
 starts=[float(x) for x in re.findall(r'silence_start:\s*([\d.]+)',r.stderr)]
 ends=[float(x) for x in re.findall(r'silence_end:\s*([\d.]+)',r.stderr)]
 if len(starts)!=len(ends):raise ValueError('Incomplete silence output')
 gaps=list(zip(starts,ends));atomic_json(receipt,{'audio_sha256':sha,'method':'ffmpeg_low_energy_-35dB_120ms','gaps':gaps});return gaps

def run(source,out,source_cache=None,minimum=10,maximum=30,max_clips=3,*,phase="all",resource_locked=False,control_check=None,max_new_candidates=None,strict=False):
 root=Path(__file__).resolve().parents[1];source=Path(source).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
 def check():
  (control_check or (lambda:check_control(root)))()
  if (out/'STOP').exists():raise RuntimeError('Pilot stopped')
 if phase not in ('all','semantic','review'):raise ValueError('Invalid pipeline phase')
 with (nullcontext() if resource_locked else hold_resources(root,['clipping'],'sentence_pause_pilot')):
  check();source_sha=digest(source)
  freeze(out/'manifest.json',{'version':'speech_sentence_pause_v2' if strict else VERSION,'source':str(source),'source_sha256':source_sha,'source_cache':str(Path(source_cache).resolve()) if source_cache else None,'min_seconds':minimum,'max_seconds':maximum,'max_clips':max_clips,'send_enabled':False})
  if source_cache:
   cache=Path(source_cache).resolve();audio=cache/'source_audio.wav';t=read(cache/'source_transcript.json')
   verified=verify_receipt(cache/'speech_source/speech',audio)
   raw=read(cache/'speech_source/speech/response.json')
   expected_segments=[{'id':i,'start':u['start_time']/1000,'end':u['end_time']/1000,'text':u['text']} for i,u in enumerate(raw['result']['utterances']) if normalize(u['text'])]
   if t['source_sha256']!=source_sha or t['words']!=verified['words'] or t['transcript']!=verified['text'] or t['segments']!=expected_segments:raise ValueError('Source cache mismatch')
  else:
   audio=out/'source_audio.wav'
   if not audio.exists():guarded_audio(source,audio,0,probe(source)['duration'],check,strict)
   t=transcribe(source,audio,out/'source_asr',check,recovery=strict and enabled())
  freeze(out/'source_transcript.json',t)
  gaps=quiet_gaps(audio,out,check);tl=timeline(t,gaps);freeze(out/'sentence_timeline.json',tl)
  (out/'逐句台词与气口.txt').write_text(annotated(tl))
  opts=windows(tl,minimum,maximum);freeze(out/'legal_windows.json',opts)
  prompt=f'''从以下已带真实语音时间和实测候选停顿的原文选出最多{max_clips}个最适合独立使用的商品讲解。程序提供的窗口已满足{minimum}–{maximum}秒且首尾在实测停顿内。只能返回合法window_id，不能创造时间或改写台词。你只负责语义，不能声称听过音频。
每段必须同一商品、至少两个不同具体事实、完整开头和结论；不是把一句话拆成一个卖点。ASR分句只是识别单元：例如“羽绒服里面”是半句，即使后面有停顿，也要与后句合并。排除价格促销、告别、感谢下单、操作闲聊/道歉、凑单退款；不能靠闲聊或重复凑时长。“够用够用”等依赖上一问答的开头不要选。穿了很久和穿包浆是同一体验，不能凑两个事实。候选不可重叠，重叠选项只取语义最完整的一条。没有合格段可以返回空数组。
逐句台词：\n'''+annotated(tl)+'\n合法窗口（引用句ID，时长已算好）：'+json.dumps([{k:w[k] for k in ('id','first_sentence','last_sentence','duration')} for w in opts],ensure_ascii=False)
  selected=None
  for attempt in range(2):
   from .selection_json_repair import choose
   decision=choose(out/'selection',f'choose_{attempt}',prompt,SELECT_SCHEMA,check,seed_text)
   try:
    if len(decision['choices'])>max_clips:raise ValueError('Too many choices')
    selected=validate_choices(opts,decision['choices']);break
   except ValueError as e:
    if attempt:
     from .quality_recovery import enabled as quality_enabled,recover_selection
     if strict and quality_enabled() and str(e)=='Duplicate or overlapping selected windows':
      selected=recover_selection(out,opts,decision,max_clips);break
     raise
    prompt+='\n程序校验失败：'+str(e)+'。只修正选择编号或重叠，不得放宽内容标准。之前输出：'+json.dumps(decision,ensure_ascii=False)
  freeze(out/'selected.json',selected)
  if phase=='semantic':return {'status':'semantic_ready','selected':selected}
  results=[];new_count=0
  for n,w in enumerate(selected):
   d=out/f'candidate_{n:02d}';d.mkdir(exist_ok=True);saved=d/'result.json'
   freeze(d/'plan.json',w)
   if saved.exists():
    old=read(saved)
    if old.get('audit_label')!='audit_enums':raise ValueError('Prior review schema requires explicit reconciliation')
    if digest(old['video'])!=old['sha256']:raise ValueError('Completed clip changed')
    if strict:
     from .sentence_production import verify_raw_result
     verify_raw_result(old,d)
    results.append(old);continue
   if max_new_candidates is not None and new_count>=max_new_candidates:return {'status':'reviewing','results':results}
   new_count+=1
   result=process_candidate(source,source_sha,w,tl,d,n,check,minimum,maximum,strict)
   atomic_json(saved,result);results.append(result);atomic_json(out/'progress.json',{'results':results,'remaining':len(selected)-len(results)})
   print(json.dumps({k:result[k] for k in ('id','status','duration','similarity')},ensure_ascii=False),flush=True)
  if digest(source)!=source_sha:raise ValueError('Source changed during trial')
  result={'version':'speech_sentence_pause_v2' if strict else VERSION,'source_sha256':source_sha,'sentences':len(tl['sentences']),'verified_pause_count':sum(s['after'] is not None for s in tl['sentences']),'legal_windows':len(opts),'results':results,'processing_complete':True,'sent':False,'requires_separate_visual_review':True}
  atomic_json(out/'result.json',result);return result

def process_candidate(source,source_sha,w,tl,d,n,check,minimum,maximum,strict):
 def media_run(args,**kwargs):
  from .parallel_clipping import render_slot
  with render_slot(Path(__file__).resolve().parents[1],check):
   if not (strict and enabled()):return subprocess.run(args,**kwargs)
   key=hashlib.sha256(json.dumps(args).encode()).hexdigest()[:20]
   return media_operation(d/'execution_recovery'/(key+'.json'),{'source_sha256':source_sha,'plan':w,'args':args},lambda:subprocess.run(args,timeout=600,**kwargs),check)
 freeze(d/'plan.json',w);check();video=d/'candidate.mp4'
 if not video.exists():
  tmp=d/'candidate.partial.mp4'
  media_run([FF,'-v','error','-y','-ss',str(w['start']),'-i',str(source),'-t',str(w['duration']),'-map','0:v:0','-map','0:a:0','-c:v','libx264','-preset','fast','-crf','19','-c:a','aac','-b:a','192k','-movflags','+faststart',str(tmp)],check=True);tmp.replace(video)
 media=probe(video);media_run([FF,'-v','error','-i',str(video),'-f','null','-'],check=True)
 if not minimum<=media['duration']<=maximum or abs(media['duration']-w['duration'])>.1:raise ValueError('Actual media duration invalid')
 actual_audio=d/'audio.wav';guarded_audio(video,actual_audio,0,media['duration'],check,strict);actual=recognize(actual_audio,d/'speech',check,recovery=strict and enabled())
 # Review actual EXPORTED audio, never audio merely proposed for later export.
 verified=verify_receipt(d/'speech',actual_audio)
 if verified['text']!=actual['text']:raise ValueError('Independent ASR changed')
 score=similarity(w['reference'],actual['text']);ref=normalize(w['reference']);act=normalize(actual['text'])
 delta=[{'kind':tag,'reference':ref[a:b],'actual':act[x:y]} for tag,a,b,x,y in difflib.SequenceMatcher(None,ref,act,autojunk=False).get_opcodes() if tag!='equal']
 context=tl['sentences'][max(0,w['first_sentence']-1):min(len(tl['sentences']),w['last_sentence']+2)]
 audit,units,delta=review_text_enums(w['reference'],actual,[{'id':s['id'],'text':s['text']} for s in context],d/'text_review',check)
 errors=[]
 try:fact_count=len(audit['fact_ids'])
 except ValueError as e:fact_count=0;errors.append(str(e))
 passed=enum_pass(w['reference'],actual['text'],audit,units) and not errors
 quality=None
 if strict:
  from .sentence_production import review_quality
  quality=review_quality(w['reference'],actual['text'],audit,units,context,d/'text_review',check)
  passed=quality['status']=='accepted'
 frames=d/'frames';frames.mkdir(exist_ok=True)
 if not (d/'frame_manifest.json').exists():
  for partial_frame in frames.glob('*.jpg'):partial_frame.unlink()
  media_run([FF,'-v','error','-y','-i',str(video),'-vf','fps=1,scale=384:-2',str(frames/'%03d.jpg')],check=True)
 frame_rows=[{'id':i,'path':str(f),'sha256':digest(f)} for i,f in enumerate(sorted(frames.glob('*.jpg')))];freeze(d/'frame_manifest.json',frame_rows)
 result={'id':n,'window_id':w['id'],'status':'visual_review_required' if passed else 'text_rejected','source_sha256':source_sha,'source_start':w['start'],'source_end':w['end'],'first_sentence':w['first_sentence'],'last_sentence':w['last_sentence'],'duration':media['duration'],'reference':w['reference'],'actual':actual['text'],'similarity':score,'differences':delta,'audit':audit,'audit_label':'audit_enums','fact_units':units,'facts':fact_count,'errors':errors,'content_flags':content_flags(w['reference'])+content_flags(actual['text']),'video':str(video),'sha256':digest(video),'frames':len(frame_rows),'seed_media_inputs':0,'audio_decode_verified':True}
 if strict:
  result['quality_gate']=quality;result['policy']='speech_sentence_pause_v2'
  if quality['status']=='needs_reconciliation':result['status']='needs_reconciliation'
 return result

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--source-cache',type=Path);p.add_argument('--min-seconds',type=float,default=10);p.add_argument('--max-seconds',type=float,default=30);p.add_argument('--max-clips',type=int,default=3);a=p.parse_args()
 if not 1<=a.max_clips<=8:p.error('max-clips must be 1..8')
 run(a.source,a.out,a.source_cache,a.min_seconds,a.max_seconds,a.max_clips)
if __name__=='__main__':main()

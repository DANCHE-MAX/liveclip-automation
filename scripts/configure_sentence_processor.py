"""Select v2 for future handoffs without resuming or rewriting existing jobs."""
import json
from pathlib import Path
from liveclip.temporal_pilot.discovery import Discovery,mode_at
from liveclip.workflow_locks import hold_resources
from liveclip.doubao_audio import atomic_json
ROOT=Path(__file__).resolve().parents[1]

def configure(root=ROOT):
 root=Path(root).resolve();d=Discovery(root)
 with hold_resources(root,['clipping'],'configure_sentence_processor'):
  with d.lock('discovery_control'),d.lock('discovery_handoff'):
   mode=mode_at(root)
   if mode!='paused':raise ValueError('Configuration requires paused discovery; do not interrupt active jobs')
   p=root/'config/temporal_processor.json'
   prior=json.loads(p.read_text()) if p.exists() else None
   value={'processor':'speech_sentence_pause_v2','selection':'provider_sentences_and_measured_pauses','semantic_media':'text_only','visual_media':'images_only','automatic_resume':False}
   atomic_json(p,value)
   return {'prior':prior,'configured':value,'mode_before':mode,'mode_after':mode_at(root),'existing_manifests_changed':0}
if __name__=='__main__':print(json.dumps(configure(),ensure_ascii=False,indent=2))

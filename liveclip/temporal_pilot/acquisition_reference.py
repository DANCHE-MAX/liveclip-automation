"""Distinguish verified download-only handoffs from historical clipping work."""
from pathlib import Path
from .gates import read
from liveclip.clipping_sop import digest

TOP={'target_start','target_end','status','scope','basis','coverage_minutes','missing','samples_path','samples_sha256','selection_path','peaks','checked_at','model_calls','actual_observed_minutes','verified_off_air_minutes','off_air_evidence','stream_id'}
PEAK={'time','sales','stream_id','observed_date_minute','observed_field','channel','observed_at','status','manifest','receipt','evidence_kind'}

def verified_download_reference(path,job):
 root=Path(job['root']);path=Path(path)
 try:
  if path.name!='run_state.json' or not path.is_relative_to(root/'outputs/hourly_runs'):return False
  state=read(path)
  if not set(state)<=TOP or state.get('scope')!='video_acquisition_handoff_only' or state.get('status')!='checked_acquisition_handed_off' or type(state.get('model_calls')) is not int or state['model_calls']!=0:return False
  samples=Path(state['samples_path'])
  if not samples.is_relative_to(root/'data/video_acquisition') or digest(samples)!=state['samples_sha256']:return False
  expected=root/'data/temporal_pilot/inbox'/job['source_sha256']/'manifest.json';found=False
  for peak in state['peaks']:
   if not set(peak)<=PEAK:return False
   if peak.get('manifest')!=str(expected):continue
   if peak.get('status')!='handed_off':return False
   manifest=read(expected)
   if manifest['source']!=job['source'] or manifest['source_sha256']!=job['source_sha256']:return False
   receipt=Path(peak['receipt'])
   if not receipt.is_relative_to(root/'data/video_acquisition'):return False
   proof=read(receipt)
   if proof.get('manifest')!=str(expected) or proof.get('source_and_sha_match') is not True or proof.get('copied_journal_and_evidence_hashes_match') is not True:return False
   found=True
  return found
 except (OSError,ValueError,KeyError,TypeError):return False

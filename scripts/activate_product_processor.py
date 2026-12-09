"""Activate only after a verified fresh-source Temporal and delivery acceptance."""
import json,sqlite3
from pathlib import Path
from liveclip.temporal_pilot.store import Store
from liveclip.temporal_pilot.discovery import Discovery
from liveclip.temporal_pilot.contracts import parse_job,identity,MODEL
from liveclip.doubao_audio import atomic_json
from liveclip.workflow_locks import hold_resources
ROOT=Path(__file__).resolve().parents[1]
def activate(root=ROOT):
 root=Path(root);pilot=root/'outputs/doubao_product_pilot_20261204';job=parse_job(json.loads((pilot/'manifest.json').read_text()),root);saved=Store(root).get(job['id'])
 if saved['status']!='complete' or saved['job'].get('processor')!='doubao_product_v1':raise ValueError('Pilot not fully completed; auto remains off')
 delivery=Path(job['output'])/'product_v1/delivery/delivery_result.json';proof=json.loads(delivery.read_text())
 if proof['status']!='complete' or not proof['packages'] or not all(p.get('message_exists') and p.get('remote_bytes_verified') for p in proof['packages']):raise ValueError('Pilot delivery not verified')
 d=Discovery(root);changed=[];skipped=[]
 with hold_resources(root,['clipping'],'activate_doubao_product'):
  with d.lock('discovery_scan'),d.lock('discovery_control'),d.lock('discovery_handoff'):
   if d.status()['mode']!='detect':raise ValueError('Activation requires detect mode')
   with d.db() as db:rows=[dict(r) for r in db.execute("select * from observed where status='ready'")]
   for row in rows:
    key=identity(row['sha'],MODEL)
    try:prior=Store(root).get(key)
    except ValueError:prior=None
    if prior or row['manifest'] or row['attempts']:
     skipped.append({'sha':row['sha'],'reason':'already_admitted_or_attempted'});continue
    p=d.inbox/row['sha']/'manifest.json';value=json.loads(p.read_text());parsed=parse_job(value,root);d.eligibility(parsed)
    if value.get('processor')=='doubao_product_v1':continue
    backup=p.with_name('manifest_before_product_v1.json')
    if not backup.exists():backup.write_bytes(p.read_bytes())
    value['processor']='doubao_product_v1';parse_job(value,root);atomic_json(p,value);changed.append(row['sha'])
   atomic_json(root/'config/temporal_processor.json',{'processor':'doubao_product_v1','validated_pilot':job['id']})
  atomic_json(pilot/'activation_preparation.json',{'migrated':changed,'skipped':skipped,'pilot':job['id'],'mode':'detect','next':'restart detector and worker before mode auto'})
 return changed
if __name__=='__main__':print(json.dumps(activate(),ensure_ascii=False))

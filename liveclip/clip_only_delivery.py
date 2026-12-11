"""Explicit, per-content user exceptions for permanently deleted originals.

Does not approve clips, create tasks, bypass SOP9, send messages, or clean media.
"""
import json,zipfile
from pathlib import Path
from .clipping_sop import digest

def authorization(root,job,clip):
 path=Path(root)/'config/export_delivery_clip_only.json'
 if not path.exists():return None
 if path.is_symlink():raise ValueError('Clip-only policy is a symlink')
 cfg=json.loads(path.read_text())
 if cfg.get('version')!='explicit_clip_only_v1' or not cfg.get('authorization') or not isinstance(cfg.get('clips'),list):raise ValueError('Invalid explicit clip-only policy')
 matches=[x for x in cfg['clips'] if x.get('clip_sha256')==clip['sha256']]
 if not matches:return None
 expected={'job_id':job['id'],'source_sha256':job['source_sha256'],'candidate_id':clip['id'],'clip_sha256':clip['sha256']}
 if matches!=[expected]:raise ValueError('Clip-only authorization identity differs')
 original=Path(job['source'])
 if not original.is_absolute() or original.resolve()!=original or not original.is_relative_to(Path(root).resolve()) or any(p.is_symlink() for p in (original,*original.parents)):raise ValueError('Unsafe omitted original path')
 if original.exists() and (not original.is_file() or digest(original)!=job['source_sha256']):raise ValueError('Present original differs from authorized source identity')
 return cfg['authorization']

def build(root,destination,job,clip,topic):
 auth=authorization(root,job,clip)
 if not auth:raise ValueError('Missing explicit clip-only authorization')
 media=Path(clip['path']);destination=Path(destination)
 if media.is_symlink() or digest(media)!=clip['sha256']:raise ValueError('Clip-only media differs')
 title=clip['title']
 if not title or any(c in title for c in ('/','\\','\0')):raise ValueError('Unsafe clip-only name')
 name=f'切片/{clip["id"]:02d}_{title}.mp4'
 inventory={'topic':topic,'clip_count':1,'source_sha256':job['source_sha256'],
            'source_included':False,'source_availability':'permanently_deleted',
            'source_omission_authorization':auth,'notice':'原片已永久删除；用户明确授权本包仅包含成片和清单。',
            'files':[{'name':name,'sha256':clip['sha256'],'size':media.stat().st_size}],
            'clips':[{k:v for k,v in clip.items() if k!='path'}]}
 destination.parent.mkdir(parents=True,exist_ok=True)
 if not destination.exists():
  temp=destination.with_suffix('.zip.tmp')
  with zipfile.ZipFile(temp,'w',zipfile.ZIP_STORED,allowZip64=True) as z:
   z.write(media,name);z.writestr('交付清单.json',json.dumps(inventory,ensure_ascii=False,indent=2))
  temp.replace(destination)
 package={'path':str(destination.resolve()),'sha256':digest(destination),'size':destination.stat().st_size,'clip_count':1,'topic':topic,'source_sha256':job['source_sha256'],'source_included':False,'source_omission_authorization':auth}
 from .export_delivery import verify_archive
 if verify_archive(package,job,clip)!=inventory:raise ValueError('Frozen clip-only inventory differs')
 return package

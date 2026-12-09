"""Local business-facing provenance view. No external assets or telemetry."""
from decimal import Decimal
import html
import json
from pathlib import Path
from .clip_tracking import encoded, stamp


def esc(value):
    return html.escape(str(value if value is not None else '待核验'))


def export(store,folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    snapshot=store.snapshot();snapshot['exported_at']=stamp()
    latest={};success={}
    for o in snapshot['observations']:
        key=(o['account'],o['sha256'],o['day'])
        if key not in latest or o['id']>latest[key]['id']:latest[key]=o
        if o['status']=='success' and (key not in success or o['id']>success[key]['id']):success[key]=o
    snapshot['latest_daily_observations']=list(latest.values())
    snapshot['latest_successful_observations']=list(success.values())
    snapshot['summary']={'clips':len(snapshot['clips']),'uploaded_clips':len({d['sha256'] for d in snapshot['destinations']}),
        'account_destinations':len(snapshot['destinations']),'issues':len(snapshot['issues']),
        'successful_clip_days':len(success),'latest_run':snapshot['runs'][-1] if snapshot['runs'] else None}
    cards=[]
    for clip in snapshot['clips']:
        sha=clip['sha256'];dests=[d for d in snapshot['destinations'] if d['sha256']==sha]
        evidence=[e for e in snapshot['evidence'] if e['sha256']==sha]
        issues=[i['code'] for i in snapshot['issues'] if i['sha256']==sha]
        reviews=[e for e in evidence if e['kind']=='review'];products=sorted({e['payload'].get('clip',{}).get('product') or '商品待核验' for e in reviews})
        title=' / '.join(products) or '商品待核验'
        body=f'<p>切片标识：<code>{esc(sha)}</code>　文件状态：{esc(clip["file_state"])}<br>记录路径：{esc(clip["path"])}</p>'
        body+='<h3>从哪里来</h3>'
        if not reviews:body+='<p>来源审核记录待补；未推测直播场次或商品。</p>'
        for e in reviews:
            p=e['payload'];c=p.get('clip',{})
            body+=f'<p>原片：{esc(p.get("source"))}<br>原片 SHA-256：{esc(p.get("source_sha256"))}<br>原片相对时段：{esc(c.get("start"))}–{esc(c.get("end"))} 秒<br>审核状态：{esc(p.get("status"))}；商品描述未经事实核验<br>审核证据：{esc(e["path"])}</p>'
        body+='<h3>上传到哪里</h3><table><tr><th>账号</th><th>视频 ID</th><th>素材 ID</th><th>入库状态</th><th>首次确认日</th></tr>'
        for d in dests:body+='<tr>'+''.join('<td>'+esc(d[k])+'</td>' for k in ('account','video_id','material_id','upload_status','first_confirmed'))+'</tr>'
        body+='</table><h3>计划、标签与交付去向</h3><p>计划关联为当时观察到的成员关系，不代表素材已获得消耗。历史记录不能替代当前状态。</p>'
        for e in evidence:
            if e['kind'] in ('historical_platform','platform_observation','delivery','source_registry'):
                body+=f'<details><summary>{esc(e["kind"])} · 记录入账 {esc(e["observed_at"])}</summary><p>{esc(e["path"])}</p><pre>{esc(json.dumps(e["payload"],ensure_ascii=False,indent=2))}</pre></details>'
        body+='<h3>持续效果（按账号、完整自然日）</h3><table><tr><th>账号 / 日期</th><th>最新尝试</th><th>最近成功的消耗 / 支付 GMV / 订单</th><th>支付 ROI</th><th>最近成功时间</th></tr>'
        keys=sorted((k for k in latest if k[1]==sha),key=lambda k:(k[0],k[2]),reverse=True)
        for key in keys:
            o=latest[key];good=success.get(key);roi=None
            if good and Decimal(good['spend'])>0:roi=str((Decimal(good['gmv'])/Decimal(good['spend'])).quantize(Decimal('.01')))
            values=' / '.join(str(good[k]) for k in ('spend','gmv','orders')) if good else '待核验'
            body+=f'<tr><td>{esc(key[0])}<br>{esc(key[2])}</td><td>{esc(o["status"])}<br>{esc(o["error"] or "")}<br>{esc(o["collected_at"])}</td><td>{esc(values)}</td><td>{esc(roi)}</td><td>{esc(good["collected_at"] if good else None)}</td></tr>'
        body+='</table>'
        if not keys:body+='<p>尚无已采集的逐日效果记录。具体阻断原因见采集健康记录；不视作零消耗。</p>'
        if issues:body+='<p class="warning">待核验：'+esc('，'.join(issues))+'</p>'
        cards.append(f'<details class="clip"><summary>{esc(title)} · {sha[:12]} · {len(dests)} 个账号记录</summary>{body}</details>')
    summary=snapshot['summary'];last=summary['latest_run']
    health='尚未运行'
    names={}
    config=store.path.parent.parent.parent/'config/clip_daily_accounts.json'
    if config.is_file():
        try:names={str(a['id']):a['name'] for a in json.loads(config.read_text())}
        except (ValueError,KeyError,TypeError):pass
    states={'complete':'本轮查询完成','partial':'部分完成','blocked':'存在阻断，需查看账号状态','deferred':'时间预算用完，留待续采','mapping_incomplete':'素材身份或日期待补','destination_incomplete':'最新计划去向未核验','failed':'查询失败','pending':'等待续采'}
    if last:
        detail=json.loads(last['summary']) if last.get('summary') else {}
        from datetime import datetime
        from zoneinfo import ZoneInfo
        finished=datetime.fromisoformat(last['finished_at']).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S') if last.get('finished_at') else '运行中'
        lines=['状态：'+states.get(last['status'],last['status']),'数据截至：'+str(detail.get('through_day','待核验')),'最近运行（北京时间）：'+finished]
        for account,state in detail.get('accounts',{}).items():
            lines.append(names.get(account,account)+'：'+states.get(state.get('status'),str(state.get('status')))+(('；平台返回 '+state['error']) if state.get('error') else ''))
        if detail.get('errors'):lines.append('阻断原因：'+'，'.join(detail['errors']))
        health='\n'.join(lines)
    document='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>切片溯源与效果台账</title>
<style>body{font:15px/1.7 system-ui;max-width:1250px;margin:32px auto;padding:0 20px;color:#192b36;background:#f4f7f8}h1{font-size:28px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border:1px solid #d6e0e4;padding:8px;text-align:left;overflow-wrap:anywhere}details{background:white;padding:12px 16px;margin:12px 0;border:1px solid #d6e0e4;border-radius:8px}summary{cursor:pointer;font-weight:650}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}input{padding:12px;width:95%;border:1px solid #adbfc8;border-radius:6px}.warning{color:#8e4600}code{overflow-wrap:anywhere}</style>
<h1>切片溯源与效果台账</h1>'''
    document+=f'<p>{summary["clips"]} 条片段记录 · {summary["uploaded_clips"]} 条存在上传记录 · {summary["account_destinations"]} 条账号去向 · {summary["successful_clip_days"]} 条最近成功的账号素材日记录</p>'
    document+='<p>仅展示配置账号。数据不按计划关联数量重复累加；支付 ROI 不等于利润。零、字段缺失、未返回和失败分别保留。</p>'
    document+=f'<details open><summary>采集健康与最近运行</summary><pre>{esc(health)}</pre></details>'
    document+='<input id="search" placeholder="搜索商品、文件名、哈希、账号、视频或素材 ID"><main>'+''.join(cards)+'</main>'
    document+='<details><summary>全局证据问题（包括未关联到片段的报告）</summary><pre>'+esc(json.dumps(snapshot['issues'],ensure_ascii=False,indent=2))+'</pre></details>'
    document+='''<script>document.getElementById('search').addEventListener('input',e=>{let q=e.target.value.toLowerCase();document.querySelectorAll('.clip').forEach(c=>c.hidden=!c.textContent.toLowerCase().includes(q))})</script></html>'''
    for name,text in [('index.html',document),('ledger.json',encoded(snapshot))]:
        temporary=folder/(name+'.tmp');temporary.write_text(text);temporary.replace(folder/name)
    return {'html':str((folder/'index.html').resolve()),'json':str((folder/'ledger.json').resolve()),'summary':summary}

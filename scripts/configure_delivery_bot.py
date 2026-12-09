"""Run in a local interactive terminal; never put App Secret in chat or argv."""
import getpass
import json
import os
from pathlib import Path
import subprocess
import sys

APP_ID = 'cli_ab9895da6479dc1b'
PROFILE = 'liveclip-delivery'

def main():
    if not sys.stdin.isatty():
        raise SystemExit('Run this script yourself in a local interactive Terminal.')
    print('Configure app '+APP_ID+' as independent profile '+PROFILE)
    secret = getpass.getpass('Paste App Secret (input hidden): ').strip()
    if not secret:
        raise SystemExit('Empty secret; no configuration changed.')
    env = {**os.environ, 'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1', 'LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
    result = subprocess.run(['lark-cli','config','init','--name',PROFILE,'--app-id',APP_ID,'--brand','feishu','--app-secret-stdin'],input=secret+'\n',text=True,capture_output=True,env=env)
    if result.returncode:
        print((result.stderr or result.stdout).replace(secret,'[REDACTED]'))
        raise SystemExit(result.returncode)
    secret = ''
    print('Configuration saved. Checking the bot identity...')
    result = subprocess.run(['lark-cli','--profile',PROFILE,'auth','status','--json','--verify'],text=True,capture_output=True,env=env,timeout=45)
    try:
        data=json.loads(result.stdout or result.stderr)
    except ValueError:
        raise SystemExit('Configuration saved; identity response could not be parsed. Tell Codex to verify it.')
    bot=data.get('identities',{}).get('bot',{})
    summary={'appId':data.get('appId'),'profile':PROFILE,'bot_verified':bot.get('verified',False),'bot_status':bot.get('status'),'bot_open_id':bot.get('openId'),'app_name':bot.get('appName')}
    out=Path(__file__).resolve().parents[1]/'outputs/feishu_bot_delivery_20261204/new_bot_setup.json'
    out.parent.mkdir(exist_ok=True,parents=True)
    out.write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    if summary['appId']!=APP_ID or not summary['bot_verified']:
        raise SystemExit('Saved but not verified; tell Codex to inspect setup status.')
    print('Verified. Return to Codex and say configuration completed.')

if __name__=='__main__':main()

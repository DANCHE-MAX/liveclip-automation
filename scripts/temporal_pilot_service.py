"""Manage local pilot launch agents, with explicit opt-in for discovery."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
DATA=Path.home()/'Library/Application Support/CANOTWAIT/TemporalClipPilot'
BIN=DATA/'bin/temporal'
PREFIX='com.canotwait.liveclip.temporal-pilot'


def definitions():
    return {
        'server':[str(BIN),'server','start-dev','--ip','127.0.0.1',
                  '--ui-ip','127.0.0.1','--namespace','liveclip-pilot','--db-filename',str(DATA/'temporal.sqlite3')],
        'worker':[str((ROOT/'.temporal-venv/bin/python').resolve()),'-m','liveclip.temporal_pilot.worker'],
        'detector':[str((ROOT/'.temporal-venv/bin/python').resolve()),'-m','liveclip.temporal_pilot.discovery','run'],
        'monitor':[str((ROOT/'.temporal-venv/bin/python').resolve()),'-m','liveclip.temporal_pilot.monitor','run']}


def run(args,check=True):return subprocess.run(args,check=check,capture_output=True,text=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['install','status','stop'])
    parser.add_argument('--role',choices=['server','worker','detector','monitor','all']);a=parser.parse_args()
    domain=f'gui/{os.getuid()}';agents=Path.home()/'Library/LaunchAgents';DATA.mkdir(parents=True,exist_ok=True)
    for role,command in definitions().items():
        if role not in (['server','worker'] if a.role is None else list(definitions()) if a.role=='all' else [a.role]):continue
        label=PREFIX+'.'+role;path=agents/(label+'.plist');target=domain+'/'+label
        if a.action=='install':
            if not Path(command[0]).is_file():raise RuntimeError('Missing executable '+command[0])
            definition={'Label':label,'ProgramArguments':command,'WorkingDirectory':str(DATA),
                        'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':10,
                        'EnvironmentVariables':{'PYTHONUNBUFFERED':'1','PYTHONPATH':str(ROOT)+':'+str(ROOT/'.temporal-venv/lib/python3.12/site-packages')},
                        'StandardOutPath':str(DATA/(role+'.log')),'StandardErrorPath':str(DATA/(role+'.error.log'))}
            agents.mkdir(parents=True,exist_ok=True)
            if path.exists() and plistlib.loads(path.read_bytes())!=definition:
                raise RuntimeError('Existing pilot service differs; inspect before replacement')
            path.write_bytes(plistlib.dumps(definition));os.chmod(path,0o600)
            state=run(['launchctl','print',target],False)
            if state.returncode:run(['launchctl','bootstrap',domain,str(path)])
        elif a.action=='stop':run(['launchctl','bootout',target],False)
        state=run(['launchctl','print',target],False)
        print(json.dumps({'role':role,'loaded':state.returncode==0,'detail':state.stdout or state.stderr},ensure_ascii=False))

if __name__=='__main__':main()

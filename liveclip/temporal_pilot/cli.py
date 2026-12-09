"""Explicit manifest admission, submission, querying and reconciliation signals."""
import argparse
import asyncio
import json
from pathlib import Path
from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.common import WorkflowIDReusePolicy
from .contracts import parse_job, QUEUE
from .gates import read
from .runner import execute_step, validate_source, inspect_prior
from .store import Store

ROOT=Path(__file__).resolve().parents[2]


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['preflight','submit','status','recheck','cancel'])
    parser.add_argument('target',help='Explicit manifest JSON or workflow ID')
    args=parser.parse_args()
    if args.action in ('preflight','submit'):
        job=parse_job(read(args.target),ROOT)
        if args.action=='preflight':
            validate_source(job);inspect_prior(job)
            print(json.dumps({'status':'eligible','id':job['id']},ensure_ascii=False));return
    client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
    if args.action=='submit':
        # Do not perform paid work here. The local admission record survives start-RPC ambiguity.
        try: saved=Store(ROOT).get(job['id'])
        except ValueError: saved=None
        if saved and saved['status'] in ('complete','no_qualifying_clips'):
            print(json.dumps({'status':'already_finished','id':job['id']}));return
        result=execute_step(job,'admit')
        if result['status']!='ok': print(json.dumps(result,ensure_ascii=False));return
        saved=Store(ROOT).get(job['id'])
        if saved['status'] in ('complete','no_qualifying_clips'):
            print(json.dumps({'status':'already_finished','id':job['id']}));return
        try:
            await client.start_workflow('ClipPilotV1',{'job':job},id=job['id'],task_queue=QUEUE,
                                        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
            print(json.dumps({'status':'submitted','id':job['id']}))
        except WorkflowAlreadyStartedError:
            print(json.dumps({'status':'already_submitted','id':job['id']}))
    else:
        handle=client.get_workflow_handle(args.target)
        if args.action=='recheck':await handle.signal('recheck')
        elif args.action=='cancel':await handle.cancel()
        description=await handle.describe()
        try:state=await handle.query('status')
        except Exception:state={'status':'query_unavailable'}
        print(json.dumps({'execution_status':description.status.name,'business':state},ensure_ascii=False,default=str))

if __name__=='__main__':asyncio.run(main())

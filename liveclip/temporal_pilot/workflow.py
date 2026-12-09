"""Deterministic orchestration. External effects only occur in activities."""
import asyncio
from datetime import timedelta, timezone
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

STEPS=('admit','semantic','verify_semantic','review','verify_review','export','register')


@workflow.defn(name='ClipPilotV1')
class ClipPilotV1:
    def __init__(self):
        self.state={'status':'queued','step':'admit'}
        self.generation=0

    @workflow.query
    def status(self) -> dict: return self.state

    @workflow.signal
    def recheck(self): self.generation+=1

    @workflow.run
    async def run(self, envelope: dict) -> dict:
        workflow.patched('clip-pilot-v1')
        job=envelope['job']; index=envelope.get('index',0); loops=0; failures=0
        try:
            while index<len(STEPS):
                step=STEPS[index]; observed=self.generation
                self.state={'status':'running','step':step,'id':job['id'],'updated_at':workflow.now().isoformat()}
                try:
                    result=await workflow.execute_activity('clip_pilot_step_v1',{'job':job,'step':step},
                        start_to_close_timeout=timedelta(minutes=30),heartbeat_timeout=timedelta(seconds=20),
                        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                        retry_policy=RetryPolicy(maximum_attempts=1))
                except ActivityError as error:
                    if workflow.patched('cancel-activity-propagates-v1') and is_cancelled_exception(error):
                        raise asyncio.CancelledError() from error
                    failures+=1
                    # Re-enter the guarded runner: it reconciles receipts before any effect.
                    result={'status':'waiting_resource' if failures<=2 else 'needs_reconciliation',
                            'reason':'Activity interrupted; reconcile persisted receipts before continuing'}
                self.state={**self.state,**result,'updated_at':workflow.now().isoformat()}
                status=result['status']
                if status in ('complete','no_qualifying_clips'):return self.state
                if status=='ok':
                    index+=1; failures=0
                elif status in ('waiting_resource','waiting_quota'):
                    delay=60
                    if status=='waiting_quota':
                        now=workflow.now().astimezone(timezone(timedelta(hours=8)))
                        tomorrow=(now+timedelta(days=1)).replace(hour=0,minute=0,second=5,microsecond=0)
                        delay=max(1,(tomorrow-now).total_seconds())
                    self.state['next_check_at']=(workflow.now()+timedelta(seconds=delay)).isoformat()
                    try:await workflow.wait_condition(lambda:self.generation!=observed,timeout=timedelta(seconds=delay))
                    except asyncio.TimeoutError:pass
                else:
                    # Business blockage remains an OPEN workflow until evidence changes.
                    await workflow.wait_condition(lambda:self.generation!=observed)
                    failures=0
                loops+=1
                if loops>=100:
                    workflow.continue_as_new({'job':job,'index':index})
            raise RuntimeError('Workflow exhausted without verified business result')
        except asyncio.CancelledError:
            self.state.update(status='cancelled',updated_at=workflow.now().isoformat())
            raise

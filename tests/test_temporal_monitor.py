import copy
from pathlib import Path
import tempfile
import unittest


def healthy(now=1000):
    return {'services':{k:{'running':True,'pid':1} for k in ('server','worker','detector','monitor')},
            'temporal':{'healthy':True,'pollers':{'workflow':now,'activity':now}},
            'detector':{'status':'ok','completed_at':now},'producer':{'status':'ok','completed_at':now},
            'mode':'auto','sources':[],'tasks':[],'disk_free':50*1024**3,'errors':{}}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
    def monitor(self):
        from liveclip.temporal_pilot.monitor import Monitor
        return Monitor(self.root)

    def test_stale_detector_is_not_reported_as_idle(self):
        s=healthy(1000);result=self.monitor().evaluate(s,1200)
        self.assertIn('detector/heartbeat',{x['key'] for x in result['alerts']})
        self.assertNotEqual(result['level'],'ok')

    def test_missing_download_heartbeat_is_unknown_not_zero_work(self):
        s=healthy();s['producer']=None;r=self.monitor().evaluate(s,1000)
        self.assertIn('producer/heartbeat',{x['key'] for x in r['alerts']})
        self.assertEqual(r['producer_state'],'unknown')

    def test_corrupt_producer_heartbeat_is_not_called_unconnected(self):
        s=healthy();s['producer']=None;s['errors']['producer']='JSONDecodeError'
        r=self.monitor().evaluate(s,1000)
        issue=next(x for x in r['alerts'] if x['key']=='producer/heartbeat')
        self.assertEqual(issue['severity'],'critical')

    def test_pause_and_quota_are_waits_not_stuck_tasks(self):
        s=healthy();s['mode']='paused';s['tasks']=[{'id':'q','status':'waiting_quota','step':'export'},{'id':'p','status':'waiting_resource','step':'review'}]
        m=self.monitor();m.evaluate(s,1000);s.update(detector={'status':'ok','completed_at':5000},producer={'status':'ok','completed_at':5000});s['temporal']['pollers']={'workflow':5000,'activity':5000}
        r=m.evaluate(s,5000)
        self.assertFalse(any(x['key'].startswith('task/') for x in r['alerts']))

    def test_task_wait_time_survives_monitor_restart(self):
        s=healthy();s['tasks']=[{'id':'a','status':'running','step':'review'}]
        self.monitor().evaluate(s,1000)
        s=healthy(3201);s['tasks']=[{'id':'a','status':'running','step':'review'}]
        r=self.monitor().evaluate(s,3201)
        self.assertIn('task/a/progress',{x['key'] for x in r['alerts']})

    def test_alerts_deduplicate_and_recovery_is_recorded_once(self):
        s=healthy();s['services']['worker']['running']=False;m=self.monitor()
        m.evaluate(s,1000);m.evaluate(s,1001)
        self.assertEqual(len(m.events()),1)
        m.evaluate(healthy(1002),1002);m.evaluate(healthy(1003),1003)
        self.assertEqual([e['kind'] for e in m.events()],['resolved','opened'])

    def test_failed_task_query_does_not_clear_prior_incident(self):
        m=self.monitor();s=healthy();s['tasks']=[{'id':'a','status':'needs_reconciliation','step':'semantic','reason':'unknown response'}];m.evaluate(s,1000)
        s=healthy(1001);s['tasks']=[{'id':'a','status':'unknown','query_error':'TimeoutError'}]
        r=m.evaluate(s,1001)
        incident=next(x for x in r['alerts'] if x['key']=='task/a/state')
        self.assertEqual(incident['last_seen'],1000)
        self.assertFalse(any(e['kind']=='resolved' and e['key']=='task/a/state' for e in m.events()))

    def test_missing_database_is_unknown_not_empty(self):
        s=healthy();s['sources']=None;s['tasks']=None;s['errors']={'sources':'missing','tasks':'missing'}
        r=self.monitor().evaluate(s,1000)
        self.assertIsNone(r['counts']['tasks']);self.assertIsNone(r['counts']['sources'])
        self.assertNotEqual(r['level'],'ok')

    def test_html_escapes_task_text_and_checks_snapshot_expiry(self):
        from liveclip.temporal_pilot.monitor import render_html
        s=healthy();s['tasks']=[{'id':'<script>alert(1)</script>','status':'failed','reason':'<img src=x onerror=alert(1)>'}]
        r=self.monitor().evaluate(s,1000);page=render_html(r)
        self.assertNotIn('<img src=x',page);self.assertNotIn('<script>alert(1)',page)
        self.assertIn('Date.now()',page);self.assertIn('180',page)

    def test_snapshot_status_marks_monitor_itself_stale(self):
        from liveclip.temporal_pilot.monitor import read_status
        self.monitor().evaluate(healthy(),1000)
        r=read_status(self.root,1181)
        self.assertEqual(r['monitor_state'],'stale');self.assertEqual(r['level'],'critical')

    def test_disk_and_reconciliation_have_distinct_alerts(self):
        s=healthy();s['disk_free']=1024**3;s['tasks']=[{'id':'a','status':'needs_reconciliation','step':'export','reason':'unknown publish'}]
        r=self.monitor().evaluate(s,1000);keys={x['key'] for x in r['alerts']}
        self.assertIn('disk/free',keys);self.assertIn('task/a/state',keys)
        self.assertEqual(r['level'],'critical')

    def test_detect_mode_backlog_does_not_become_execution_failure(self):
        s=healthy();s['mode']='detect';s['sources']=[{'sha':'a','status':'ready','path':'source'}]
        m=self.monitor();m.evaluate(s,1000);s2=healthy(5000);s2.update(mode='detect',sources=s['sources'])
        r=m.evaluate(s2,5000);self.assertFalse(any(x['key'].startswith('source/') for x in r['alerts']))

    def test_data_outage_never_records_false_recovery(self):
        m=self.monitor();s=healthy();s['temporal']['pollers']={'workflow':0,'activity':0}
        s['sources']=[{'sha':'a','status':'ready','path':'source'}]
        s['tasks']=[{'id':'a','status':'unknown','query_error':'TimeoutError'}]
        m.evaluate(s,1000);s['detector']['completed_at']=3000;s['producer']['completed_at']=3000;m.evaluate(s,3000)
        before={x['key'] for x in m.evaluate(s,3001)['alerts']}
        outage=healthy(3002);outage.update(mode=None,tasks=None,temporal={'healthy':False});outage['sources']=s['sources'];outage['errors']={'mode':'error','tasks':'error'}
        after={x['key'] for x in m.evaluate(outage,3002)['alerts']}
        self.assertTrue(before.issubset(after),before-after)
        self.assertFalse(any(x['kind']=='resolved' for x in m.events()))

    def test_unknown_mode_does_not_reset_accumulated_wait(self):
        m=self.monitor();s=healthy();s['sources']=[{'sha':'a','status':'ready','path':'source'}];m.evaluate(s,1000)
        unavailable=healthy(2000);unavailable.update(mode=None,sources=s['sources']);m.evaluate(unavailable,2000)
        restored=healthy(2901);restored['sources']=s['sources']
        self.assertIn('source/a/wait',{x['key'] for x in m.evaluate(restored,2901)['alerts']})

    def test_running_label_alone_cannot_hide_dead_activity_poller(self):
        s=healthy();s['temporal']['pollers']['activity']=0;s['tasks']=[{'id':'a','status':'running','step':'review'}]
        self.assertIn('temporal/poller/activity',{x['key'] for x in self.monitor().evaluate(s,1000)['alerts']})
        s['tasks'][0]['activity_heartbeat']=999
        self.assertNotIn('temporal/poller/activity',{x['key'] for x in self.monitor().evaluate(s,1000)['alerts']})

    def test_global_pause_prevents_false_resource_stall(self):
        m=self.monitor();s=healthy();s['control']={'allowed':False,'reason':'workflow_hold'};s['tasks']=[{'id':'a','status':'waiting_resource'}];s['sources']=[{'sha':'a','status':'ready','path':'source'}]
        m.evaluate(s,1000);s2=healthy(4000);s2.update(control=s['control'],tasks=s['tasks'],sources=s['sources'])
        r=m.evaluate(s2,4000)
        self.assertTrue(r['effective_paused'])
        self.assertFalse(any(x['key'].startswith(('task/','source/')) for x in r['alerts']))

    def test_task_sampling_rotates_beyond_first_sixty(self):
        from liveclip.temporal_pilot.monitor import select_task_ids
        tasks=[{'id':str(i),'status':'running'} for i in range(130)]
        first,cursor=select_task_ids(tasks,0)
        second,cursor=select_task_ids(tasks,cursor)
        third,cursor=select_task_ids(tasks,cursor)
        self.assertEqual(set(first)|set(second)|set(third),{str(i) for i in range(130)})


class TemporalCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_workflow_is_read_without_requiring_its_old_worker(self):
        from liveclip.temporal_pilot.monitor import remote_state
        from unittest.mock import AsyncMock,MagicMock,patch
        from types import SimpleNamespace
        handle=SimpleNamespace(describe=AsyncMock(return_value=SimpleNamespace(status=SimpleNamespace(name='COMPLETED'))),query=AsyncMock(side_effect=TimeoutError),result=AsyncMock(return_value={'status':'complete'}))
        client=SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=True)),workflow_service=SimpleNamespace(describe_task_queue=AsyncMock(return_value=SimpleNamespace(pollers=[]))),get_workflow_handle=MagicMock(return_value=handle))
        with patch('temporalio.client.Client.connect',AsyncMock(return_value=client)):
            info,tasks=await remote_state([{'id':'a','status':'running'}])
        self.assertEqual(tasks[0]['status'],'complete')

    async def test_failed_execution_overrides_old_business_state(self):
        from liveclip.temporal_pilot.monitor import remote_state
        from unittest.mock import AsyncMock,MagicMock,patch
        from types import SimpleNamespace
        handle=SimpleNamespace(describe=AsyncMock(return_value=SimpleNamespace(status=SimpleNamespace(name='FAILED'))),query=AsyncMock(return_value={'status':'complete'}))
        client=SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=True)),workflow_service=SimpleNamespace(describe_task_queue=AsyncMock(return_value=SimpleNamespace(pollers=[]))),get_workflow_handle=MagicMock(return_value=handle))
        with patch('temporalio.client.Client.connect',AsyncMock(return_value=client)):
            info,tasks=await remote_state([{'id':'a','status':'running'}])
        self.assertEqual(tasks[0]['status'],'failed')

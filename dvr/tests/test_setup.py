import importlib.util
import json
import io
import signal
from unittest.mock import Mock
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('channel_setup', ROOT/'source/tvheadend/setup.py')
setup=importlib.util.module_from_spec(spec);spec.loader.exec_module(setup)

class API:
    def __init__(self, empty=False): self.calls=[];self.empty=empty
    def wait(self): pass
    def call(self, endpoint, **kw):
        self.calls.append((endpoint,kw))
        return {'total':1,'ok':1} if endpoint=='service/mapper/status' else {}
    def grid(self, endpoint):
        return {'mpegts/mux/grid':[{'uuid':'mux','network_uuid':'network','scan_state':0,'scan_result':1}],
                'mpegts/service/grid':[] if self.empty else [
                    {'uuid':'wanted','multiplex_uuid':'mux','svcname':'Local service'},
                    {'uuid':'unrelated','multiplex_uuid':'other','svcname':'Other network'}],
                'channel/grid':[{'uuid':'channel','name':'Local service','services':['wanted']}]}[endpoint]

class SetupTests(unittest.TestCase):
    def test_ninelife_hd_aliases_cover_nine_cities_and_preserve_other_icons(self):
        cities=('Adelaide','Brisbane','Canberra','Darwin','Hobart','Melbourne','Newcastle','Perth','Sydney')
        channels=[{'uuid':city,'name':'9LifeHD '+city,'icon':''} for city in cities]
        channels.append({'uuid':'custom','name':'My channel','icon':'custom.png'})
        api=Mock()
        api.grid.return_value=channels
        with patch.object(setup,'ICONS',ROOT/'dependencies/channel-icons.tsv'):
            setup.apply_icons(api)
        nodes=[call.kwargs['node'] for call in api.call.call_args_list]
        self.assertEqual({n['uuid'] for n in nodes},set(cities))
        for node in nodes:
            city=node['uuid']
            expected=('9life%20'+city.lower()+'.png') if city in ('Brisbane','Melbourne','Newcastle','Sydney') else '9life.png'
            self.assertTrue(node['icon'].endswith('/'+expected),node)
        self.assertEqual(channels[-1]['icon'],'custom.png')
    def test_success_maps_only_discovered_network_then_clears_pending(self):
        api=API()
        with tempfile.TemporaryDirectory() as d:
            pending=Path(d)/'pending';pending.touch()
            with patch.object(setup,'network',return_value={'uuid':'network'}), patch.object(setup,'PENDING',pending), patch.object(setup,'run_phase'), patch.object(setup,'refresh_playlist',return_value=[{'uuid':'mux'}]), patch.object(setup.time,'sleep'), patch.object(setup,'apply_icons'), patch.object(setup,'set_channel_service_names'):
                setup.firstboot(api,'eu')
            mapped=[kw for ep,kw in api.calls if ep=='service/mapper/save']
            self.assertEqual(mapped[0]['node']['services'],['wanted'])
            self.assertFalse(pending.exists())
            # Prevent the automatic playlist scan from racing with the sweep.
            settings=[kw['node'] for ep,kw in api.calls if ep=='idnode/save']
            self.assertFalse(settings[0]['enabled']);self.assertFalse(settings[0]['scan_create'])

    def test_capacity_failure_blocks_mapping_and_keeps_firstboot_pending(self):
        with tempfile.TemporaryDirectory() as d:
            pending=Path(d)/'pending';pending.touch()
            with patch.object(setup,'network',return_value={'uuid':'network'}), patch.object(setup,'PENDING',pending), patch.object(setup,'run_phase',side_effect=[None,RuntimeError('capacity')]) as run, patch.object(setup,'refresh_playlist') as refresh, patch.object(setup,'map_services') as mapping:
                with self.assertRaisesRegex(RuntimeError,'capacity'):setup.firstboot(API(),'eu')
                self.assertEqual(run.call_args_list[0].args,(setup.SWEEP,'--plan','eu','--write'))
                self.assertEqual(run.call_args_list[1].args,(setup.CAPACITY,))
                refresh.assert_not_called();mapping.assert_not_called();self.assertTrue(pending.exists())

    def test_zero_services_retries_mux_and_never_completes(self):
        api=API(empty=True)
        with patch.object(setup.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'Could not finish channel discovery'):
                setup.discover_services(api,'network',[{'uuid':'mux','name':'VHF 6'}])
        self.assertEqual(sum(ep=='idnode/save' for ep,_ in api.calls),2)
        self.assertFalse(any(ep=='service/mapper/save' for ep,_ in api.calls))

    def test_mapper_waits_until_the_async_queue_finishes(self):
        api=API();original=api.call
        states=iter([{'total':0}, {'total':1,'active':'wanted','ok':0},{'total':1,'ok':1}])
        api.call=lambda ep,**kw:next(states) if ep=='service/mapper/status' else original(ep,**kw)
        with patch.object(setup.time,'sleep') as sleep:
            self.assertEqual(setup.map_services(api,'network'),1)
            self.assertEqual(sleep.call_count,2)

    def test_mapper_failure_cannot_be_reported_as_completion(self):
        api=API();original=api.call
        states=iter([{'total':0},{'total':1,'fail':1}])
        api.call=lambda ep,**kw:next(states) if ep=='service/mapper/status' else original(ep,**kw)
        with patch.object(setup.time,'sleep'), self.assertRaisesRegex(RuntimeError,'could not be mapped'):
            setup.map_services(api,'network')

    def test_progress_is_atomic_bounded_and_tracks_real_counts(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'status.json';p=setup.Progress(path)
            for n in range(50):p.update('sweep',current=n,total=50,message='Scanning '+str(n))
            state=json.loads(path.read_text());self.assertEqual(state['current'],49)
            self.assertEqual(len(state['events']),40);self.assertFalse(path.with_suffix('.new').exists())
            p.update('mapping',message='Mapping channels')
            self.assertEqual(json.loads(path.read_text())['total'],0)

    def test_subprocess_progress_is_forwarded_as_structured_status(self):
        with tempfile.TemporaryDirectory() as d:
            progress=setup.Progress(Path(d)/'status.json')
            child=Mock();child.stdout=io.StringIO('SETUP_PROGRESS {"stage":"sweep","current":3,"total":32,"found":2}\n')
            child.wait.return_value=0;child.poll.return_value=0
            with patch.object(setup,'PROGRESS',progress), patch.object(setup.subprocess,'Popen',return_value=child):
                setup.run_phase(Path('sweep.py'),'--write')
            self.assertEqual(progress.data['current'],3);self.assertEqual(progress.data['found'],2)

    def test_shutdown_signals_only_the_verified_setup_command(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);job=root/'99999991';job.mkdir()
            (job/'cmdline').write_bytes(b'python3\0/data/phoenix/tvheadend/setup.py\0firstboot\0')
            unrelated=root/'99999992';unrelated.mkdir();(unrelated/'cmdline').write_bytes(b'other\0')
            def kill(pid,sig):
                self.assertEqual((pid,sig),(99999991,signal.SIGTERM));(job/'cmdline').unlink();job.rmdir()
            with patch.object(setup.os,'kill',side_effect=kill) as stop, patch.object(setup.time,'sleep'):
                setup.stop_setup(root,root/'lock')
            stop.assert_called_once();self.assertTrue(unrelated.exists())

    def test_shutdown_recovers_a_dead_shell_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);lock=root/'lock';lock.mkdir();(lock/'pid').write_text('99999991')
            with patch.object(setup.os,'kill',side_effect=ProcessLookupError):setup.stop_setup(root,lock)
            self.assertFalse(lock.exists())

    def test_shutdown_does_not_interrupt_the_cleanup_with_repeated_signals(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);job=root/'99999991';job.mkdir()
            cmd=job/'cmdline';cmd.write_bytes(b'python3\0/data/phoenix/tvheadend/setup.py\0firstboot\0')
            ticks=[]
            def pause(_):
                ticks.append(1)
                if len(ticks)==3:cmd.unlink();job.rmdir()
            with patch.object(setup.os,'kill') as stop, patch.object(setup.time,'sleep',side_effect=pause):
                setup.stop_setup(root,root/'lock')
            stop.assert_called_once_with(99999991,signal.SIGTERM)

    def test_mapper_waits_for_deferred_save_and_ignores_previous_counters(self):
        api=API();original=api.call
        states=iter([{'total':58,'ignore':58}, {'total':58,'ignore':58}, {'total':1,'active':'wanted'}, {'total':1,'ok':1}])
        grids=api.grid;reads=[]
        def grid(ep):
            if ep=='channel/grid':
                reads.append(1)
                if len(reads)<3:return []
            return grids(ep)
        api.grid=grid
        api.call=lambda ep,**kw:next(states) if ep=='service/mapper/status' else original(ep,**kw)
        with patch.object(setup.time,'sleep'):
            self.assertEqual(setup.map_services(api,'network'),1)
        self.assertEqual(len(reads),3)

    def test_running_progress_clears_a_previous_error(self):
        with tempfile.TemporaryDirectory() as d:
            p=setup.Progress(Path(d)/'status.json')
            p.update(state='error',error='Previous failure')
            p.update('mapping',state='running',message='Mapping channels')
            self.assertNotIn('error',json.loads(p.path.read_text()))

    def test_mapping_resume_enables_hidden_objects_only_after_approval_check(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('capacity_fixture',ROOT/'source/tuner-manager/capacity.py')
        capacity=importlib.util.module_from_spec(spec);spec.loader.exec_module(capacity)
        class ResumeAPI(API):
            enabled=False
            def call(self,ep,**kw):
                if ep=='idnode/save' and kw.get('node',{}).get('enabled'):self.enabled=True
                return super().call(ep,**kw)
            def grid(self,ep):
                if ep=='mpegts/mux/grid':
                    return [{'uuid':'mux','network_uuid':'network','scan_result':1,'iptv_url':'http://127.0.0.1:9990/mux/177500000/7'}] if self.enabled else []
                return super().grid(ep)
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);pending=d/'pending';pending.touch();status=d/'status.json';status.write_text('{"state":"error","stage":"mapping"}')
            muxes=d/'muxes.txt';muxes.write_text('177500000 7 VHF 6\n')
            ready=muxes.with_suffix('.txt.ready');ready.write_text('%08x\n'%capacity.crc32_mpeg(muxes.read_bytes()))
            with patch.object(setup,'STATUS',status),patch.object(setup,'PENDING',pending),patch.object(setup,'MUXES',muxes),patch.object(setup,'CAPACITY',ROOT/'source/tuner-manager/capacity.py'),patch.object(setup,'network',return_value={'uuid':'network'}),patch.object(setup,'finish_setup') as finish:
                api=ResumeAPI();setup.resume_mapping(api);self.assertTrue(api.enabled);finish.assert_called_once()
                ready.write_text('00000000')
                api=ResumeAPI()
                with self.assertRaisesRegex(RuntimeError,'approval changed'):setup.resume_mapping(api)
                self.assertFalse(api.enabled)

    def test_channel_name_uses_the_service_matching_its_logical_number(self):
        services={'alias':{'svcname':'Other alias','lcn':2},'primary':{'svcname':'ABC TV','lcn':21}}
        self.assertEqual(setup.channel_service_name({'number':21.0,'services':['alias','primary']},services),'ABC TV')
        self.assertIsNone(setup.channel_service_name({'services':['unrelated']},services))

    def test_channel_names_are_fixed_and_unrelated_channels_are_preserved(self):
        class NamesAPI(API):
            channels=[{'uuid':'channel','name':'VHF 12 226.500 MHz','autoname':True,'number':21,'services':['wanted']},
                      {'uuid':'other','name':'Custom channel','autoname':True,'services':['unrelated']}]
            def call(self,ep,**kw):
                if ep=='idnode/save':
                    for row in self.channels:
                        if row['uuid']==kw['node']['uuid']:row.update(kw['node'])
                return super().call(ep,**kw)
            def grid(self,ep):
                return self.channels if ep=='channel/grid' else super().grid(ep)
        api=NamesAPI()
        self.assertEqual(setup.set_channel_service_names(api,'network'),{'channel':'Local service'})
        self.assertFalse(api.channels[0]['autoname']);self.assertEqual(api.channels[0]['name'],'Local service')
        self.assertEqual(api.channels[1]['name'],'Custom channel')
        count=len(api.calls);setup.set_channel_service_names(api,'network');self.assertEqual(len(api.calls),count)

if __name__=='__main__':unittest.main()

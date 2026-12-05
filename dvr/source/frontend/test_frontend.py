import time
import unittest
from unittest.mock import patch
import importlib.util
import sys
from pathlib import Path

# The ARM renderer is also called frontend.so. Load the controller explicitly
# rather than letting Python prefer that shared object on a subsequent build.
spec = importlib.util.spec_from_file_location('frontend', Path(__file__).with_name('frontend.py'))
controller = importlib.util.module_from_spec(spec)
sys.modules['frontend'] = controller
spec.loader.exec_module(controller)
from frontend import Menu, ascii_text, identifier, API

CHANNEL='a'*32
RECORDING='b'*32

class FakeAPI:
    def __init__(self):
        self.calls=[]
        self.existing=[]
        self.event={'eventId':123,'channelUuid':CHANNEL,'start':int(time.time())+60,
                    'stop':int(time.time())+3600,'title':'News'}
    def rows(self,path,**kwargs):
        if path=='channel/grid': return [{'uuid':CHANNEL,'name':'Nine','number':9}]
        if path=='epg/events/grid':
            assert kwargs['channel']==CHANNEL
            return [self.event]
        if path=='dvr/entry/grid_upcoming': return self.existing
        if path=='dvr/entry/grid_finished':
            return [{'uuid':RECORDING,'start':1,'disp_title':'Recording'}]
        raise AssertionError(path)
    def call(self,path,params,post=False):
        self.calls.append((path,params,post))
        return {'uuid':RECORDING}

class Tests(unittest.TestCase):
    def test_settings_device_info_and_back_preserve_home_selection_without_backend(self):
        menu = Menu(None)
        self.assertEqual(menu.items[-1], ('Settings', 'settings'))
        menu.selection = len(menu.items)-1
        menu.command('OK')
        self.assertEqual(menu.items, [("Device info", "device-info"), ("EPG settings", "epg-settings"), ("Network configuration", "network"), ("Restart", "restart"), ("Power off", "power-off")])
        with patch.object(controller, 'device_info', return_value=[('Phoenix version: test', None), ('IP address: 192.0.2.8', None)]):
            menu.command('OK')
        self.assertEqual(menu.page, 'device-info')
        self.assertIn('192.0.2.8', menu.items[1][0])
        self.assertIsNone(menu.command('OK'))
        menu.command('BACK')
        self.assertEqual(menu.page, 'settings')
        menu.command('BACK')
        self.assertEqual((menu.page, menu.selection), ('home', 4))

    def test_device_info_reads_installed_version_and_current_interface_address(self):
        from types import SimpleNamespace
        with patch.object(controller.Path, 'read_text', return_value='test-release\n'), patch.object(controller.subprocess, 'run', return_value=SimpleNamespace(stdout='2: eth0 inet 192.0.2.8/24\n')):
            self.assertEqual(controller.device_info(), [('Phoenix version: test-release', None), ('IP address: 192.0.2.8', None)])
        with patch.object(controller.Path, 'read_text', side_effect=FileNotFoundError), patch.object(controller.subprocess, 'run', side_effect=controller.subprocess.TimeoutExpired('ip', 2)):
            self.assertEqual(controller.device_info(), [('Phoenix version: Unknown', None), ('IP address: Not connected', None)])

    def setUp(self):
        # Model tests isolate formatting; on-device --check validates tzdata too.
        self.clock=patch('frontend.when',lambda t:'MON 10 12:00')
        self.clock.start();self.addCleanup(self.clock.stop)
        self.api=FakeAPI();self.menu=Menu(self.api,'c'*32)
    def event(self):
        self.menu.command('DOWN');self.menu.command('OK')
        self.menu.command('OK');self.menu.command('OK')
    def test_schedule_requires_confirmation(self):
        self.event()
        self.assertEqual(self.menu.page,'confirm')
        self.assertFalse(self.api.calls)
        self.menu.command('OK') # default is Back
        self.assertEqual(self.menu.page,'events')
        self.menu.command('OK');self.menu.command('DOWN');self.menu.command('OK')
        self.assertEqual(self.api.calls,[('dvr/entry/create_by_event',{'event_id':123,'config_uuid':'c'*32},True)])
        self.menu.command('OK');self.menu.command('OK');self.menu.command('DOWN');self.menu.command('OK')
        self.assertEqual(len(self.api.calls),1)
    def test_existing_booking_not_duplicated(self):
        self.api.existing=[{'start':self.api.event['start'],'channel':CHANNEL}]
        self.event();self.menu.command('DOWN');self.menu.command('OK')
        self.assertFalse(self.api.calls)
        self.assertEqual(self.menu.message,'ALREADY SCHEDULED')
    def test_live_uses_pass(self):
        self.menu.command('OK')
        self.assertEqual(self.menu.command('OK'),'/stream/channel/'+CHANNEL+'?profile=pass')
    def test_recording_uses_tvh_uuid(self):
        self.menu.command('DOWN');self.menu.command('DOWN');self.menu.command('OK')
        self.assertEqual(self.menu.command('OK'),'/dvrfile/'+RECORDING)
    def test_bad_identifiers_rejected(self):
        for x in ('../passwd','http://evil/', 'a'*31, 123):
            with self.assertRaises(ValueError): identifier(x)
    def test_active_recordings_first_and_future_excluded(self):
        active={'uuid':'d'*32,'start':2,'disp_title':'Still recording','sched_status':'recording'}
        self.api.existing=[active,{'uuid':'e'*32,'start':3,'sched_status':'scheduled'}]
        self.menu.enter('recordings')
        self.assertEqual(len(self.menu.items),2)
        self.assertTrue(self.menu.items[0][0].startswith('RECORDING NOW'))
        self.assertEqual(self.menu.command('OK'),'/dvrfile/'+'d'*32)
        self.assertTrue(self.menu.playback_active)
        self.assertIn('-timeshift',controller.player_options(self.menu.playback_active))
        self.api.existing=[] # recording finishes while the menu is open
        self.menu.command('OK')
        self.assertFalse(self.menu.playback_active)
        self.assertNotIn('-timeshift',controller.player_options(False))
    def test_active_recording_deduplicated(self):
        self.api.existing=[{'uuid':RECORDING,'start':1,'sched_status':'recording'}]
        self.menu.enter('recordings')
        self.assertEqual(len(self.menu.items),1)
    def test_wire_view_bounded_ascii(self):
        self.menu.title='Title\nINJECT'
        view=self.menu.screen(5)
        self.assertEqual(len(view.splitlines()),11)
        self.assertTrue(view.isascii())
        self.assertNotIn('\n',ascii_text('CafÃ©\nTest'))
    def test_navigation_clamps_and_back_restores(self):
        self.menu.command('UP');self.assertEqual(self.menu.selection,0)
        self.menu.command('RIGHT');self.assertEqual(self.menu.selection,4)
        self.menu.command('LEFT');self.assertEqual(self.menu.selection,0)
        self.menu.command('OK');self.menu.command('BACK')
        self.assertEqual((self.menu.page,self.menu.selection),('home',0))
    def test_empty_guide(self):
        self.api.event['stop']=0
        self.menu.command('DOWN');self.menu.command('OK');self.menu.command('OK')
        self.assertFalse(self.menu.items)
        self.assertIsNone(self.menu.command('OK'))
    def test_pagination(self):
        api=object.__new__(API)
        pages=[]
        def call(path,params):
            pages.append(params['start'])
            return {'entries':[{}]* (200 if params['start']==0 else 1),'total':201}
        api.call=call
        self.assertEqual(len(api.rows('channel/grid')),201)
        self.assertEqual(pages,[0,200])
    def test_api_failure_restores_navigation(self):
        self.api.rows=lambda *a,**k: (_ for _ in ()).throw(OSError('offline'))
        with self.assertRaises(OSError):self.menu.command('OK')
        self.assertEqual((self.menu.page,self.menu.selection,len(self.menu.stack)),('home',0,0))


class DigestRecoveryTests(unittest.TestCase):
    def make_api(self):
        import io
        import urllib.request
        import urllib.response
        from email.message import Message

        responses = []

        class DigestServer(urllib.request.BaseHandler):
            handler_order = 100
            rejecting = False
            challenges = 0

            def http_open(self, request):
                headers = Message()
                if self.rejecting or not request.get_header('Authorization'):
                    self.challenges += 1
                    code = 401
                    headers['WWW-Authenticate'] = 'Digest realm="test", nonce="nonce", qop="auth", algorithm=MD5'
                else:
                    code = 404 if request.selector == '/missing' else (
                        400 if request.selector == '/bad-save' else 200)
                response = urllib.response.addinfourl(io.BytesIO(b'{}'), headers, request.full_url, code)
                response.msg = str(code)
                responses.append(response)
                return response

        api = API({'url': 'http://test', 'username': 'user', 'password': 'password'})
        self.addCleanup(lambda: [response.close() for response in responses])
        self.server = DigestServer()
        api.opener.add_handler(self.server)
        return api

    def test_http_errors_do_not_exhaust_later_digest_authentication(self):
        import urllib.error
        api = self.make_api()
        for index in range(10):
            path, code = ('/missing', 404) if index % 2 else ('/bad-save', 400)
            with self.assertRaises(urllib.error.HTTPError) as raised:
                api.open(path, data=b'node={}' if code == 400 else None)
            self.assertEqual(raised.exception.code, code)
            raised.exception.close()
        with api.open('/good') as response:
            self.assertEqual(response.code, 200)

    def test_auth_failure_is_bounded_and_does_not_poison_next_request(self):
        import urllib.error
        api = self.make_api()
        self.server.rejecting = True
        with self.assertRaises(urllib.error.HTTPError) as raised:
            api.open('/good')
        self.assertEqual(raised.exception.code, 401)
        raised.exception.close()
        self.assertLessEqual(self.server.challenges, 8)
        self.server.rejecting = False
        with api.open('/good') as response:
            self.assertEqual(response.code, 200)

if __name__=='__main__': unittest.main()

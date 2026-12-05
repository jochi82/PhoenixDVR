import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('tvh_lan', str(ROOT/'source/boot/rootfs/usr/local/sbin/tvheadend-lan'))
spec = importlib.util.spec_from_loader(loader.name, loader)
lan = importlib.util.module_from_spec(spec)
loader.exec_module(lan)
spec = importlib.util.spec_from_file_location('setup_lan', ROOT/'source/tvheadend/setup.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class LanTests(unittest.TestCase):
    def test_install_link_is_never_allowed_and_household_prefix_follows_address(self):
        self.assertEqual(lan.prefix('2: eth0 inet 169.254.251.1/30'), '127.0.0.1/32')
        self.assertEqual(lan.prefix('2: eth0 inet 192.168.50.9/23'), '127.0.0.1/32,192.168.50.0/23')
        self.assertEqual(lan.prefix('2: eth0 inet 10.42.1.8/16'), '127.0.0.1/32,10.42.0.0/16')
        self.assertEqual(lan.prefix(''), '127.0.0.1/32')
        self.assertEqual(lan.prefix('2: eth0 inet 1.2.3.4/0'), '127.0.0.1/32')

    def test_offline_replaces_only_managed_prefix_and_keeps_credentials_and_custom_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)
            (config/'accesscontrol').mkdir()
            original = {'username': 'admin', 'enabled': True, 'admin': True,
                        'comment': lan.COMMENT, 'prefix': '127.0.0.1/32'}
            managed = config/'accesscontrol/managed'
            managed.write_text(json.dumps(original))
            custom = config/'accesscontrol/custom'
            custom.write_text(json.dumps(dict(original, comment='custom', prefix='10.0.0.0/8')))
            before = custom.read_bytes()
            for addresses in ('inet 192.168.1.8/24', 'inet 10.20.3.5/16', ''):
                allowed = lan.prefix(addresses)
                lan.offline(config, allowed)
                self.assertEqual(json.loads(managed.read_text()), dict(original, prefix=allowed))
                self.assertEqual(custom.read_bytes(), before)

    def test_renew_updates_live_acl_without_restarting_recordings_or_touching_files(self):
        api = Mock()
        api.grid.return_value = [
            {'uuid': 'managed', 'username': 'admin', 'comment': lan.COMMENT, 'prefix': 'old'},
            {'uuid': 'custom', 'username': 'admin', 'comment': 'custom', 'prefix': 'old'},
            {'uuid': 'anonymous', 'username': '*', 'comment': lan.COMMENT, 'prefix': 'old'}]
        allowed = lan.prefix('inet 192.168.2.5/24')
        lan.live(api, allowed)
        api.call.assert_called_once_with('idnode/save', node={'uuid': 'managed', 'prefix': allowed})
        api.reset_mock()
        api.grid.return_value = [dict(api.grid.return_value[0], prefix=allowed)]
        lan.live(api, allowed)
        api.call.assert_not_called()

    def test_seed_marks_automatic_and_explicit_acl_separately(self):
        for automatic, comment in ((True, lan.COMMENT), (False, 'phoenix installer')):
            api = Mock()
            api.grid.return_value = []
            setup.seed(api, 'admin', 'example', '127.0.0.1/32', auto_lan=automatic)
            entries = [call.kwargs['conf'] for call in api.call.call_args_list if call.args[0] == 'access/entry/create']
            self.assertEqual(entries[0]['comment'], comment)
            self.assertEqual(entries[0]['prefix'], '127.0.0.1/32')


if __name__ == '__main__':
    unittest.main()

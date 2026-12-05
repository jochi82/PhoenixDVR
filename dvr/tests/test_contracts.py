import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_own_names_have_no_old_brand_except_documented_external_identifiers(self):
        exceptions = json.loads((ROOT/'docs/vendor-references.json').read_text())['code_exceptions']
        pattern = re.compile('fet' + 'ch', re.I)
        for path in (p for folder in ('source','tools','build','tests') for p in (ROOT/folder).rglob('*')):
            self.assertFalse(pattern.search(path.name), str(path))
            if not path.is_file() or path.suffix == '.png':
                continue
            text = path.read_text(encoding='utf-8')
            for literal in exceptions.get(path.relative_to(ROOT).as_posix(), {}):
                self.assertIn(literal, text)
                text = text.replace(literal, '')
            self.assertFalse(pattern.search(text), str(path))

    def test_tuning_has_no_compiled_profile_input(self):
        manager = (ROOT/'source/tuner-manager/manager.c').read_text()
        self.assertNotIn('#include "profiles.h"', manager)
        self.assertFalse((ROOT/'source/tuner-manager/service-profiles.json').exists())
        self.assertTrue((ROOT/'source/tuner-manager/psi.h').exists())

    def test_tuner_manager_runs_standalone_without_patching_vendor_programs(self):
        manager = (ROOT/'source/tuner-manager/manager.c').read_text()
        launch = (ROOT/'source/tuner-manager/launch.sh').read_text()
        self.assertIn('int main(int argc,char **argv)', manager)
        self.assertNotIn('int NxClient_Join(', manager)   # no interposition of a host's join
        self.assertNotIn('RTLD_NEXT', manager)
        self.assertNotIn('LD_PRELOAD=', launch)
        self.assertIn('/opt/tuner-manager/tuner-manager', launch)
        self.assertNotIn('screen-client', launch)
        self.assertFalse((ROOT/'source/vendor/patch-screen-client.py').exists())
        for path in ('source/provision/prepare.py', 'source/boot/rootfs/usr/local/sbin/nexus-display-autostart'):
            self.assertNotIn('screen-client', (ROOT/path).read_text(), path)

    def test_boot_archive_initializer_and_policy_contracts_agree(self):
        selector = (ROOT/'source/boot/hdd/selector.sh.in').read_text()
        init = (ROOT/'source/boot/hdd/alpine-init').read_text()
        self.assertIn('"$src/alpine.tar.gz" /alpine.tar.gz', selector)
        self.assertIn('"$src/alpine-init" /alpine-init', selector)
        self.assertIn('tar -xzf /alpine.tar.gz', init)
        self.assertIn('ALPINE_HDD_SYSTEM_V1', selector)
        self.assertIn('NEXUS_RUNTIME_V1', (ROOT/'source/boot/rootfs/usr/local/sbin/nexus-display-start').read_text())


if __name__ == '__main__':
    unittest.main()

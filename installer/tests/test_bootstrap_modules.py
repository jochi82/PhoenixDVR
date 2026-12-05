from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'bootstrap'))
import stage2


class BootstrapModuleTests(unittest.TestCase):
    def test_package_network_script_loads_and_validates_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            target = package/'project/source/boot/rootfs/usr/local/sbin/phoenix-network'
            target.parent.mkdir(parents=True)
            shutil.copyfile(ROOT/'runtime/project/source/boot/rootfs/usr/local/sbin/phoenix-network', target)
            with patch.object(stage2, 'NETWORK_RULES', None):
                rules = stage2.network_rules(package)
                self.assertEqual(rules.__name__, 'phoenix_network')
                config = {'network': {'ethernet': {'mode': 'static', 'address': '192.168.1.20',
                          'prefix': 24, 'gateway': '192.168.1.1'}}}
                stage2.validate_network(config)
                self.assertEqual(config['network']['ethernet']['netmask'], '255.255.255.0')
                self.assertEqual(config['network']['ethernet']['dns'], ['192.168.1.1'])
                self.assertEqual(config['network']['wifi']['mode'], 'dhcp')
                with self.assertRaises(ValueError):
                    stage2.validate_network({'network': {'ethernet': {'mode': 'invalid'}}})

    def test_python_preparation_modules_still_load(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/'prepare.py'
            script.write_text('VALUE = 42\n', encoding='utf-8')
            self.assertEqual(stage2.module('package_prepare', script).VALUE, 42)

    def test_missing_extensionless_script_raises_oserror(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                stage2.module('missing_network', Path(directory)/'phoenix-network')


if __name__ == '__main__':
    unittest.main()

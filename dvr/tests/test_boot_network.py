"""Exercise startup ordering with a deliberately slow DHCP client."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NetworkBootTests(unittest.TestCase):
    def test_unset_clock_does_not_block_backend_start(self):
        bash = shutil.which('bash')
        if not bash:
            self.skipTest('Bash required for boot integration test')
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder/'run').mkdir()
            (folder/'run/alpine-data-status').write_text('DATA_MOUNTED_RW\n')
            code = (ROOT/'source/boot/rootfs/usr/local/sbin/tvheadend-start').read_text()
            code = code.replace('/run/', './run/').replace('/mnt/', './mnt/').replace('/var/log/', './')
            code = code.replace('/usr/local/sbin/recording-disk', 'recording_disk')
            code = code.replace('/usr/local/sbin/tvheadend-supervise', './supervise.sh')
            stubs = 'date() { echo 1970; }; pidof() { return 1; }; recording_disk() { :; }\n'
            (folder/'start.sh').write_text(stubs+code, newline='\n')
            (folder/'supervise.sh').write_text('echo $$ > ./run/tvh-supervisor.pid\nsleep 3\n', newline='\n')
            result = subprocess.run([bash, './start.sh'], cwd=folder, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b'TVHEADEND_SUPERVISOR_STARTED', result.stdout)
            self.assertIn(b'TVHEADEND_CLOCK_UNSET_STARTING_WITHOUT_SYNC', result.stdout)

    def test_late_dhcp_does_not_block_display_ui_or_ssh(self):
        bash = shutil.which('bash')
        if not bash:
            self.skipTest('Bash required for boot integration test')
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            code = (ROOT/'source/boot/rootfs/usr/local/sbin/network-start').read_text()
            code = code.replace('export PATH=', '# export PATH=')
            code = code.replace('/var/log/', './').replace('/run/request-status', './request-status')
            for command in ('mount-data', 'persistent-settings', 'update-motd', 'nexus-display-autostart',
                            'network-time-start', 'phoenix-time', 'pvr-autostart', 'ui-autostart'):
                code = code.replace('/usr/local/sbin/'+command, command.replace('-', '_'))
            code = code.replace('/usr/sbin/dropbear', 'dropbear')
            stubs = '''
mkdir() { :; }; chmod() { :; }; mount() { :; }; hostname() { :; }; ip() { :; }
mount_data() { :; }; persistent_settings() { :; }; update_motd() { :; }
dropbear() { touch ssh-started; }
nexus_display_autostart() { touch display-started; }
ui_autostart() { touch ui-started; }
network_time_start() { :; }; phoenix_time() { :; }; pvr_autostart() { :; }
udhcpc() { sleep 4; touch dhcp-finished; }
'''
            script = folder/'boot.sh'
            script.write_text(stubs+code+'\ntouch boot-returned\nwait\n', newline='\n')
            process = subprocess.Popen([bash, './boot.sh'], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic()+3
                while not (folder/'boot-returned').exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue((folder/'boot-returned').exists(), 'boot blocked on DHCP')
                self.assertFalse((folder/'dhcp-finished').exists())
                for name in ('ssh-started', 'display-started', 'ui-started'):
                    self.assertTrue((folder/name).exists(), name)
            finally:
                out, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, (out, err))


if __name__ == '__main__':
    unittest.main()

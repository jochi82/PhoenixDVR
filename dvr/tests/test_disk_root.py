"""Exercise real on-disk root seeding/merging without mounting or booting a host."""
import hashlib
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT/'source/boot/hdd/alpine-init'


class DiskRootTests(unittest.TestCase):
    def setUp(self):
        self.bash = shutil.which('bash')
        if not self.bash:
            self.skipTest('Bash and coreutils required for boot filesystem tests')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.disk = self.folder/'disk'; self.disk.mkdir()
        self.live = self.disk/'phoenix-user-system/root'
        self.boot = self.folder/'alpine.tar.gz'
        self.policy = self.folder/'disk.conf'; self.policy.write_text('DISK_MODEL=SAMPLE\n')
        self.seed = self.folder/'image'
        for name, value in {
            'etc/alpine-release': '3.24.3\n', 'etc/phoenix/disk.conf': self.policy.read_text(),
            'etc/phoenix/firmware-policy': 'STRICT_VENDOR_HASHES_V1\n',
            'etc/passwd': 'accounts', 'etc/group': 'groups', 'etc/shadow': 'password', 'etc/hostname': 'phoenix',
            'etc/dropbear/host_key': 'host-key', 'root/.ssh/authorized_keys': 'authorized-key',
            'usr/local/bin/boot-stock': 'stock-script', 'usr/local/sbin/network-start': 'network-v1',
            'lib/apk/db/installed': 'base-packages', 'etc/apk/world': 'base-world',
        }.items():
            path = self.seed/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(value)
        self.pack()

    def pack(self):
        with tarfile.open(self.boot, 'w:gz') as archive:
            archive.add(self.seed, arcname='.')

    def run_boot(self, fail_extract=False):
        # Execute the actual early-boot filesystem transaction. Mounts and PID1
        # entry are outside this section and still require hardware validation.
        code = INIT.read_text()
        code = code[code.index('STORE='):code.index('# switch_root requires')]
        def shell_path(path):
            value = path.as_posix()
            return '/'+value[0].lower()+value[2:] if os.name == 'nt' and value[1:2] == ':' else value
        code = code.replace('/alpine.tar.gz', shell_path(self.boot)).replace('/phoenix-disk.conf', shell_path(self.policy))
        prefix = '''BB=bb
bb() {
 if [ "$1" = sync ]; then return 0; fi
 if [ "$1" = tar ] && [ "$2" = -xzf ] && [ "${FAIL_EXTRACT:-}" = 1 ]; then
  echo partial > partial-file; return 1
 fi
 command "$@"
}
fail() { echo "BOOT_FAILED: $*"; exit 1; }
'''
        script = self.folder/'transaction.sh'
        script.write_text(prefix+'DISK='+shlex.quote(shell_path(self.disk))+'\n'+code, newline='\n')
        return subprocess.run([self.bash, './transaction.sh'], cwd=self.folder,
                              env=dict(os.environ, FAIL_EXTRACT='1' if fail_extract else ''),
                              capture_output=True, text=True, timeout=15)

    def assert_boot(self):
        result = self.run_boot()
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_boot_uses_only_verified_stock_busybox_applets(self):
        available = set("cat chmod cmp cp mkdir mount mv rm sha1sum sleep sync tar tr".split())
        used = set(re.findall(r'"\$BB"\s+([a-z0-9_]+)', INIT.read_text()))
        self.assertLessEqual(used, available)

    def test_first_boot_and_reboot_preserve_installed_packages_and_application_data(self):
        self.assert_boot()
        self.assertEqual((self.live/'.phoenix-root-id').read_text().strip(), 'PHOENIX_DISK_ROOT_V1')
        for name in ('etc/apk/world', 'lib/apk/db/installed', 'etc/user-app.conf', 'var/lib/user-app/database'):
            path = self.live/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('user-state')
        # A normal reboot must not extract the archive again.
        result = self.run_boot(fail_extract=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for name in ('etc/apk/world', 'lib/apk/db/installed', 'etc/user-app.conf', 'var/lib/user-app/database'):
            self.assertEqual((self.live/name).read_text(), 'user-state')
        self.assertFalse((self.live.parent/'root.preparing').exists())

    def test_update_refreshes_scripts_and_identity_without_resetting_user_files(self):
        self.assert_boot()
        (self.live/'lib/apk/db/installed').write_text('user-installed-packages')
        (self.live/'etc/user-app.conf').write_text('user-settings')
        (self.live/'usr/local/bin/my-app').write_text('user-binary')
        (self.live/'root/.ssh/revoked-key').write_text('revoked')
        (self.seed/'usr/local/sbin/network-start').write_text('network-v2')
        (self.seed/'etc/shadow').write_text('current-password-snapshot')
        self.pack(); self.assert_boot()
        self.assertEqual((self.live/'usr/local/sbin/network-start').read_text(), 'network-v2')
        self.assertEqual((self.live/'etc/shadow').read_text(), 'current-password-snapshot')
        self.assertFalse((self.live/'root/.ssh/revoked-key').exists())
        self.assertEqual((self.live/'lib/apk/db/installed').read_text(), 'user-installed-packages')
        self.assertEqual((self.live/'etc/user-app.conf').read_text(), 'user-settings')
        self.assertEqual((self.live/'usr/local/bin/my-app').read_text(), 'user-binary')

    def test_interrupted_extraction_never_publishes_a_partial_root(self):
        result = self.run_boot(fail_extract=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.live.exists())
        self.assertTrue((self.live.parent/'root.preparing').is_dir())
        result = self.run_boot()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Incomplete root.preparing', result.stdout)
        self.assertFalse(self.live.exists())

    def test_completed_seed_resumes_interrupted_merge(self):
        self.assert_boot()
        (self.seed/'usr/local/sbin/network-start').write_text('network-v2')
        self.pack()
        seed = self.live.parent/'root.preparing'
        shutil.copytree(self.seed, seed)
        (seed/'.phoenix-seed-sha1').write_text(hashlib.sha1(self.boot.read_bytes()).hexdigest()+'\n')
        # Simulate power loss between removal and replacement of key directories.
        shutil.rmtree(self.live/'root/.ssh')
        self.assert_boot()
        self.assertEqual((self.live/'usr/local/sbin/network-start').read_text(), 'network-v2')
        self.assertEqual((self.live/'root/.ssh/authorized_keys').read_text(), 'authorized-key')

    def test_unmarked_root_is_refused_without_overwriting_it(self):
        self.live.mkdir(parents=True)
        (self.live/'important').write_text('keep')
        result = self.run_boot()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('root-identity', result.stdout)
        self.assertEqual((self.live/'important').read_text(), 'keep')

    def test_interrupted_seed_cleanup_is_completed_on_next_boot(self):
        self.assert_boot()
        seed = self.live.parent/'root.preparing'; seed.mkdir()
        (seed/'.phoenix-seed-sha1').write_text(hashlib.sha1(self.boot.read_bytes()).hexdigest()+'\n')
        result = self.run_boot(fail_extract=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertFalse(seed.exists())

    def test_shutdown_stops_user_processes_before_remounting_root_read_only(self):
        code = (ROOT/'source/boot/rootfs/usr/local/sbin/phoenix-root-shutdown').read_text()
        code = code.replace('[ "$PPID" = 1 ]', '[ 1 = 1 ]')
        code = code.replace('cat /run/phoenix-root-mode', 'printf PHOENIX_DISK_ROOT_V1')
        code = code.replace(' /proc/mounts', ' ./mounts')
        (self.folder/'mounts').write_text('/dev/sda1 /mnt/recording-disk xfs rw 0 0\n')
        stubs = '''kill() { echo "kill $*" >> events; }
sleep() { :; }
sync() { echo sync >> events; }
mount() { echo "mount $*" >> events; }
'''
        (self.folder/'shutdown.sh').write_text(stubs+code, newline='\n')
        result = subprocess.run([self.bash, './shutdown.sh'], cwd=self.folder, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.folder/'events').read_text().splitlines(),
                         ['kill -TERM -1', 'kill -KILL -1', 'sync', 'mount -o remount,ro /mnt/recording-disk'])


if __name__ == '__main__':
    unittest.main()

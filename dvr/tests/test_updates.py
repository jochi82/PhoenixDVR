import base64
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('update_worker', ROOT/'source/provision/update.py')
u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def archive(path, files):
    with tarfile.open(path, 'w:gz') as output:
        for name, data in files.items():
            member = tarfile.TarInfo(name); member.size = len(data)
            output.addfile(member, io.BytesIO(data))


def bundle(path, files=None, signature=None):
    files = files or {'data/native-frontend/version.txt': b'test-release\n', 'data/native-frontend/frontend.py': b'new-code'}
    manifest = {'format': 1, 'version': 'test-release', 'kernel': '4.1.20-1.9', 'alpine': '3.24.3', 'settings_migration': 'none',
                'files': {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'mode': 0o644} for name, data in files.items()}}
    contents = {'manifest.json': json.dumps(manifest).encode(), **{'files/'+name: data for name, data in files.items()}}
    if signature is not None: contents['signature.bin'] = signature
    archive(path, contents)


class UpdateTests(unittest.TestCase):
    def test_unsigned_needs_explicit_out_of_band_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'update.tar.gz'; bundle(path)
            with self.assertRaisesRegex(ValueError, 'explicit user approval'): u.package(path)
            manifest, files = u.package(path, allow_unsigned=True)
            self.assertEqual(manifest['version'], 'test-release')
            self.assertEqual(files['data/native-frontend/frontend.py'], b'new-code')

    def test_invalid_signature_cannot_be_downgraded_to_unsigned(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'update.tar.gz'; bundle(path, signature=bytes(384))
            with self.assertRaisesRegex(ValueError, 'signature rejected'):
                u.package(path, key=ROOT/'source/provision/update-public-key.json', allow_unsigned=True)

    def test_protected_and_traversing_targets_are_never_admitted(self):
        for name in ('rootfs/etc/shadow', 'rootfs/root/.ssh/authorized_keys', 'phoenix-pvr/recordings/show.ts',
                     'data/native-frontend/config.json', 'data/phoenix/timezone', '../etc/shadow',
                     'rootfs/usr/local/sbin/../../shadow', '/data/native-frontend/frontend.py'):
            self.assertFalse(u.allowed(name), name)
        self.assertTrue(u.allowed('rootfs/usr/local/sbin/network-start'))
        for name in ('xmltv.py', 'epg_settings.py'):
            self.assertTrue(u.allowed('data/native-frontend/' + name))

    def test_unsigned_checksums_still_detect_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'update.tar.gz'; bundle(path)
            with tarfile.open(path) as source: files = {m.name: source.extractfile(m).read() for m in source}
            files['files/data/native-frontend/frontend.py'] = b'bad-code'
            archive(path, files)
            with self.assertRaisesRegex(ValueError, 'checksum differs'): u.package(path, allow_unsigned=True)

    def test_archive_links_and_unlisted_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'update.tar.gz'; bundle(path)
            with tarfile.open(path) as source: files = {m.name: source.extractfile(m).read() for m in source}
            files['files/rootfs/etc/shadow'] = b'injected'; archive(path, files)
            with self.assertRaisesRegex(ValueError, 'differs from manifest'): u.package(path, allow_unsigned=True)
            with tarfile.open(path, 'w:gz') as output:
                member = tarfile.TarInfo('manifest.json'); member.type = tarfile.SYMTYPE; member.linkname = '/etc/shadow'; output.addfile(member)
            with self.assertRaisesRegex(ValueError, 'member types'): u.package(path, allow_unsigned=True)

    def test_recordings_and_imminent_schedules_block_activation(self):
        for row in ({'sched_status': 'recording', 'disp_title': 'Current'},
                    {'sched_status': 'scheduled', 'start': 1100, 'disp_title': 'Soon'}):
            with patch.object(u, 'api', return_value={'entries': [row]}), patch.object(u.time, 'time', return_value=1000):
                self.assertFalse(u.recording_status()['can_apply'])
                with self.assertRaisesRegex(ValueError, 'deferred'): u.require_idle()
        with patch.object(u, 'api', side_effect=OSError('backend down')):
            with self.assertRaises(OSError): u.require_idle()

    def fixture(self, directory):
        disk = Path(directory)/'disk'; active = disk/'alpine-system'; store = disk/'phoenix-pvr'; live = Path(directory)/'live'
        for name in ('etc/shadow', 'etc/passwd', 'etc/group', 'etc/hostname', 'etc/phoenix/disk.conf', 'etc/dropbear/host_key', 'root/.ssh/authorized_keys'):
            write(live/name, 'private-'+name)
        root = Path(directory)/'old-root'; write(root/'etc/shadow', 'stale-password')
        (active/'boot').mkdir(parents=True)
        with tarfile.open(active/'boot/alpine.tar.gz', 'w:gz') as output: output.add(root, arcname='.')
        write(active/'storage-id.txt', 'ALPINE_HDD_SYSTEM_V1\n')
        write(active/'data/native-frontend/frontend.py', 'old-code')
        write(active/'data/native-frontend/version.txt', 'old-release')
        write(live/'proc/sys/kernel/random/boot_id', 'activation-boot')
        write(active/'data/native-frontend/config.json', 'existing-login')
        write(active/'data/phoenix/timezone', 'Australia/Sydney')
        write(store/'settings/frontend.json', 'keep-login')
        write(store/'tvheadend/config/dvr/log/example', 'keep-catalogue-and-schedules')
        write(store/'recordings/show.ts', 'recording-media')
        path = disk/'phoenix-updates'/('a'*32); path.mkdir(parents=True)
        bundle(path/'package.tar.gz')
        state = {'phase': 'uploaded', 'session': 'a'*32, 'device': {'model': 'test'}, 'package_sha256': u.sha(path/'package.tar.gz'), 'allow_unsigned': True, 'boot_id': 'old-boot'}
        write(path/'state.json', json.dumps(state))
        return disk, active, store, live, path

    def patches(self, disk, active, store, live):
        stack = contextlib.ExitStack()
        for name, value in [('DISK', disk), ('ACTIVE', active), ('STORE', store), ('LIVE', live)]: stack.enter_context(patch.object(u, name, value))
        stack.enter_context(patch.object(u, 'environment', return_value={'model': 'test'}))
        stack.enter_context(patch.object(u, 'sync_dir'))
        stack.enter_context(patch.object(u.os, 'sync', create=True))
        stack.enter_context(patch.object(u.os, 'chdir'))
        stack.enter_context(patch.object(u, 'exchange'))
        stack.enter_context(patch.object(u, 'recording_status', return_value={'can_apply': True, 'active_recordings': [], 'starting_soon': []}))
        stack.enter_context(patch.object(u.shutil, 'disk_usage', return_value=type('Usage', (), {'free': 20*1024**3})()))
        return stack

    def test_staging_replaces_code_but_retains_every_recording_setting_and_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            before = {p.relative_to(store).as_posix(): p.read_bytes() for p in store.rglob('*') if p.is_file()}
            with self.patches(disk, active, store, live): result = u.stage(path)
            self.assertEqual(result['phase'], 'ready')
            self.assertEqual((active/'data/native-frontend/frontend.py').read_text(), 'old-code')
            self.assertEqual((path/'core/data/native-frontend/frontend.py').read_text(), 'new-code')
            self.assertEqual((path/'core/data/native-frontend/config.json').read_text(), 'existing-login')
            self.assertEqual((path/'core/data/phoenix/timezone').read_text(), 'Australia/Sydney')
            with tarfile.open(path/'core/boot/alpine.tar.gz') as boot:
                for name in ('etc/shadow', 'etc/dropbear/host_key', 'root/.ssh/authorized_keys'):
                    self.assertEqual(boot.extractfile('./'+name).read(), (live/name).read_bytes())
            self.assertEqual(before, {p.relative_to(store).as_posix(): p.read_bytes() for p in store.rglob('*') if p.is_file()})

    def test_recording_starting_after_windows_confirmation_prevents_service_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            with self.patches(disk, active, store, live):
                u.stage(path)
                with patch.object(u, 'require_idle', side_effect=ValueError('deferred')), patch.object(u.subprocess, 'run') as command:
                    with self.assertRaisesRegex(ValueError, 'deferred'): u.apply(path)
                    command.assert_not_called()
            self.assertEqual((active/'data/native-frontend/frontend.py').read_text(), 'old-code')

    def test_modified_staging_or_changed_password_is_refused_before_shutdown(self):
        for tamper in ('code', 'password'):
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as directory:
                disk, active, store, live, path = self.fixture(directory)
                with self.patches(disk, active, store, live):
                    u.stage(path)
                    write(path/'core/data/native-frontend/frontend.py' if tamper == 'code' else live/'etc/shadow', 'changed')
                    with patch.object(u.subprocess, 'run') as command:
                        with self.assertRaises(ValueError): u.apply(path)
                        command.assert_not_called()

    def test_atomic_exchange_activation_retains_previous_core_and_settings_backup(self):
        class Reboot(BaseException): pass
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            with self.patches(disk, active, store, live):
                u.stage(path)
                def swap(left, right):
                    temporary = left.with_name('test-swap'); left.rename(temporary); right.rename(left); temporary.rename(right)
                with patch.object(u, 'exchange', side_effect=swap), patch.object(u.subprocess, 'run') as commands, patch.object(u.os, 'execv', side_effect=Reboot):
                    with self.assertRaises(Reboot): u.apply(path)
                    self.assertEqual(commands.call_args_list[0].args[0], ['/usr/local/sbin/data-stop'])
            self.assertEqual((active/'data/native-frontend/frontend.py').read_text(), 'new-code')
            self.assertEqual((path/'core/data/native-frontend/frontend.py').read_text(), 'old-code')
            self.assertEqual((store/'recordings/show.ts').read_text(), 'recording-media')
            self.assertEqual((path/'settings-backup/tvheadend-config/dvr/log/example').read_text(), 'keep-catalogue-and-schedules')
            self.assertEqual(u.read_state(path)['phase'], 'activated')

    def test_rollback_retains_password_and_keys_changed_since_update(self):
        class Reboot(BaseException): pass
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            with self.patches(disk, active, store, live):
                u.stage(path)
                def swap(left, right):
                    temporary = left.with_name('test-swap'); left.rename(temporary); right.rename(left); temporary.rename(right)
                with patch.object(u, 'exchange', side_effect=swap), patch.object(u.subprocess, 'run'), patch.object(u.os, 'execv', side_effect=Reboot):
                    with self.assertRaises(Reboot): u.apply(path)
                    write(live/'etc/shadow', 'password-changed-after-update')
                    write(live/'root/.ssh/authorized_keys', 'new-authorized-key')
                    with self.assertRaises(Reboot): u.apply(path, rollback=True)
                    self.assertEqual(u.read_state(path)['phase'], 'rollback-awaiting-reboot')
                    self.assertFalse(u.read_state(path)['rollback_confirmed'])
            self.assertEqual((active/'data/native-frontend/frontend.py').read_text(), 'old-code')
            with tarfile.open(active/'boot/alpine.tar.gz') as boot:
                self.assertEqual(boot.extractfile('./etc/shadow').read(), b'password-changed-after-update')
                self.assertEqual(boot.extractfile('./root/.ssh/authorized_keys').read(), b'new-authorized-key')
            self.assertEqual((store/'recordings/show.ts').read_text(), 'recording-media')

    def test_identity_copy_does_not_resurrect_removed_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            target = path/'identity-root'
            write(target/'root/.ssh/revoked-key', 'obsolete')
            with self.patches(disk, active, store, live): u.preserve_identity(target)
            self.assertFalse((target/'root/.ssh/revoked-key').exists())
            self.assertEqual((target/'root/.ssh/authorized_keys').read_bytes(), (live/'root/.ssh/authorized_keys').read_bytes())

    def test_disk_root_update_and_rollback_never_unmount_the_running_os(self):
        class Reboot(BaseException): pass
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            write(live/'run/phoenix-root-mode', 'PHOENIX_DISK_ROOT_V1\n')
            write(disk/'phoenix-user-system/root/lib/apk/db/installed', 'user-packages')
            with self.patches(disk, active, store, live):
                u.stage(path)
                def swap(left, right):
                    temporary = left.with_name('test-swap'); left.rename(temporary); right.rename(left); temporary.rename(right)
                with patch.object(u, 'exchange', side_effect=swap), patch.object(u.subprocess, 'run') as commands, patch.object(u.os, 'execv', side_effect=Reboot) as reboot:
                    with self.assertRaises(Reboot): u.apply(path)
                    reboot.assert_called_with('/sbin/reboot', ['reboot'])
                    with self.assertRaises(Reboot): u.apply(path, rollback=True)
                    self.assertEqual(u.read_state(path)['phase'], 'rollback-awaiting-reboot')
                    self.assertFalse(u.read_state(path)['rollback_confirmed'])
                    self.assertTrue(all(call.args[0] == ['/usr/local/sbin/data-stop'] for call in commands.call_args_list))
            self.assertEqual((disk/'phoenix-user-system/root/lib/apk/db/installed').read_text(), 'user-packages')


    def test_exchange_failure_leaves_original_core_and_recordings_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            with self.patches(disk, active, store, live):
                u.stage(path)
                with patch.object(u, 'exchange', side_effect=OSError('unsupported')), patch.object(u.subprocess, 'run'), patch.object(u.os, 'execv') as reboot:
                    with self.assertRaises(OSError): u.apply(path)
                    reboot.assert_not_called()
            self.assertEqual((active/'data/native-frontend/frontend.py').read_text(), 'old-code')
            self.assertEqual((store/'recordings/show.ts').read_text(), 'recording-media')

    def test_detached_staging_uses_ram_log_and_atomic_readable_status(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            log = Path(directory)/'ram-log'; log.mkdir()
            fake_fcntl = SimpleNamespace(LOCK_EX=1, LOCK_NB=2, flock=Mock())
            with self.patches(disk, active, store, live), patch.dict(sys.modules, {'fcntl': fake_fcntl}), patch.object(u, 'LOG', log), patch.object(u, 'LOCK', log/'lock'), patch.object(sys, 'argv', ['update.py', 'stage', '--session', 'a'*32]), patch.object(u.subprocess, 'Popen') as launch, contextlib.redirect_stdout(io.StringIO()):
                u.main()
                self.assertTrue(launch.call_args.kwargs['start_new_session'])
                self.assertEqual(Path(launch.call_args.kwargs['stdout'].name).parent, log)
                self.assertEqual(u.read_state(path)['phase'], 'stage-queued')
                fake_fcntl.flock.reset_mock()
                with patch.object(sys, 'argv', ['update.py', 'status', '--session', 'a'*32]): u.main()
                fake_fcntl.flock.assert_not_called()

    def test_rollback_requires_new_boot_expected_version_and_healthy_services(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            state = {'session': 'a'*32, 'phase': 'rollback-awaiting-reboot',
                     'rollback': True, 'previous_release': None,
                     'activation_boot_id': 'activation-boot', 'expected_version': 'old-release'}
            write(path/'state.json', json.dumps(state))
            write(live/'data/native-frontend/version.txt', 'old-release')
            write(live/'run/nexus-display-status', 'SERVER_RUNNING')
            write(live/'run/nexus-tuner-manager.pid', '123')
            response = Mock()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.read.return_value = b'{"page":"home","rows":[]}'
            opener = Mock(); opener.open.return_value = response
            with self.patches(disk, active, store, live), patch.object(u, 'api') as api, patch.object(u.urllib.request, 'build_opener', return_value=opener), patch.object(u.os, 'kill'):
                self.assertEqual(u.status(path)['phase'], 'rollback-awaiting-reboot')
                api.assert_not_called()
                write(live/'proc/sys/kernel/random/boot_id', 'new-boot')
                api.side_effect = OSError('backend down')
                self.assertEqual(u.status(path)['phase'], 'rollback-awaiting-reboot')
                api.side_effect = None
                write(live/'data/native-frontend/version.txt', 'wrong-release')
                self.assertEqual(u.status(path)['phase'], 'rollback-awaiting-reboot')
                write(live/'data/native-frontend/version.txt', 'old-release')
                response.read.return_value = b'{"page":"setup","rows":[]}'
                self.assertEqual(u.status(path)['phase'], 'rollback-awaiting-reboot')
                response.read.return_value = b'{"page":"home","rows":[]}'
                result = u.status(path)
                self.assertEqual(result['phase'], 'rolled-back')
                self.assertTrue(result['rollback_confirmed'])
                self.assertEqual(u.read_state(path)['running_version'], 'old-release')

    def test_legacy_rollback_without_activation_identity_is_not_confirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            disk, active, store, live, path = self.fixture(directory)
            write(path/'state.json', json.dumps({'session': 'a'*32, 'phase': 'rolled-back',
                                               'rollback': True, 'previous_release': None}))
            with self.patches(disk, active, store, live):
                result = u.status(path)
                self.assertEqual(result['phase'], 'rollback-awaiting-reboot')
                self.assertIn('manual recovery', result['health'])



class ExternalStorageUpdateTests(unittest.TestCase):
    def test_identity_bound_install_refuses_legacy_update_before_staging(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(u,'LIVE',Path(directory)):
            write(Path(directory)/'etc/phoenix/disk.conf','DISK_TOKEN='+'a'*32+'\n')
            with self.assertRaisesRegex(ValueError,'storage-aware'):u.check_storage_compatibility({})
            with self.assertRaisesRegex(ValueError,'storage-aware'):u.check_storage_compatibility({'storage_policy':'identity-v1','files':{}})
            required=['rootfs/usr/local/lib/phoenix_storage.py','rootfs/etc/phoenix/storage-resolve.sh','rootfs/usr/local/sbin/recording-disk','boot/alpine-init']
            u.check_storage_compatibility({'storage_policy':'identity-v1','files':dict.fromkeys(required,{})})

    def test_legacy_install_can_still_stage_legacy_update(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(u,'LIVE',Path(directory)):
            write(Path(directory)/'etc/phoenix/disk.conf','DISK_MODEL=D\n')
            u.check_storage_compatibility({})

    def test_identity_uses_the_verified_mount_device(self):
        values={'/sys/class/block/sdc/device/model':'USB Drive', '/sys/class/block/sdc/size':'10000000', '/sys/class/block/sdc1/size':'9990000'}
        with patch.object(u,'STORAGE_DEVICE','/dev/sdc1'),patch.object(Path,'read_text',autospec=True,side_effect=lambda p:values[str(p).replace('\\','/')]):
            self.assertEqual(u.identity(),{'model':'USBDrive','sectors':'10000000','partition':'9990000'})

    def test_ram_remount_retains_external_device_selection(self):
        with patch.object(u,'STORAGE_DEVICE','/dev/sdc1'),patch.object(u,'disk_root_running',return_value=False),patch.object(u.subprocess,'run') as command:
            u.mount_after_stop()
            self.assertEqual(command.call_args.args[0][-2],'/dev/sdc1')

    def test_update_allowlist_includes_only_the_new_storage_helpers(self):
        self.assertTrue(u.allowed('rootfs/usr/local/lib/phoenix_storage.py'))
        self.assertTrue(u.allowed('rootfs/etc/phoenix/storage-resolve.sh'))
        self.assertFalse(u.allowed('rootfs/etc/phoenix/disk.conf'))
        self.assertFalse(u.allowed('rootfs/usr/local/lib/unrelated.py'))


if __name__ == '__main__': unittest.main()

import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT/relative)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


prepare = load('prepare_package','source/provision/prepare.py')
download = load('download_input','tools/download-public-inputs.py')


class ProvisionTests(unittest.TestCase):
    def test_password_confirmation_retries_mismatch_and_empty_without_logging_secrets(self):
        with patch.object(prepare.getpass, 'getpass', side_effect=['mistyped', 'different', '', '', 'correct', 'correct']) as prompt, patch('builtins.print') as output:
            self.assertEqual(prepare.confirmed_password('root'), 'correct')
        self.assertEqual(prompt.call_count, 6)
        messages = ' '.join(str(call) for call in output.call_args_list)
        self.assertIn('do not match', messages)
        self.assertIn('must not be empty', messages)
        for secret in ('mistyped', 'different', 'correct'):
            self.assertNotIn(secret, messages)

    def test_each_password_has_its_own_confirmation(self):
        with patch.object(prepare.getpass, 'getpass', side_effect=['same', 'same']) as prompt:
            self.assertEqual(prepare.confirmed_password('Tvheadend'), 'same')
        self.assertEqual([call.args[0] for call in prompt.call_args_list], ['New Tvheadend password: ', 'Confirm Tvheadend password: '])

    def test_package_manifest_detects_tampering_and_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'MANIFEST.json').write_text('{"id":"test"}')
            expected = prepare.sha(root/'MANIFEST.json')
            (root/'SHA256SUMS').write_text(expected+'  MANIFEST.json\n')
            self.assertEqual(prepare.verify_package(root)['id'],'test')
            (root/'MANIFEST.json').write_text('{"id":"changed"}')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):
                prepare.verify_package(root)
            (root/'SHA256SUMS').write_text(expected+'  ../outside\n')
            with self.assertRaisesRegex(ValueError,'manifest path'):
                prepare.verify_package(root)

    def test_only_valid_openssh_public_lines_are_carried_to_the_new_root(self):
        kind = b'ssh-ed25519'
        wire = len(kind).to_bytes(4,'big')+kind+(32).to_bytes(4,'big')+bytes(32)
        key = 'ssh-ed25519 '+base64.b64encode(wire).decode()+' owner'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'keys'
            path.write_text('---- BEGIN SSH2 PUBLIC KEY ----\nnot-a-key\n'+key+'\n'+key+'\n')
            self.assertEqual(prepare.public_keys(path),key+'\n')
            path.write_text('not a public key')
            with self.assertRaises(ValueError): prepare.public_keys(path)

    def test_archive_parent_paths_are_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory)/'payload.tar.gz'
            with tarfile.open(archive,'w:gz') as out:
                item = tarfile.TarInfo('../escape');item.size=1
                out.addfile(item,io.BytesIO(b'x'))
            with self.assertRaisesRegex(ValueError,'Unsafe archive'):
                prepare.unpack(archive,Path(directory)/'root')
            self.assertFalse((Path(directory)/'escape').exists())

    def test_bad_download_does_not_replace_an_existing_input(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'input.tar.gz'; output.write_bytes(b'previous')
            with patch.object(download.urllib.request,'urlopen',return_value=io.BytesIO(b'wrong')):
                with self.assertRaisesRegex(ValueError,'checksum mismatch'):
                    download.download('https://example.invalid/input','0'*64,output)
            self.assertEqual(output.read_bytes(),b'previous')
            self.assertFalse(output.with_suffix('.gz.partial').exists())

    def test_known_input_is_reused_without_a_network_request(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'input';output.write_bytes(b'known')
            with patch.object(download.urllib.request,'urlopen') as request:
                download.download('https://example.invalid/input',hashlib.sha256(b'known').hexdigest(),output)
                request.assert_not_called()


if __name__=='__main__': unittest.main()

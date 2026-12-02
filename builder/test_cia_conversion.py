"""Exercise the real converter's paths and failure preservation without keys or a game."""
import contextlib
import hashlib
import importlib.util
import io
import os
from pathlib import Path
from types import SimpleNamespace
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get('CIA_CONVERTER_SOURCE', HERE / 'cia_to_decrypted_3ds.py'))
spec = importlib.util.spec_from_file_location('converter_under_test', SOURCE)
conv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conv)


class SeedPrompt(unittest.TestCase):
    def test_only_seed_errors_ask_for_database(self):
        from pyctr.crypto.seeddb import MissingSeedError
        from pyctr.type.ncch import NCCHSeedError
        import decrypt
        from pyctr.type.cia import CIAReader

        operations = (
            ('metadata.cia', 'program_icon', decrypt, '_reader', lambda path: decrypt.program_icon(path)),
            ('update.cia', '_full_decrypted', decrypt, '_reader',
             lambda path: decrypt._full_decrypted(path, None, path + '.out')),
            ('extras.cia', 'dlc_contents', sys.modules[CIAReader.__module__], 'CIAReader',
             lambda path: decrypt.dlc_contents(path, '.')),
        )
        for path, name, module, member, action in operations:
            for error in (MissingSeedError('synthetic title'), NCCHSeedError('seed verification'), ValueError('invalid input')):
                with self.subTest(operation=name, error=type(error).__name__), patch.object(module, member, side_effect=error):
                    with self.assertRaises(decrypt.DecryptError) as caught:
                        action(path)
                    self.assertEqual('seeddb.bin' in str(caught.exception), not isinstance(error, ValueError))

    def test_base_cia_and_card_keep_seed_error_from_converter(self):
        from pyctr.crypto.seeddb import MissingSeedError
        import decrypt

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, header, member in (('base.cia', b'\x20\x20\0\0', 'convert_and_decrypt'),
                                         ('base.3ds', bytes(0x100) + b'NCSD', 'decrypt_in_place')):
                source = root / name
                source.write_bytes(header)
                with patch.object(decrypt.converter(), member, side_effect=MissingSeedError('synthetic title')):
                    with self.assertRaisesRegex(decrypt.DecryptError, rf'{name}.*seeddb\.bin'):
                        decrypt.to_plain(str(source), str(root / 'plain'))
                self.assertEqual(source.read_bytes(), header)

    def test_converter_does_not_swallow_missing_seed(self):
        from pyctr.crypto.seeddb import MissingSeedError

        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            path = Path(directory) / 'staged.3ds'
            path.touch()
            with patch.object(conv, 'CCIReader', side_effect=MissingSeedError('synthetic title')) as reader:
                with self.assertRaises(MissingSeedError):
                    conv.decrypt_in_place(path)
            self.assertTrue(reader.call_args.args[0].closed)
            path.unlink()

    def test_retry_loads_seed_database_added_to_default_folder(self):
        import decrypt
        import pyctr.crypto.seeddb as upstream

        with tempfile.TemporaryDirectory() as directory, patch.object(decrypt, 'KEYS_DEFAULT', directory):
            seeddb = Path(directory) / 'seeddb.bin'
            seen = []
            with patch.object(upstream, 'load_seeddb', side_effect=lambda source: seen.append(source.read())):
                decrypt.use_keys('')
                self.assertEqual(seen, [])
                seeddb.write_bytes(bytes(16))
                decrypt.use_keys('')
                self.assertEqual(seen, [bytes(16)])

    def test_padded_seed_database_in_a_chosen_folder_is_used(self):
        # A seeddb.bin padded past its last seed (as some tools write it) was skipped after 2.0.1, and every game needing a seed then
        # failed to open; pyctr reads such a file fine.
        import decrypt
        import pyctr.crypto.seeddb as upstream

        padded = struct.pack('<I', 1) + bytes(12) + bytes(range(32)) + bytes(0x1E0)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=False):
            (Path(directory) / 'seeddb.bin').write_bytes(padded)
            seen = []
            with patch.object(upstream, 'load_seeddb', side_effect=lambda source: seen.append(source.read())):
                decrypt.use_keys(directory)
            self.assertEqual(os.environ.get('SEEDDB_PATH'), str(Path(directory) / 'seeddb.bin'))
            self.assertEqual(seen, [padded])

    def test_dlc_checks_later_present_content_for_encryption(self):
        import dumps

        dlc = dumps.Dump.__new__(dumps.Dump)
        dlc.kind = 'dlc'
        dlc.cia = SimpleNamespace(contents=[(0, 0, 0, 512, 0), (1, 1, 0, 512, None), (2, 2, 0, 512, 512)])
        plain = bytearray(0x200)
        plain[0x100:0x104] = b'NCCH'
        plain[0x18f] = 4

        def content(index):
            self.assertNotEqual(index, 1)
            return SimpleNamespace(pread=lambda *_: plain if index == 0 else bytes(0x200))

        dlc.cia.content = content
        self.assertTrue(dlc.encrypted())
        dlc.cia.contents.pop()
        self.assertFalse(dlc.encrypted())


class Conversion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cia-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'Street Fighter Ⅳ.cia'
        self.source.write_bytes(b'original CIA, never modified')
        self.source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.outdir = self.root / '出力'
        self.outdir.mkdir()
        self.output = self.outdir / 'Game Ⅳ.3ds'
        self.output.write_bytes(b'existing output')
        self.mode = 'ok'
        self.command = None

    def run_makerom(self, command, **kwargs):
        self.command = command
        cwd = Path(kwargs.get('cwd', Path.cwd()))
        source = Path(command[2])
        target = Path(command[4])
        # Reproduce the shipped executable's silent success with an unrepresentable argument.
        if not str(source).isascii() or not str(target).isascii():
            return subprocess.CompletedProcess(command, 0, '', 'cannot open Unicode argument')
        self.assertEqual((cwd / source).read_bytes(), self.source.read_bytes())
        self.assertFalse(source.is_absolute())
        self.assertFalse(target.is_absolute())
        if self.mode == 'exception':
            raise OSError('controlled process launch failure')
        if self.mode != 'missing':
            data = b'G' * (0x100 if self.mode == 'short' else 0x200)
            (cwd / target).write_bytes(data)
        return subprocess.CompletedProcess(command, 7 if self.mode == 'failure' else 0, '', 'diagnostic')

    def convert(self, *, decrypt=True, verify=True, source=None, output=None, copy_failure=False):
        def decrypted(path):
            return Path(path).is_file() and decrypt
        copy = patch.object(conv.shutil, 'copyfile', side_effect=OSError('copy failed')) if copy_failure else contextlib.nullcontext()
        with contextlib.redirect_stdout(io.StringIO()), copy, \
                patch.object(conv.subprocess, 'run', side_effect=self.run_makerom), \
                patch.object(conv, 'decrypt_in_place', side_effect=decrypted), \
                patch.object(conv, 'verify', return_value=verify):
            result = conv.convert_and_decrypt(str(source or self.source),
                str(output or self.output), makerom_path=str(self.root / 'makerom.exe'))
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.source_hash)
        self.assertEqual(list(self.outdir.glob('ciatocci-*')), [])
        return result

    def test_unicode_arguments_and_parent_directory(self):
        self.assertTrue(self.convert())
        self.assertEqual(self.output.read_bytes(), b'G' * 0x200)

    def test_ascii_input(self):
        ascii_source = self.root / 'input.cia'
        ascii_source.write_bytes(self.source.read_bytes())
        self.assertTrue(self.convert(source=ascii_source))

    def test_copy_failure_keeps_existing_output(self):
        self.assertFalse(self.convert(copy_failure=True))
        self.assertEqual(self.output.read_bytes(), b'existing output')

    def test_external_tool_failure_keeps_existing_output(self):
        self.mode = 'failure'
        self.assertFalse(self.convert())
        self.assertEqual(self.output.read_bytes(), b'existing output')

    def test_false_success_and_short_output_keep_existing_output(self):
        for mode in ('missing', 'short'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.assertFalse(self.convert())
                self.assertEqual(self.output.read_bytes(), b'existing output')

    def test_decryption_and_verification_failure_keep_existing_output(self):
        for decrypt, verify in ((False, True), (True, False)):
            with self.subTest(decrypt=decrypt, verify=verify):
                self.assertFalse(self.convert(decrypt=decrypt, verify=verify))
                self.assertEqual(self.output.read_bytes(), b'existing output')

    def test_launch_failure_keeps_existing_output(self):
        self.mode = 'exception'
        self.assertFalse(self.convert())
        self.assertEqual(self.output.read_bytes(), b'existing output')

    def test_same_source_path_is_rejected(self):
        self.assertFalse(self.convert(output=self.source))
        self.assertIsNone(self.command)

    def test_hardlinked_source_is_rejected(self):
        self.output.unlink()
        os.link(self.source, self.output)
        self.assertFalse(self.convert())
        self.assertIsNone(self.command)


if __name__ == '__main__':
    unittest.main()

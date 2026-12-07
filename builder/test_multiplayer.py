import errno
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import multiplayer

class MultiplayerDefaultsTests(unittest.TestCase):
    def test_choose_relay_switch_to_lan_and_disable_without_rebuilding(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertTrue(multiplayer.configure_room(root, 'example.invalid:12345'))
            target = root/'3DS2U'/'multiplayer-room.txt'
            self.assertEqual(multiplayer.current_room(root), 'example.invalid:12345')
            target.write_text(target.read_text().replace('nickname=auto', 'nickname=Player'))
            multiplayer.configure_room(root, 'example.invalid:12345')
            self.assertIn('nickname=Player\n', target.read_text())
            with self.assertRaises(ValueError):
                multiplayer.configure_room(root, 'example.invalid:0')
            self.assertIn('host=example.invalid\n', target.read_text())
            multiplayer.configure_room(root, '192.168.1.2')
            self.assertEqual(multiplayer.current_room(root), '192.168.1.2:64000')
            self.assertFalse(multiplayer.configure_room(root, ''))
            self.assertIn('host=\n', target.read_text())

    def test_shared_build_does_not_embed_one_players_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / 'defaults.json'
            cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
            result = multiplayer.write_config(root/'content', cfg)
            text = result.read_text()
            self.assertEqual(result, root/'content'/'3DS2U'/'multiplayer-room.txt')
            self.assertIn('host=example.invalid\nport=64000\n', text)
            self.assertIn('nickname=auto\nconsole_id=auto\n', text)
            # No title identifier or allowlist: every title gets the same endpoint.
            self.assertEqual(multiplayer.write_config(root/'other', cfg).read_text(), text)


    def test_blank_template_defaults_off_with_public_directory(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);cfg=root/'defaults.json'
            cfg.write_text(json.dumps({'host':'','port':64000}))
            result=multiplayer.write_config(root/'card',cfg)
            self.assertTrue(result.read_text().startswith('enabled=0\nhost=\nport=64000\n'))
            self.assertIn(f'web_api_url={multiplayer.DEFAULT_WEB_API}\nweb_api_username=\nnetwork_token=\n',result.read_text())

    def test_existing_shared_endpoint_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root/'defaults.json'
            cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
            existing = root/'card'/'3DS2U'/'multiplayer-room.txt'
            existing.parent.mkdir(parents=True)
            existing.write_text('host=127.0.0.1\nport=24872\nweb_api_url=https://custom.example\nnetwork_token=private\n')
            self.assertEqual(multiplayer.write_config(root/'card', cfg), existing)
            self.assertEqual(existing.read_text(), 'host=127.0.0.1\nport=24872\nweb_api_url=https://custom.example\nnetwork_token=private\n')

    def test_existing_directory_is_left_for_the_runtime(self):
        for suffix in ('', 'web_api_url=\n'):
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);cfg=root/'defaults.json'
                cfg.write_text(json.dumps({'host':'','port':24872}))
                target=root/'card/3DS2U/multiplayer-room.txt';target.parent.mkdir(parents=True)
                target.write_text('host=custom.example\nnetwork_token=private\n'+suffix)
                multiplayer.write_config(root/'card',cfg)
                self.assertIn('host=custom.example\nnetwork_token=private\n',target.read_text())
                self.assertEqual(target.read_text(), 'host=custom.example\nnetwork_token=private\n' + suffix)
                original=target.read_text();multiplayer.write_config(root/'card',cfg)
                self.assertEqual(original,target.read_text())

    def test_defaults_reject_redirected_settings_directory_or_file(self):
        for directory in (True, False):
            with self.subTest(directory=directory), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                cfg = root/'defaults.json'
                cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
                card = root/'card'
                target = card/'3DS2U'/'multiplayer-room.txt'
                redirected = target.parent if directory else target
                redirected.parent.mkdir(parents=True)
                outside = root/'outside'
                outside.mkdir()
                outside_settings = outside/target.name
                outside_settings.write_bytes(b'host=user.invalid\n')
                if os.name == 'nt':
                    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(redirected), str(outside)],
                                   check=True, capture_output=True)
                else:
                    redirected.symlink_to(outside if directory else outside_settings, target_is_directory=directory)
                with self.assertRaisesRegex(ValueError, 'points to another location'):
                    multiplayer.write_config(card, cfg)
                self.assertEqual(list(outside.iterdir()), [outside_settings])
                self.assertEqual(outside_settings.read_bytes(), b'host=user.invalid\n')

    def test_interrupted_default_publication_can_be_retried(self):
        def interrupt(staged, target):
            self.assertEqual(staged.read_text(), multiplayer.room_text('example.invalid', 64000))
            self.assertFalse(target.exists())
            raise OSError(errno.EIO, 'interrupted publication')

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root/'defaults.json'
            cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
            card = root/'card'
            with patch.object(os, 'rename' if os.name == 'nt' else 'link', side_effect=interrupt):
                with self.assertRaisesRegex(OSError, 'interrupted publication'):
                    multiplayer.write_config(card, cfg)
            self.assertEqual(list((card/'3DS2U').iterdir()), [])
            self.assertEqual(multiplayer.write_config(card, cfg).read_text(),
                             multiplayer.room_text('example.invalid', 64000))

    def test_settings_created_during_default_publication_are_preserved(self):
        publish_name = 'rename' if os.name == 'nt' else 'link'
        publish = getattr(os, publish_name)
        custom = b'host=user.invalid\nnickname=Player\n'

        def publish_after_user(staged, target):
            target.write_bytes(custom)
            publish(staged, target)

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root/'defaults.json'
            cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
            with patch.object(os, publish_name, side_effect=publish_after_user):
                target = multiplayer.write_config(root/'card', cfg)
            self.assertEqual(target.read_bytes(), custom)
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_defaults_work_on_posix_filesystems_without_hardlinks(self):
        no_links = Mock(name='posix_os')
        no_links.name = 'posix'
        no_links.link.side_effect = OSError(errno.EPERM, 'hard links unsupported')
        with tempfile.TemporaryDirectory() as d, patch.object(multiplayer, 'os', no_links):
            root = Path(d)
            cfg = root/'defaults.json'
            cfg.write_text(json.dumps({'host':'example.invalid','port':64000}))
            target = multiplayer.write_config(root/'card', cfg)
            self.assertEqual(target.read_text(), multiplayer.room_text('example.invalid', 64000))
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_bad_endpoint_cannot_inject_room_settings(self):
        for host, port in [('host\nnickname=spoofed',64000), ('host',0), ('host',65536), ('host',True)]:
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);cfg=root/'defaults.json'
                cfg.write_text(json.dumps({'host':host,'port':port}))
                with self.assertRaises(ValueError):
                    multiplayer.write_config(root/'content',cfg)
                self.assertFalse((root/'content').exists())

if __name__ == '__main__': unittest.main()

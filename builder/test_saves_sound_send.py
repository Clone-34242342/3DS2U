from pathlib import Path
"""Self-check for the window's save editor (saveedit.py), a game's own start-up jingle (jingle.py), sending a game to the Wii U over FTP
(wiiu_ftp.py, against a fake server) and the start-up art to choose from (covers.banner_choices, with the network faked). Nothing reaches the
network, and the user's settings and saves are never touched. python builder/test_saves_sound_send.py"""
import ftplib
import json
import os
import shutil
import struct
import sys
import tempfile
import wave
from types import SimpleNamespace
from unittest import mock


def array_of(data):
    import array
    a = array.array('h')
    a.frombytes(data)
    return a

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, HERE)
sys.path.insert(0, str(Path(HERE).parent / "tools"))

import covers  # noqa: E402
import jingle  # noqa: E402
import saveedit  # noqa: E402
import wiiu_ftp  # noqa: E402
import wup_update  # noqa: E402

base = tempfile.mkdtemp()
try:
    # ---- the jingle: a CWAV of PCM16, and one of DSP-ADPCM, inside a CBMD
    def cwav(encoding, rate, channels):
        """a CWAV as banners hold one: header, INFO with one channel reference each, DATA"""
        count = len(channels)
        info_size = 0x20 + count * 8 + count * (0x14 + (0x2E if encoding == 2 else 0))
        info_size = (info_size + 0x1F) & ~0x1F
        data_off = 0x40 + info_size
        samples = len(channels[0][1]) // 8 * 14 if encoding == 2 else len(channels[0])
        info = bytearray(info_size)
        info[0:4] = b'INFO'
        struct.pack_into('<I', info, 4, info_size)
        info[8] = encoding
        struct.pack_into('<III', info, 0xC, rate, 0, samples)
        table = 0x1C
        struct.pack_into('<I', info, table, count)
        chan_at = table + 4 + count * 8
        body, refs = bytearray(), []
        for c in range(count):
            refs.append(chan_at - table)
            struct.pack_into('<Hxxi', info, table + 4 + c * 8, 0x7100, chan_at - table)
            if encoding == 2:
                coefs, frames = channels[c]
                struct.pack_into('<HxxiHxxi', info, chan_at, 0x1F00, len(body), 0x0300, 0x14)
                struct.pack_into('<16h', info, chan_at + 0x14, *coefs)
                body += frames
                chan_at += 0x14 + 0x2E
            else:
                struct.pack_into('<HxxiHxxi', info, chan_at, 0x1F00, len(body), 0, -1)
                body += struct.pack('<%dh' % len(channels[c]), *channels[c])
                chan_at += 0x14
        data = b'DATA' + struct.pack('<I', 8 + len(body)) + bytes(body)
        head = bytearray(0x40)
        head[0:4] = b'CWAV'
        struct.pack_into('<HH', head, 4, 0xFEFF, 0x40)
        struct.pack_into('<HxxII', head, 0x14, 0x7000, 0x40, info_size)
        struct.pack_into('<HxxII', head, 0x20, 0x7001, data_off, len(data))
        return bytes(head + info + data)

    wave_l = [int(8000 * ((i % 40) / 20 - 1)) for i in range(3200)]
    wave_r = [-v for v in wave_l]
    banner = bytearray(0x200)
    banner[0:4] = b'CBMD'
    struct.pack_into('<I', banner, 0x84, 0x200)
    banner = bytes(banner) + cwav(1, 16000, [wave_l, wave_r])
    rate, chans = jingle.decode_cwav(jingle.cwav_of(banner))
    assert rate == 16000 and chans == [wave_l, wave_r]
    pcm = jingle.stereo_48k(rate, chans)
    assert len(pcm) == 3200 * 3 * 4 and struct.unpack_from('<hh', pcm, 0) == (wave_l[0], wave_r[0])
    # DSP-ADPCM: zero coefficients and scale 1 give the nibbles back; a frame of 14 samples
    nibbles = [1, 2, 3, 4, 5, 6, 7, -1, -2, -3, -4, -5, -6, -7]
    frame = bytes([0x00]) + bytes(((nibbles[i] & 15) << 4) | (nibbles[i + 1] & 15) for i in range(0, 14, 2))
    _, (dsp,) = jingle.decode_cwav(cwav(2, 32000, [([0] * 16, frame)]))
    assert dsp[:14] == nibbles, dsp[:14]
    # with a predictor: s = (n * scale * 2048 + 1024 + c1 * h1) >> 11
    frame = bytes([0x11]) + bytes([0x10]) + bytes(6)  # predictor 1, scale 2: 1 * 2, then the history halved
    _, (dsp,) = jingle.decode_cwav(cwav(2, 32000, [([0, 0, 1024, 0] + [0] * 12, frame)]))
    assert dsp[:3] == [2, 1, 1], dsp[:3]  # rounded as the hardware does: (h1 + 1) // 2 with the 1024
    for broken in (b'CBMD' + bytes(0x100), b'nothing'):
        try:
            jingle.cwav_of(broken)
            raise AssertionError('a banner without a sound was taken')
        except jingle.JingleError:
            pass
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'tools'))
    import make_boot_sound
    snd = make_boot_sound.btsnd(pcm)
    wav = jingle.btsnd_to_wav(snd)
    with open(os.path.join(base, 'p.wav'), 'wb') as f:
        f.write(wav)
    with wave.open(os.path.join(base, 'p.wav')) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (2, 48000, 2)
        assert w.readframes(1) == pcm[:4]

    # ---- the save editor: a copy, changes with backups, values, search, restore; the player's folder is never written
    mine = os.path.join(base, 'Checkpoint', 'Some game', '20261114-050000')
    os.makedirs(os.path.join(mine, 'sub'))
    original = bytes(range(256)) * 4
    open(os.path.join(mine, 'main'), 'wb').write(original)
    open(os.path.join(mine, 'sub', 'extra'), 'wb').write(b'Link\x00' + 'Zelda'.encode('utf-16-le'))
    open(os.path.join(mine, 'desktop.ini'), 'wb').write(b'junk')
    folder = os.path.join(base, 'saves', 'game')
    copy = saveedit.working_copy(os.path.dirname(mine), folder)  # Checkpoint's folder for the game: its newest backup taken
    assert sorted(os.path.relpath(os.path.join(d, n), copy) for d, _, ns in os.walk(copy) for n in ns) == ['main', os.path.join('sub', 'extra')]
    data = saveedit.read(copy, 'main')
    off = saveedit.parse_offset('0x10', len(data))
    assert off == 16 and saveedit.parse_offset('16', len(data)) == 16 and saveedit.value_at(data, off, 16) == 0x1110
    saveedit.write(copy, 'main', saveedit.with_value(data, off, 16, '999'))
    assert saveedit.value_at(saveedit.read(copy, 'main'), 16, 16) == 999 and len(saveedit.read(copy, 'main')) == len(original)
    assert saveedit.value_at(saveedit.with_value(data, 0, 8, '-1'), 0, 8) == 255
    for bad in (('0x10', 8, '256'), ('0x10', 16, 'many')):
        try:
            saveedit.with_value(data, int(bad[0], 16), bad[1], bad[2])
            raise AssertionError(f'{bad} was written')
        except saveedit.EditError:
            pass
    try:
        saveedit.parse_offset('0x100000', len(data))
        raise AssertionError('an offset past the end was taken')
    except saveedit.EditError:
        pass
    try:
        saveedit.read(copy, '../../outside')
        raise AssertionError('a file outside the save was read')
    except saveedit.EditError:
        pass
    assert open(os.path.join(mine, 'main'), 'rb').read() == original, "the player's own save was changed"
    extra = saveedit.read(copy, 'sub/extra')
    assert saveedit.find(extra, 'Link') == 0 and saveedit.find(extra, 'Zelda') == 5 and saveedit.find(extra, '5A 00 65') == 5
    assert saveedit.find(extra, 'Ganon') == -1 and saveedit.find(original, 'FF 00', 300) == 255 + 256
    page = saveedit.hex_page(data, 0).splitlines()
    assert len(page) == saveedit.PAGE // 16 and page[1].startswith('00000010  10 11 12') and saveedit.pages(data) == 2
    backups = saveedit.backups(copy)
    assert len(backups) == 1
    saveedit.restore(copy, backups[0])
    assert saveedit.read(copy, 'main') == original and len(saveedit.backups(copy)) == 2, 'restoring lost the state before it'

    # ---- the window's part: Edit makes the copy and the build takes it; Use original goes back
    import gui
    settings = os.path.join(base, 'settings.json')
    gui.settings_file = lambda: settings
    gui.updater.home = lambda: os.path.join(base, 'app')
    gui.pipeline.WORK = os.path.join(base, 'work')
    os.makedirs(os.path.join(base, 'keys'))
    json.dump({'keys': os.path.join(base, 'keys'), 'language': 'en'}, open(settings, 'w'))
    from PySide6.QtWidgets import QApplication
    qt = QApplication(['test'])
    state = gui.App()
    state.game = SimpleNamespace(title_id=0x00040000000AAAA0, path=os.path.join(base, 'g.3ds'), product='CTR-P-AAAE', icon=None, encrypted=lambda: False)
    state.set(gameName='A game')
    state.set_save(os.path.dirname(mine))
    assert not state.saveEditing
    state.editSave()
    assert state.saveEditing and state.save_in == state.save_copy() and state.saveText == 'Some game', state.saveText
    assert state.saveFile == 'main' and [f['name'] for f in state.saveFiles] == ['main', 'sub/extra']
    state.readSaveValue('0x10', 32)
    assert state.saveValue == str(0x13121110)
    state.writeSaveValue('0x10', 8, '7')
    state.readSaveValue('0x10', 8)
    assert state.saveValue == '7' and len(state.saveBackups) == 1
    state.selectSaveFile('sub/extra')
    state.findInSave('Zelda')
    assert state.saveFound == '0x5' and state.saveFile == 'sub/extra'
    state.saveGoPage(5)
    assert state.savePage == 0, 'a page past the end'
    state.restoreSaveBackup(state.saveBackups[0])
    state.selectSaveFile('main')
    state.readSaveValue('0x10', 8)
    assert state.saveValue == '16'
    state.useOriginalSave()
    assert not state.saveEditing and state.save_in == os.path.dirname(mine)

    # ---- sending to the Wii U: a fake ftpiiu that keeps what it's sent
    class FakeFTP:
        tree = {'/fs/vol/external01': None, '/fs/vol/external01/install/Old': None, '/fs/vol/external01/install/Old/x': b'old'}
        blocked_renames = set()
        fail_transfer = False
        fail_manifest_transfer = False
        unlisted = set()

        def __init__(self, timeout=None):
            self.at = '/'

        def connect(self, host, port):
            if host == 'nowhere':
                raise OSError('timed out')

        def login(self):
            pass

        def cwd(self, path):
            if path not in self.tree or self.tree[path] is not None:
                raise ftplib.error_perm('550 no')
            self.at = path

        def mkd(self, path):
            if path in self.tree:
                raise ftplib.error_perm('550 exists')
            self.tree[path] = None

        def retrbinary(self, cmd, callback, blocksize=8192):
            path = cmd[5:]
            if path not in self.tree or self.tree[path] is None:
                raise ftplib.error_perm('550 no')
            callback(self.tree[path])

        def storbinary(self, cmd, f, blocksize=8192, callback=lambda data: None):
            data = f.read()
            self.tree[cmd[5:]] = data
            if self.fail_transfer or (self.fail_manifest_transfer and 'base-manifests' in cmd):
                raise OSError('connection lost during transfer')
            callback(data)

        def nlst(self, path):
            return [name for name, _ in self.mlsd(path)]

        def mlsd(self, path):
            if path not in self.tree:
                raise ftplib.error_perm('550 no')
            for p, v in list(self.tree.items()):
                if os.path.dirname(p) == path and p != path and p not in self.unlisted:
                    yield os.path.basename(p), {'type': 'dir' if v is None else 'file'}

        def delete(self, path):
            del self.tree[path]

        def rmd(self, path):
            if any(p.startswith(path + '/') for p in self.tree):
                raise ftplib.error_perm('550 Directory not empty')
            del self.tree[path]

        def rename(self, a, b):
            if b in self.tree and any(p.startswith(b + '/') for p in self.tree):
                raise ftplib.error_perm('550 Directory not empty')
            if (a, b) in self.blocked_renames or a not in self.tree or b in self.tree:
                raise ftplib.error_perm('550 rename failed')
            for p in sorted(list(self.tree), key=len):
                if p == a or p.startswith(a + '/'):
                    self.tree[b + p[len(a):]] = self.tree.pop(p)

        def quit(self):
            pass

        def close(self):
            pass

    wiiu_ftp.ftplib.FTP = FakeFTP
    wup = os.path.join(base, 'out', 'Old')
    os.makedirs(os.path.join(wup, 'code'))
    open(os.path.join(wup, 'code', 'app.rpx'), 'wb').write(b'rpx' * 100)
    open(os.path.join(wup, 'title.tik'), 'wb').write(b'tik')
    final = '/fs/vol/external01/install/Old'
    part = final + '.part'
    previous = '/fs/vol/external01/install/.Old.previous'
    FakeFTP.fail_transfer = True
    try:
        wiiu_ftp.send(wup, '10.0.0.2')
        raise AssertionError('a failed transfer reported success')
    except wiiu_ftp.SendError:
        assert FakeFTP.tree[final + '/x'] == b'old'
    FakeFTP.fail_transfer = False
    FakeFTP.tree[part + '/stale'] = b'left over'
    FakeFTP.blocked_renames = {(part, final)}
    try:
        wiiu_ftp.send(wup, '10.0.0.2')
        raise AssertionError('a failed publish reported success')
    except wiiu_ftp.SendError:
        assert FakeFTP.tree[final + '/x'] == b'old' and previous not in FakeFTP.tree
        assert part + '/stale' not in FakeFTP.tree
    FakeFTP.blocked_renames.add((previous, final))
    try:
        wiiu_ftp.send(wup, '10.0.0.2')
        raise AssertionError('a failed rollback reported success')
    except wiiu_ftp.SendError:
        assert final not in FakeFTP.tree and FakeFTP.tree[previous + '/x'] == b'old'
    FakeFTP.blocked_renames.clear()
    try:
        wiiu_ftp.send(wup, '10.0.0.2', cancelled=lambda: True)
        raise AssertionError('a cancelled retry went on')
    except wiiu_ftp.SendError:
        assert FakeFTP.tree[final + '/x'] == b'old' and previous not in FakeFTP.tree
    seen = []
    where = wiiu_ftp.send(wup, '10.0.0.2', progress=seen.append)
    assert where == '/fs/vol/external01/install/Old' and seen[-1] == 100
    assert FakeFTP.tree[where + '/code/app.rpx'] == b'rpx' * 100 and FakeFTP.tree[where + '/title.tik'] == b'tik'
    assert where + '/x' not in FakeFTP.tree and part not in FakeFTP.tree and previous not in FakeFTP.tree
    # A server can list a retry folder as empty and still reject removing it.
    FakeFTP.tree.update({previous: None, previous + '/hidden': b'prior',
                         '/fs/vol/external01/install/unrelated': b'keep'})
    FakeFTP.unlisted = {previous + '/hidden'}
    FakeFTP.blocked_renames = {(part, final)}
    try:
        wiiu_ftp.send(wup, '10.0.0.2')
        raise AssertionError('a failed publish reported success')
    except wiiu_ftp.SendError:
        assert FakeFTP.tree[final + '/title.tik'] == b'tik'
        assert FakeFTP.tree['/fs/vol/external01/install/unrelated'] == b'keep'
        assert {v for name, v in FakeFTP.tree.items() if '.stale-' in name and v} == {b'prior'}
        assert previous not in FakeFTP.tree
    FakeFTP.blocked_renames.clear()
    FakeFTP.tree[part + '/hidden'] = b'partial'
    FakeFTP.unlisted.add(part + '/hidden')
    assert wiiu_ftp.send(wup, '10.0.0.2') == final
    assert part not in FakeFTP.tree and previous not in FakeFTP.tree
    assert {v for name, v in FakeFTP.tree.items() if '.stale-' in name and v} == {b'partial', b'prior'}

    shaders = Path(base) / 'out' / 'shaders-test'
    shaders.mkdir()
    (shaders / 'manifest.json').write_bytes(b'{}')
    inbox = '/fs/vol/external01/3DS2U/inbox'
    FakeFTP.fail_transfer = True
    try:
        wiiu_ftp.send(shaders, '10.0.0.2', shader_inbox=True)
        raise AssertionError('a failed shader upload reported success')
    except wiiu_ftp.SendError:
        assert inbox + '/shaders-test' not in FakeFTP.tree
        assert inbox + '/.shaders-test.part/manifest.json' in FakeFTP.tree
    FakeFTP.fail_transfer = False
    assert wiiu_ftp.send(shaders, '10.0.0.2', shader_inbox=True) == inbox + '/shaders-test'
    assert FakeFTP.tree[inbox + '/shaders-test/manifest.json'] == b'{}'

    # A native update carries only its own title's preview assets.
    catalog = Path(wup).parent / '3DS2U/wup-icons'
    catalog.mkdir(parents=True)
    icon = b'SMDH' + bytes(0x36c0 - 4)
    (catalog / '1d055f00.smdh').write_bytes(icon)
    (catalog / '1d055f00.banner.bin').write_bytes(b'CBMD example')
    (catalog / '1d030800.smdh').write_bytes(icon)
    tmd = bytearray(0xb04 + 0x30)
    struct.pack_into('>I', tmd, 0, 0x10004)
    struct.pack_into('>Q', tmd, 0x18c, 0x0005000E1D055F00)
    struct.pack_into('>H', tmd, 0x1de, 1)
    (Path(wup) / 'title.tmd').write_bytes(tmd)
    assert wiiu_ftp.send(wup, '10.0.0.2') == final
    remote = '/fs/vol/external01/3DS2U/wup-icons/'
    assert FakeFTP.tree[remote + '1d055f00.smdh'] == icon
    assert FakeFTP.tree[remote + '1d055f00.banner.bin'] == b'CBMD example'
    assert remote + '1d030800.smdh' not in FakeFTP.tree
    (catalog / '1d055f00.banner.bin').write_bytes(b'CBMD replaced')
    assert wiiu_ftp.send(wup, '10.0.0.2') == final
    assert FakeFTP.tree[remote + '1d055f00.banner.bin'] == b'CBMD replaced'

    # Sending a full base WUP must also publish its exact sidecar for later FTP-only updates.
    base_title = Path(wup) / 'base-title'
    content = base_title / 'content'
    (content / 'code').mkdir(parents=True)
    (content / 'meta').mkdir()
    for name in ('code.bin', 'exheader.bin', 'romfs.bin', 'shaders.gsh', 'shaders.idx'):
        (content / name).write_bytes(name.encode())
    (content / 'code' / 'app.xml').write_text('<app><title_version>0000</title_version></app>', encoding='utf-8')
    (base_title / 'code').mkdir(exist_ok=True)
    (base_title / 'code' / 'app.xml').write_text('<app><title_version>0000</title_version></app>', encoding='utf-8')
    manifest = Path(wup).with_name(Path(wup).name + '.base.json')
    record = wup_update.remember_base(manifest, base_title, 0x000500001D030800,
                                      inputs={'program_id': '0004000000030800'}, contract='test')
    wiiu_ftp.send(wup, '10.0.0.2')
    remote_manifest = '/fs/vol/external01/3DS2U/base-manifests/' + wup_update.sd_manifest_name(record)
    assert json.loads(FakeFTP.tree[remote_manifest])['identity'] == record['identity']
    recovered = wiiu_ftp.fetch_base_manifests('10.0.0.2', Path(base) / 'ftp-manifests')
    assert len(recovered) == 1
    assert wup_update.read_manifest(recovered[0], 0x000500001D030800)['identity'] == record['identity']
    FakeFTP.fail_manifest_transfer = True
    try:
        wiiu_ftp.send(wup, '10.0.0.2')
        raise AssertionError('a failed base-manifest upload was reported as a complete send')
    except wiiu_ftp.SendError as error:
        assert 'already on the Wii U' in str(error) and 'local build is still available' in str(error)
        assert FakeFTP.tree['/fs/vol/external01/install/Old/title.tmd'] == tmd
        assert not any('/base-manifests/.' in name and name.endswith('.part') for name in FakeFTP.tree)
    FakeFTP.fail_manifest_transfer = False

    assert wiiu_ftp.check('10.0.0.2').startswith('The Wii U answers')
    assert wiiu_ftp.discover('10.0.0.2') == '10.0.0.2', 'manual address validation should avoid a network scan'

    class FakeUdp:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def connect(self, address): pass
        def getsockname(self): return ('10.0.0.1', 12345)

    class FakeSocket:
        def __enter__(self): return self
        def __exit__(self, *args): return False

    def fake_connect(address, timeout=None):
        if address == ('10.0.0.42', 21): return FakeSocket()
        raise OSError('closed')

    with mock.patch.object(wiiu_ftp.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.1', 0))]), \
         mock.patch.object(wiiu_ftp.socket, 'socket', side_effect=lambda *args, **kwargs: FakeUdp()), \
         mock.patch.object(wiiu_ftp.socket, 'create_connection', side_effect=fake_connect):
        assert wiiu_ftp.discover() == '10.0.0.42', 'automatic FTP discovery should find a Wii U in the local subnet'
    try:
        wiiu_ftp.send(wup, 'nowhere')
        raise AssertionError('a Wii U that is not there took the game')
    except wiiu_ftp.SendError as e:
        assert 'nowhere' in str(e)
    state.setWiiuAddress('not an address!')
    assert state.wiiuAddress == '' and 'address' in state.wiiuState
    state.setWiiuAddress(' 10.0.0.2 ')
    assert state.wiiuAddress == '10.0.0.2' and json.load(open(settings))['wiiu_address'] == '10.0.0.2'
    state.setTarget('wiiu')
    assert state.target == 'wiiu' and '10.0.0.2' in state.destText
    state.setTarget('moon')
    assert state.target == 'wiiu'

    # ---- start-up art to choose from: the site's banners, GameTDB's cover and the title screen, each kept once
    pictures = os.path.join(base, 'covers')
    png = b'\x89PNG' + bytes(20)
    asked = []
    real = (covers.asked, covers.fetch, covers.cover, covers.title_screen)
    covers.asked = lambda path, key, b: asked.append(path) or ([{'id': 1, 'name': 'A game'}] if 'autocomplete' in path else
                                                               [{'id': 7, 'url': 'u7', 'width': 920, 'height': 430}, {'id': 8, 'url': 'u8', 'width': 460, 'height': 215}])
    covers.fetch = lambda url, key=None: png
    tdb = os.path.join(pictures, 'AAAE.jpg')
    os.makedirs(pictures)
    open(tdb, 'wb').write(b'\xff\xd8\xff')
    covers.cover = lambda product, folder: tdb
    covers.title_screen = lambda product, names, folder: None
    try:
        found = covers.banner_choices('A game', 'key', pictures, '00040000000aaaa0', 'CTR-P-AAAE')
        assert [os.path.basename(p) for p in found] == ['sgdb_00040000000aaaa0_choice_7.png', 'sgdb_00040000000aaaa0_choice_8.png', 'AAAE.jpg'], found
        assert covers.banner_choices('A game', '', pictures, '00040000000aaaa0', 'CTR-P-AAAE') == [tdb], 'SteamGridDB asked without a key'
        state.pickCover(found[0])
        assert state.art == found[0]
    finally:
        covers.asked, covers.fetch, covers.cover, covers.title_screen = real
    state.game = None
    # ---- a GamePad bezel of the game's art: 854x480, made from the cover (its case band cut off), or the icon where there's no picture
    from PySide6.QtGui import QImage, QColor
    scan = os.path.join(pictures, 'AAAE.jpg')
    pic = QImage(400, 360, QImage.Format_RGB32)
    pic.fill(QColor(200, 30, 30))
    for y in range(360):
        for x in range(354, 400):
            pic.setPixel(x, y, QColor(255, 255, 255).rgb())  # the white band a case scan has on its right
    pic.save(scan, 'JPG')
    made = os.path.join(base, 'bezel.png')
    assert gui.art_bezel(scan, made, case_scan=True)
    bez = QImage(made)
    assert (bez.width(), bez.height()) == (854, 480)
    right = bez.pixelColor(800, 240)
    assert right.red() > right.green() + 60, 'the case band came into the bezel'
    assert gui.art_bezel(None, made, icon=[[(0, 0, 255)] * 48] * 48) and QImage(made).pixelColor(427, 240).blue() > 100
    assert not gui.art_bezel(None, made)
    state.game = SimpleNamespace(title_id=0x00040000000AAAA0, path=os.path.join(base, 'g.3ds'), product='CTR-P-AAAE', icon=None, encrypted=lambda: False)
    state.art = None
    real_covers = gui.covers_folder
    gui.covers_folder = lambda: pictures
    try:
        state.artBezel()
        assert state.bezel and os.path.basename(state.bezel) == 'bezel_00040000000aaaa0.png' and state.bezelText == gui.ART_BEZEL
        state.removeBezel()
        state.setAutoBezel(True)
        assert state.bezelText == gui.ART_BEZEL and not state.hasBezel and json.load(open(settings))['auto_bezel'] is True
        state.setAutoBezel(False)
        assert state.bezelText == gui.NO_BEZEL
    finally:
        gui.covers_folder = real_covers
    state.game = None

    # ---- the window's own sounds: made once into a folder and read back from it; the mixer adds the loop and the clicks
    import sounds
    snd = os.path.join(base, 'sounds')
    sounds.BUNDLED = os.path.join(base, 'no app sounds')  # as a run from the source: nothing ready-made
    quick = sounds.load(os.path.join(base, 'quick'))
    assert quick['ambient'] is None and quick['select'] is not None, "the slow loop was made in the window's own process"
    made = sounds.load(snd, make_ambient=True)
    assert set(made) == {'move', 'select', 'back', 'page', 'done', 'error', 'ambient'} and len(made['ambient']) == int(sounds.LOOP * sounds.RATE)
    assert sorted(os.listdir(snd)) == sorted(f'{n}.v{sounds.VERSION}.wav' for n in made)
    assert sounds.load(snd)['select'] == made['select'], 'the kept sound reads back otherwise'
    sounds.BUNDLED = snd  # the app's own, ready-made: read as they are, nothing made
    assert sounds.load(os.path.join(base, 'elsewhere'))['ambient'] == made['ambient'] and not os.path.exists(os.path.join(base, 'elsewhere'))
    loop = made['ambient']
    assert abs(loop[0] - loop[-1]) < 3000, 'the loop jumps at its seam'
    player = sounds.Player(snd)
    player.sounds = made
    assert player.mix_chunk() == bytes(player.CHUNK * 2), 'silence when nothing plays'
    player.music_on, player.music_volume = True, 0.5
    player.play('select')
    chunk = array_of(player.mix_chunk())
    assert any(chunk) and len(player.playing) == 1
    player.fx_on = False
    player.play('done')
    assert len(player.playing) == 1, 'a click with the clicks off'
    print('saves, sound and sending ok')
finally:
    shutil.rmtree(base, ignore_errors=True)

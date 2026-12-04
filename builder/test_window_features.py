"""Self-check for what the 2.0 window added in gui.py: every text ui/Main.qml shows has its Dutch translation (lang/nl.json) and the
translations name no text the window lacks; the language follows the setting; a finished build lands in the history and marks a game built by an
older Builder; the compatibility list from GitHub is checked, kept per app version and read back; a shared problem report names the user's
folder by its variable. No network, and the user's settings are never touched. python builder/test_window_features.py"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, HERE)

from PySide6.QtWidgets import QApplication  # noqa: E402
import gui  # noqa: E402

base = tempfile.mkdtemp()
try:
    settings = os.path.join(base, 'settings.json')
    gui.settings_file = lambda: settings
    gui.updater.home = lambda: os.path.join(base, 'app')
    gui.pipeline.WORK = os.path.join(base, 'work')
    os.makedirs(os.path.join(base, 'keys'))
    json.dump({'keys': os.path.join(base, 'keys'), 'language': 'en'}, open(settings, 'w'))
    qt = QApplication(['test'])

    # every tr("...") in the window has a Dutch text, and the Dutch file has nothing the window doesn't show (a stage or a status counts)
    qml = open(os.path.join(HERE, 'ui', 'Main.qml'), encoding='utf-8').read()
    shown = set(re.findall(r'tr\("([^"]*)"\)', qml))
    shown |= {n for n, _ in gui.pipeline.STAGES} | {'Queued', 'Building', 'Done', 'Failed', 'Cancelled', 'Plays', 'Limited', 'Untested', 'Complete'}
    nl = json.load(open(os.path.join(HERE, 'lang', 'nl.json'), encoding='utf-8'))
    missing = sorted(t for t in shown if t not in nl and not t.startswith('.'))
    assert not missing, f'lang/nl.json lacks {missing}'
    holes = re.compile(r'\{(\w+)\}')
    bad = sorted(k for k, v in nl.items() if set(holes.findall(k)) != set(holes.findall(v)))
    assert not bad, f'translations whose {{holes}} differ from their English: {bad}'
    # the C# window's texts (cswindow/*.cs, tr("...")) have theirs too
    cs = ''.join(open(os.path.join(HERE, 'cswindow', n), encoding='utf-8').read() for n in os.listdir(os.path.join(HERE, 'cswindow')) if n.endswith('.cs'))
    cs_missing = sorted(t.replace('\\"', '"') for t in re.findall(r'tr\("((?:[^"\\]|\\.)*)"\)', cs) if t.replace('\\"', '"') not in nl)
    assert not cs_missing, f'lang/nl.json lacks the C# window\'s {cs_missing}'
    for key, value in gui.HELP.values():  # the Info buttons' texts have theirs
        assert key in nl and value in nl, key
    faq, faq_nl = gui.faq_for('en'), gui.faq_for('nl')
    assert len(faq) == len(faq_nl) and faq != faq_nl, 'faq.nl.json has a different number of questions than faq.json'
    assert 'nl' in gui.ui_languages() and gui.ui_strings('en') == {} and gui.ui_strings('xx') == {}
    # every other language: the same texts as Dutch, the same {holes}, a name of its own, and its help with as many questions
    for code in gui.ui_languages():
        if code in ('en', 'nl'):
            continue
        other = json.load(open(os.path.join(HERE, 'lang', code + '.json'), encoding='utf-8'))
        assert set(other) == set(nl), f'lang/{code}.json: {sorted(set(nl) ^ set(other))[:5]}'
        bad = sorted(k for k, v in other.items() if set(holes.findall(k)) != set(holes.findall(v)) or not v.strip())
        assert not bad, f'lang/{code}.json: {bad}'
        assert gui.LANGUAGE_NAMES.get(code), f'{code} has no name to show'
        assert len(gui.faq_for(code)) == len(faq) and gui.faq_for(code) != faq, f'faq.{code}.json'

    state = gui.App()
    assert state.uiLanguage == 'en' and state.strings == {}
    assert state.translate('Where should it go?') == 'Where should it go?', 'English changed'
    state.setLanguage('nl')
    assert state.strings['Your games'] == 'Je games' and json.load(open(settings))['language'] == 'nl'
    assert state.faq == faq_nl
    # gui.py's messages: as they are, and with names in them; the parts filled in are translated too where the file has them
    assert state.translate('Where should it go?') == 'Waar moet hij heen?'
    assert state.translate('Found an update for Mario Kart 7') == 'Gevonden: een update voor Mario Kart 7'
    assert state.translate('v1.1  ·  x.cia\n\nUse it? It adds the latest version of the game, with its fixes.') == \
        'v1.1  ·  x.cia\n\nGebruiken? Het voegt de nieuwste versie van de game, met de fixes toe.'
    assert state.translate('Something new nobody translated') == 'Something new nobody translated'
    state.tell('That isn\'t a game', 'It looks like a system title.')
    assert state.dialog['title'] == 'Dat is geen game' and state.dialog['yes'] == 'OK'
    state.answer(True)
    state.setLanguage('klingon')
    assert state.uiLanguage == 'nl', 'a language without a file was taken'
    state.setLanguage('system')
    assert state.uiLanguage == 'system' and state.strings == gui.ui_strings(gui.system_language())

    # a finished build: in the history, and the library tile knows it was built, by this Builder
    game = os.path.join(base, 'A game.3ds')
    state.st['library'] = [dict(path=game, name='A game', id='0004000000033500', product='CTR-P-AQEE', icon='')]
    job = gui.BuildJob('A game', ('x',), os.path.join(base, 'out'), False, {}, '', game_path=game, title='0004000000033500', started=1.0)
    state.record(job, True, os.path.join(base, 'out', 'A game'))
    assert state.history[0]['ok'] and state.history[0]['name'] == 'A game'
    tile = state.library[0]
    assert tile['built'] and tile['lastOk'] and not tile['stale'] and tile['status'] == 'Plays', tile
    state.st['history'][0]['version'] = '0.9'
    state.refresh_library()
    assert state.library[0]['stale'], 'a game built by an older Builder is not marked'
    # how it played: a filled-in issue on GitHub, the user's folder named by its variable; nothing for an answer it doesn't know
    opened = []
    from PySide6.QtGui import QDesktopServices
    real_open = QDesktopServices.openUrl
    QDesktopServices.openUrl = lambda url: opened.append(url.toString())
    try:
        state.reportPlay(0, 'great', 'about 30 fps; log in ' + os.path.join(os.path.expanduser('~'), 'x.txt'), 'wiiu')
        state.reportPlay(0, 'meh', '', 'wiiu')
        state.reportPlay(0, 'great', '', 'switch')
    finally:
        QDesktopServices.openUrl = real_open
    from urllib.parse import unquote_plus
    assert len(opened) == 1 and 'Playtest' in unquote_plus(opened[0]) and 'Plays great' in unquote_plus(opened[0]), opened
    assert '**On:** Wii U' in unquote_plus(opened[0]) and 'on Wii U' in unquote_plus(opened[0]), opened
    assert '%USERPROFILE%' in unquote_plus(opened[0]) and os.path.expanduser('~') not in unquote_plus(opened[0])
    state.st['history'][0]['version'] = gui.VERSION  # built by this Builder: nothing outdated
    state.refresh_library()
    assert state.queueOutdated() == 0 and len(state.library) == 1, 'a library with nothing outdated queued something'
    state.st['history'][0]['version'] = '0.9'
    state.refresh_library()
    state.record(job, False, 'it stopped')
    assert not state.history[0]['ok'] and state.history[0]['detail'] == 'it stopped' and state.library[0]['built']
    state.clearHistory()
    assert state.history == [] and not state.library[0]['built']

    # the compatibility list from GitHub: read, kept with this app's version, read back; a wrong one is refused and nothing kept
    compat = json.load(open(os.path.join(HERE, 'compat.json'), encoding='utf-8'))
    compat['0004000000033600']['status'] = 'Plays'

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    got, when = gui.fetch_compat(lambda req, timeout: Reply(json.dumps(compat).encode()))
    assert got == compat and when
    assert gui.cached_compat() == (compat, when)
    state.compat_fetched((got, when))
    eur = next(r for r in state.compatList if r['program_id'] == '0004000000033600')
    assert eur['wiiu_status'] == 'Plays' and state.compatFetched == when and state.compatState == 'done'
    kept = json.load(open(gui.compat_cache(), encoding='utf-8'))
    kept['app'] = 'an older app'
    json.dump(kept, open(gui.compat_cache(), 'w', encoding='utf-8'))
    assert gui.cached_compat() == (None, ''), "an older app's list was used"
    os.remove(gui.compat_cache())
    try:
        gui.fetch_compat(lambda req, timeout: Reply(b'[1, 2]'))
        raise AssertionError('a list that is no list was taken')
    except ValueError:
        pass
    assert not os.path.exists(gui.compat_cache())
    state.compat_fetched(OSError('offline'))
    assert state.compatState == 'failed' and eur['wiiu_status'] == 'Plays'

    # what goes to GitHub names the user's folder by %USERPROFILE%
    home = os.path.expanduser('~')
    assert gui.private(os.path.join(home, 'games', 'x.3ds')) == os.path.join('%USERPROFILE%', 'games', 'x.3ds')

    # remembered extras: a mod chosen for a game is kept for it, and forgetting drops it
    state.game = SimpleNamespace(title_id=0x0004000000033500, path=game, unique=1, encrypted=lambda: False)
    state.set_extra('mod', os.path.join(base, 'mod.zip'), 'some files')
    assert state.st['extras']['0004000000033500']['mods'] == [dict(path=os.path.join(base, 'mod.zip'), on=True)]
    state.resetGameOptions()
    assert '0004000000033500' not in state.st['extras'] and not state.hasMod and state.mods == []

    # several mods for a game: each on or off, in the order they go on, and kept for the game that way
    def make_mod(name, files):
        for rel in files:
            path = os.path.join(base, name, 'luma', 'titles', '0004000000033500', *rel.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'wb').write(b'x')
        return os.path.join(base, name)
    music, models = make_mod('Music mod', ['romfs/sound/a.bcstm']), make_mod('Models mod', ['romfs/model/b.bin', 'code.ips'])
    assert state.add_mod(music) and state.add_mod(models) and state.add_mod(music)  # the same one twice stays once
    assert [m['name'] for m in state.mods] == ['Music mod', 'Models mod'] and state.hasMod and '2 of 2 on' in state.modText
    assert state.mods[1]['what'] == '1 files, code.ips', state.mods
    state.moveMod(1, -1)
    state.toggleMod(1)
    state.moveMod(0, -1)  # already first: nothing
    assert [(m['name'], m['on']) for m in state.mods] == [('Models mod', True), ('Music mod', False)] and '1 of 2 on' in state.modText
    assert state.st['extras']['0004000000033500']['mods'] == [dict(path=models, on=True), dict(path=music, on=False)]
    state.toggleMod(0)
    assert not state.hasMod and 'all off' in state.modText
    # a game opened again gets them back as they were; one kept by an older Builder (a single path) too
    state.mod_list = []
    assert state.restore_extras(state.game, {'mods': [dict(path=models, on=True), dict(path=music, on=False), dict(path=os.path.join(base, 'gone'))]})
    assert [(m['name'], m['on']) for m in state.mods] == [('Models mod', True), ('Music mod', False)]
    state.mod_list = []
    assert state.restore_extras(state.game, {'mod': music}) and [m['name'] for m in state.mods] == ['Music mod']
    state.removeMod(5)  # nothing there
    state.removeMod(0)
    assert state.mods == [] and not state.hasMod and '0004000000033500' not in state.st.get('extras', {})
    state.game = None
    # how the window is drawn: a mode whose last start drew nothing gives way to the next, once; the first frame keeps it
    st = {'graphics': 'auto', 'graphics_pending': 'auto'}
    assert gui.starting_mode(st)['graphics'] == 'opengl' and st['graphics_pending'] == 'opengl'
    assert gui.starting_mode(st)['graphics'] == 'software'
    assert gui.starting_mode(st)['graphics'] == 'software', 'past the last mode'
    st = {'graphics': 'opengl'}
    assert gui.starting_mode(st)['graphics'] == 'opengl' and st['graphics_pending'] == 'opengl', 'a mode that drew was moved on'
    kept_backend = os.environ.pop('QT_QUICK_BACKEND', None)
    try:
        assert gui.drawn_mode({'graphics': 'auto'}) == 'auto'
        os.environ['QT_QUICK_BACKEND'] = 'software'  # as the safe-mode exe starts
        assert gui.drawn_mode({'graphics': 'auto'}) == 'software', 'the safe-mode exe would draw effects it cannot'
    finally:
        os.environ.pop('QT_QUICK_BACKEND', None)
        if kept_backend is not None:
            os.environ['QT_QUICK_BACKEND'] = kept_backend
    name, vendor = gui.main_graphics_card()
    assert not gui.WIN or (name and len(vendor) == 4), (name, vendor)
    # a start that never draws its first frame (issue #124: an old settings.json from 1.0.x): the settings set aside once, the safe ones
    # kept, the app started again with the backup named, and never a second time
    kept_settings = open(settings, encoding='utf-8').read()
    json.dump({'keys': os.path.join(base, 'keys'), 'otp': 'x/otp.bin', 'folder': 'D:/out', 'library': [{'path': 'a'}], 'art': {}, 'layout': 'simple'},
              open(settings, 'w'))
    started, ended = [], []
    real = (gui.FROZEN, gui.subprocess.Popen, gui.os._exit)
    try:
        gui.FROZEN = True
        gui.subprocess.Popen = lambda argv, env=None, **k: started.append(env)
        gui.os._exit = lambda code: ended.append(code)
        os.environ.pop(gui.RESET_ENV, None)
        gui.recover_from_hang()
        now = json.load(open(settings, encoding='utf-8'))
        assert now == {'keys': os.path.join(base, 'keys'), 'otp': 'x/otp.bin', 'folder': 'D:/out'}, now
        backup = started[0][gui.RESET_ENV]
        assert ended == [0] and os.path.isfile(backup) and json.load(open(backup, encoding='utf-8'))['layout'] == 'simple'
        os.environ[gui.RESET_ENV] = backup  # the start after: once is enough
        gui.recover_from_hang()
        assert len(started) == 1 and ended == [0], 'the settings were set aside twice'
    finally:
        gui.FROZEN, gui.subprocess.Popen, gui.os._exit = real
        os.environ.pop(gui.RESET_ENV, None)
        open(settings, 'w', encoding='utf-8').write(kept_settings)
    gui.watch_start(60)
    gui.watch_end()
    assert gui.watchdog is None
    import nativestack  # the watchdog's native stack: this thread's, read from another, names Python's DLL among its frames
    import threading
    if nativestack.usable():
        here, got = nativestack.open_current_thread(), []
        reader = threading.Thread(target=lambda: got.extend(nativestack.describe(here)))
        reader.start()
        reader.join()
        assert any('python3' in f.lower() for f in got), got
    kept = dict(os.environ)
    try:
        for k in gui.GRAPHICS_ENV:
            os.environ.pop(k, None)
        os.environ['QSG_RHI_BACKEND'] = 'd3d12'  # set by hand: left as it is
        assert gui.graphics({'graphics': 'software'}) == 'software'
        assert os.environ['QT_QUICK_BACKEND'] == 'software' and os.environ['QSG_RENDER_LOOP'] == 'basic' and os.environ['QSG_RHI_BACKEND'] == 'd3d12'
        assert 'QSG_RHI_BACKEND' not in gui.set_by_us and 'QT_QUICK_BACKEND' not in gui.restart_env()
    finally:
        os.environ.clear()
        os.environ.update(kept)
        gui.set_by_us.clear()
    state.setGraphics('software')
    assert json.load(open(settings))['graphics'] == 'software' and state.graphicsPending == 'software'
    state.setGraphics('nonsense')
    assert json.load(open(settings))['graphics'] == 'software'
    state.setLite(True)
    assert state.liteGraphics and json.load(open(settings))['lite'] is True
    gui.log('a line for the test, from C:' + os.sep + 'nowhere')
    assert 'a line for the test' in open(gui.log_path(), encoding='utf-8').read()
    # Qt 6.12 under Wine: its colour-profile calls answer "no profile". On Windows nothing is touched; under Wine (faked here, in this process
    # alone) each of the four functions Qt's plugin imports starts with xor eax,eax; ret
    assert gui.quiet_wine_color_profiles() == [] or gui.under_wine(), 'Windows had its colour-profile functions changed'
    if gui.WIN and not gui.under_wine():
        import ctypes
        real = gui.under_wine
        gui.under_wine = lambda: True
        try:
            done = gui.quiet_wine_color_profiles()
        finally:
            gui.under_wine = real
        assert sorted(done) == sorted(gui.WINE_COLOR_FUNCTIONS), done
        mscms = ctypes.WinDLL('mscms')
        f = mscms.WcsCreateIccProfile
        f.restype, f.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint32]
        assert f(None, 0) in (None, 0), 'a patched function answered something'
        k = ctypes.WinDLL('kernel32')
        k.GetProcAddress.restype = ctypes.c_void_p
        k.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        address = k.GetProcAddress(mscms._handle, b'OpenColorProfileW')
        assert ctypes.string_at(address, 3) == bytes((0x31, 0xC0, 0xC3))
    print('window features ok')
finally:
    shutil.rmtree(base, ignore_errors=True)

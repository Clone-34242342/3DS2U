"""Self-check for service.py, the Builder's engine under the C# window: started as `app.py --service`, it sends every property of App's at
once, then each change; it runs a call and returns its value, says when there's no such call, asks the window for a file and takes its answer,
and ends when told to. The C# window (cswindow/) compiles with Windows' own C# compiler. The user's settings are never touched: the engine runs
with a settings folder of its own. python builder/test_service.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
base = tempfile.mkdtemp()
try:
    os.makedirs(os.path.join(base, 'keys'))
    appdata = os.path.join(base, 'appdata')
    config_root = appdata if os.name == 'nt' else os.path.join(base, 'home', '.config')
    settings = os.path.join(config_root, '3DS2U', 'settings.json')
    os.makedirs(os.path.dirname(settings))
    json.dump({'keys': os.path.join(base, 'keys'), 'language': 'nl'}, open(settings, 'w'))
    env = dict(os.environ, APPDATA=appdata, HOME=os.path.join(base, 'home'), PYTHONIOENCODING='utf-8', QT_QPA_PLATFORM='offscreen')
    p = subprocess.Popen([sys.executable, os.path.join(HERE, 'app.py'), '--service'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding='utf-8', env=env)

    def send(**m):
        p.stdin.write(json.dumps(m) + '\n')
        p.stdin.flush()

    def read():
        line = p.stdout.readline()
        assert line, 'the engine ended'
        return json.loads(line)

    first = read()
    assert first['t'] == 'props', first
    props = first['v']
    assert len(props) > 100 and props['uiLanguage'] == 'nl' and props['strings'].get('Your games') == 'Je games', sorted(props)[:20]
    assert props['library'] == [] and props['appIcon'].startswith('data:image/png;base64,')
    send(t='call', id=1, name='translate', args=['Where should it go?'])
    send(t='call', id=2, name='nosuch', args=[])
    send(t='call', id=3, name='setLanguage', args=['en'])
    send(t='call', id=4, name='chooseOtp', args=[])
    got, sets, asked = {}, {}, []
    while len(got) < 4:
        m = read()
        if m['t'] == 'ret':
            got[m['id']] = m
        elif m['t'] == 'set':
            sets.update(m['v'])
        elif m['t'] == 'ask':
            asked.append(m)
            send(t='answer', id=m['id'], v=os.path.join(base, 'otp.bin'))
    assert got[1]['v'] == 'Waar moet hij heen?', got[1]
    assert 'error' in got[2], got[2]
    assert sets.get('uiLanguage') == 'en' and sets.get('strings') == {}, 'a change was not sent'
    assert asked and asked[0]['kind'] == 'open' and 'otp.bin' in asked[0]['filter'], asked
    send(t='quit')
    assert p.wait(30) == 0
    saved_settings = json.load(open(settings, encoding='utf-8'))
    assert saved_settings['language'] == 'en', 'the call did not reach App'

    # the C# window compiles with the compiler every Windows has
    if os.name == 'nt':
        sys.path.insert(0, HERE)
        import make_app  # noqa: E402
        exe = make_app.compile_window(os.path.join(base, '3DS2U (C#).exe'), None)
        assert os.path.getsize(exe) > 50000, exe
    print('service ok')
finally:
    shutil.rmtree(base, ignore_errors=True)

"""Self-check for make_app.ENGINE_DIRS: every third_party folder the Wii U port's sources include goes into the app's engine. The DS Virtual
Console menu's port/wiiu/lua_all.cpp includes third_party/lua, which the app left out: every build from it then stopped compiling the
runtime ("lapi.c: No such file or directory"). python builder/test_engine_dirs.py"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import make_app  # noqa: E402

included = set()
for top in ('port', os.path.join('tools', 'win')):
    for d, _, files in os.walk(os.path.join(ROOT, top)):
        for name in files:
            if name.endswith(('.c', '.cpp', '.h', '.hpp', '.inc')):
                with open(os.path.join(d, name), encoding='utf-8', errors='replace') as f:
                    for path in re.findall(r'#\s*include\s+"((?:\.\./)+third_party/[^"]+)"', f.read()):
                        included.add(path.lstrip('./'))
assert included, 'no third_party includes found: the scan looks in the wrong place'
missing = sorted(p for p in included if not any(p.startswith(d + '/') for d in make_app.ENGINE_DIRS) and p not in make_app.ENGINE_FILES)
assert not missing, f'the app\'s engine leaves out what the port includes: {missing}'
print(f'engine dirs ok ({len(included)} includes)')

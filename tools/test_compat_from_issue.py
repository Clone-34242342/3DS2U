"""Self-check for tools/compat_from_issue.py: the Builder's own playtest report (builder/gui.py playtest_body) read back into compat.json,
one game's line changed and the rest of the hand-laid-out file left as it was. The repository's compat.json is read, never written.
python tools/test_compat_from_issue.py"""
import difflib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, os.path.join(ROOT, 'builder'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import compat_from_issue as c  # noqa: E402
import gui  # noqa: E402

text = open(os.path.join(ROOT, 'builder', 'compat.json'), 'rb').read().decode('utf-8')
data = json.loads(text)


def report(name, tid, result, on, notes=''):
    return gui.playtest_body(dict(name=name, title=tid.lower(), version='2.0.2', when='2026-12-03 12:00'), result, notes, on)


def changed(before, after):
    return [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm='', n=0) if l[:1] in '+-' and l[:3] not in ('+++', '---')]


# a game the list doesn't know, played on a Wii U: a new line in _wiiu, in order, with its name
new = '0004000000ABCD00'
assert new not in data['_wiiu']
out, summary = c.apply(text, 140, report('Some Game', new, 'issues', 'wiiu', 'About 30 fps. The map **flickers** <b>sometimes</b>.'))
got = json.loads(out)['_wiiu'][new]
assert got == {'name': 'Some Game', 'status': 'Plays', 'note': 'Playtest report #140: played with issues. About 30 fps. The map flickers sometimes.'}, got
assert 'Untested → Plays' in summary and 'on Wii U' in summary, summary
diff = changed(text, out)  # the new line, and at most the line before it gaining a comma
assert sum(new in l for l in diff) == 1 and len(diff) <= 3, diff
assert all(new in l or l[1:].rstrip(',') == l[1:].rstrip(',').rstrip(',') for l in diff), diff
keys = list(json.loads(out)['_wiiu'])
assert keys == sorted(keys), 'the _wiiu lines are out of order'
# everything else as it was
rest = json.loads(out)
rest['_wiiu'].pop(new)
assert rest == data, 'more than the report changed'

# a game the list knows on Cemu (its name in the profile): "doesn't work" marks it Limited, its note keeps what it said
known = next(k for k, v in data['_cemu'].items() if 'status' not in v and k in data)
out, summary = c.apply(text, 141, report('Known Game', known, 'broken', 'cemu', 'Black screen after the logo.'))
got = json.loads(out)['_cemu'][known]
assert got['status'] == 'Limited' and got['note'].startswith(data['_cemu'][known]['note']) and '#141' in got['note'] and 'name' not in got, got
assert 'Plays → Limited' in summary, summary
# and played well again later: back to Plays, which Cemu's entries leave unsaid
out2, _ = c.apply(out, 142, report('Known Game', known, 'great', 'cemu'))
assert 'status' not in json.loads(out2)['_cemu'][known] and '#142: played well.' in json.loads(out2)['_cemu'][known]['note']

# the same report twice: nothing changes
assert c.apply(out, 141, report('Known Game', known, 'broken', 'cemu', 'Black screen after the logo.')) == (out, None)

# Complete is the team's call: a report adds its note, never the status
complete = json.loads(out)
complete['_wiiu'] = {new: {'name': 'Some Game', 'status': 'Complete', 'note': 'Finished.'}}
ctext = '{\n  "_wiiu": {\n    "' + new + '": ' + json.dumps(complete['_wiiu'][new]) + '\n  },\n  "_cemu": {\n  }\n}\n'
out, summary = c.apply(ctext, 143, report('Some Game', new, 'broken', 'wiiu'))
assert json.loads(out)['_wiiu'][new]['status'] == 'Complete' and 'stays Complete' in summary, summary

# a long note is cut, and reports that can't be read say why
out, _ = c.apply(text, 144, report('Some Game', new, 'great', 'wiiu', 'x' * 1000))
assert len(json.loads(out)['_wiiu'][new]['note']) == c.NOTE_MAX
for body, why in ((report('Some Game', new, 'great', 'wiiu').replace('**On:** Wii U', '**On:** Wii U / Cemu'), 'On'),
                  (report('Some Game', new, 'great', 'wiiu').replace('Plays great', 'Fine I guess'), 'How it played'),
                  ('**Game:** Some Game\n**How it played:** Plays great\n**On:** Wii U\n', 'Game')):
    try:
        c.apply(text, 145, body)
    except c.Unreadable as e:
        assert why in str(e), (why, e)
    else:
        raise AssertionError(f'a report without a good {why} was taken')

# a report edited on GitHub with Windows line ends still reads
out, _ = c.apply(text, 146, report('Some Game', new, 'great', 'wiiu', 'fine').replace('\n', '\r\n'))
assert json.loads(out)['_wiiu'][new]['status'] == 'Plays'
print('compat from issue ok')

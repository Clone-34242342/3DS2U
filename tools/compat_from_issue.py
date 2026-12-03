"""A playtest report from the Builder ("How did it play?", builder/gui.py playtest_body), approved by the team, into builder/compat.json.

The GitHub Action .github/workflows/compat-from-playtest.yml runs this when a report gets the label compat-approved, and opens a pull
request with the change; nothing reaches the list without the team's review there. Only the report's game line in _wiiu or _cemu changes,
the rest of the hand-laid-out file stays as it is.

  python tools/compat_from_issue.py --number 123 --body-file body.md [--compat builder/compat.json]
Exit 0: changed (the summary on stdout, for the pull request); 3: nothing to change; 2: the report can't be read (why, on stdout)."""
import argparse
import json
import re
import sys

RESULTS = {'plays great': 'great', 'plays, with issues': 'issues', "doesn't work": 'broken'}
ON = {'wii u': '_wiiu', 'cemu': '_cemu'}
# what each answer means for the list; Complete is the team's own call (a finished Wii U verification) and is never set or taken away here
STATUS = {'_wiiu': {'great': 'Plays', 'issues': 'Plays', 'broken': 'Limited'},
          '_cemu': {'great': 'Plays', 'issues': 'Plays', 'broken': 'Limited'}}
NOTE_MAX = 300


class Unreadable(Exception):
    pass


def field(body, name):
    m = re.search(r'^\*\*' + re.escape(name) + r':\*\*[ \t]*(.*)$', body, re.M)
    return m.group(1).strip() if m else ''


def read(body):
    """(3DS title id, game name, 'great'/'issues'/'broken', '_wiiu'/'_cemu', notes) from a report's text"""
    body = body.replace('\r\n', '\n')
    game = re.match(r'(.*?)\s*\(`([0-9A-Fa-f]{16})`\)\s*$', field(body, 'Game'))
    if not game:
        raise Unreadable('The report has no **Game:** line with a 16-digit title id in `backticks`.')
    result = RESULTS.get(field(body, 'How it played').lower())
    if not result:
        raise Unreadable('**How it played:** should be one of: ' + ', '.join(sorted(RESULTS)) + '.')
    on = ON.get(field(body, 'On').lower())
    if not on:
        raise Unreadable('**On:** should be Wii U or Cemu.')
    notes = body.split('**Notes:**', 1)[1] if '**Notes:**' in body else ''
    notes = ' '.join(notes.split())  # one line, as the list keeps its notes
    notes = re.sub(r'[*`<>]', '', re.sub(r'<[^>]*>', '', notes)).strip()  # no markup or markdown in the list
    if notes.lower() == '(none)':
        notes = ''
    return game.group(2).upper(), game.group(1).strip(), result, on, notes


def note_for(number, notes, result):
    said = {'great': 'played well', 'issues': 'played with issues', 'broken': "didn't work"}[result]
    text = f'Playtest report #{number}: {said}.' + (f' {notes}' if notes else '')
    return text if len(text) <= NOTE_MAX else text[:NOTE_MAX - 1].rstrip() + '…'


def section(lines, name):
    """the first and last line index of a section's entries ("  "<name>": {" .. "  },")"""
    start = next((i for i, l in enumerate(lines) if l.rstrip() == f'  "{name}": {{'), None)
    if start is None:
        raise Unreadable(f'compat.json has no "{name}" section.')
    end = next(i for i in range(start + 1, len(lines)) if lines[i].strip() in ('},', '}'))
    return start, end


def apply(text, number, body):
    """compat.json's text with the report in it, and a summary; (text, None) when nothing changes"""
    tid, name, result, on, notes = read(body)
    data = json.loads(text)
    old = data.get(on, {}).get(tid)
    entry = dict(old or {})
    status = STATUS[on][result]
    previous = entry.get('status', 'Plays' if on == '_cemu' and old else 'Untested')
    if previous != 'Complete':
        if on == '_cemu' and status == 'Plays':
            entry.pop('status', None)  # Cemu's entries are Plays unless they say otherwise
        else:
            entry['status'] = status
    if name and not entry.get('name') and tid not in data:
        entry['name'] = name  # a game the list already knows by its profile keeps its name there
    added = note_for(number, notes, result)
    if f'#{number}:' in entry.get('note', ''):
        return text, None  # this report is in already
    entry['note'] = (entry['note'].rstrip() + ' ' + added) if entry.get('note') else added
    ordered = {k: entry[k] for k in ('name', 'status', 'note') if k in entry}
    ordered.update({k: v for k, v in entry.items() if k not in ordered})

    nl = '\r\n' if '\r\n' in text else '\n'
    lines = text.split(nl)
    start, end = section(lines, on)
    entries = {}
    for line in lines[start + 1:end]:
        m = re.match(r'\s*"([0-9A-Fa-f]{16})":', line)
        if not m:
            raise Unreadable(f'compat.json\'s "{on}" section has a line this script can\'t place: {line.strip()[:60]}')
        entries[m.group(1).upper()] = line.strip().rstrip(',')
    entries[tid] = f'"{tid}": ' + json.dumps(ordered, ensure_ascii=False)
    keys = sorted(entries)
    body_lines = ['    ' + entries[k] + (',' if i < len(keys) - 1 else '') for i, k in enumerate(keys)]
    out = nl.join(lines[:start + 1] + body_lines + lines[end:])
    json.loads(out)  # still a valid list
    where = 'Wii U' if on == '_wiiu' else 'Cemu'
    now = ordered.get('status', 'Plays')
    summary = (f'{ordered.get("name") or name or tid} (`{tid}`) on {where}: '
               + (f'{previous} → {now}' if previous != now else f'stays {now}') + f'\n\nNote: {ordered["note"]}')
    return out, summary


def main():
    a = argparse.ArgumentParser()
    a.add_argument('--number', type=int, required=True)
    a.add_argument('--body-file', required=True)
    a.add_argument('--compat', default='builder/compat.json')
    args = a.parse_args()
    body = open(args.body_file, encoding='utf-8').read()
    with open(args.compat, 'rb') as f:
        text = f.read().decode('utf-8')
    try:
        out, summary = apply(text, args.number, body)
    except Unreadable as e:
        print(e)
        return 2
    if summary is None:
        print(f'Report #{args.number} is in the list already.')
        return 3
    with open(args.compat, 'wb') as f:
        f.write(out.encode('utf-8'))
    print(summary)
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Shared SD-card room configuration, emitted for every output format."""
import errno
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

DEFAULT_WEB_API = "http://88.198.47.46:5000"


def room_text(host, port):
    if (not isinstance(host, str) or len(host) > 253 or any(c not in
            'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-' for c in host)):
        raise ValueError('Invalid multiplayer room hostname')
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError('Invalid multiplayer room port')
    return (f'enabled={int(bool(host))}\nhost={host}\nport={port}\nnickname=auto\nconsole_id=auto\npassword=\n'
            f'web_api_url={DEFAULT_WEB_API}\nweb_api_username=\nnetwork_token=\nchat_side=right\n')


def room_path(sd_root, *, allow_missing_root=False):
    root = Path(sd_root).resolve(strict=not allow_missing_root)
    directory = root / '3DS2U'
    target = directory / 'multiplayer-room.txt'
    for path in (directory, target):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'The multiplayer settings path points to another location: {path}')
    return target


def _read_room(path):
    try:
        with path.open(encoding='utf-8') as file:
            content = file.read(4097)
    except FileNotFoundError:
        return {}
    if len(content) > 4096:
        raise ValueError('The multiplayer settings file is too large.')
    return dict(line.split('=', 1) for line in content.splitlines() if '=' in line)


def current_room(sd_root):
    settings = _read_room(room_path(sd_root))
    host = settings.get('host', '')
    return f'{host}:{settings.get("port", "64000")}' if host else ''


def configure_room(sd_root, address):
    host, separator, port = address.strip().partition(':')
    if separator and (not host or not port.isascii() or not port.isdigit() or len(port) > 5):
        raise ValueError('Enter a room hostname, optionally followed by :port.')
    port = int(port) if separator else 64000
    defaults = dict(line.split('=', 1) for line in room_text(host, port).splitlines())
    target = room_path(sd_root)
    settings = _read_room(target)
    updated = defaults | settings | {key: defaults[key] for key in ('enabled', 'host', 'port')}
    if updated == settings:
        return bool(host)
    text = ''.join(f'{key}={value}\n' for key, value in updated.items())
    with _staged_room(target, text) as temp:
        os.replace(temp, target)
    return bool(host)


@contextmanager
def _staged_room(target, text):
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, mode='w', encoding='utf-8', newline='\n', delete=False) as f:
            temp = Path(f.name)
            f.write(text)
        yield temp
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _publish_defaults(temp, target, text):
    if os.name == 'nt':
        os.rename(temp, target)
        return
    try:
        os.link(temp, target)
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
            raise
        # shortcut: FAT/exFAT on POSIX can leave a partial file if interrupted, until there is a portable no-replace rename.
        with target.open('x', encoding='utf-8', newline='\n') as output:
            output.write(text)


def write_config(sd_root, defaults):
    settings = json.loads(Path(defaults).read_text(encoding='utf-8'))
    text = room_text(settings['host'], settings['port'])
    target = room_path(sd_root, allow_missing_root=True)
    if target.exists():
        return target
    with _staged_room(target, text) as temp:
        try:
            _publish_defaults(temp, target, text)
        except FileExistsError:
            pass  # The user's shared endpoint takes precedence over builder defaults.
    return target

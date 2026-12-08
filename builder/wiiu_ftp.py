"""A built game sent straight to the Wii U's SD card over the network, to the console's FTP server: ftpiiu, the Aroma plugin (enable it in
the plugin menu, L + D-Pad Down + Minus). It serves the SD card at /fs/vol/external01; older homebrew servers at /sd. The game goes into the
card's install folder, where WUP Installer GX2 finds it, and a copy there already is replaced only once the new one is all there."""
import ftplib
import os
import posixpath
from pathlib import Path
from uuid import uuid4

ROOTS = ('/fs/vol/external01', '/sd')  # where an FTP server on the Wii U puts its SD card
TIMEOUT = 20
FTP_ERRORS = (OSError, ftplib.Error, EOFError)


class SendError(Exception):
    """what to tell the player"""


def connect(host, port=21):
    """a logged-in connection to the console, and the folder its SD card is at"""
    try:
        ftp = ftplib.FTP(timeout=TIMEOUT)
        ftp.connect(host, port)
        ftp.login()  # ftpiiu takes anyone
    except (OSError, ftplib.Error, EOFError) as e:
        raise SendError(f'The Wii U at {host} didn\'t answer ({e}). Is it on, on the same network, with ftpiiu running?') from None
    for root in ROOTS:
        try:
            ftp.cwd(root)
            return ftp, root
        except ftplib.Error:
            continue
    ftp.close()
    raise SendError('The Wii U answered, but its SD card isn\'t there. Is a card in it?')


def check(host):
    """whether the console answers, as a sentence for the window"""
    ftp, root = connect(host)
    ftp.close()
    return f'The Wii U answers. Games go to {root}/install.'


def directory_exists(ftp, path):
    try:
        ftp.cwd(path)
    except ftplib.error_perm as e:
        if str(e).startswith('550'):
            return False
        raise
    return True


def clear_staging(ftp, path):
    """Clear a retry slot or move it aside if the server refuses to remove it."""
    try:
        remove_tree(ftp, path)
    except ftplib.error_perm:
        if not directory_exists(ftp, path):
            raise
        parent, name = posixpath.split(path)
        ftp.cwd(parent)
        ftp.rename(path, posixpath.join(parent, f'.{name.lstrip(".")}.stale-{uuid4().hex[:12]}'))


def publish_home_catalog(ftp, root, folder):
    """Send the packaged title's HOME assets before exposing its installer."""
    catalog = Path(folder).parent / '3DS2U' / 'wup-icons'
    if not catalog.is_dir():
        return
    from wup_safety import wup_title_id
    try:
        title = wup_title_id(folder)
    except ValueError as error:
        raise SendError(str(error)) from None
    if title >> 32 not in (0x00050000, 0x0005000e) or (title >> 24) & 0xff not in (0x1d, 0x1e):
        return
    stem = f'{title & 0xffffffff:08x}'
    icon = catalog / (stem + '.smdh')
    if not icon.is_file():
        return
    with icon.open('rb') as stream:
        if icon.stat().st_size != 0x36c0 or stream.read(4) != b'SMDH':
            raise SendError('The 3DS HOME icon is invalid.')

    parent = root
    for segment in ('3DS2U', 'wup-icons'):
        parent = posixpath.join(parent, segment)
        if not directory_exists(ftp, parent):
            ftp.mkd(parent)
    existing = {posixpath.basename(name) for name in ftp.nlst(parent)}
    for extension in ('.banner.bin', '.logo.bin', '.smdh'):
        source = catalog / (stem + extension)
        if not source.is_file():
            continue
        target = posixpath.join(parent, source.name)
        scratch = posixpath.join(parent, '.' + source.name + '-' + uuid4().hex[:12])
        previous = scratch + '.previous'
        with source.open('rb') as stream:
            ftp.storbinary('STOR ' + scratch, stream)
        replacing = source.name in existing
        if replacing:
            ftp.rename(target, previous)
        try:
            ftp.rename(scratch, target)
        except FTP_ERRORS:
            if replacing:
                ftp.rename(previous, target)
            raise
        if replacing:
            ftp.delete(previous)


def send(folder, host, progress=None, cancelled=None, *, shader_inbox=False):
    """Publish a WUP or its separately staged shader package on the console SD card."""
    files = []
    for top, _, names in os.walk(folder):
        for n in sorted(names):
            path = os.path.join(top, n)
            files.append((path, os.path.relpath(path, folder).replace(os.sep, '/'), os.path.getsize(path)))
    if not files:
        raise SendError('There is nothing to send.')
    total, done = sum(size for _, _, size in files) or 1, 0
    ftp, root = connect(host)
    name = os.path.basename(os.path.normpath(folder))
    parents = ('3DS2U', 'inbox') if shader_inbox else ('install',)
    install = posixpath.join(root, *parents)
    staging_name = '.' + name + '.part' if shader_inbox else name + '.part'
    final, part = posixpath.join(install, name), posixpath.join(install, staging_name)
    previous = posixpath.join(install, '.' + name + '.previous')
    try:
        parent = root
        for segment in parents:
            parent = posixpath.join(parent, segment)
            if not directory_exists(ftp, parent):
                ftp.mkd(parent)
        if directory_exists(ftp, previous):
            if directory_exists(ftp, final):
                clear_staging(ftp, previous)
            else:
                ftp.cwd(install)
                ftp.rename(previous, final)
        if directory_exists(ftp, part):
            clear_staging(ftp, part)
        ftp.mkd(part)
        made = {part}
        for path, rel, _ in files:
            target = posixpath.join(part, rel)
            parent = posixpath.dirname(target)
            if parent not in made:
                for depth in range(len(part.split('/')), len(parent.split('/')) + 1):
                    d = '/'.join(parent.split('/')[:depth])
                    if d not in made:
                        ftp.mkd(d)
                        made.add(d)

            def sent(block):
                nonlocal done
                done += len(block)
                if cancelled and cancelled():
                    raise SendError('Stopped.')
                if progress:
                    progress(done * 100 // total)
            with open(path, 'rb') as f:
                ftp.storbinary('STOR ' + target, f, blocksize=256 * 1024, callback=sent)
        if cancelled and cancelled():
            raise SendError('Stopped.')
        if not shader_inbox:
            publish_home_catalog(ftp, root, folder)
        replacing = directory_exists(ftp, final)
        ftp.cwd(install)
        if replacing:
            ftp.rename(final, previous)
        try:
            ftp.rename(part, final)
        except FTP_ERRORS:
            if replacing:
                try:
                    if not directory_exists(ftp, final):
                        ftp.rename(previous, final)
                except FTP_ERRORS:
                    pass  # A later send can restore the old copy from previous.
            raise
        if replacing:
            try:
                remove_tree(ftp, previous)
            except FTP_ERRORS:
                pass  # The next send can clean up after a successful publish.
        return final
    except FTP_ERRORS as e:
        raise SendError(f'Sending stopped: {e}. Try again to recover any previous copy and resend.') from None
    finally:
        try:
            ftp.quit()
        except FTP_ERRORS:
            ftp.close()


def remove_tree(ftp, path):
    """a folder on the console and all in it, if it's there"""
    try:
        entries = list(ftp.mlsd(path))
    except ftplib.Error:
        names = ftp.nlst(path)
        entries = []
        for n in names:
            base = posixpath.basename(n)
            if base in ('.', '..'):
                continue
            try:
                ftp.cwd(posixpath.join(path, base))
                entries.append((base, {'type': 'dir'}))
            except ftplib.Error:
                entries.append((base, {'type': 'file'}))
    for name, facts in entries:
        if name in ('.', '..') or facts.get('type') in ('cdir', 'pdir'):
            continue
        if name != posixpath.basename(name) or not name:
            raise ftplib.error_perm('The Wii U returned an invalid staging folder listing.')
        child = posixpath.join(path, name)
        if facts.get('type') == 'dir':
            remove_tree(ftp, child)
        else:
            ftp.delete(child)
    ftp.cwd(posixpath.dirname(path))
    ftp.rmd(path)

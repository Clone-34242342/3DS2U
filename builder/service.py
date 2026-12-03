"""The Builder without a Qt window, for a window of another kind (the C# one): gui.App as it is, run under a Qt application that shows nothing,
spoken to over stdin and stdout, one JSON object per line. Qt Quick never starts, so a PC whose Qt Quick window stays white still builds.

To the window:
  {"t": "props", "v": {name: value, ...}}     every property of App's, once at the start
  {"t": "set", "v": {name: value}}            a property that changed
  {"t": "signal", "name": ..., "args": [...]} App's other signals (destWanted, keyRefused, ...)
  {"t": "ret", "id": n, "v": ...}             what a call returned ("error" instead when it raised)
  {"t": "ask", "id": n, "kind": ..., ...}     a file, folder or text to choose: the window asks it and answers
From the window:
  {"t": "call", "id": n, "name": slot, "args": [...]}
  {"t": "answer", "id": n, "v": ...}           the path or text chosen ("" or null: cancelled)
  {"t": "shown"}                               the window drew its first frame: App.windowShown
  {"t": "quit"}
Anything Python prints goes to stderr: stdout carries these lines alone."""
import json
import os
import sys
import threading

from PySide6.QtCore import QMetaMethod, QObject, Qt, QTimer, Signal


def keep_to_ourselves():
    """The protocol's two pipes, out of reach of every process this one starts. A build and its tools inherited stdin, the window's pipe
    a thread here is always reading; on Windows a process starting with that as its own stdin waits for the read to end, which it never
    does (a Shovel Knight build stopped at 17 %, its shader tool's exe stuck before Python loaded). So: our own copies of both, kept from
    children, and stdin and stdout themselves pointed at NUL and stderr. Returns (protocol in, protocol out) as file objects."""
    inp = os.fdopen(os.dup(sys.stdin.fileno()), 'r', encoding='utf-8', newline='\n')  # os.dup makes copies children don't inherit
    out = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8', newline='\n')
    nul = os.open(os.devnull, os.O_RDWR)
    os.dup2(nul, 0)
    os.dup2(sys.stderr.fileno(), 1)
    if os.name == 'nt':
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        k32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE: what subprocess gives a child started with stdin=None
        k32.SetStdHandle(0xFFFFFFF5, msvcrt.get_osfhandle(1))  # STD_OUTPUT_HANDLE
    sys.stdin = open(os.devnull, encoding='utf-8')
    sys.stdout = sys.stderr  # a stray print never breaks a line of the protocol
    return inp, out


class Wire:
    def __init__(self):
        self.inp, self.out = keep_to_ourselves()
        self.lock = threading.Lock()
        self.asked, self.answers, self.next_ask = {}, {}, 0

    def send(self, **message):
        line = json.dumps(message, default=str, ensure_ascii=False)
        with self.lock:
            self.out.write(line + '\n')
            self.out.flush()

    def ask(self, kind, **what):
        """the window's answer to a question, waited for here (a dialog is modal in Qt too)"""
        with self.lock:
            self.next_ask += 1
            n = self.next_ask
            done = self.asked[n] = threading.Event()
        self.send(t='ask', id=n, kind=kind, **what)
        done.wait()
        return self.answers.pop(n, None)


class Inbox(QObject):
    """lines from stdin, read on a thread of their own, handled on the main thread"""
    got = Signal(object)


def filters(text):
    """Qt's 'Pictures (*.png *.jpg);;All files (*.*)' as the window's 'Pictures (*.png;*.jpg)|*.png;*.jpg|All files (*.*)|*.*'"""
    out = []
    for part in (text or '').split(';;'):
        part = part.strip()
        if not part:
            continue
        pats = part[part.find('(') + 1:part.rfind(')')].split() if '(' in part else ['*.*']
        out.append(f'{part}|{";".join(pats)}')
    return '|'.join(out) or 'All files (*.*)|*.*'


def install_dialogs(wire):
    """QFileDialog and QInputDialog, as gui.App calls them, asked of the window instead"""
    import gui

    class FileDialog:
        @staticmethod
        def getOpenFileName(parent=None, caption='', folder='', filter='', *a, **k):
            return wire.ask('open', title=caption, folder=folder or '', filter=filters(filter)) or '', ''

        @staticmethod
        def getSaveFileName(parent=None, caption='', path='', filter='', *a, **k):
            return wire.ask('save', title=caption, path=path or '', filter=filters(filter)) or '', ''

        @staticmethod
        def getExistingDirectory(parent=None, caption='', folder='', *a, **k):
            return wire.ask('folder', title=caption, folder=folder or '') or ''

    class InputDialog:
        @staticmethod
        def getText(parent=None, title='', label='', *a, text='', **k):
            got = wire.ask('text', title=title, label=label, text=text or '')
            return (got or '', got is not None)

    gui.QFileDialog, gui.QInputDialog = FileDialog, InputDialog


def properties(state):
    """App's properties: name -> (getter, notify signal name)"""
    meta = state.metaObject()
    found = {}
    for i in range(QObject.staticMetaObject.propertyCount(), meta.propertyCount()):  # PySide's propertyOffset() counts App's own as inherited
        p = meta.property(i)
        notify = p.notifySignal()
        found[p.name()] = bytes(notify.name()).decode() if p.hasNotifySignal() else None
    return found


WINDOW_EXE = '3Dii U Builder (C#).exe'


def window_beside(exe):
    """the C# window of the version exe belongs to, or exe itself where that version has none"""
    cs = os.path.join(os.path.dirname(exe), WINDOW_EXE)
    return cs if os.path.isfile(cs) else exe


def install_hand_over(wire):
    """updates, for the C# window: a downloaded version opens as its C# window, never as the Qt one"""
    import gui
    real = gui.updater.hand_over

    def hand_over(exe, argv):
        return real(window_beside(exe), argv)
    gui.updater.hand_over = hand_over


def handed_over(wire):
    """A downloaded newer version opens in place of this one, as app.py does for the Qt window: its C# window is started, and this window
    told to close. Shift held while starting keeps this version."""
    import updater
    if not getattr(sys, 'frozen', False) or not updater.may_hand_over([], os.environ):
        return False
    try:
        import ctypes
        if ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000:
            return False
        exe = updater.current(updater.own_tag())
        if exe and updater.hand_over(window_beside(exe), []):
            wire.send(t='signal', name='handedOver', args=[])
            return True
        updater.hold_version()
    except Exception:  # an update never stops the app starting as itself
        pass
    return False


def serve():
    wire = Wire()
    if handed_over(wire):
        return 0
    import gui
    from PySide6.QtWidgets import QApplication
    gui.log(f'---- starting {gui.APP} {gui.VERSION} ({gui.updater.own_tag() or "test build"}) as a service, for the C# window')
    install_dialogs(wire)
    install_hand_over(wire)
    qt = QApplication(sys.argv[:1])
    qt.setQuitOnLastWindowClosed(False)
    gui.start_logging(qt, 'service')
    state = gui.App()
    # a build's end, said by the C# window (a card of its own, with buttons) instead of a tray icon of this windowless process
    state.notify_done = lambda title, text: state._s['notify'] and wire.send(t='signal', name='buildEnded', args=[title, text])
    props = properties(state)
    value = lambda name: getattr(state, name)

    def snapshot():
        out = {}
        for name in props:
            try:
                out[name] = value(name)
            except Exception as e:  # one unreadable property never keeps the window from the rest
                gui.log(f'service: {name} unreadable: {e!r}')
        return out
    start = snapshot()
    start['appIcon'] = gui.png_url(gui.draw_icon(256))  # the Builder's own icon, as the Qt window's rail shows it
    wire.send(t='props', v=start)

    # each property's own signal sends its new value; App's other signals go as they are
    meta = state.metaObject()
    notifies = {}
    for name, sig in props.items():
        if sig:
            notifies.setdefault(sig, []).append(name)
    for sig, names in notifies.items():
        def changed(*_, names=names):
            v = {}
            for n in names:
                try:
                    v[n] = value(n)
                except Exception:
                    pass
            wire.send(t='set', v=v)
        getattr(state, sig).connect(changed)
    for i in range(QObject.staticMetaObject.methodCount(), meta.methodCount()):
        m = meta.method(i)
        name = bytes(m.name()).decode()
        if m.methodType() == QMetaMethod.MethodType.Signal and name not in notifies and name not in ('changed', 'updateEvent', 'coverReady'):
            getattr(state, name).connect(lambda *args, name=name: wire.send(t='signal', name=name, args=[a for a in args if isinstance(a, (str, int, float, bool, list, dict, type(None)))]))

    def handle(msg):
        kind = msg.get('t')
        if kind == 'call':
            n, name, args = msg.get('id'), msg.get('name', ''), msg.get('args') or []
            f = getattr(state, name, None) if not name.startswith('_') else None
            if not callable(f):
                wire.send(t='ret', id=n, error=f'no slot {name}')
                return
            try:
                wire.send(t='ret', id=n, v=f(*args))
            except Exception as e:
                import traceback
                gui.log(f'service: {name} failed:\n' + traceback.format_exc())
                wire.send(t='ret', id=n, error=repr(e))
        elif kind == 'shown':
            state.windowShown()
        elif kind == 'quit':
            state.stop_for_close()
            qt.quit()

    inbox = Inbox()
    inbox.got.connect(handle, Qt.ConnectionType.QueuedConnection)

    def read():
        for line in wire.inp:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get('t') == 'answer':  # answered here: the main thread is waiting in ask()
                n = msg.get('id')
                wire.answers[n] = msg.get('v')
                done = wire.asked.pop(n, None)
                if done:
                    done.set()
            else:
                inbox.got.emit(msg)
        inbox.got.emit({'t': 'quit'})  # the window's end of the pipe closed: it is gone
    threading.Thread(target=read, daemon=True).start()
    code = qt.exec()
    gui.log(f'service: ended ({code})')
    return code

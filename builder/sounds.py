"""The window's sounds: a soft click for what's pressed, a few chimes, and a calm ambient loop behind it, all made here from sine waves (no
recorded sound comes with the app), and played through Windows' waveOut with a small mixer of its own, so the music and the clicks sound
together without Qt Multimedia. Made once and kept as WAV files beside the settings. Elsewhere than Windows the window stays silent.

The loop: four chords of eight seconds (Fmaj9, Em7, Dm9, G6sus), a pad that swells from one into the next, and a bell that plays a few notes
of a pentatonic scale over it, the same each time round so it loops without a seam."""
import array
import math
import os
import random
import struct
import threading
import wave

RATE = 22050
TABLE = 4096
SINE = [math.sin(2 * math.pi * i / TABLE) for i in range(TABLE)]
LOOP = 32.0  # seconds


def note(n):
    """the frequency of MIDI note n"""
    return 440.0 * 2 ** ((n - 69) / 12)


def tone(freq, seconds, attack=0.005, decay=0.12, volume=0.5, overtone=0.0, glide=1.0):
    """a short sine tone with a quick attack and an exponential fade; glide bends it to freq * glide by its end"""
    n = int(seconds * RATE)
    out = [0.0] * n
    phase = phase2 = 0.0
    for i in range(n):
        t = i / RATE
        f = freq * (1 + (glide - 1) * i / n)
        env = min(1.0, t / attack) * math.exp(-t / decay)
        phase = (phase + f * TABLE / RATE) % TABLE
        phase2 = (phase2 + 2 * f * TABLE / RATE) % TABLE
        out[i] = volume * env * (SINE[int(phase)] + overtone * SINE[int(phase2)])
    return out


def mix(*parts):
    """parts as (start in seconds, samples), added together"""
    end = max(int(start * RATE) + len(s) for start, s in parts)
    out = [0.0] * end
    for start, s in parts:
        at = int(start * RATE)
        for i, v in enumerate(s):
            out[at + i] += v
    return out


def effects():
    """the window's short sounds, as lists of floats"""
    return {
        'move': tone(note(88), 0.05, decay=0.015, volume=0.18),
        'select': mix((0, tone(note(81), 0.09, decay=0.035, volume=0.35, overtone=0.2)), (0.045, tone(note(88), 0.12, decay=0.05, volume=0.3))),
        'back': mix((0, tone(note(84), 0.09, decay=0.035, volume=0.3)), (0.05, tone(note(77), 0.12, decay=0.05, volume=0.28))),
        'page': tone(note(76), 0.18, decay=0.06, volume=0.3, overtone=0.3, glide=1.5),
        'done': mix(*((i * 0.09, tone(note(n), 0.6, decay=0.25, volume=0.25, overtone=0.15)) for i, n in enumerate((72, 76, 79, 84)))),
        'error': mix((0, tone(note(58), 0.25, decay=0.1, volume=0.35, overtone=0.4)), (0.12, tone(note(55), 0.3, decay=0.12, volume=0.35, overtone=0.4))),
    }


def ambient(seconds=LOOP):
    """the loop: a pad of four chords and a bell over it, seamless at its ends"""
    n = int(seconds * RATE)
    out = [0.0] * n
    chords = [(53, 57, 60, 64, 67), (52, 55, 59, 62, 67), (50, 53, 57, 60, 64), (55, 60, 62, 64, 69)]
    span = n // len(chords)
    fade = int(2.5 * RATE)
    for c, chord in enumerate(chords):
        start = c * span - fade  # each chord swells in over the last one's end, round the loop
        length = span + 2 * fade
        for k, m in enumerate(chord):
            f = note(m)
            detune = (1.0, 1.003)  # two voices a hair apart: a slow shimmer
            phases = [k * 300.0, k * 700.0]
            vol = 0.055 if k else 0.07
            for i in range(length):
                pos = i / length
                env = math.sin(math.pi * pos) ** 2  # rises, holds, falls
                s = 0.0
                for j, d in enumerate(detune):
                    phases[j] = (phases[j] + f * d * TABLE / RATE) % TABLE
                    s += SINE[int(phases[j])]
                out[(start + i) % n] += vol * env * s * 0.5
    rng = random.Random(3)  # the same bell every time
    scale = [72, 74, 76, 79, 81, 84, 86, 88]
    step = 0.5
    t = 0.25
    while t < seconds - 0.1:
        if rng.random() < 0.38:
            m = rng.choice(scale)
            bell = tone(note(m), 2.2, attack=0.004, decay=0.7, volume=0.09, overtone=0.25)
            at = int(t * RATE)
            for i, v in enumerate(bell):
                out[(at + i) % n] += v
        t += step
    # a slow echo of everything, round the loop
    delay = int(0.375 * RATE)
    echoed = [out[i] + 0.25 * out[i - delay] for i in range(n)]
    peak = max(abs(v) for v in echoed) or 1
    return [v * 0.6 / peak for v in echoed]


def to_pcm(samples):
    return array.array('h', (max(-32767, min(32767, int(v * 32767))) for v in samples))


def write_wav(path, pcm):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path + '.part', 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    os.replace(path + '.part', path)


def read_wav(path):
    with wave.open(path, 'rb') as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
            raise ValueError('not one of these sounds')
        pcm = array.array('h')
        pcm.frombytes(w.readframes(w.getnframes()))
        return pcm


VERSION = 1  # made again when the sounds change


NAMES = ('move', 'select', 'back', 'page', 'done', 'error', 'ambient')
BUNDLED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sounds')  # the app's own, made when it was packed (make_app.py)


def load(folder, make_ambient=False):
    """{name: pcm} of every sound: the app's own where it carries them, else kept in folder, else made into folder. The clicks take a moment
    to make; the ambient loop takes seconds of Python, which slowed the window to "Not Responding" on a slower PC's first start (2026-11-30),
    so it's made here only when asked (make_app.py, a source run's own process) and is left out (None) otherwise."""
    sounds = {}
    for name in NAMES:
        sounds[name] = None
        for path in (os.path.join(BUNDLED, f'{name}.v{VERSION}.wav'), os.path.join(folder, f'{name}.v{VERSION}.wav')):
            try:
                sounds[name] = read_wav(path)
                break
            except (OSError, ValueError, EOFError, wave.Error):
                continue
    missing = [k for k, v in sounds.items() if v is None and (k != 'ambient' or make_ambient)]
    if missing:
        fresh = effects()
        for name in missing:
            pcm = to_pcm(ambient() if name == 'ambient' else fresh[name])
            try:
                write_wav(os.path.join(folder, f'{name}.v{VERSION}.wav'), pcm)
            except OSError:
                pass
            sounds[name] = pcm
    return sounds


def make_in_other_process(folder):
    """the ambient loop made by another Python, so this one's window never waits on it (a run from the source, without the app's own)"""
    import subprocess
    import sys
    try:
        subprocess.run([sys.executable, os.path.abspath(__file__), '--make', folder], timeout=300, capture_output=True,
                       creationflags=0x08000000 if os.name == 'nt' else 0)  # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError):
        pass


class Player:
    """mixes the ambient loop and the clicks into one waveOut stream on a thread of its own"""
    CHUNK = 1024  # samples per buffer: about 46 ms
    BUFFERS = 4

    def __init__(self, folder):
        self.folder = folder
        self.sounds = {}
        self.playing = []  # [pcm, position, volume]
        self.music_on, self.music_volume, self.fx_on, self.fx_volume = False, 0.5, True, 0.7
        self.music_pos = 0
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if os.name != 'nt' or self.thread:
            return
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def play(self, name):
        if not self.fx_on:
            return
        pcm = self.sounds.get(name)
        if pcm is not None:
            with self.lock:
                self.playing = [p for p in self.playing if p[0] is not pcm][-6:] + [[pcm, 0, self.fx_volume]]

    def mix_chunk(self):
        n = self.CHUNK
        acc = [0] * n
        music = self.sounds.get('ambient')
        with self.lock:
            if self.music_on and music:
                vol = self.music_volume
                pos, size = self.music_pos, len(music)
                for i in range(n):
                    acc[i] = music[(pos + i) % size] * vol
                self.music_pos = (pos + n) % size
            keep = []
            for item in self.playing:
                pcm, pos, vol = item
                end = min(len(pcm), pos + n)
                for i in range(end - pos):
                    acc[i] += pcm[pos + i] * vol
                if end < len(pcm):
                    item[1] = end
                    keep.append(item)
            self.playing = keep
        return array.array('h', (32767 if v > 32767 else -32767 if v < -32767 else int(v) for v in acc)).tobytes()

    def run(self):
        try:
            self.sounds = load(self.folder)
            if self.sounds.get('ambient') is None and not getattr(__import__('sys'), 'frozen', False):
                make_in_other_process(self.folder)  # a run from the source: the app carries its loop ready-made
                self.sounds = load(self.folder)
        except Exception:  # no sound is no reason for the window to stop
            return
        import ctypes
        from ctypes import wintypes
        winmm = ctypes.WinDLL('winmm')

        class WAVEFORMATEX(ctypes.Structure):
            _fields_ = [('wFormatTag', wintypes.WORD), ('nChannels', wintypes.WORD), ('nSamplesPerSec', wintypes.DWORD),
                        ('nAvgBytesPerSec', wintypes.DWORD), ('nBlockAlign', wintypes.WORD), ('wBitsPerSample', wintypes.WORD), ('cbSize', wintypes.WORD)]

        class WAVEHDR(ctypes.Structure):
            pass
        WAVEHDR._fields_ = [('lpData', ctypes.c_void_p), ('dwBufferLength', wintypes.DWORD), ('dwBytesRecorded', wintypes.DWORD),
                            ('dwUser', ctypes.c_void_p), ('dwFlags', wintypes.DWORD), ('dwLoops', wintypes.DWORD),
                            ('lpNext', ctypes.POINTER(WAVEHDR)), ('reserved', ctypes.c_void_p)]
        fmt = WAVEFORMATEX(1, 1, RATE, RATE * 2, 2, 16, 0)
        handle = ctypes.c_void_p()
        if winmm.waveOutOpen(ctypes.byref(handle), 0xFFFFFFFF, ctypes.byref(fmt), None, None, 0):
            return  # no sound device
        size = self.CHUNK * 2
        buffers = [ctypes.create_string_buffer(size) for _ in range(self.BUFFERS)]
        headers = [WAVEHDR() for _ in range(self.BUFFERS)]
        WHDR_DONE = 1
        try:
            for buf, hdr in zip(buffers, headers):
                hdr.lpData, hdr.dwBufferLength, hdr.dwFlags = ctypes.cast(buf, ctypes.c_void_p), size, 0
                winmm.waveOutPrepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
                ctypes.memmove(buf, self.mix_chunk(), size)
                winmm.waveOutWrite(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            while not self.stop_event.is_set():
                waited = True
                for buf, hdr in zip(buffers, headers):
                    if hdr.dwFlags & WHDR_DONE:
                        ctypes.memmove(buf, self.mix_chunk(), size)
                        hdr.dwFlags &= ~WHDR_DONE
                        winmm.waveOutWrite(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        waited = False
                if waited:
                    self.stop_event.wait(0.01)
        finally:
            winmm.waveOutReset(handle)
            for hdr in headers:
                winmm.waveOutUnprepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveOutClose(handle)


if __name__ == '__main__' and len(__import__('sys').argv) > 2 and __import__('sys').argv[1] == '--make':  # python sounds.py --make <folder>
    load(__import__('sys').argv[2], make_ambient=True)
elif __name__ == '__main__':  # listen: python builder/sounds.py <folder>
    import sys
    import time
    p = Player(sys.argv[1] if len(sys.argv) > 1 else 'sounds_preview')
    p.music_on = True
    p.start()
    for name in ('move', 'select', 'back', 'page', 'done', 'error'):
        time.sleep(1.2)
        p.play(name)
    time.sleep(20)

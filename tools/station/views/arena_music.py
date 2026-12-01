"""
arena_music.py - Power Station Wars' music, made here from numbers.

No sound files in the repository and nothing to download: each tune below is
a list of notes, synthesised with numpy (additive tones, and a drum kit made
of noise and a falling sine) into a WAV in the temp folder, once per PC and
volume, in a background thread.  The operating system's own player plays it:
winsound on Windows (asynchronous, so it costs the picture nothing), afplay
on macOS, paplay or aplay on Linux.  Without numpy, or a player, the game is
silent and nothing breaks.

    lobby   92 bpm, A minor, night-city synthwave: pads, an arpeggio, a tune   (loops, ~42 s)
    match  132 bpm, A minor/harmonic: four on the floor, driving bass, a lead   (loops, ~29 s)
    win    116 bpm, C major fanfare, then the lobby tune again                  (once, ~12 s)
    lose    72 bpm, a falling line over A minor, then the lobby tune again      (once, ~7 s)

    m = Music();  m.play("match", "low");  ...  m.play(None, None);  m.stop()

play() is called every frame and costs nothing unless the wanted tune changes.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave

try:
    import numpy as np
except ImportError:          # no numpy: no music
    np = None

try:
    import winsound
except ImportError:
    winsound = None

VERSION = 1                                  # bump when a tune changes: new files are made
RATE = 22050
VOLUME = {"low": 0.30, "high": 0.70}         # the loudest sample, of full scale
DIR = os.path.join(tempfile.gettempdir(), f"power_station_wars_music_v{VERSION}")

# ---- the synthesiser -----------------------------------------------------------------------
SOFT = ((1, 1.0), (2, 0.25), (3, 0.08))
TRI = ((1, 1.0), (3, 1 / 9), (5, 1 / 25), (7, 1 / 49))
SQUARE = ((1, 1.0), (3, 1 / 3), (5, 1 / 5), (7, 1 / 7), (9, 1 / 9))
SAW = tuple((k, 1.0 / k) for k in range(1, 9))
BRASS = tuple((k, 1.0 / k ** 0.8) for k in range(1, 11))


def _hz(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def _env(n, a, d, s, r):
    """Attack, decay (seconds), sustain level, release (seconds), over n samples."""
    e = np.full(n, float(s))
    ia = min(n, int(a * RATE))
    if ia:
        e[:ia] = np.linspace(0.0, 1.0, ia, endpoint=False)
    j = min(n, ia + int(d * RATE))
    if j > ia:
        e[ia:j] = np.linspace(1.0, s, j - ia, endpoint=False)
    ir = min(n, int(r * RATE))
    if ir:
        e[n - ir:] *= np.linspace(1.0, 0.0, ir)
    return e


def _tone(m, dur, timbre, adsr, vib=0.0):
    """One note: MIDI number m (fractions detune), dur seconds, a sum of harmonics."""
    n = max(1, int(dur * RATE))
    t = np.arange(n) / RATE
    f = _hz(m)
    ph = 2 * np.pi * f * t
    if vib:                                  # vibrato: +-vib of the pitch, 5.5 times a second
        ph = ph + (vib * f / 5.5) * np.sin(2 * np.pi * 5.5 * t) * np.minimum(1.0, t * 3)
    x = np.zeros(n)
    for k, amp in timbre:
        if f * k < RATE * 0.45:              # nothing above what the rate can hold
            x += amp * np.sin(k * ph)
    return x * _env(n, *adsr)


def _kick(rnd, dur=0.32, f0=150.0, f1=44.0, fall=30.0):
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    f = f1 + (f0 - f1) * np.exp(-t * fall)
    return np.sin(2 * np.pi * np.cumsum(f) / RATE) * np.exp(-t * 9.0)


def _snare(rnd, dur=0.18):
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    return (rnd.uniform(-1, 1, n) * 0.75 + 0.45 * np.sin(2 * np.pi * 190 * t)) * np.exp(-t * 24.0)


def _hat(rnd, dur=0.05):
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    return np.diff(rnd.uniform(-1, 1, n + 1)) * np.exp(-t * 85.0) * 0.5


class _Track:
    def __init__(self, bpm, beats, loop):
        self.spb = 60.0 / bpm
        self.loop = loop
        tail = 0 if loop else int(2.5 * RATE)        # a one-off tune: room for its last chord to ring
        self.n = int(round(beats * self.spb * RATE))
        self.buf = np.zeros(self.n + tail)

    def put(self, beat, x, gain):
        i = int(round(beat * self.spb * RATE))
        end = len(self.buf) if not self.loop else self.n
        k = min(len(x), end - i)
        if k > 0:
            self.buf[i:i + k] += gain * x[:k]
        if self.loop and k < len(x):         # the tail goes round to the start: the loop has no seam
            rest = x[max(k, 0):]
            self.buf[:len(rest)] += gain * rest

    def note(self, beat, m, beats, timbre, adsr, gain, vib=0.0):
        self.put(beat, _tone(m, beats * self.spb, timbre, adsr, vib), gain)

    def chord(self, beat, ms, beats, timbre, adsr, gain, detune=0.0):
        for m in ms:
            self.note(beat, m - detune, beats, timbre, adsr, gain)
            if detune:
                self.note(beat, m + detune, beats, timbre, adsr, gain)


def _lobby(rnd):
    """A city at night: pads, a soft arpeggio, a quiet beat, a tune in the second half."""
    T = _Track(92, 64, loop=True)
    prog = (((57, 60, 64), 45), ((53, 57, 60), 41), ((55, 60, 64), 48), ((55, 59, 62), 43))   # Am F C G
    for rep in range(2):
        for i, (ch, root) in enumerate(prog):
            b = rep * 32 + i * 8
            T.chord(b, ch, 8, SOFT, (1.2, 0.5, 0.8, 1.6), 0.07, detune=0.08)
            for bar in range(2):
                T.note(b + bar * 4, root, 1.5, SOFT, (0.01, 0.25, 0.6, 0.2), 0.32)
                T.note(b + bar * 4 + 2.5, root, 1.0, SOFT, (0.01, 0.2, 0.5, 0.2), 0.22)
                if b + bar * 4 >= 8:                                  # the arpeggio after the intro
                    arp = (ch[0] + 12, ch[1] + 12, ch[2] + 12, ch[0] + 24)
                    for s, idx in enumerate((0, 1, 2, 3, 2, 1, 0, 1)):
                        T.note(b + bar * 4 + s * 0.5, arp[idx], 0.45, TRI, (0.004, 0.15, 0.3, 0.12), 0.09)
                if b + bar * 4 >= 16:                                 # a quiet beat
                    T.put(b + bar * 4, _kick(rnd, f0=110.0, fall=24.0), 0.30)
                    T.put(b + bar * 4 + 2, _kick(rnd, f0=110.0, fall=24.0), 0.22)
                    for off in (0.5, 1.5, 2.5, 3.5):
                        T.put(b + bar * 4 + off, _hat(rnd), 0.07)
    tune = ((32, 76, 2), (34, 74, 1), (35, 72, 1), (36, 69, 4),
            (40, 72, 2), (42, 74, 1), (43, 76, 1), (44, 77, 3), (47, 76, 1),
            (48, 76, 2), (50, 79, 2), (52, 76, 1), (53, 74, 1), (54, 72, 2),
            (56, 74, 2), (58, 71, 2), (60, 67, 3.5))
    for b, m, d in tune:
        T.note(b, m, d * 0.95, SOFT, (0.03, 0.2, 0.7, 0.3), 0.17, vib=0.004)
    return T


def _match(rnd):
    """The fight: four on the floor, a driving bass, a sixteenth arpeggio, a lead."""
    T = _Track(132, 64, loop=True)
    prog = (((57, 60, 64), 45), ((57, 60, 65), 41), ((55, 59, 62), 43), ((56, 59, 64), 40))   # Am F G E
    for rep in range(2):
        for i, (ch, root) in enumerate(prog):
            b0 = rep * 32 + i * 8
            T.chord(b0, ch, 0.9, BRASS, (0.01, 0.2, 0.4, 0.15), 0.05)
            for bar in range(2):
                b = b0 + bar * 4
                for beat in range(4):
                    T.put(b + beat, _kick(rnd), 0.55)
                    T.put(b + beat + 0.5, _hat(rnd), 0.10)
                    if beat in (1, 3):
                        T.put(b + beat, _snare(rnd), 0.30)
                    if rep:                                           # busier the second time round
                        T.put(b + beat + 0.25, _hat(rnd, 0.03), 0.05)
                        T.put(b + beat + 0.75, _hat(rnd, 0.03), 0.05)
                for s, up in enumerate((0, 0, 12, 0, 0, 12, 0, 12)):
                    T.note(b + s * 0.5, root + up, 0.45, SAW[:6], (0.003, 0.08, 0.5, 0.05), 0.16)
                arp = (ch[0] + 12, ch[1] + 12, ch[2] + 12, ch[0] + 24)
                for s, idx in enumerate((0, 1, 2, 3, 2, 1, 2, 3) * 2):
                    T.note(b + s * 0.25, arp[idx], 0.22, SQUARE, (0.002, 0.06, 0.2, 0.04), 0.045)
        if rep == 0:                                                  # a fill into the second half
            for s in range(8):
                T.put(30 + s * 0.25, _snare(rnd, 0.12), 0.12 + s * 0.03)
    lead = ((32, 69, 1.5), (33.5, 72, 0.5), (34, 76, 1), (35, 74, 1), (36, 72, 1.5), (37.5, 71, 0.5), (38, 69, 2),
            (40, 69, 1), (41, 72, 1), (42, 77, 2), (44, 76, 1), (45, 74, 1), (46, 72, 2),
            (48, 71, 1), (49, 74, 1), (50, 79, 2), (52, 77, 1), (53, 76, 1), (54, 74, 2),
            (56, 76, 1.5), (57.5, 74, 0.5), (58, 72, 1), (59, 71, 1), (60, 68, 3.5))
    for b, m, d in lead:
        T.note(b, m, d * 0.92, SAW, (0.01, 0.15, 0.65, 0.12), 0.08, vib=0.005)
    return T


def _win(rnd):
    """A fanfare in C major, timpani, a final chord with sparkle."""
    T = _Track(116, 21, loop=False)
    timp = lambda: _kick(rnd, dur=0.7, f0=120.0, f1=62.0, fall=8.0)   # noqa: E731
    horn = (0.03, 0.15, 0.75, 0.2)
    for b, m, d in ((0, 67, 0.3), (0.33, 67, 0.3), (0.67, 67, 0.3), (1, 72, 2),
                    (3, 67, 0.45), (3.5, 72, 0.45), (4, 76, 1.4), (5.5, 74, 0.45), (6, 76, 0.9), (7, 79, 3.5),
                    (11, 69, 0.9), (12, 72, 0.9), (13, 71, 0.9), (14, 74, 0.9), (15, 72, 5)):
        T.note(b, m, d, BRASS, horn, 0.20, vib=0.004)
        T.note(b, m - 12, d, BRASS, horn, 0.08)
    for b, ch, d in ((1, (48, 52, 55, 60), 2), (4, (52, 55, 60), 1.5), (5.5, (55, 59, 62), 1.5),
                     (7, (48, 55, 60, 64), 4), (11, (53, 57, 60), 2), (13, (55, 59, 62), 2),
                     (15, (48, 55, 60, 64), 5)):
        T.chord(b, ch, d, SOFT, (0.05, 0.3, 0.7, 0.6), 0.07, detune=0.06)
        T.note(b, ch[0] - 12, d, SOFT, (0.01, 0.3, 0.6, 0.4), 0.25)
    for b in (0, 1, 7, 11, 13, 15):
        T.put(b, timp(), 0.55)
    for s in range(8):                                                # a roll into the last chord
        T.put(14 + s * 0.125, _snare(rnd, 0.1), 0.06 + s * 0.025)
    for s, m in enumerate((72, 76, 79, 84, 88, 91, 96)):              # sparkle
        T.note(15.5 + s * 0.25, m, 1.2, TRI, (0.002, 0.3, 0.2, 0.5), 0.07)
    return T


def _lose(rnd):
    """A falling line over D minor to A minor."""
    T = _Track(72, 7, loop=False)
    for b, m, d in ((0, 69, 0.95), (1, 67, 0.95), (2, 65, 0.95), (3, 64, 3.5)):
        T.note(b, m, d, SOFT, (0.04, 0.3, 0.6, 0.5), 0.22, vib=0.006)
    T.chord(0, (50, 53, 57), 3, SOFT, (0.3, 0.4, 0.7, 0.8), 0.08, detune=0.07)
    T.chord(3, (45, 52, 57, 60), 4, SOFT, (0.2, 0.5, 0.6, 1.5), 0.08, detune=0.07)
    T.put(3, _kick(rnd, dur=0.8, f0=90.0, f1=45.0, fall=6.0), 0.4)
    return T


TUNES = {"lobby": _lobby, "match": _match, "win": _win, "lose": _lose}
AFTER = {"win": "lobby", "lose": "lobby"}        # what a one-off tune hands over to


def path(name, level):
    return os.path.join(DIR, f"{name}_{level}.wav")


def make_all():
    """Every tune at every volume, skipping what is already on disk."""
    os.makedirs(DIR, exist_ok=True)
    for name, fn in TUNES.items():
        if all(os.path.exists(path(name, lv)) for lv in VOLUME):
            continue
        tr = fn(np.random.default_rng(20))
        x = tr.buf
        x = x / max(1e-9, float(np.max(np.abs(x))))
        if not tr.loop:                                       # a one-off tune: no silence at the end
            loud = np.nonzero(np.abs(x) > 1e-3)[0]
            x = x[:loud[-1] + 1 + RATE // 10] if len(loud) else x
        for lv, vol in VOLUME.items():
            pcm = (x * vol * 32767).astype("<i2").tobytes()
            tmp = path(name, lv) + f".{os.getpid()}.tmp"      # two stations on one PC: never half a file
            with wave.open(tmp, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes(pcm)
            os.replace(tmp, path(name, lv))


def _duration(p):
    try:
        with wave.open(p, "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except (OSError, wave.Error, EOFError):
        return 0.0


def _player():
    if winsound is not None:
        return "winsound"
    for cmd in (["afplay"], ["paplay"], ["aplay", "-q"]):
        if shutil.which(cmd[0]):
            return cmd
    return None


class Music:
    """One tune at a time.  play(name, level) every frame: name a key of TUNES or
    None, level "low" / "high" or None (silence)."""

    def __init__(self):
        self.player = _player() if np is not None else None
        self.want = None                  # (name, level) asked for
        self.now_playing = None           # (name, level) actually playing
        self.loop = False
        self.ends = 0.0                   # a one-off tune: when it is over
        self.proc = None
        self.making = None                # the thread writing the WAVs
        self.failed = False

    @property
    def available(self):
        return self.player is not None and not self.failed

    def play(self, name, level):
        want = (name, level) if name in TUNES and level in VOLUME else None
        if want != self.want:
            self.want = want
            self._start(want)
        elif want is not None:
            self._tick()

    def stop(self):
        self.want = None
        self._start(None)

    # ---- inside ----------------------------------------------------------------------------
    def _ready(self, name, level):
        if os.path.exists(path(name, level)):
            return True
        if self.making is None:
            def work():
                try:
                    make_all()
                except Exception:  # noqa: BLE001 - a full disk, no temp folder: no music
                    self.failed = True
            self.making = threading.Thread(target=work, name="arena-music", daemon=True)
            self.making.start()
        elif not self.making.is_alive() and not os.path.exists(path(name, level)):
            self.failed = True
        return False

    def _start(self, want):
        self._silence()
        self.now_playing = None
        if want is None or not self.available or not self._ready(*want):
            return
        name, level = want
        self._open(path(name, level), loop=AFTER.get(name) is None)
        self.now_playing = want

    def _tick(self):
        """Every frame: the WAVs became ready, a one-off tune ended, a player quit."""
        if self.now_playing is None:
            if self.want is not None and self.available and self._ready(*self.want):
                self._start(self.want)
            return
        now = time.monotonic()
        name, level = self.now_playing
        if not self.loop and now >= self.ends and name in AFTER:
            nxt = (AFTER[name], level)
            if self._ready(*nxt):
                self._silence()
                self._open(path(*nxt), loop=True)
                self.now_playing = nxt
        elif self.loop and self.proc is not None and self.proc.poll() is not None:
            self._open(path(name, level), loop=True)         # afplay/aplay have no loop: again

    def _open(self, p, loop):
        self.loop = loop
        self.ends = time.monotonic() + _duration(p)
        try:
            if self.player == "winsound":
                flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
                winsound.PlaySound(p, flags | (winsound.SND_LOOP if loop else 0))
            else:
                self.proc = subprocess.Popen(self.player + [p], stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, RuntimeError):
            self.failed = True

    def _silence(self):
        try:
            if self.player == "winsound":
                winsound.PlaySound(None, 0)
            elif self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
        except (OSError, RuntimeError):
            pass
        self.proc = None


if __name__ == "__main__":                       # python arena_music.py [tune] [low|high]: listen
    tune = sys.argv[1] if len(sys.argv) > 1 else "lobby"
    lv = sys.argv[2] if len(sys.argv) > 2 else "low"
    t0 = time.perf_counter()
    make_all()
    print(f"made in {time.perf_counter() - t0:.1f} s: {DIR}")
    m = Music()
    m.play(tune, lv)
    for _ in range(600):
        m.play(tune, lv)
        time.sleep(0.05)
    m.stop()

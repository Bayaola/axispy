"""Audio generation providers: procedural chiptune synth (free) and ElevenLabs."""
from __future__ import annotations

import hashlib
import io
import json
import math
import urllib.request
import wave

import numpy as np

from core.ai.media_providers.base import AudioProvider
from core.logger import get_logger

_logger = get_logger("ai.media.audio")

REQUEST_TIMEOUT = 120
SAMPLE_RATE = 22050


# ----------------------------------------------------------------------
# Small synthesis helpers (numpy-based, offline)
# ----------------------------------------------------------------------

def _seed_from(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def _midi_to_freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _const(value: float):
    return lambda t: np.full_like(np.asarray(t, dtype=np.float32), value, dtype=np.float32)


def _osc(kind: str, phase: np.ndarray) -> np.ndarray:
    if kind == "square":
        return np.sign(np.sin(phase))
    if kind == "saw":
        return 2.0 * (phase / (2.0 * math.pi) % 1.0) - 1.0
    if kind == "tri":
        x = phase / (2.0 * math.pi) % 1.0
        return 4.0 * np.abs(x - 0.5) - 1.0
    return np.sin(phase)  # sine


def _adsr(n: int, sr: int, attack: float, decay: float,
          sustain: float, release: float) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    a = max(1, int(attack * sr))
    d = max(1, int(decay * sr))
    r = max(1, int(release * sr))
    idx = np.arange(n)
    env[idx < a] = idx[idx < a] / a
    mid = (idx >= a) & (idx < a + d)
    env[mid] = sustain + (1.0 - sustain) * (1.0 - (idx[mid] - a) / d)
    tail_start = n - r
    if tail_start > 0:
        env[idx >= tail_start] = sustain * (1.0 - (idx[idx >= tail_start] - tail_start) / r)
    return env


def _render(freq_fn, dur: float, sr: int, wave_kind: str = "square",
            attack: float = 0.005, decay: float = 0.08,
            sustain: float = 0.5, release: float = 0.1,
            detune: float = 0.0) -> np.ndarray:
    """Render a tone. freq_fn(t_seconds) -> frequency (scalar or array)."""
    n = max(1, int(dur * sr))
    t = np.arange(n, dtype=np.float32) / sr
    freq = np.asarray(freq_fn(t), dtype=np.float32)
    freq = np.clip(freq, 20.0, sr / 2.0)
    phase = 2.0 * math.pi * np.cumsum(freq) / sr
    if detune:
        sig = (_osc(wave_kind, phase) + _osc(wave_kind, phase * (1.0 + detune))) * 0.5
    else:
        sig = _osc(wave_kind, phase)
    env = _adsr(n, sr, attack, decay, sustain, release)
    return (sig * env).astype(np.float32)


def _noise(dur: float, sr: int, decay: float = 6.0) -> np.ndarray:
    n = max(1, int(dur * sr))
    rng = np.random.default_rng(1234)
    sig = rng.uniform(-1.0, 1.0, n).astype(np.float32)
    t = np.arange(n, dtype=np.float32) / sr
    return sig * np.exp(-decay * t)


def _place(dst: np.ndarray, sig: np.ndarray, start_s: float, sr: int):
    """Mix sig into dst starting at start_s seconds."""
    i0 = int(start_s * sr)
    if i0 >= len(dst):
        return
    avail = len(dst) - i0
    dst[i0: i0 + min(avail, len(sig))] += sig[: min(avail, len(sig))]


def _normalize(sig: np.ndarray, peak: float = 0.6) -> np.ndarray:
    peak_val = float(np.max(np.abs(sig))) if sig.size else 0.0
    if peak_val > 1e-6:
        sig = sig * (peak / peak_val)
    return np.tanh(sig).astype(np.float32)


def _fade(sig: np.ndarray, sr: int, fade_s: float = 0.02) -> np.ndarray:
    n = min(len(sig), int(fade_s * sr))
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        sig[:n] *= ramp
        sig[-n:] *= ramp[::-1]
    return sig


def _to_wav_bytes(sig: np.ndarray, sr: int = SAMPLE_RATE) -> bytes:
    pcm = (sig * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


# ----------------------------------------------------------------------
# SFX recipes — keyword-driven chiptune one-shots
# ----------------------------------------------------------------------

def _sfx_recipe(prompt: str, duration: float) -> np.ndarray:
    p = prompt.lower()
    dur = max(0.15, min(5.0, duration))
    sr = SAMPLE_RATE

    def const(f):
        return _const(f)

    def sweep(f0, f1):
        return lambda t: f0 + (f1 - f0) * np.minimum(t / max(dur, 1e-6), 1.0)

    if any(k in p for k in ("jump", "boing", "spring")):
        return _render(sweep(280, 620), dur * 0.6, sr, "square",
                       attack=0.005, decay=0.1, sustain=0.4, release=0.15)

    if any(k in p for k in ("coin", "pickup", "collect", "gem", "score")):
        n1 = _render(const(_midi_to_freq(88)), 0.09, sr, "square",
                     attack=0.002, decay=0.15, sustain=0.5, release=0.05)
        n2 = _render(const(_midi_to_freq(95)), 0.22, sr, "square",
                     attack=0.002, decay=0.2, sustain=0.5, release=0.12)
        gap = np.zeros(int(0.02 * sr), dtype=np.float32)
        return np.concatenate([n1, gap, n2])

    if any(k in p for k in ("shoot", "laser", "zap", "pew", "blaster", "gun")):
        sig = _render(sweep(1400, 180), dur * 0.5, sr, "saw",
                      attack=0.002, decay=0.2, sustain=0.2, release=0.1)
        nz = _noise(dur * 0.3, sr, decay=10.0) * 0.3
        return sig + np.pad(nz, (0, max(0, len(sig) - len(nz))))[: len(sig)]

    if any(k in p for k in ("hit", "punch", "damage", "slash", "sword", "attack")):
        nz = _noise(dur * 0.4, sr, decay=8.0) * 0.7
        thump = _render(sweep(160, 50), dur * 0.35, sr, "sine",
                        attack=0.002, decay=0.2, sustain=0.2, release=0.1)
        length = max(len(nz), len(thump))
        return np.pad(nz, (0, length - len(nz)))[:length] + np.pad(thump, (0, length - len(thump)))[:length]

    if any(k in p for k in ("explosion", "boom", "blast", "destroy")):
        nz = _noise(dur * 0.9, sr, decay=3.5) * 0.9
        sub = _render(sweep(120, 35), dur * 0.8, sr, "sine",
                      attack=0.005, decay=0.3, sustain=0.3, release=0.4)
        length = max(len(nz), len(sub))
        return np.pad(nz, (0, length - len(nz)))[:length] + np.pad(sub, (0, length - len(sub)))[:length]

    if any(k in p for k in ("click", "ui", "select", "button", "confirm", "hover")):
        return _render(const(_midi_to_freq(96)), min(dur, 0.08), sr, "square",
                       attack=0.001, decay=0.1, sustain=0.3, release=0.03)

    if any(k in p for k in ("death", "game over", "lose", "fail")):
        notes = [72, 67, 64, 60]  # C5 G4 E4 C4
        parts = []
        step = min(0.22, dur / len(notes))
        for i, m in enumerate(notes):
            note = _render(const(_midi_to_freq(m)), step * 1.4, sr, "square",
                           attack=0.005, decay=0.15, sustain=0.4, release=0.15)
            parts.append((i * step, note))
        out = np.zeros(int(dur * sr), dtype=np.float32)
        for start_s, sig in parts:
            _place(out, sig, start_s, sr)
        return out

    if any(k in p for k in ("powerup", "power up", "level up", "upgrade")):
        notes = [72, 76, 79, 84]  # C5 E5 G5 C6
        step = min(0.12, dur / (len(notes) + 1))
        out = np.zeros(int(dur * sr), dtype=np.float32)
        for i, m in enumerate(notes):
            sig = _render(const(_midi_to_freq(m)), step * 1.6, sr, "square",
                          attack=0.003, decay=0.15, sustain=0.5, release=0.1)
            _place(out, sig, i * step, sr)
        return out

    if any(k in p for k in ("splash", "water", "swim")):
        return _noise(dur * 0.7, sr, decay=4.0) * 0.6

    if any(k in p for k in ("heal", "magic", "spell", "buff")):
        notes = [79, 84, 88]  # G5 C6 E6
        step = min(0.15, dur / (len(notes) + 1))
        out = np.zeros(int(dur * sr), dtype=np.float32)
        for i, m in enumerate(notes):
            f = _midi_to_freq(m)
            vib = lambda t, f=f: f * (1.0 + 0.01 * np.sin(2 * math.pi * 6.0 * t))
            sig = _render(vib, step * 1.8, sr, "sine",
                          attack=0.01, decay=0.2, sustain=0.6, release=0.3)
            _place(out, sig, i * step, sr)
        return out

    if any(k in p for k in ("step", "footstep", "walk")):
        return _noise(min(dur, 0.15), sr, decay=15.0) * 0.5

    # Default: pleasant two-note chime
    n1 = _render(const(_midi_to_freq(79)), 0.12, sr, "sine",
                 attack=0.005, decay=0.2, sustain=0.5, release=0.15)
    n2 = _render(const(_midi_to_freq(84)), min(dur * 0.6, 0.4), sr, "sine",
                 attack=0.005, decay=0.25, sustain=0.5, release=0.2)
    gap = np.zeros(int(0.03 * sr), dtype=np.float32)
    return np.concatenate([n1, gap, n2])


# ----------------------------------------------------------------------
# Music — simple chiptune loop generator
# ----------------------------------------------------------------------

def _music_loop(prompt: str, duration: float) -> np.ndarray:
    p = prompt.lower()
    sr = SAMPLE_RATE
    dur = max(2.0, min(60.0, duration))

    minor = any(k in p for k in ("dark", "tense", "horror", "sad", "battle",
                                 "aggressive", "epic", "minor"))
    fast = any(k in p for k in ("fast", "action", "intense", "energetic", "boss"))
    calm = any(k in p for k in ("calm", "chill", "relax", "ambient", "peaceful"))
    bpm = 132 if fast else (92 if calm else 112)
    beat = 60.0 / bpm
    bar = beat * 4.0

    prog = [0, 5, 3, 7] if minor else [0, 7, 5, 3]
    root_midi = 45 if minor else 48  # A2 / C3

    out = np.zeros(int(dur * sr), dtype=np.float32)

    t = 0.0
    bar_idx = 0
    while t < dur:
        chord_root = root_midi + prog[bar_idx % len(prog)]
        # Bass on each beat
        for b in range(4):
            note = chord_root - 12 if b % 2 == 0 else chord_root - 5
            if b == 3:
                note = chord_root + 7
            sig = _render(_const(_midi_to_freq(note)), beat * 0.9, sr, "tri",
                          attack=0.005, decay=0.1, sustain=0.7, release=0.15)
            _place(out, sig * 0.5, t + b * beat, sr)
        # Lead arpeggio: 8th notes cycling chord tones
        tones = [0, 7, 12, 16, 12, 7]
        steps = max(1, int(round(bar / (beat / 2))))
        for s in range(steps):
            note = chord_root + 12 + tones[s % len(tones)]
            sig = _render(_const(_midi_to_freq(note)), beat * 0.45, sr, "square",
                          attack=0.004, decay=0.12, sustain=0.35, release=0.08)
            _place(out, sig * 0.22, t + s * (beat / 2), sr)
        # Hat tick on offbeats
        for s in range(steps):
            if s % 2 == 1:
                _place(out, _noise(0.03, sr, decay=30.0) * 0.08, t + s * (beat / 2), sr)
        t += bar
        bar_idx += 1

    return _fade(_normalize(out, peak=0.55), sr, fade_s=0.08)


# ----------------------------------------------------------------------
# Providers
# ----------------------------------------------------------------------

class ProceduralAudioProvider(AudioProvider):
    """Free offline chiptune-style audio synthesis — no API key required."""

    name = "procedural"
    file_extension = ".wav"

    def generate(self, prompt: str, duration: float = 1.0, kind: str = "sfx",
                 seed: int = None) -> bytes:
        if kind == "music":
            sig = _music_loop(prompt, duration)
        else:
            sig = _sfx_recipe(prompt, duration)
        sig = _normalize(_fade(sig, SAMPLE_RATE, fade_s=0.01), peak=0.6)
        return _to_wav_bytes(sig)

    def is_available(self) -> bool:
        return True

    def describe(self) -> str:
        return "procedural chiptune synth (free, offline)"


class ElevenLabsAudioProvider(AudioProvider):
    """Audio generation via ElevenLabs sound-generation / music APIs."""

    name = "elevenlabs"
    file_extension = ".mp3"
    BASE_URL = "https://api.elevenlabs.io/v1"

    def __init__(self, api_key: str = "", model: str = ""):
        self.api_key = api_key
        self.model = model or ""

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "xi-api-key": self.api_key,
        }

    def generate(self, prompt: str, duration: float = 1.0, kind: str = "sfx",
                 seed: int = None) -> bytes:
        if kind == "music":
            url = f"{self.BASE_URL}/music"
            body = {
                "prompt": prompt,
                "music_length_ms": int(max(3.0, min(300.0, duration)) * 1000),
            }
        else:
            url = f"{self.BASE_URL}/sound-generation"
            body = {
                "text": prompt,
                "duration_seconds": round(max(0.5, min(30.0, duration)), 2),
            }
        if self.model:
            body["model_id"] = self.model

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            data = resp.read()
        if not data:
            raise RuntimeError("ElevenLabs returned empty audio")
        return data

    def is_available(self) -> bool:
        return bool(self.api_key)

    def describe(self) -> str:
        return "elevenlabs"

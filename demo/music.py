"""Writes a quiet, looping background track for the demo videos: a soft pad, a bass note, and a light pulse.

    uv run python demo/music.py demo/output/music.wav

The track is synthesized here, so it needs no download and has no license to track. Its 32 bars at 96 BPM last
80 seconds, and its first and last chord match, so `edit.py` can loop it under a longer video.
"""

import argparse
import wave
from pathlib import Path

import numpy as np

RATE = 44_100
BPM = 96
BEAT = 60 / BPM
BAR = 4 * BEAT
# A calm I–vi–IV–V in C major, one chord per two bars: (root MIDI note, chord tones above the root).
PROGRESSION = [(48, (0, 4, 7, 11)), (45, (0, 3, 7, 10)), (41, (0, 4, 7, 11)), (43, (0, 4, 7, 10))]


def _hz(note: float) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


def _pad(note: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(np.sin(2 * np.pi * _hz(note) * (1 + d) * t) for d in (-0.003, 0.0, 0.003)) / 3
    tone += 0.25 * np.sin(2 * np.pi * _hz(note + 12) * t)
    attack, release = int(1.2 * RATE), int(1.6 * RATE)
    env = np.ones_like(t)
    env[:attack] = np.linspace(0, 1, attack)
    env[-release:] = np.linspace(1, 0, release)
    return tone * env


def _pluck(note: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return np.sin(2 * np.pi * _hz(note) * t) * np.exp(-t * 7)


def track(bars: int = 32) -> np.ndarray:
    total = int(bars * BAR * RATE)
    mix = np.zeros(total + RATE * 2)
    for bar in range(0, bars, 2):
        root, tones = PROGRESSION[(bar // 2) % len(PROGRESSION)]
        start = int(bar * BAR * RATE)
        chord = sum(_pad(root + 12 + i, 2 * BAR + 1.0) for i in tones) / len(tones)
        mix[start : start + len(chord)] += 0.32 * chord
        bass = _pad(root - 12, 2 * BAR + 0.5)
        mix[start : start + len(bass)] += 0.22 * bass
        for beat in range(8):
            note = root + 24 + tones[(beat * 2) % len(tones)]
            pluck = _pluck(note, BEAT * 1.5)
            at = start + int(beat * BEAT * RATE)
            mix[at : at + len(pluck)] += 0.07 * pluck
    mix = mix[:total]
    # A soft room: two short echoes, then gentle limiting.
    for delay, gain in ((0.19, 0.25), (0.37, 0.12)):
        shift = int(delay * RATE)
        mix[shift:] += gain * mix[:-shift]
    mix = np.tanh(mix * 1.4) / np.tanh(1.4)
    return mix / max(np.abs(mix).max(), 1e-9) * 0.7


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    mono = track()
    stereo = np.stack([mono, np.roll(mono, int(0.012 * RATE))], axis=1)
    pcm = (stereo * 32767).astype("<i2")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


if __name__ == "__main__":
    main()

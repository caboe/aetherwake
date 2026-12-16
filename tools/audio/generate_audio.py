#!/usr/bin/env python3
"""AETHERWAKE — original procedural audio for docs/ASSET_SPEC.md §6.5.

Everything in assets/audio/ is synthesized from scratch with numpy in this
script (no external samples, no downloads).  All files are 48 kHz / 16-bit PCM;
music, the result stinger and ambience are stereo, SFX and vehicle loops are
mono.  Loops are rendered cyclically (events, reverb and delays wrap around the
loop point) so that sample N-1 flows into sample 0 without a click.

Usage:
    /opt/anaconda3/bin/python3 tools/audio/generate_audio.py             # build all + report + previews
    /opt/anaconda3/bin/python3 tools/audio/generate_audio.py --only music_title,sfx_gate_1
    /opt/anaconda3/bin/python3 tools/audio/generate_audio.py --report-only
    /opt/anaconda3/bin/python3 tools/audio/generate_audio.py --list
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import time
import traceback
import wave
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

# Note: the anaconda scipy build in this environment is binary-incompatible
# with the installed numpy (scipy 1.13.1 vs numpy 2.2.6), so all DSP including
# convolution reverb is implemented with numpy.fft.  No external samples or
# third-party audio libraries are used anywhere.

# ---------------------------------------------------------------------------
# Global configuration
# ---------------------------------------------------------------------------
SR = 48000
ROOT = Path(__file__).resolve().parents[2]
AUDIO_DIR = ROOT / "assets" / "audio"
REPORT_PATH = ROOT / "artifacts" / "reports" / "audio_report.json"
PREVIEW_DIR = ROOT / "artifacts" / "asset_previews"
PEAK_LIMIT_DBFS = -1.0
GENERATOR_VERSION = "1.0"

TAU = 2.0 * math.pi


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------
def db_to_lin(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def lin_to_db(x, floor: float = 1e-12):
    a = np.maximum(np.abs(np.asarray(x, dtype=np.float64)), floor)
    return 20.0 * np.log10(a)


def midi_to_hz(m: float) -> float:
    return 440.0 * 2.0 ** ((float(m) - 69.0) / 12.0)


def rms_of(x) -> float:
    a = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(a * a)))


def peak_of(x) -> float:
    return float(np.max(np.abs(x))) if np.size(x) else 0.0


def db_rms(x) -> float:
    return float(lin_to_db(rms_of(x)))


def db_peak(x) -> float:
    return float(lin_to_db(peak_of(x)))


def smoothstep(x):
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def tgrid(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.float64) / SR


def n_samples(seconds: float) -> int:
    return int(round(seconds * SR))


def env_asr(n: int, attack: float, release: float, hold: float | None = None) -> np.ndarray:
    """Smooth attack / sustain / release envelope, exactly zero at both ends."""
    t = np.arange(n, dtype=np.float64) / SR
    total = n / SR
    if hold is None:
        hold = max(0.0, total - attack - release)
    env = np.ones(n, dtype=np.float64)
    if attack > 0:
        env *= smoothstep(t / attack)
    if release > 0:
        env *= smoothstep((total - t) / release)
    return env


def env_exp(n: int, attack: float, tau: float, release: float = 0.02) -> np.ndarray:
    """Fast attack + exponential decay + tiny final release ramp to exact zero."""
    t = np.arange(n, dtype=np.float64) / SR
    env = (1.0 - np.exp(-t / max(attack, 1e-5))) * np.exp(-t / max(tau, 1e-5))
    if release > 0:
        env *= smoothstep(((n / SR) - t) / release)
    return env


def pan_gains(pan: float):
    """Constant-power pan, -1 = hard left, 0 = centre (0.707 each), +1 = hard right."""
    p = float(np.clip(pan, -1.0, 1.0))
    theta = (p + 1.0) * (math.pi / 4.0)
    return math.cos(theta), math.sin(theta)


# ---------------------------------------------------------------------------
# Spectral shaping helpers (zero-phase, FFT based; circular when requested)
# ---------------------------------------------------------------------------
def lp_H(f, fc: float, order: float = 2.0):
    return 1.0 / np.sqrt(1.0 + (np.asarray(f, dtype=np.float64) / fc) ** (2.0 * order))


def hp_H(f, fc: float, order: float = 2.0):
    r = np.maximum(np.asarray(f, dtype=np.float64), 0.0) / fc
    return (r ** order) / np.sqrt(1.0 + r ** (2.0 * order))


def bp_H(f, lo: float, hi: float, order: float = 2.0):
    return hp_H(f, lo, order) * lp_H(f, hi, order)


def peaking_H(f, fc: float, gain_db: float, q: float = 1.0):
    """Gentle bell EQ in the frequency domain (zero phase)."""
    f = np.maximum(np.asarray(f, dtype=np.float64), 1e-6)
    r = f / fc
    # resonant bump: 1 + (g-1) * bell
    g = db_to_lin(gain_db)
    bell = 1.0 / (1.0 + (q * (r - 1.0 / r)) ** 2)
    # narrower alternative around fc
    bell2 = np.exp(-0.5 * (np.log2(np.maximum(r, 1e-6)) * q * 1.7) ** 2)
    return 1.0 + (g - 1.0) * np.maximum(bell, bell2)


def apply_spectral(x, H_fn, circular: bool = False, pad_s: float = 0.25):
    """Zero-phase FFT filter.  circular=True keeps exact periodicity (for loops)."""
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 2:
        return np.stack(
            [apply_spectral(x[:, c], H_fn, circular, pad_s) for c in range(x.shape[1])], axis=1
        )
    n = len(x)
    if n == 0:
        return x
    if circular:
        M = n
    else:
        M = int(2 ** np.ceil(np.log2(n + max(256, int(pad_s * SR)))))
    X = np.fft.rfft(x, M)
    f = np.fft.rfftfreq(M, 1.0 / SR)
    y = np.fft.irfft(X * H_fn(f), M)
    return y[:n]


# ---------------------------------------------------------------------------
# Oscillators & noise
# ---------------------------------------------------------------------------
def _polyblep(ph, dt):
    y = np.zeros_like(ph)
    safe_dt = np.where(dt > 1e-12, dt, 1.0)
    m = ph < dt
    t = ph[m] / safe_dt[m]
    y[m] = t + t - t * t - 1.0
    m = ph > 1.0 - dt
    t = (ph[m] - 1.0) / safe_dt[m]
    y[m] = t * t + t + t + 1.0
    return y


def saw_blep(freq, n: int, phase0: float = 0.0):
    """Band-limited (PolyBLEP) sawtooth; freq scalar or per-sample array."""
    if np.isscalar(freq):
        dt = float(freq) / SR
        ph = (phase0 + np.arange(n, dtype=np.float64) * dt) % 1.0
        dt_arr = np.full(n, dt)
    else:
        dt_arr = np.asarray(freq, dtype=np.float64) / SR
        ph = (phase0 + np.cumsum(dt_arr)) % 1.0
    return 2.0 * ph - 1.0 - _polyblep(ph, dt_arr)


def square_blep(freq, n: int, phase0: float = 0.0, duty: float = 0.5):
    """Band-limited (PolyBLEP) pulse wave."""
    if np.isscalar(freq):
        dt = float(freq) / SR
        ph = (phase0 + np.arange(n, dtype=np.float64) * dt) % 1.0
        dt_arr = np.full(n, dt)
    else:
        dt_arr = np.asarray(freq, dtype=np.float64) / SR
        ph = (phase0 + np.cumsum(dt_arr)) % 1.0
    y = np.where(ph < duty, 1.0, -1.0)
    y += _polyblep(ph, dt_arr) - _polyblep((ph + (1.0 - duty)) % 1.0, dt_arr)
    return y


def glide_phase(freq_curve) -> np.ndarray:
    """Integrated phase in radians for a per-sample frequency curve (Hz)."""
    return TAU * np.cumsum(np.asarray(freq_curve, dtype=np.float64)) / SR


def additive_tone(freq, n: int, amps, phases=None, detune_cents: float = 0.0, rng=None):
    """Alias-free additive tone: amps[k-1] is the amplitude of harmonic k.

    freq may be a scalar (Hz) or a per-sample frequency curve.  Harmonic
    amplitudes can be any shape; harmonics above Nyquist are the caller's
    responsibility (amps are assumed to roll off).
    """
    amps = np.asarray(amps, dtype=np.float64)
    K = len(amps)
    if rng is not None:
        phases = rng.uniform(0.0, TAU, K)
    phases = np.zeros(K) if phases is None else np.asarray(phases, dtype=np.float64)
    scale = 2.0 ** (detune_cents / 1200.0)
    ks = np.arange(1, K + 1, dtype=np.float64)[:, None]
    if np.isscalar(freq):
        t = np.arange(n, dtype=np.float64) / SR
        f = float(freq) * scale
        y = np.sum(amps[:, None] * np.sin(TAU * ks * f * t[None, :] + phases[:, None]), axis=0)
    else:
        base = glide_phase(np.asarray(freq, dtype=np.float64) * scale)
        y = np.sum(amps[:, None] * np.sin(ks * base[None, :] + phases[:, None]), axis=0)
    return y


def fade_edges(x, fade_in_s: float = 0.0, fade_out_s: float = 0.0):
    x = np.asarray(x, dtype=np.float64).copy()
    n = x.shape[0]
    if fade_in_s > 0:
        m = min(n, int(fade_in_s * SR))
        if m > 0:
            r = smoothstep(np.arange(m) / m)
            x[:m] *= r[:, None] if x.ndim == 2 else r
    if fade_out_s > 0:
        m = min(n, int(fade_out_s * SR))
        if m > 0:
            r = smoothstep((m - 1 - np.arange(m)) / m)
            x[n - m:] *= r[:, None] if x.ndim == 2 else r
    return x


def fft_noise(n: int, lo: float | None, hi: float | None, seed: int,
              order: float = 2.0, tilt: float = 0.0) -> np.ndarray:
    """Unit-RMS band-limited noise which is exactly periodic over n samples."""
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(n)
    W = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    H = np.ones_like(f)
    if lo:
        r = np.maximum(f, 1e-9) / lo
        H *= (r ** order) / np.sqrt(1.0 + r ** (2.0 * order))
    if hi:
        r = np.maximum(f, 1e-9) / hi
        H *= 1.0 / np.sqrt(1.0 + r ** (2.0 * order))
    if tilt:
        H *= (np.maximum(f, 20.0) / 1000.0) ** tilt
    H[0] = 0.0
    y = np.fft.irfft(W * H, n)
    s = float(np.std(y))
    return y / (s if s > 0 else 1.0)


def moving_band_noise(n: int, fc, bw: float, seed: int = 0, order: float = 2.0) -> np.ndarray:
    """Band-limited noise whose centre frequency follows fc(t) (Hz, scalar or curve).

    Implemented as low-pass baseband noise heterodyned with cos(phi(t)), giving
    a clean, alias-free moving resonance for whooshes, risers and wind.
    """
    rng = np.random.default_rng(seed)
    fc_arr = np.broadcast_to(np.asarray(fc, dtype=np.float64), (n,))
    k = int(2.0 ** np.ceil(np.log2(n + 2048)))
    w = rng.standard_normal(k)
    W = np.fft.rfft(w)
    f = np.fft.rfftfreq(k, 1.0 / SR)
    base = np.fft.irfft(W * lp_H(f, max(bw, 5.0), order), k)[:n]
    base /= (float(np.std(base)) + 1e-12)
    return base * np.cos(glide_phase(fc_arr))


def fftconvolve(a, b) -> np.ndarray:
    """Full linear convolution via numpy.fft (replacement for scipy.signal.fftconvolve)."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    n = len(a) + len(b) - 1
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    nfft = 1 << int(math.ceil(math.log2(max(2, n))))
    y = np.fft.irfft(np.fft.rfft(a, nfft) * np.fft.rfft(b, nfft), nfft)
    return y[:n]


# ---------------------------------------------------------------------------
# Circular / placement helpers
# ---------------------------------------------------------------------------
def _add(dst, start: int, src, gain: float = 1.0, wrap: bool = False):
    N = dst.shape[0]
    n = src.shape[0]
    if n == 0:
        return
    start = int(start)
    if wrap:
        pos = start % N
        i = 0
        while i < n:
            step = min(N - pos, n - i)
            dst[pos:pos + step] += src[i:i + step] * gain
            i += step
            pos = 0
    else:
        a = max(0, -start)
        b = min(n, N - start)
        if b > a:
            dst[start + a:start + b] += src[a:b] * gain


def place_mono(buf, start: int, sig, gain: float = 1.0, wrap: bool = False, pan: float | None = None):
    """Place a mono signal into a mono or stereo buffer (optionally circular)."""
    sig = np.asarray(sig, dtype=np.float64)
    if buf.ndim == 2:
        gl, gr = pan_gains(0.0 if pan is None else pan)
        st = np.empty((len(sig), 2), dtype=np.float64)
        st[:, 0] = sig * gl
        st[:, 1] = sig * gr
        _add(buf, start, st, gain, wrap)
    else:
        _add(buf, start, sig, gain, wrap)


def place_stereo(buf, start: int, sig, gain: float = 1.0, wrap: bool = False):
    """Place a stereo signal into a stereo buffer (optionally circular)."""
    sig = np.asarray(sig, dtype=np.float64)
    if buf.ndim == 1:
        _add(buf, start, sig.mean(axis=1), gain, wrap)
    else:
        _add(buf, start, sig, gain, wrap)


# ---------------------------------------------------------------------------
# Reverb (synthetic impulse responses, mid-band unity-gain normalised)
# ---------------------------------------------------------------------------
def make_ir(dur: float = 2.8, predelay: float = 0.018, t60=(3.4, 2.4, 1.15),
            bands=(350.0, 2600.0), seed: int = 1, channels: int = 2,
            hp: float = 150.0, lp: float = 9000.0, early: float = 0.28,
            attack_ms: float = 8.0) -> np.ndarray:
    """Synthesize a smooth hall/plate impulse response (stereo or mono).

    Three noise bands with independent T60 (lows ring longest) + a few early
    reflections.  Each channel is normalized to unity mid-band power gain
    (180 Hz - 5 kHz), so convolving a signal and mixing the result at gain g
    yields a wet/dry ratio of roughly g for music, chimes and noise.
    """
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(seed)

    def one(seed_off: int) -> np.ndarray:
        r = np.random.default_rng(seed * 7919 + seed_off * 104729 + 17)
        w = r.standard_normal(n)
        W = np.fft.rfft(w)
        f = np.fft.rfftfreq(n, 1.0 / SR)
        low = np.fft.irfft(W * (hp_H(f, hp, 2.0) * lp_H(f, bands[0], 1.0)), n)
        mid = np.fft.irfft(W * (hp_H(f, bands[0], 1.0) * lp_H(f, bands[1], 1.0)), n)
        high = np.fft.irfft(W * (hp_H(f, bands[1], 1.0) * lp_H(f, lp, 2.0)), n)
        y = (low * np.exp(-6.907755 * t / t60[0])
             + mid * np.exp(-6.907755 * t / t60[1])
             + high * np.exp(-6.907755 * t / t60[2]))
        # diffuse onset: short smooth rise so the tail blooms instead of clicking
        rise = max(1, int(attack_ms * 1e-3 * SR))
        y[:rise] *= smoothstep(np.arange(rise) / rise)
        # early reflections
        if early > 0:
            for _ in range(7):
                d = r.uniform(0.006, 0.055)
                g = r.uniform(0.08, 0.30) * early * r.choice([-1.0, 1.0])
                m = min(n - 1, int(d * SR))
                y[m] += g
        # gentle fade-out over the last 8% to guarantee a clean tail
        fo = max(1, int(0.08 * n))
        y[-fo:] *= smoothstep(np.arange(fo - 1, -1, -1) / fo)
        nfft = 1 << int(math.ceil(math.log2(n + 1024)))
        H = np.fft.rfft(y, nfft)
        fgrid = np.fft.rfftfreq(nfft, 1.0 / SR)
        band = (fgrid >= 180.0) & (fgrid <= 5000.0)
        gain = math.sqrt(float(np.mean(np.abs(H[band]) ** 2)))
        return y / (gain if gain > 0 else 1.0)

    chans = [one(c) for c in range(channels)]
    ir = np.stack(chans, axis=1) if channels > 1 else chans[0]
    if predelay > 0:
        pad = np.zeros((int(predelay * SR),) + ir.shape[1:], dtype=np.float64)
        ir = np.concatenate([pad, ir], axis=0)
    return ir


def reverb_circular(stereo, ir, gain: float = 1.0):
    """Circular (wrap-around) convolution reverb for loop material."""
    stereo = np.asarray(stereo, dtype=np.float64)
    N = stereo.shape[0]
    out = np.empty_like(stereo)
    for c in range(stereo.shape[1]):
        ic = c if (ir.ndim == 2 and ir.shape[1] > 1) else 0
        y = fftconvolve(stereo[:, c], ir[:, ic])
        out[:, c] = y[:N]
        if len(y) > N:
            _add(out[:, c], 0, y[N:], 1.0)
    return out * gain


def reverb_mono(dry, ir_mono, out_len: int, gain: float = 1.0, wrap: bool = False, start: int = 0):
    """Convolve a mono dry signal with an IR and return out_len samples (or wrap into loop)."""
    y = fftconvolve(np.asarray(dry, dtype=np.float64), ir_mono)
    if wrap:
        buf = np.zeros(out_len, dtype=np.float64)
        _add(buf, start, y, gain, wrap=True)
        return buf
    if len(y) < out_len:
        y = np.pad(y, (0, out_len - len(y)))
    return y[:out_len] * gain


def reverb_linear(stereo, ir, out_len: int | None = None):
    """Non-circular convolution reverb for one-shot stereo material (stinger)."""
    stereo = np.asarray(stereo, dtype=np.float64)
    n = stereo.shape[0] if out_len is None else out_len
    out = np.zeros((n, stereo.shape[1]), dtype=np.float64)
    for c in range(stereo.shape[1]):
        ic = c if (ir.ndim == 2 and ir.shape[1] > 1) else 0
        y = fftconvolve(stereo[:, c], ir[:, ic])
        m = min(n, len(y))
        out[:m, c] = y[:m]
    return out


def _layer_mix(layers, n: int):
    """Sum (name, signal, target_rms_db) layers, each normalised to its target RMS."""
    out = np.zeros((n, 2), dtype=np.float64) if any(np.asarray(s).ndim == 2 for _, s, _ in layers) else np.zeros(n, dtype=np.float64)
    for name, sig, target_db in layers:
        sig = np.asarray(sig, dtype=np.float64)
        if sig.ndim == 1 and out.ndim == 2:
            sig = np.stack([sig, sig], axis=1)
        raw = db_rms(sig)
        if raw < -120:
            print(f"      layer {name:10s} empty")
            continue
        out += sig * db_to_lin(target_db - raw)
    return out


# ---------------------------------------------------------------------------
# Circular delay, sidechain, periodic envelopes
# ---------------------------------------------------------------------------
def delay_circular(stereo, delay_s: float, feedback: float = 0.35, taps: int = 4,
                   wet: float = 0.3, cross: float = 0.7):
    """Ping-pong style feedback delay that wraps around the loop boundary."""
    stereo = np.asarray(stereo, dtype=np.float64)
    d = int(round(delay_s * SR))
    out = stereo.copy()
    for k in range(1, taps + 1):
        tap = np.roll(stereo, k * d, axis=0)
        if k % 2 == 1:
            tap = cross * tap[:, ::-1] + (1.0 - cross) * tap
        out += (wet * (feedback ** (k - 1))) * tap
    return out


def delay_mono(x, delay_s: float, feedback: float = 0.3, taps: int = 3, wet: float = 0.25):
    """Non-circular feedback delay for mono one-shots."""
    x = np.asarray(x, dtype=np.float64)
    out = x.copy()
    d = int(round(delay_s * SR))
    for k in range(1, taps + 1):
        sh = np.zeros_like(x)
        if k * d < len(x):
            sh[k * d:] = x[:len(x) - k * d]
        out += (wet * feedback ** (k - 1)) * sh
    return out


def sidechain_curve(N: int, kick_times, depth: float = 0.5, tau: float = 0.11) -> np.ndarray:
    """Periodic ducking envelope (1.0 = no ducking) derived from kick positions."""
    red = np.zeros(N, dtype=np.float64)
    m = int(min(N, 8.0 * tau * SR))
    ts = np.arange(m, dtype=np.float64) / SR
    shape = depth * np.exp(-ts / tau)
    for tk in kick_times:
        d = int(round(tk * SR)) % N
        idx = (d + np.arange(m)) % N
        red[idx] = np.maximum(red[idx], shape)
    return 1.0 - red


def periodic_swell(N: int, t0: float, rise: float = 1.4, fall: float = 3.0,
                   power: float = 1.0) -> np.ndarray:
    """Periodic asymmetric wave/swell envelope: rises over 'rise', decays with tau 'fall'."""
    dt = ((np.arange(N, dtype=np.float64) - t0 * SR) % N) / SR
    up = 0.5 - 0.5 * np.cos(np.pi * np.clip(dt / rise, 0.0, 1.0))
    down = np.exp(-np.maximum(dt - rise, 0.0) / fall)
    env = np.where(dt < rise, up, down)
    return env ** power


def periodic_lfo(N: int, rate_hz: float, phase: float = 0.0, shape: str = "sine",
                 depth: float = 1.0, offset: float = 0.0) -> np.ndarray:
    """Periodic LFO; rate_hz is snapped to an integer number of cycles per loop."""
    cycles = max(1, int(round(rate_hz * N / SR)))
    ph = TAU * cycles * np.arange(N, dtype=np.float64) / N + phase
    if shape == "sine":
        w = np.sin(ph)
    elif shape == "tri":
        w = 2.0 / np.pi * np.arcsin(np.sin(ph))
    else:
        w = np.sin(ph)
    return offset + depth * w


# ---------------------------------------------------------------------------
# Mastering / WAV IO
# ---------------------------------------------------------------------------
def soft_clip(x, ceiling: float, knee: float = 0.82):
    """Smooth linked-stereo soft peak limiter (memoryless, preserves loop periodicity)."""
    x = np.asarray(x, dtype=np.float64)
    a = np.max(np.abs(x), axis=1) if x.ndim == 2 else np.abs(x)
    k = ceiling * knee
    over = a > k
    if not np.any(over):
        return x.copy()
    span = ceiling - k
    shrunk = k + span * np.tanh((a - k) / span)
    red = np.where(over, shrunk / np.maximum(a, 1e-12), 1.0)
    return x * (red[:, None] if x.ndim == 2 else red)


def master(x, peak_db: float = -1.5, rms_db: float | None = None, loop: bool = False,
           hp_hz: float | None = 28.0, lp_hz: float | None = None,
           knee: float = 0.82, info: dict | None = None,
           peaks: list[tuple[float, float, float]] | None = None):
    """DC removal, gentle spectral cleanup, peak target and optional RMS target.

    peak_db is a ceiling.  If rms_db is given, the signal is driven into a smooth
    tanh soft-knee limiter until its RMS reaches the target while the peak stays
    below the ceiling (the actual peak may land slightly below peak_db).
    """
    x = np.asarray(x, dtype=np.float64)
    x = x - np.mean(x, axis=0, keepdims=True)
    if hp_hz or lp_hz:
        def H(f):
            h = np.ones_like(f)
            if hp_hz:
                h = h * hp_H(f, hp_hz, 2.0)
            if lp_hz:
                h = h * lp_H(f, lp_hz, 2.0)
            if peaks:
                for fc, gdb, q in peaks:
                    h = h * peaking_H(f, fc, gdb, q)
            return h
        x = apply_spectral(x, H, circular=loop, pad_s=0.15)
        x = x - np.mean(x, axis=0, keepdims=True)
    P = db_to_lin(peak_db)
    pk = peak_of(x)
    if pk > 0:
        x = x * (P / pk)
    pre_rms = db_rms(x)
    limited_fraction = 0.0
    if rms_db is not None:
        R = db_to_lin(rms_db)
        g = 1.0
        for _ in range(12):
            y = soft_clip(x * g, P, knee=knee)
            r = rms_of(y)
            if r <= 0:
                break
            ratio = R / r
            if abs(ratio - 1.0) < 0.008:
                break
            g *= ratio
        x = soft_clip(x * g, P, knee=knee)
        a_eff = np.max(np.abs(x), axis=1) if x.ndim == 2 else np.abs(x)
        limited_fraction = float(np.mean(a_eff > P * knee))
    else:
        pk = peak_of(x)
        if pk > 0:
            x = x * (P / pk)
    if info is not None:
        info.update({
            "pre_normalize_rms_dbfs": round(pre_rms, 2),
            "limited_fraction": round(limited_fraction, 5),
        })
    return x


def write_wav(path: Path, samples, channels: int, dither: bool = True, seed: int = 1234):
    """Write 48 kHz / 16-bit PCM WAV with TPDF dither."""
    x = np.asarray(samples, dtype=np.float64)
    if channels == 1:
        assert x.ndim == 1, "mono buffer expected"
    else:
        assert x.ndim == 2 and x.shape[1] == channels, "stereo buffer expected"
    scaled = x * 32767.0
    if dither:
        rng = np.random.default_rng(seed)
        scaled = scaled + (rng.random(scaled.shape) - rng.random(scaled.shape))
    pcm = np.clip(np.round(scaled), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return int(pcm.shape[0])


def read_wav(path: Path):
    """Read a PCM WAV file and return (samples float64, sample_rate, channels, sampwidth)."""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    if sw != 2:
        raise ValueError(f"unexpected sample width {sw} in {path}")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch)
    return data, sr, ch, sw


# ---------------------------------------------------------------------------
# Asset registry
# ---------------------------------------------------------------------------
BUILDERS: dict[str, dict] = {}


def asset(filename: str, category: str, channels: int, loop: bool,
          dur_range: tuple[float, float], peak_db: float, rms_db: float | None = None,
          notes: str = "", **extra):
    """Register a builder function for one WAV deliverable."""
    def deco(fn):
        BUILDERS[filename] = {
            "fn": fn,
            "category": category,
            "channels": channels,
            "loop": loop,
            "dur_range": dur_range,
            "peak_db": peak_db,
            "rms_db": rms_db,
            "notes": notes,
            **extra,
        }
        return fn
    return deco


# ============================================================================
# ASSET BUILDERS
# ============================================================================

# ---------------------------------------------------------------------------
# Signature voices shared across music, ambience and SFX
# ---------------------------------------------------------------------------
def glass_chime(freq: float, dur: float = 1.4, vel: float = 1.0, bright: float = 1.0,
                decay: float = 0.75, seed: int = 0, attack: float = 0.0035,
                detune: float = 3.0, lp: float = 10500.0, release: float | None = None):
    """Glassy bell / chime: FM strike + inharmonic glass partials + beating twin.

    This is the signature 'future crystal' timbre used for gates, lap, finish,
    record, ring and the bell layers of the title music.  Returns mono, peak = vel.
    """
    n = n_samples(dur)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    tau = decay
    base = np.sin(TAU * freq * t)
    h2 = 0.22 * np.sin(TAU * 2.0 * freq * t + 0.4) * np.exp(-t / (tau * 0.55))
    h3 = 0.10 * np.sin(TAU * 3.0 * freq * t + 1.1) * np.exp(-t / (tau * 0.38))
    part = np.zeros(n, dtype=np.float64)
    for ratio, amp, dmul in ((2.0, 0.30, 0.55), (2.99, 0.14, 0.42), (4.03, 0.085, 0.32),
                             (5.42, 0.05, 0.24), (6.79, 0.03, 0.18)):
        if freq * ratio < 0.42 * SR:
            part += amp * np.sin(TAU * freq * ratio * t + rng.uniform(0.0, TAU)) * np.exp(-t / (tau * dmul))
    mod = np.sin(TAU * freq * 3.5 * t + 0.2)
    idx = bright * (0.85 * np.exp(-t / 0.028) + 0.22 * np.exp(-t / 0.11))
    fm_part = np.sin(TAU * freq * t + idx * mod) * np.exp(-t / (tau * 0.80))
    twin = 0.30 * np.sin(TAU * freq * 2.0 ** (detune / 1200.0) * t + 0.9) * np.exp(-t / (tau * 1.05))
    body = 0.85 * base + h2 + h3 + part + 0.45 * fm_part + twin
    env = (1.0 - np.exp(-t / attack)) * np.exp(-t / tau)
    y = body * env
    tn = min(n, n_samples(0.02))
    tk = tgrid(tn)
    y[:tn] += fft_noise(tn, 2500.0, 7000.0, seed + 7) * np.exp(-tk / 0.0035) * 0.05
    y = apply_spectral(y, lambda f: lp_H(f, lp, 2.0) * hp_H(f, 140.0, 2.0), pad_s=0.05)
    rel = min(0.15, 0.25 * dur) if release is None else release
    y = fade_edges(y, 0.0, rel)
    return y / (peak_of(y) + 1e-9) * vel


def glass_pluck(freq: float, dur: float = 0.95, vel: float = 1.0, decay: float = 0.34,
                bright: float = 1.0, seed: int = 0, attack: float = 0.0035,
                inharm: float = 0.0, lp: float = 9000.0):
    """Glassy additive pluck (bright attack, mellow tail) for arpeggios."""
    n = n_samples(dur)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    y = np.zeros(n, dtype=np.float64)
    for k in range(1, 11):
        fk = freq * k * (1.0 + inharm * k * k * 0.00025)
        if fk > 0.42 * SR:
            break
        amp = (1.0 / k ** 1.45) * (1.0 if k == 1 else (0.55 + 0.45 * bright))
        tk = decay / (1.0 + 0.62 * (k - 1))
        y += amp * np.sin(TAU * fk * t + rng.uniform(0.0, 0.4)) * np.exp(-t / tk)
    idx = 0.65 * bright * np.exp(-t / 0.028)
    y += 0.34 * np.sin(TAU * freq * t + idx * np.sin(TAU * 2.0 * freq * t + 0.3)) * np.exp(-t / (decay * 0.6))
    y *= 1.0 - np.exp(-t / attack)
    y = apply_spectral(y, lambda f: lp_H(f, lp, 2.0) * hp_H(f, 150.0, 2.0), pad_s=0.06)
    y = fade_edges(y, 0.0, min(0.08, dur * 0.3))
    return y / (peak_of(y) + 1e-9) * vel


def soft_kick(dur: float = 0.5, f_start: float = 62.0, f_end: float = 43.0,
              pitch_tau: float = 0.05, decay: float = 0.15, click: float = 0.1,
              seed: int = 0, drive: float = 1.0, lp: float = 900.0):
    """Rounded sine kick with pitch drop; soft by default, punchy with drive/lp."""
    n = n_samples(dur)
    t = tgrid(n)
    f = f_end + (f_start - f_end) * np.exp(-t / pitch_tau)
    env = (1.0 - np.exp(-t / 0.003)) * np.exp(-t / decay)
    y = np.sin(glide_phase(f)) * env
    if drive != 1.0:
        y = np.tanh(y * drive) / np.tanh(drive)
    tn = min(n, n_samples(0.03))
    tk = tgrid(tn)
    y[:tn] += fft_noise(tn, 900.0, 3200.0, seed + 11) * np.exp(-tk / 0.003) * click
    y = apply_spectral(y, lambda fr: lp_H(fr, lp, 2.0) * hp_H(fr, 32.0, 2.0), pad_s=0.05)
    y = fade_edges(y, 0.0, min(0.06, dur * 0.25))
    return y / (peak_of(y) + 1e-9)


def shaker(dur: float = 0.13, attack: float = 0.012, decay: float = 0.048,
           lo: float = 4800.0, hi: float = 11500.0, seed: int = 0):
    """Soft airy shaker / brush stroke."""
    n = n_samples(dur)
    t = tgrid(n)
    nz = fft_noise(n, lo, hi, seed, order=1.8)
    env = (1.0 - np.exp(-t / attack)) * np.exp(-t / decay)
    y = fade_edges(nz * env, 0.0, 0.025)
    return y / (peak_of(y) + 1e-9)


def brush(dur: float = 0.24, decay: float = 0.07, seed: int = 0):
    """Very soft brush/snare-like noise sweep for the calm title pulse."""
    n = n_samples(dur)
    t = tgrid(n)
    nz = fft_noise(n, 1200.0, 4200.0, seed, order=1.8)
    env = (1.0 - np.exp(-t / 0.012)) * np.exp(-t / decay)
    y = fade_edges(nz * env, 0.0, 0.035)
    return y / (peak_of(y) + 1e-9)


# ============================================================================
# MUSIC
# ============================================================================
TITLE_BPM = 80.0
RACE_BPM = 120.0
TITLE_BEAT = 60.0 / TITLE_BPM           # 0.75 s
TITLE_BAR = 4.0 * TITLE_BEAT            # 3.0 s
TITLE_BLOCK = 2.0 * TITLE_BAR           # 6.0 s (one chord, two bars)
TITLE_PROG = ["D", "Bm", "G", "A"] * 3  # 12 blocks = 24 bars = 72 s
TITLE_CHORDS = {
    "D":  dict(bass=38, pad=[50, 57, 66, 73, 76], air=[74, 78, 81, 85], arp=[74, 76, 78, 81, 85, 88]),
    "Bm": dict(bass=35, pad=[47, 54, 57, 62, 64], air=[71, 74, 78, 81], arp=[71, 74, 76, 78, 81, 83]),
    "G":  dict(bass=31, pad=[43, 50, 57, 59, 66], air=[71, 76, 79, 83], arp=[71, 74, 76, 79, 81, 86]),
    "A":  dict(bass=33, pad=[45, 52, 59, 61, 66], air=[73, 76, 78, 81], arp=[69, 73, 76, 78, 81, 83]),
}


def _title_pad_chord(midis, dur: float, cutoff: float, attack: float = 1.35,
                     release: float = 2.6, voices: int = 5, detune: float = 9.0,
                     seed: int = 0):
    """Lush detuned-saw pad chord, stereo, gently low-passed and warm."""
    n = n_samples(dur + release)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    L = np.zeros(n, dtype=np.float64)
    R = np.zeros(n, dtype=np.float64)
    for m in midis:
        f = midi_to_hz(m)
        for v in range(voices):
            spread = (2.0 * v / (voices - 1) - 1.0) if voices > 1 else 0.0
            det = detune * spread + rng.uniform(-1.2, 1.2)
            fv = f * 2.0 ** (det / 1200.0)
            w = saw_blep(fv, n, rng.uniform(0.0, 1.0))
            va = 0.72 if abs(spread) > 0.9 else 1.0
            pan = float(np.clip(0.82 * spread + rng.uniform(-0.06, 0.06), -1.0, 1.0))
            gl, gr = pan_gains(pan)
            L += va * gl * w
            R += va * gr * w
        sw = 0.55 * np.sin(TAU * f * t + rng.uniform(0.0, TAU))
        L += 0.35 * sw
        R += 0.35 * sw
    env = env_asr(n, attack, release)
    st = np.stack([L, R], axis=1) * env[:, None]
    st = apply_spectral(
        st,
        lambda fr: lp_H(fr, cutoff, 2.0) * hp_H(fr, 95.0, 2.0) * peaking_H(fr, 360.0, 0.8, 0.9),
        pad_s=0.3,
    )
    return st / math.sqrt(len(midis) * voices)


def _title_air_pad(midis, dur: float, attack: float = 1.8, release: float = 2.9,
                   seed: int = 0):
    """Ethereal glass-choir layer: slow vibrato sine stacks with gentle drift."""
    n = n_samples(dur + release)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    out = np.zeros((n, 2), dtype=np.float64)
    for m in midis:
        f0 = midi_to_hz(m)
        for det, pan in ((5.0, 0.55), (-5.0, -0.55)):
            vib = 0.0032 * np.sin(TAU * 4.7 * t + rng.uniform(0.0, TAU))
            drift = 0.0018 * np.sin(TAU * rng.uniform(0.18, 0.30) * t + rng.uniform(0.0, TAU))
            f_inst = f0 * 2.0 ** (det / 1200.0) * (1.0 + vib + drift)
            tone = additive_tone(f_inst, n, [1.0, 0.30, 0.15, 0.08, 0.04], rng=rng)
            trem = 0.82 + 0.18 * np.sin(TAU * rng.uniform(0.22, 0.38) * t + rng.uniform(0.0, TAU))
            gl, gr = pan_gains(pan * rng.uniform(0.65, 1.0))
            w = tone * trem
            out[:, 0] += gl * w
            out[:, 1] += gr * w
    out *= env_asr(n, attack, release)[:, None]
    out = apply_spectral(
        out,
        lambda f: bp_H(f, 260.0, 6500.0, 1.8) * peaking_H(f, 1400.0, 2.5, 1.2),
        pad_s=0.3,
    )
    return out / math.sqrt(len(midis) * 2.0)


def _title_bass_sustain(freq: float, dur: float, seed: int = 0):
    n = n_samples(dur)
    t = tgrid(n)
    tone = additive_tone(freq, n, [1.0, 0.34, 0.16, 0.07, 0.03], rng=np.random.default_rng(seed))
    tone *= 0.88 + 0.12 * np.sin(TAU * 0.5 * t + seed * 0.7)
    y = tone * env_asr(n, 0.5, 1.3)
    y = apply_spectral(y, lambda fr: lp_H(fr, 420.0, 2.0) * hp_H(fr, 28.0, 2.0), pad_s=0.1)
    return y


def _title_bass_pluck(freq: float, vel: float = 1.0, dur: float = 0.9, seed: int = 0):
    n = n_samples(dur)
    t = tgrid(n)
    tone = additive_tone(freq, n, [1.0, 0.42, 0.22, 0.11, 0.05], rng=np.random.default_rng(seed))
    env = (1.0 - np.exp(-t / 0.012)) * np.exp(-t / 0.24)
    y = tone * env
    tn = min(n, n_samples(0.02))
    y[:tn] += fft_noise(tn, 150.0, 900.0, seed + 5) * np.exp(-tgrid(tn) / 0.004) * 0.12
    y = apply_spectral(y, lambda fr: lp_H(fr, 420.0, 2.0) * hp_H(fr, 28.0, 2.0), pad_s=0.06)
    y = fade_edges(y, 0.0, 0.12)
    return y / (peak_of(y) + 1e-9) * vel


def _title_lead_note(freq: float, dur_s: float, vel: float = 1.0, seed: int = 0):
    """Soft glass-flute lead: additive harmonics + light saw warmth + breath, stereo."""
    total = dur_s + 0.62
    n = n_samples(total)
    t = tgrid(n)
    out = np.zeros((n, 2), dtype=np.float64)
    for det, pan, rseed in ((4.0, 0.28, seed + 1), (-4.0, -0.28, seed + 2)):
        f0 = freq * 2.0 ** (det / 1200.0)
        vib = 0.0055 * smoothstep((t - 0.18) / 0.45)
        f_inst = f0 * (1.0 + vib * np.sin(TAU * 5.1 * t + 0.35) + 0.0014 * np.sin(TAU * 0.63 * t + 1.0))
        base = glide_phase(f_inst)
        tone = (np.sin(base) + 0.36 * np.sin(2.0 * base + 0.2) + 0.16 * np.sin(3.0 * base + 0.6)
                + 0.07 * np.sin(4.0 * base + 1.0) + 0.03 * np.sin(5.0 * base + 1.4))
        y = tone + 0.17 * saw_blep(f_inst, n, phase0=0.13)
        env = env_asr(n, 0.09, 0.6)
        breath = fft_noise(n, 1100.0, 5000.0, rseed) * 0.05
        y = (y + breath) * env
        gl, gr = pan_gains(pan)
        out[:, 0] += y * gl
        out[:, 1] += y * gr
    out = apply_spectral(out, lambda f: lp_H(f, 4300.0, 2.0) * hp_H(f, 180.0, 2.0), pad_s=0.12)
    return out * vel


TITLE_LEAD_A = [
    # D (block 0)
    (0, 0.0, 2.0, 78, 0.90), (0, 2.0, 0.75, 76, 0.72), (0, 2.75, 0.75, 74, 0.74),
    (0, 3.5, 1.5, 69, 0.80), (0, 5.0, 0.75, 73, 0.74), (0, 5.75, 0.75, 76, 0.76), (0, 6.5, 1.5, 78, 0.85),
    # Bm (block 1)
    (1, 0.0, 2.0, 81, 0.90), (1, 2.0, 1.0, 78, 0.78), (1, 3.0, 1.0, 76, 0.76),
    (1, 4.0, 1.5, 74, 0.80), (1, 5.5, 1.0, 78, 0.78), (1, 6.5, 1.5, 81, 0.85),
    # G (block 2)
    (2, 0.0, 2.0, 83, 0.92), (2, 2.0, 1.0, 81, 0.80), (2, 3.0, 1.0, 79, 0.78),
    (2, 4.0, 1.5, 78, 0.82), (2, 5.5, 1.0, 74, 0.76), (2, 6.5, 1.5, 76, 0.82),
    # A (block 3)
    (3, 0.0, 1.5, 76, 0.84), (3, 1.5, 0.5, 78, 0.70), (3, 2.0, 0.5, 76, 0.70),
    (3, 2.5, 2.0, 73, 0.84), (3, 4.5, 1.0, 69, 0.74), (3, 5.5, 1.0, 71, 0.76), (3, 6.5, 1.5, 76, 0.85),
]
TITLE_LEAD_B = [
    # D (block 0) - lifted variation
    (0, 0.0, 1.5, 81, 0.92), (0, 1.5, 0.5, 78, 0.74), (0, 2.0, 0.75, 76, 0.76), (0, 2.75, 0.75, 78, 0.78),
    (0, 3.5, 1.5, 74, 0.82), (0, 5.0, 0.75, 76, 0.76), (0, 5.75, 0.75, 78, 0.78), (0, 6.5, 1.5, 81, 0.90),
    # Bm (block 1)
    (1, 0.0, 1.5, 83, 0.94), (1, 1.5, 0.75, 81, 0.80), (1, 2.25, 0.75, 78, 0.78),
    (1, 3.0, 1.5, 76, 0.82), (1, 4.5, 0.75, 74, 0.76), (1, 5.25, 0.75, 78, 0.80), (1, 6.0, 2.0, 81, 0.88),
    # G (block 2)
    (2, 0.0, 1.0, 81, 0.86), (2, 1.0, 1.5, 83, 0.92), (2, 2.5, 0.75, 81, 0.80), (2, 3.25, 0.75, 79, 0.78),
    (2, 4.0, 1.5, 78, 0.84), (2, 5.5, 0.75, 76, 0.76), (2, 6.25, 0.75, 74, 0.76), (2, 7.0, 1.0, 78, 0.82),
    # A (block 3)
    (3, 0.0, 1.5, 76, 0.86), (3, 1.5, 0.5, 78, 0.74), (3, 2.0, 1.0, 81, 0.84), (3, 3.0, 1.0, 83, 0.90),
    (3, 4.0, 1.0, 81, 0.86), (3, 5.0, 1.0, 78, 0.82), (3, 6.0, 2.0, 76, 0.86),
]


@asset("music_title.wav", "music", 2, True, (60.0, 80.0), peak_db=-1.6, rms_db=-18.0,
       notes="Ruhiger, ätherischer Titel-Loop: 24 Takte 4/4 @ 80 BPM (72,0 s), D-Dur / B-Moll "
             "(Dmaj9 - Bm11 - Gmaj9 - A6/9), drei Steigerungsdurchgänge mit warmen Supersaw-Pads, "
             "Glas-Chor, sanften Glas-Arpeggien, Glocken, Flöten-Lead, weichem Bass und zartem "
             "Percussion-Puls; Hall + Ping-Pong-Delay, Loop-Punkt zyklisch gerendert.",
       bpm=TITLE_BPM, key="D major / B minor", bars=24)
def build_music_title():
    N = n_samples(24 * TITLE_BAR)  # 3,456,000 samples = 72.0 s
    rng = np.random.default_rng(20260616)

    # ---------------- warm pad + air pad + bass ----------------
    pad_bus = np.zeros((N, 2), dtype=np.float64)
    air_bus = np.zeros((N, 2), dtype=np.float64)
    bass_bus = np.zeros((N, 2), dtype=np.float64)
    for b, ch in enumerate(TITLE_PROG):
        t0 = b * TITLE_BLOCK
        p = b // 4
        cd = TITLE_CHORDS[ch]
        cutoff = (1180.0, 1550.0, 2050.0)[p]
        if ch == "D":
            cutoff *= 1.06
        elif ch == "A":
            cutoff *= 1.16
        pad = _title_pad_chord(cd["pad"], TITLE_BLOCK, cutoff, attack=1.35, release=2.6,
                               voices=5, detune=9.0, seed=100 + b)
        place_stereo(pad_bus, n_samples(t0), pad, wrap=True)
        air = _title_air_pad(cd["air"], TITLE_BLOCK, attack=1.8, release=2.9, seed=200 + b)
        place_stereo(air_bus, n_samples(t0), air, wrap=True)
        # bass: sustained root + gentle plucks in passes 2 and 3
        root = cd["bass"]
        sus = _title_bass_sustain(midi_to_hz(root), TITLE_BLOCK + 1.0, seed=300 + b)
        place_mono(bass_bus, n_samples(t0), sus, wrap=True, pan=0.0)
        if p >= 1:
            for bar_i in range(2):
                bar_t = t0 + bar_i * TITLE_BAR
                hits = [(0.0, 0, 0.95), (2.0, 0, 0.72)]
                if p == 2:
                    hits += [(3.0, 0, 0.62), (3.5, 7, 0.45)]
                for beat_i, semi, vel in hits:
                    pl = _title_bass_pluck(midi_to_hz(root + semi), vel=vel, dur=0.9, seed=400 + b * 10 + bar_i)
                    place_mono(bass_bus, n_samples(bar_t + beat_i * TITLE_BEAT), pl, wrap=True, pan=0.0)

    # ---------------- arpeggios ----------------
    arp_bus = np.zeros((N, 2), dtype=np.float64)
    P8 = [0, 2, 3, 4, 3, 2, 3, 1, 0, 2, 4, 3, 5, 4, 3, 2]
    P16 = [0, 2, 4, 2, 3, 5, 3, 2, 0, 2, 4, 2, 5, 4, 3, 1,
           0, 2, 4, 3, 5, 4, 3, 2, 1, 2, 3, 4, 5, 4, 3, 2]
    for b, ch in enumerate(TITLE_PROG):
        p = b // 4
        if p == 0 and b < 2:
            continue  # dawn: pad + bells only for the first 12 s
        t0 = b * TITLE_BLOCK
        pool = TITLE_CHORDS[ch]["arp"]
        if p <= 1:
            for step, idx in enumerate(P8):
                vel = 0.74 if step % 2 == 0 else 0.54
                if step in (0, 8):
                    vel += 0.10
                vel *= rng.uniform(0.9, 1.08)
                note = glass_pluck(midi_to_hz(pool[idx]), dur=0.95, decay=0.36, bright=0.98,
                                   seed=5000 + b * 100 + step)
                pan = 0.30 * math.sin(step * 1.7)
                place_mono(arp_bus, n_samples(t0 + step * 0.375 + rng.uniform(-0.004, 0.004)),
                           note, gain=vel, wrap=True, pan=pan)
        else:
            for step, idx in enumerate(P16):
                acc = 1.0 if step % 4 == 0 else (0.78 if step % 2 == 0 else 0.58)
                vel = acc * rng.uniform(0.88, 1.06)
                note = glass_pluck(midi_to_hz(pool[idx]), dur=0.8, decay=0.26, bright=1.08,
                                   seed=7000 + b * 100 + step)
                pan = 0.34 * math.sin(step * 1.9)
                place_mono(arp_bus, n_samples(t0 + step * 0.1875 + rng.uniform(-0.003, 0.003)),
                           note, gain=vel, wrap=True, pan=pan)
                if step % 2 == 0:
                    hi = pool[min(5, idx + 1)] + 12
                    note2 = glass_pluck(midi_to_hz(hi), dur=0.7, decay=0.22, bright=0.8,
                                        seed=9000 + b * 100 + step)
                    place_mono(arp_bus, n_samples(t0 + step * 0.1875 + 0.01), note2,
                               gain=vel * 0.30, wrap=True, pan=-pan * 0.8)
    arp_bus = delay_circular(arp_bus, 0.5625, feedback=0.34, taps=4, wet=0.26, cross=0.72)

    # ---------------- bells (sparse in pass 1, sparkles in pass 3) ----------------
    bell_bus = np.zeros((N, 2), dtype=np.float64)
    for b, ch in enumerate(TITLE_PROG):
        p = b // 4
        t0 = b * TITLE_BLOCK
        pool = TITLE_CHORDS[ch]["arp"]
        if p == 0:
            plan = [(0.0, 2, 0.90, -0.30), (1.5, 4, 0.62, 0.35), (3.0, 3, 0.78, 0.05),
                    (4.5, 5, 0.55, -0.40), (6.0, 4, 0.68, 0.30)]
        elif p == 1:
            plan = [(0.0, 4, 0.55, 0.30), (3.0, 2, 0.55, -0.30)]
        else:
            plan = [(1.5, 3, 0.55, -0.35), (4.5, 5, 0.55, 0.30)]
        for boff, idx, vel, pan in plan:
            note = glass_chime(midi_to_hz(pool[idx]), dur=2.6, bright=0.85 if p == 0 else 1.0,
                               decay=0.95, seed=3000 + b * 17 + idx)
            place_mono(bell_bus, n_samples(t0 + boff * TITLE_BEAT), note, gain=vel, wrap=True, pan=pan)
        if p == 2:
            for _ in range(5):
                tt = t0 + rng.uniform(0.0, TITLE_BLOCK)
                midi = int(rng.choice(pool)) + 12
                note = glass_chime(midi_to_hz(midi), dur=1.8, bright=0.7, decay=0.6,
                                   seed=int(rng.integers(1, 10 ** 6)))
                place_mono(bell_bus, n_samples(tt), note, gain=rng.uniform(0.16, 0.30),
                           wrap=True, pan=rng.uniform(-0.6, 0.6))
    bell_bus = delay_circular(bell_bus, 0.75, feedback=0.32, taps=3, wet=0.22, cross=0.6)

    # ---------------- lead (passes 2 and 3) ----------------
    lead_bus = np.zeros((N, 2), dtype=np.float64)
    for pass_idx, phrase, vscale, oct_double in ((1, TITLE_LEAD_A, 0.80, False), (2, TITLE_LEAD_B, 1.0, True)):
        for bi, beat_i, dur_b, midi, vel in phrase:
            abs_t = (pass_idx * 4 + bi) * TITLE_BLOCK + beat_i * TITLE_BEAT
            note = _title_lead_note(midi_to_hz(midi), dur_b * TITLE_BEAT, vel=vel * vscale,
                                    seed=int(abs_t * 100) + midi)
            place_stereo(lead_bus, n_samples(abs_t), note, wrap=True)
            if oct_double and dur_b >= 1.5:
                low = _title_lead_note(midi_to_hz(midi - 12), dur_b * TITLE_BEAT, vel=vel * 0.36,
                                       seed=int(abs_t * 100) + midi + 7)
                place_stereo(lead_bus, n_samples(abs_t), low, wrap=True)

    # ---------------- gentle percussion (passes 2 and 3) ----------------
    perc_bus = np.zeros((N, 2), dtype=np.float64)
    for b in range(4, 12):
        p = b // 4
        t0 = b * TITLE_BLOCK
        for bar_i in range(2):
            bt = t0 + bar_i * TITLE_BAR
            for beat_i, kv in ((0, 0.92), (2, 0.76)):
                k = soft_kick(dur=0.55, f_start=60.0, f_end=42.0, pitch_tau=0.055, decay=0.15,
                              click=0.05, lp=210.0, seed=600 + b * 3 + beat_i)
                place_mono(perc_bus, n_samples(bt + beat_i * TITLE_BEAT), k, gain=kv, wrap=True, pan=0.0)
            for s in range(8):
                acc = 0.95 if s % 2 == 1 else 0.62
                sh = shaker(dur=0.13, attack=0.014, decay=0.05, seed=650 + b * 11 + bar_i * 8 + s)
                place_mono(perc_bus, n_samples(bt + s * 0.375 + rng.uniform(-0.003, 0.003)), sh,
                           gain=acc * 0.28, wrap=True, pan=0.25 if s % 2 else -0.15)
            if p == 2:
                for beat_i, bv in ((1, 0.34), (3, 0.30)):
                    br = brush(dur=0.24, decay=0.07, seed=700 + b * 5 + bar_i * 2 + beat_i)
                    place_mono(perc_bus, n_samples(bt + beat_i * TITLE_BEAT), br, gain=bv, wrap=True, pan=0.1)
                for s in (1, 3, 5, 7):
                    sh = shaker(dur=0.09, attack=0.01, decay=0.03, seed=760 + b * 9 + bar_i * 4 + s)
                    place_mono(perc_bus, n_samples(bt + s * 0.375 + 0.1875), sh, gain=0.12, wrap=True,
                               pan=-0.28)

    # ---------------- texture / FX ----------------
    fx_bus = np.zeros((N, 2), dtype=np.float64)
    idx_n = np.arange(N, dtype=np.float64)
    for c, seed in ((0, 601), (1, 602)):
        n1 = fft_noise(N, 4500.0, 11000.0, seed, order=1.6)
        n2 = fft_noise(N, 1800.0, 4500.0, seed + 10, order=1.6)
        lfo = 0.55 + 0.45 * np.sin(TAU * 4.0 * idx_n / N + c * 0.9) * (0.7 + 0.3 * np.sin(TAU * 11.0 * idx_n / N + 0.4))
        fx_bus[:, c] += (0.55 * n1 + 0.45 * n2) * lfo
    low_rum = fft_noise(N, 45.0, 220.0, 610, order=1.5)
    lfo2 = 0.6 + 0.4 * np.sin(TAU * 3.0 * idx_n / N + 0.5)
    fx_bus[:, 0] += 0.35 * low_rum * lfo2
    fx_bus[:, 1] += 0.35 * np.roll(low_rum, 1234) * np.roll(lfo2, 3210)
    for ts, dur_s, amp, seed in [(21.6, 2.4, 1.0, 621), (45.6, 2.4, 1.0, 622), (69.6, 2.4, 1.0, 623)]:
        nn = n_samples(dur_s)
        tt = tgrid(nn)
        env = smoothstep(tt / dur_s) ** 2.2 * smoothstep((dur_s - tt) / 0.12)
        sw = moving_band_noise(nn, 600.0 + 2400.0 * (tt / dur_s) ** 2, 700.0, seed) * env
        sw_st = np.stack([sw, np.roll(sw, 331)], axis=1)
        place_stereo(fx_bus, n_samples(ts), sw_st, gain=amp, wrap=True)

    # ---------------- mix ----------------
    dry = np.zeros((N, 2), dtype=np.float64)
    send = np.zeros((N, 2), dtype=np.float64)
    stems = [
        ("pad", pad_bus, -26.0, 0.65),
        ("air_pad", air_bus, -27.5, 0.85),
        ("bass", bass_bus, -25.0, 0.06),
        ("arp", arp_bus, -24.8, 0.55),
        ("lead", lead_bus, -25.2, 0.65),
        ("bells", bell_bus, -25.8, 0.85),
        ("perc", perc_bus, -29.5, 0.25),
        ("texture", fx_bus, -31.0, 0.60),
    ]
    for name, buf, target, send_amt in stems:
        raw = db_rms(buf)
        if raw < -120:
            print(f"    [title] stem {name:8s} empty")
            continue
        g = db_to_lin(target - raw)
        dry += buf * g
        send += buf * (g * send_amt)
        print(f"    [title] stem {name:8s} rms {target:6.1f} dBFS (raw {raw:6.1f}), peak {db_peak(buf * g):6.1f} dBFS, send {send_amt:.2f}")
    print(f"    [title] dry rms {db_rms(dry):.2f} dBFS, peak {db_peak(dry):.2f} dBFS")
    ir = make_ir(dur=3.2, predelay=0.022, t60=(3.8, 2.7, 1.3), bands=(350.0, 2600.0), seed=41,
                 channels=2, hp=180.0, lp=8500.0, early=0.22)
    wet = reverb_circular(send, ir)
    print(f"    [title] wet rms {db_rms(wet):.2f} dBFS")
    mix = dry + wet
    info = {}
    y = master(mix, peak_db=-1.6, rms_db=-18.0, loop=True, hp_hz=28.0, lp_hz=16500.0,
               info=info, peaks=[(90.0, 0.6, 0.6), (380.0, -2.2, 0.9), (3000.0, 1.0, 0.8), (7500.0, 2.5, 0.55), (11000.0, 2.0, 0.7)])
    print(f"    [title] master: rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


# ---------------------------------------------------------------------------
# Race music: 120 BPM, 48 bars (96 s), B minor / D major
# ---------------------------------------------------------------------------
RACE_BEAT = 60.0 / RACE_BPM               # 0.5 s
RACE_BAR = 4.0 * RACE_BEAT                # 2.0 s
RACE_STEP = RACE_BEAT / 4.0               # 0.125 s (16th)
RACE_PROG = (["Bm", "G", "D", "A"] * 2) + (["Bm", "G", "D", "A"] * 4) + (["D", "A", "Bm", "G"] * 4) + (["Bm", "G", "D", "A"] * 2)
RACE_CHORDS = {
    "Bm": dict(bass=35, pad=[47, 54, 59, 62, 66], arp=[71, 74, 78, 81, 83, 86]),
    "G":  dict(bass=31, pad=[43, 50, 55, 59, 62, 66], arp=[67, 71, 74, 79, 83, 86]),
    "D":  dict(bass=38, pad=[50, 57, 62, 64, 66, 69], arp=[69, 74, 78, 81, 86, 88]),
    "A":  dict(bass=33, pad=[45, 52, 57, 59, 61, 64], arp=[69, 73, 76, 81, 85, 88]),
}


def race_section(bar: int) -> str:
    if bar < 8:
        return "intro"
    if bar < 24:
        return "A"
    if bar < 28:
        return "B1"
    if bar < 32:
        return "B2"
    if bar < 40:
        return "B3"
    return "outro"


def _center(mono):
    mono = np.asarray(mono, dtype=np.float64)
    return np.stack([mono, mono], axis=1)


def race_kick(seed: int = 0, drive: float = 1.8):
    n = n_samples(0.42)
    t = tgrid(n)
    f = 46.0 + 122.0 * np.exp(-t / 0.028) + 26.0 * np.exp(-t / 0.008)
    env = (1.0 - np.exp(-t / 0.0018)) * np.exp(-t / 0.112)
    body = np.sin(glide_phase(f)) * env
    body = np.tanh(body * drive) / np.tanh(drive)
    body += 0.22 * np.sin(glide_phase(f * 2.15)) * np.exp(-t / 0.03) * (1.0 - np.exp(-t / 0.002))
    tn = n_samples(0.014)
    body[:tn] += fft_noise(tn, 1100.0, 5200.0, seed + 5) * np.exp(-tgrid(tn) / 0.0018) * 0.20
    y = apply_spectral(body, lambda fr: lp_H(fr, 750.0, 2.0) * hp_H(fr, 30.0, 2.0), pad_s=0.04)
    y = fade_edges(y, 0.0, 0.06)
    return y / (peak_of(y) + 1e-9)


def race_clap(seed: int = 0):
    n = n_samples(0.38)
    t = tgrid(n)
    y = np.zeros(n, dtype=np.float64)
    for off, gain, dec, fseed in ((0.0, 0.55, 0.010, 1), (0.011, 0.65, 0.012, 2), (0.023, 0.85, 0.016, 3), (0.032, 1.0, 0.092, 4)):
        m = n_samples(0.30)
        tt = tgrid(m)
        nz = fft_noise(m, 850.0, 4800.0, seed * 13 + fseed, order=1.6)
        env = (1.0 - np.exp(-tt / 0.0015)) * np.exp(-tt / dec)
        s = int(off * SR)
        ln = min(m, n - s)
        y[s:s + ln] += gain * nz[:ln] * env[:ln]
    y += 0.52 * np.sin(TAU * 195.0 * t) * np.exp(-t / 0.045) * (1.0 - np.exp(-t / 0.002))
    y += 0.24 * np.sin(TAU * 320.0 * t + 0.5) * np.exp(-t / 0.028)
    y += 0.30 * fft_noise(n, 5000.0, 12000.0, seed * 13 + 77, order=1.6) * np.exp(-t / 0.085) * (1.0 - np.exp(-t / 0.005))
    y = np.tanh(y * 1.25) / np.tanh(1.25)
    y = apply_spectral(y, lambda fr: hp_H(fr, 130.0, 2.0) * lp_H(fr, 12000.0, 2.0), pad_s=0.05)
    y = fade_edges(y, 0.0, 0.04)
    return y / (peak_of(y) + 1e-9)


def race_snare(seed: int = 0):
    n = n_samples(0.22)
    t = tgrid(n)
    nz = fft_noise(n, 900.0, 5200.0, seed, order=1.6)
    env = (1.0 - np.exp(-t / 0.0012)) * np.exp(-t / 0.062)
    body = 0.5 * np.sin(TAU * 205.0 * t) * np.exp(-t / 0.032) + 0.25 * np.sin(TAU * 340.0 * t) * np.exp(-t / 0.02)
    y = nz * env + body * (1.0 - np.exp(-t / 0.0015))
    y = apply_spectral(y, lambda fr: hp_H(fr, 160.0, 2.0) * lp_H(fr, 11000.0, 2.0), pad_s=0.04)
    y = fade_edges(y, 0.0, 0.03)
    return y / (peak_of(y) + 1e-9)


def race_hat(seed: int = 0, open_: bool = False):
    dur = 0.42 if open_ else 0.10
    n = n_samples(dur)
    t = tgrid(n)
    nz = fft_noise(n, 6500.0, 14000.0, seed, order=1.8)
    dec = 0.105 if open_ else 0.026
    env = (1.0 - np.exp(-t / 0.0012)) * np.exp(-t / dec)
    y = nz * env
    if open_:
        y += 0.22 * np.sin(TAU * 8100.0 * t) * env
    y = fade_edges(y, 0.0, 0.06 if open_ else 0.02)
    return y / (peak_of(y) + 1e-9)


def race_tom(freq: float = 110.0, seed: int = 0):
    n = n_samples(0.32)
    t = tgrid(n)
    f = freq * (1.0 + 0.85 * np.exp(-t / 0.03))
    env = (1.0 - np.exp(-t / 0.002)) * np.exp(-t / 0.115)
    y = np.sin(glide_phase(f)) * env
    tn = n_samples(0.012)
    y[:tn] += fft_noise(tn, 400.0, 2600.0, seed + 1) * np.exp(-tgrid(tn) / 0.003) * 0.20
    y = apply_spectral(y, lambda fr: lp_H(fr, 950.0, 2.0) * hp_H(fr, 52.0, 2.0), pad_s=0.04)
    y = fade_edges(y, 0.0, 0.05)
    return y / (peak_of(y) + 1e-9)


def race_crash(seed: int = 0, dur: float = 2.8):
    n = n_samples(dur)
    t = tgrid(n)
    chans = []
    for c in range(2):
        nz1 = fft_noise(n, 3000.0, 13000.0, seed + c * 31, order=1.4)
        nz2 = fft_noise(n, 600.0, 4000.0, seed + c * 31 + 3, order=1.4)
        env = (1.0 - np.exp(-t / 0.004)) * (0.55 * np.exp(-t / 0.33) + 0.45 * np.exp(-t / 0.95))
        y = (0.70 * nz1 + 0.50 * nz2) * env
        chans.append(y)
    st = np.stack(chans, axis=1)
    st = apply_spectral(st, lambda fr: hp_H(fr, 450.0, 2.0) * lp_H(fr, 13000.0, 2.0), pad_s=0.12)
    st = fade_edges(st, 0.0, 0.4)
    return st / (peak_of(st) + 1e-9)


def race_riser(dur: float = 4.0, seed: int = 0, f0: float = 280.0, f1: float = 5600.0,
               bw: float = 650.0, tone: float = 0.22):
    n = n_samples(dur)
    t = tgrid(n)
    u = t / dur
    env = smoothstep(u) ** 1.9 * smoothstep((dur - t) / 0.07)
    fc = f0 * (f1 / f0) ** (u ** 1.4)
    L = moving_band_noise(n, fc, bw, seed)
    R = moving_band_noise(n, fc * 1.03, bw, seed + 17)
    st = np.stack([L, R], axis=1) * env[:, None]
    if tone > 0:
        f_tone = 150.0 * (4.0 ** (u ** 1.5))
        tn = np.sin(glide_phase(f_tone)) * env * tone
        st[:, 0] += tn * 0.5
        st[:, 1] += tn * 0.5
    return st / (peak_of(st) + 1e-9)


def race_downlifter(dur: float = 2.8, seed: int = 0):
    n = n_samples(dur)
    t = tgrid(n)
    u = t / dur
    env = (1.0 - np.exp(-t / 0.01)) * np.exp(-t / (0.42 * dur)) * smoothstep((dur - t) / 0.2)
    fc = 5200.0 * (330.0 / 5200.0) ** (u ** 0.65)
    L = moving_band_noise(n, fc, 700.0, seed)
    R = moving_band_noise(n, fc * 1.04, 700.0, seed + 13)
    st = np.stack([L, R], axis=1) * env[:, None]
    return st / (peak_of(st) + 1e-9)


def race_pad_chord(midis, dur: float, cutoff: float, attack: float = 0.18, release: float = 0.7,
                   voices: int = 5, detune: float = 11.0, seed: int = 0):
    n = n_samples(dur + release)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    L = np.zeros(n, dtype=np.float64)
    R = np.zeros(n, dtype=np.float64)
    for m in midis:
        f = midi_to_hz(m)
        for v in range(voices):
            spread = (2.0 * v / (voices - 1) - 1.0) if voices > 1 else 0.0
            det = detune * spread + rng.uniform(-1.6, 1.6)
            w = saw_blep(f * 2.0 ** (det / 1200.0), n, rng.uniform(0.0, 1.0))
            va = 0.7 if abs(spread) > 0.9 else 1.0
            pan = float(np.clip(0.94 * spread + rng.uniform(-0.06, 0.06), -1.0, 1.0))
            gl, gr = pan_gains(pan)
            L += va * gl * w
            R += va * gr * w
        sw = 0.5 * np.sin(TAU * f * t + rng.uniform(0.0, TAU))
        L += 0.32 * sw
        R += 0.32 * sw
    st = np.stack([L, R], axis=1) * env_asr(n, attack, release)[:, None]
    st = apply_spectral(
        st,
        lambda fr: lp_H(fr, cutoff, 2.0) * hp_H(fr, 95.0, 2.0) * peaking_H(fr, 380.0, 1.2, 0.9),
        pad_s=0.2,
    )
    return st / math.sqrt(len(midis) * voices)


def race_bass_note(freq: float, dur_s: float, vel: float = 1.0, bright: float = 1.0, seed: int = 0):
    total = dur_s + 0.06
    n = n_samples(total)
    t = tgrid(n)
    y = np.zeros(n, dtype=np.float64)
    w_bright = np.exp(-t / 0.15)
    w_dark = 1.0 - w_bright
    for k in range(1, 23):
        fk = freq * k
        if fk > 0.42 * SR:
            break
        dark_a = 1.0 if k == 1 else 0.16
        a = (1.0 / k ** 1.05) * (w_bright * bright + w_dark * dark_a)
        y += a * np.sin(TAU * fk * t + 0.11 * k)
    y += 0.85 * np.sin(TAU * freq * t)
    env = (1.0 - np.exp(-t / 0.004)) * (0.72 + 0.28 * np.exp(-t / 0.08))
    env *= smoothstep((total - t) / 0.045)
    y = np.tanh(y * env * 1.35) / np.tanh(1.35)
    y = apply_spectral(
        y,
        lambda fr: lp_H(fr, 1050.0 * bright, 2.0) * hp_H(fr, 32.0, 2.0) * peaking_H(fr, 180.0, 2.0, 1.0),
        pad_s=0.05,
    )
    y = fade_edges(y, 0.0, 0.012)
    return y * vel


def race_arp_note(freq: float, vel: float = 1.0, decay: float = 0.18, bright: float = 1.0, seed: int = 0):
    n = n_samples(0.52)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    y = np.zeros(n, dtype=np.float64)
    for k in range(1, 13):
        fk = freq * k
        if fk > 0.42 * SR:
            break
        amp = (1.0 / k ** 1.25) * (1.0 if k == 1 else (0.5 + 0.5 * bright))
        tk = decay / (1.0 + 0.5 * (k - 1))
        y += amp * np.sin(TAU * fk * t + rng.uniform(0.0, 0.5)) * np.exp(-t / tk)
    idx = 1.0 * bright * np.exp(-t / 0.022)
    y += 0.45 * np.sin(TAU * freq * t + idx * np.sin(TAU * 2.0 * freq * t + 0.2)) * np.exp(-t / (decay * 0.55))
    y += 0.10 * fft_noise(n, 1800.0, 6500.0, seed + 3) * np.exp(-t / 0.006)
    y *= 1.0 - np.exp(-t / 0.0025)
    y = apply_spectral(y, lambda fr: lp_H(fr, 8000.0, 2.0) * hp_H(fr, 200.0, 2.0), pad_s=0.05)
    y = fade_edges(y, 0.0, 0.06)
    return y / (peak_of(y) + 1e-9) * vel


def race_lead_note(freq: float, dur_s: float, vel: float = 1.0, seed: int = 0, bright: float = 1.0):
    total = dur_s + 0.22
    n = n_samples(total)
    t = tgrid(n)
    out = np.zeros((n, 2), dtype=np.float64)
    for det, pan in ((6.0, 0.34), (-6.0, -0.34)):
        f0 = freq * 2.0 ** (det / 1200.0)
        vib = 0.0045 * smoothstep((t - 0.16) / 0.25)
        f_inst = f0 * (1.0 + vib * np.sin(TAU * 5.6 * t + 0.3))
        y = saw_blep(f_inst, n, phase0=0.1) + 0.35 * square_blep(f_inst * 0.5, n, phase0=0.35)
        env = (1.0 - np.exp(-t / 0.010)) * smoothstep((total - t) / 0.11) * (0.82 + 0.18 * np.exp(-t / 0.25))
        y *= env
        gl, gr = pan_gains(pan)
        out[:, 0] += y * gl
        out[:, 1] += y * gr
    out = apply_spectral(
        out,
        lambda f: lp_H(f, 3300.0 * bright, 2.0) * hp_H(f, 190.0, 2.0) * peaking_H(f, 1400.0, 2.5, 1.1),
        pad_s=0.08,
    )
    return out * vel


RACE_LEAD_A1 = [
    (0, 0.0, 1.5, 78, 0.95), (0, 1.5, 0.5, 76, 0.78), (0, 2.0, 1.0, 74, 0.82), (0, 3.0, 1.0, 78, 0.86),
    (1, 0.0, 1.5, 83, 0.98), (1, 1.5, 0.5, 81, 0.80), (1, 2.0, 1.0, 78, 0.84), (1, 3.0, 1.0, 81, 0.88),
    (2, 0.0, 1.5, 81, 0.95), (2, 1.5, 0.5, 78, 0.80), (2, 2.0, 1.0, 76, 0.82), (2, 3.0, 1.0, 74, 0.84),
    (3, 0.0, 2.0, 76, 0.90), (3, 2.0, 0.5, 78, 0.80), (3, 2.5, 0.5, 81, 0.86), (3, 3.0, 1.0, 76, 0.84),
]
RACE_LEAD_A2 = [
    (0, 0.0, 1.0, 78, 0.95), (0, 1.0, 1.0, 81, 0.92), (0, 2.0, 0.5, 78, 0.80), (0, 2.5, 0.5, 76, 0.78), (0, 3.0, 1.0, 74, 0.82),
    (1, 0.0, 1.5, 83, 0.98), (1, 1.5, 0.5, 81, 0.82), (1, 2.0, 1.0, 79, 0.86), (1, 3.0, 1.0, 83, 0.90),
    (2, 0.0, 1.5, 81, 0.95), (2, 1.5, 0.5, 78, 0.80), (2, 2.0, 1.0, 76, 0.82), (2, 3.0, 1.0, 78, 0.86),
    (3, 0.0, 1.0, 76, 0.88), (3, 1.0, 0.5, 78, 0.80), (3, 1.5, 0.5, 81, 0.86), (3, 2.0, 1.0, 83, 0.92), (3, 3.0, 1.0, 81, 0.88),
]
RACE_LEAD_B1 = [
    (0, 0.0, 1.5, 81, 0.95), (0, 1.5, 0.5, 78, 0.80), (0, 2.0, 0.5, 76, 0.80), (0, 2.5, 0.5, 78, 0.82), (0, 3.0, 1.0, 81, 0.90),
    (1, 0.0, 1.5, 83, 0.98), (1, 1.5, 0.5, 81, 0.82), (1, 2.0, 1.5, 76, 0.88), (1, 3.5, 0.5, 73, 0.80),
    (2, 0.0, 1.5, 83, 0.98), (2, 1.5, 0.5, 81, 0.82), (2, 2.0, 1.5, 78, 0.88), (2, 3.5, 0.5, 76, 0.80),
    (3, 0.0, 1.0, 79, 0.86), (3, 1.0, 1.0, 81, 0.90), (3, 2.0, 1.5, 83, 0.96), (3, 3.5, 0.5, 81, 0.84),
]
RACE_LEAD_B2 = [
    (0, 0.0, 1.5, 81, 0.95), (0, 1.5, 0.5, 78, 0.80), (0, 2.0, 1.0, 76, 0.84), (0, 3.0, 1.0, 74, 0.82),
    (1, 0.0, 1.5, 76, 0.90), (1, 1.5, 0.5, 78, 0.80), (1, 2.0, 1.0, 81, 0.90), (1, 3.0, 1.0, 83, 0.94),
    (2, 0.0, 1.5, 83, 0.98), (2, 1.5, 0.5, 81, 0.84), (2, 2.0, 1.0, 78, 0.86), (2, 3.0, 1.0, 81, 0.90),
    (3, 0.0, 1.5, 81, 0.94), (3, 1.5, 0.5, 79, 0.82), (3, 2.0, 1.0, 78, 0.86), (3, 3.0, 1.0, 79, 0.86),
]


@asset("music_race.wav", "music", 2, True, (80.0, 110.0), peak_db=-1.5, rms_db=-14.5,
       notes="Treibender Renn-Loop: 48 Takte 4/4 @ 120 BPM (96,0 s), B-Moll / D-Dur. "
             "Intro (0-16 s) → A-Groove mit Lead (16-48 s) → B1-Breakdown (48-56 s) → B2-Build mit "
             "Snare-Roll und Riser (56-64 s) → B3-Lift (64-80 s) → Outro mit Fill zurück in den Loop "
             "(80-96 s). Synth-Bass (Sub + Saw-Harmonik + Drive), 16tel-Arpeggio mit Ping-Pong-Delay, "
             "Supersaw-Pads mit Sidechain-Pump, Synth-Lead, Kick/Clap/Hats/Shaker/Toms/Crash, "
             "Hall; Loop-Punkt zyklisch gerendert.",
       bpm=RACE_BPM, key="B minor / D major", bars=48)
def build_music_race():
    N = n_samples(48 * RACE_BAR)  # 4,608,000 = 96.0 s
    rng = np.random.default_rng(120120)

    # ---------------- kick schedule + sidechain ----------------
    kick_events: list[tuple[float, float]] = []
    clap_events: list[tuple[float, float]] = []
    for bar in range(48):
        sec = race_section(bar)
        if sec == "intro":
            beats = [(0, 0.95), (1, 0.9), (2, 0.95), (3, 0.9)]
            if bar == 7:
                beats.append((3.5, 0.7))
            claps = [(1, 0.7), (3, 0.7)] if bar >= 4 else []
        elif sec == "A":
            beats = [(0, 1.0), (1, 0.93), (2, 1.0), (3, 0.93)]
            if bar % 2 == 1:
                beats.append((2.5, 0.62))
            if bar % 8 == 7:
                beats.append((3.5, 0.72))
            claps = [(1, 0.92), (3, 0.92)]
            if bar % 8 == 7:
                claps += [(3.5, 0.55), (3.75, 0.68)]
        elif sec == "B1":
            beats = [(0, 0.8)] + ([(2, 0.62)] if bar >= 26 else [])
            if bar == 27:
                beats.append((3.5, 0.65))
            claps = []
        elif sec == "B2":
            if bar < 30:
                beats = [(0, 0.9), (1, 0.84), (2, 0.9), (3, 0.84)]
                claps = [(3, 0.45)] if bar == 29 else []
            else:
                beats = [(0, 1.0), (1, 0.93), (2, 1.0), (3, 0.93), (3.5, 0.75)]
                claps = [(1, 0.85), (3, 0.9)]
        elif sec == "B3":
            beats = [(0, 1.0), (1, 0.93), (2, 1.0), (3, 0.93)]
            if bar % 2 == 1:
                beats.append((2.5, 0.62))
            if bar % 8 == 7:
                beats.append((3.5, 0.72))
            claps = [(1, 0.95), (3, 0.95)]
            if bar % 8 == 7:
                claps += [(3.5, 0.55), (3.75, 0.68)]
        else:  # outro
            if bar < 44:
                beats = [(0, 1.0), (1, 0.93), (2, 1.0), (3, 0.93)]
                claps = [(1, 0.92), (3, 0.92)]
            elif bar < 46:
                beats = [(0, 0.92), (1, 0.86), (2, 0.92), (3, 0.86)]
                claps = []
            else:
                beats = [(0, 1.0), (1, 0.93), (2, 1.0), (3, 0.93), (3.5, 0.78)]
                claps = [(1, 0.85), (3, 0.9)]
        for beat, g in beats:
            kick_events.append((bar * RACE_BAR + beat * RACE_BEAT, g))
        for beat, g in claps:
            clap_events.append((bar * RACE_BAR + beat * RACE_BEAT, g))
    kick_times = [t for t, _ in kick_events]
    duck_pad = sidechain_curve(N, kick_times, depth=0.56, tau=0.115)
    duck_bass = sidechain_curve(N, kick_times, depth=0.24, tau=0.09)
    duck_arp = sidechain_curve(N, kick_times, depth=0.22, tau=0.085)
    duck_lead = sidechain_curve(N, kick_times, depth=0.13, tau=0.085)
    duck_hats = sidechain_curve(N, kick_times, depth=0.07, tau=0.06)

    # ---------------- drums ----------------
    kick_variants = [race_kick(seed=10 + i) for i in range(4)]
    kick_m = np.zeros(N, dtype=np.float64)
    for i, (tk, g) in enumerate(kick_events):
        k = kick_variants[(i * 7 + int(tk * 4)) % 4]
        place_mono(kick_m, n_samples(tk), k, gain=g, wrap=True)
    kick_bus = _center(kick_m)

    clap_variants = [race_clap(seed=20 + i) for i in range(3)]
    clap_m = np.zeros(N, dtype=np.float64)
    for i, (tk, g) in enumerate(clap_events):
        place_mono(clap_m, n_samples(tk), clap_variants[i % 3], gain=g, wrap=True)
    # snare roll in the build (bars 28-31)
    roll_variants = [race_snare(seed=30 + i) for i in range(3)]
    for bar in range(28, 32):
        t0 = bar * RACE_BAR
        if bar < 30:
            for s in range(0, 16, 2):
                u = ((bar - 28) * 8 + s // 2) / 16.0
                g = 0.22 + 0.24 * u
                place_mono(clap_m, n_samples(t0 + s * RACE_STEP), roll_variants[s % 3], gain=g, wrap=True)
        else:
            for s in range(16):
                u = ((bar - 30) * 16 + s) / 32.0
                acc = 1.0 if s % 4 == 0 else 0.78
                g = (0.32 + 0.56 * u) * acc
                place_mono(clap_m, n_samples(t0 + s * RACE_STEP), roll_variants[s % 3], gain=g, wrap=True)
    clap_bus = _center(clap_m)

    # hats
    closed_variants = [race_hat(seed=40 + i, open_=False) for i in range(3)]
    open_variants = [race_hat(seed=50 + i, open_=True) for i in range(2)]
    hat_bus = np.zeros((N, 2), dtype=np.float64)
    hat_events = []
    for bar in range(48):
        sec = race_section(bar)
        t0 = bar * RACE_BAR
        if sec == "intro":
            if bar < 2:
                for s in (2, 6, 10, 14):
                    hat_events.append((t0 + s * RACE_STEP, False, 0.65, 0.18))
            else:
                for s in range(16):
                    if s % 4 == 2:
                        hat_events.append((t0 + s * RACE_STEP, True, 0.7, -0.18))
                    else:
                        hat_events.append((t0 + s * RACE_STEP, False, 0.5 if s % 2 == 0 else 0.34, 0.16))
        elif sec in ("A", "B3") or (sec == "outro" and (bar < 44 or bar >= 46)):
            for s in range(16):
                if s % 4 == 2:
                    hat_events.append((t0 + s * RACE_STEP, True, 0.85, -0.18))
                else:
                    hat_events.append((t0 + s * RACE_STEP, False, 0.62 if s % 2 == 0 else 0.42, 0.16))
        elif sec == "B1":
            for s in range(16):
                if s % 4 == 2:
                    hat_events.append((t0 + s * RACE_STEP, True, 0.42, -0.20))
                elif s % 2 == 0:
                    hat_events.append((t0 + s * RACE_STEP, False, 0.36, 0.16))
        elif sec == "B2":
            if bar < 30:
                for s in range(0, 16, 2):
                    hat_events.append((t0 + s * RACE_STEP, False, 0.45, 0.16))
                for s in (2, 6, 10, 14):
                    hat_events.append((t0 + s * RACE_STEP, True, 0.45, -0.18))
            else:
                for s in range(16):
                    if s % 4 == 2:
                        hat_events.append((t0 + s * RACE_STEP, True, 0.7, -0.18))
                    else:
                        hat_events.append((t0 + s * RACE_STEP, False, 0.55 if s % 2 == 0 else 0.38, 0.16))
        else:  # outro 44-45
            for s in range(0, 16, 2):
                hat_events.append((t0 + s * RACE_STEP, False, 0.52, 0.16))
            for s in (2, 6, 10, 14):
                hat_events.append((t0 + s * RACE_STEP, True, 0.6, -0.18))
    for i, (tk, is_open, g, pan) in enumerate(hat_events):
        sig = open_variants[i % 2] if is_open else closed_variants[i % 3]
        place_mono(hat_bus, n_samples(tk + rng.uniform(-0.002, 0.002)), sig, gain=g, wrap=True, pan=pan)

    # shaker
    shaker_bus = np.zeros((N, 2), dtype=np.float64)
    for bar in range(48):
        sec = race_section(bar)
        t0 = bar * RACE_BAR
        if sec == "intro" and bar < 2:
            continue
        if sec in ("A", "B3", "B2") or (sec == "outro" and (bar < 44 or bar >= 46)):
            gs = 0.62 if sec in ("A", "B3") else 0.5
        elif sec == "B1" or (sec == "outro" and 44 <= bar < 46):
            gs = 0.42
        else:
            gs = 0.5
        for s in range(16):
            acc = 1.0 if s % 4 == 2 else (0.74 if s % 2 == 0 else 0.52)
            sh = shaker(dur=0.11, attack=0.014, decay=0.042, lo=4200.0, hi=10000.0, seed=900 + bar * 17 + s)
            place_mono(shaker_bus, n_samples(t0 + s * RACE_STEP + rng.uniform(-0.003, 0.003)), sh,
                       gain=gs * acc * rng.uniform(0.9, 1.08), wrap=True, pan=0.30)
    shaker_bus *= duck_hats[:, None]

    # toms + fills
    tom_bus = np.zeros((N, 2), dtype=np.float64)
    def add_fill(bar: int, beat_start: float, pattern, gain: float = 1.0):
        for off16, freq, g, pan in pattern:
            tt = bar * RACE_BAR + beat_start * RACE_BEAT + off16 * RACE_STEP
            tom = race_tom(freq=freq, seed=700 + int(freq) + off16)
            place_mono(tom_bus, n_samples(tt), tom, gain=gain * g, wrap=True, pan=pan)
    for bar in (15, 23, 39):
        add_fill(bar, 3.0, [(0, 155, 0.8, -0.32), (1, 130, 0.75, -0.12), (2, 105, 0.8, 0.14), (3, 88, 0.9, 0.32)])
    add_fill(7, 3.5, [(0, 140, 0.5, -0.25), (1, 105, 0.58, 0.25)], gain=0.8)
    add_fill(27, 3.5, [(0, 140, 0.55, -0.25), (1, 105, 0.62, 0.25)])
    add_fill(31, 2.0, [(i, f, 0.55 + 0.045 * i, -0.36 + 0.10 * i) for i, f in enumerate([170, 160, 150, 140, 125, 115, 100, 85])])
    add_fill(47, 3.0, [(i, f, 0.55 + 0.055 * i, -0.36 + 0.10 * i) for i, f in enumerate([170, 155, 140, 125, 110, 98, 88, 78])], gain=1.05)
    tom_bus *= duck_pad[:, None] * 0.35 + 0.65

    # ---------------- bass ----------------
    BASS_FULL = [(0, 0, 1.0, 0.25), (2, 0, 0.72, 0.125), (4, 0, 0.86, 0.25), (6, 12, 0.80, 0.25),
                 (8, 0, 0.92, 0.25), (10, 0, 0.70, 0.125), (12, 12, 0.84, 0.25), (14, 7, 0.72, 0.125), (15, 0, 0.55, 0.125)]
    BASS_SOFT8 = [(0, 0, 0.90, 0.25), (2, 0, 0.66, 0.25), (4, 0, 0.80, 0.25), (6, 0, 0.66, 0.25),
                  (8, 0, 0.86, 0.25), (10, 0, 0.64, 0.25), (12, 0, 0.80, 0.25), (14, 0, 0.68, 0.25)]
    bass_m = np.zeros(N, dtype=np.float64)
    for bar in range(48):
        sec = race_section(bar)
        if sec == "intro" and bar < 4:
            continue
        root = RACE_CHORDS[RACE_PROG[bar]]["bass"]
        t0 = bar * RACE_BAR
        if sec == "intro":
            pattern, bright, gscale = BASS_SOFT8, 0.62, 0.85
        elif sec == "A":
            pattern, bright, gscale = BASS_FULL, 1.0, 1.0
        elif sec == "B1":
            for step, dur_s, semi, vel in [(0, 0.92, 0, 0.95), (8, 0.92, 0, 0.85), (6, 0.34, 0, 0.42), (14, 0.34, 12, 0.38)]:
                note = race_bass_note(midi_to_hz(root + semi), dur_s, vel=vel, bright=0.62, seed=4000 + bar * 16 + step)
                place_mono(bass_m, n_samples(t0 + step * RACE_STEP), note, gain=0.72, wrap=True)
            continue
        elif sec == "B2":
            pattern, bright, gscale = (BASS_SOFT8, 0.78, 0.9) if bar < 30 else (BASS_FULL, 0.95, 1.0)
        elif sec == "B3":
            pattern, bright, gscale = BASS_FULL, 1.05, 1.0
        else:
            if bar < 44:
                pattern, bright, gscale = BASS_FULL, 1.0, 1.0
            elif bar < 46:
                pattern, bright, gscale = BASS_SOFT8, 0.8, 0.9
            else:
                pattern, bright, gscale = BASS_FULL, 0.95, 1.0
        for step, semi, vel, dur_s in pattern:
            note = race_bass_note(midi_to_hz(root + semi), dur_s * 0.92, vel=vel * gscale, bright=bright,
                                  seed=4000 + bar * 16 + step)
            place_mono(bass_m, n_samples(t0 + step * RACE_STEP), note, wrap=True)
    bass_m *= duck_bass
    bass_bus = _center(bass_m)

    # ---------------- pads ----------------
    pad_bus = np.zeros((N, 2), dtype=np.float64)
    for bar in range(48):
        sec = race_section(bar)
        ch = RACE_PROG[bar]
        midis = list(RACE_CHORDS[ch]["pad"])
        t0 = bar * RACE_BAR
        if sec == "intro":
            cutoff = 1250.0 + 900.0 * (bar / 7.0)
            attack, release = 0.22, 0.75
        elif sec == "A":
            cutoff = 2850.0
            attack, release = 0.16, 0.65
            if bar >= 16:
                midis = midis + [midis[-1] + 12]
        elif sec == "B1":
            cutoff = 4700.0
            attack, release = 0.45, 0.95
            midis = midis + [midis[-1] + 12]
        elif sec == "B2":
            cutoff = 2800.0 + 1500.0 * ((bar - 28) / 3.0)
            attack, release = 0.18, 0.7
            if bar >= 30:
                midis = midis + [midis[-1] + 12]
        elif sec == "B3":
            cutoff = 3800.0
            attack, release = 0.15, 0.65
            midis = midis + [midis[-1] + 12]
        else:
            cutoff = 3000.0 if bar < 44 else (2600.0 if bar < 46 else 3000.0)
            attack, release = 0.18, 0.7
        pad = race_pad_chord(midis, RACE_BAR, cutoff, attack=attack, release=release, voices=5,
                             detune=11.0, seed=500 + bar)
        place_stereo(pad_bus, n_samples(t0), pad, wrap=True)
    pad_bus *= duck_pad[:, None]

    # ---------------- arpeggio ----------------
    arp_bus = np.zeros((N, 2), dtype=np.float64)
    ARP_A = [0, 2, 4, 2, 3, 5, 4, 2, 0, 2, 4, 3, 5, 4, 3, 1]
    ARP_B = [0, 3, 4, 2, 3, 5, 4, 3, 0, 2, 4, 3, 5, 4, 2, 1]
    for bar in range(2, 48):
        sec = race_section(bar)
        if sec == "intro":
            gs = 0.55 if bar < 4 else 0.68
        elif sec == "A":
            gs = 0.92
        elif sec == "B1":
            gs = 0.75
        elif sec == "B2":
            gs = 0.80 if bar < 30 else 0.90
        elif sec == "B3":
            gs = 1.0
        else:
            gs = 0.9 if bar < 44 else (0.72 if bar < 46 else 0.9)
        pool = RACE_CHORDS[RACE_PROG[bar]]["arp"]
        pat = ARP_A if bar % 2 == 0 else ARP_B
        t0 = bar * RACE_BAR
        for s, idx in enumerate(pat):
            acc = 1.0 if s % 4 == 0 else (0.84 if s % 4 == 2 else (0.62 if s % 2 == 0 else 0.50))
            vel = gs * acc * rng.uniform(0.9, 1.08)
            midi = pool[idx]
            note = race_arp_note(midi_to_hz(midi), vel=vel, decay=0.17, bright=1.0, seed=6000 + bar * 16 + s)
            pan = 0.48 * math.sin(s * 2.1 + bar * 0.7)
            place_mono(arp_bus, n_samples(t0 + s * RACE_STEP + rng.uniform(-0.003, 0.003)), note, wrap=True, pan=pan)
            if (sec == "B3" or (sec == "A" and bar >= 16)) and s % 2 == 0:
                hi = pool[min(5, idx + 1)] + 12
                note2 = race_arp_note(midi_to_hz(hi), vel=vel * 0.30, decay=0.13, bright=0.85, seed=8000 + bar * 16 + s)
                place_mono(arp_bus, n_samples(t0 + s * RACE_STEP + 0.008), note2, wrap=True, pan=-pan * 0.85)
    arp_bus = delay_circular(arp_bus, 0.375, feedback=0.34, taps=4, wet=0.28, cross=0.72)
    arp_bus *= duck_arp[:, None]

    # ---------------- lead ----------------
    lead_bus = np.zeros((N, 2), dtype=np.float64)
    lead_schedule = [
        (8, RACE_LEAD_A1, 1.0, 1.0),
        (16, RACE_LEAD_A2, 1.0, 1.0),
        (24, RACE_LEAD_B1, 0.85, 0.9),
        (28, RACE_LEAD_B2, 0.9, 0.92),
        (32, RACE_LEAD_B1, 1.0, 1.0),
        (36, RACE_LEAD_B2, 1.0, 1.0),
        (40, RACE_LEAD_A1, 0.9, 0.95),
    ]
    for start_bar, phrase, gs, br in lead_schedule:
        for bar_off, beat, dur_b, midi, vel in phrase:
            tt = (start_bar + bar_off) * RACE_BAR + beat * RACE_BEAT
            note = race_lead_note(midi_to_hz(midi), dur_b * RACE_BEAT * 0.92, vel=vel * gs, seed=int(tt * 50) + midi, bright=br)
            place_stereo(lead_bus, n_samples(tt), note, wrap=True)
    lead_bus = delay_circular(lead_bus, 0.375, feedback=0.30, taps=3, wet=0.20, cross=0.6)
    lead_bus *= duck_lead[:, None]

    # ---------------- FX: crashes, impacts, risers, downlifter ----------------
    fx_bus = np.zeros((N, 2), dtype=np.float64)
    crash_specs = [(0.0, 0.65, 11), (16.0, 0.85, 12), (48.0, 0.50, 13), (64.0, 0.90, 14), (80.0, 0.75, 15)]
    for tt, g, sd in crash_specs:
        crash = race_crash(seed=sd, dur=2.9)
        place_stereo(fx_bus, n_samples(tt), crash, gain=g, wrap=True)
    for tt, g, sd in [(16.0, 0.65, 21), (48.0, 0.55, 22), (64.0, 0.75, 23), (80.0, 0.65, 24)]:
        imp = soft_kick(dur=1.1, f_start=95.0, f_end=34.0, pitch_tau=0.10, decay=0.36, click=0.03, lp=170.0, seed=sd, drive=1.3)
        place_mono(fx_bus, n_samples(tt), imp, gain=g, wrap=True, pan=0.0)
    for t_start, dur_r, g, sd, f1 in [(12.4, 3.6, 0.75, 31, 5200.0), (60.0, 4.0, 0.95, 32, 6000.0), (78.8, 1.2, 0.55, 33, 4200.0), (93.8, 2.2, 0.85, 34, 5200.0)]:
        ris = race_riser(dur=dur_r, seed=sd, f0=280.0, f1=f1, bw=650.0, tone=0.22)
        place_stereo(fx_bus, n_samples(t_start), ris, gain=g, wrap=True)
    down = race_downlifter(dur=2.8, seed=41)
    place_stereo(fx_bus, n_samples(48.0), down, gain=0.85, wrap=True)

    # ---------------- mix ----------------
    dry = np.zeros((N, 2), dtype=np.float64)
    send = np.zeros((N, 2), dtype=np.float64)
    stems = [
        ("kick", kick_bus, -19.4, 0.03),
        ("bass", bass_bus, -19.6, 0.02),
        ("clap_snare", clap_bus, -23.2, 0.30),
        ("toms", tom_bus, -27.8, 0.25),
        ("hats", hat_bus, -28.0, 0.07),
        ("shaker", shaker_bus, -31.0, 0.06),
        ("pad", pad_bus, -22.0, 0.40),
        ("arp", arp_bus, -22.8, 0.38),
        ("lead", lead_bus, -21.0, 0.42),
        ("fx", fx_bus, -29.0, 0.42),
    ]
    for name, buf, target, send_amt in stems:
        raw = db_rms(buf)
        if raw < -120:
            print(f"    [race] stem {name:9s} empty")
            continue
        g = db_to_lin(target - raw)
        dry += buf * g
        send += buf * (g * send_amt)
        print(f"    [race] stem {name:9s} rms {target:6.1f} dBFS (raw {raw:6.1f}), peak {db_peak(buf * g):6.1f} dBFS, send {send_amt:.2f}")
    print(f"    [race] dry rms {db_rms(dry):.2f} dBFS, peak {db_peak(dry):.2f} dBFS")
    ir = make_ir(dur=2.4, predelay=0.018, t60=(2.8, 1.9, 0.95), bands=(350.0, 2600.0), seed=52,
                 channels=2, hp=220.0, lp=9000.0, early=0.25)
    wet = reverb_circular(send, ir)
    print(f"    [race] wet rms {db_rms(wet):.2f} dBFS")
    mix = dry + wet
    info = {}
    y = master(mix, peak_db=-1.5, rms_db=-14.5, loop=True, hp_hz=30.0, lp_hz=16500.0, info=info,
               peaks=[(95.0, 0.4, 0.6), (360.0, 1.0, 0.8), (1200.0, 0.5, 1.0), (3200.0, 0.6, 0.8), (8500.0, 0.2, 0.7)])
    print(f"    [race] master: rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


# ---------------------------------------------------------------------------
# Result stinger: suspended A6/9 lifting into a resolved Dmaj9 (4.6 s, stereo)
# ---------------------------------------------------------------------------
@asset("stinger_result.wav", "music", 2, False, (3.0, 5.0), peak_db=-1.6, rms_db=-17.0,
       notes="Auflösender Ergebnis-Stinger (4,60 s, stereo): A6/9-Spannung mit aufsteigendem "
             "Glas-Glocken-Lauf (E5-A5-C#6-E6), Auflösung bei 0,55 s in warmes Dmaj9 mit "
             "Supersaw-Pad, Glas-Chor, Bass D2, aufsteigendem Glocken-Arpeggio (D5-F#5-A5-D6-F#6-A6), "
             "Sub-Impuls, Schimmer-Swell und langem Hall.")
def build_stinger_result():
    N = n_samples(4.6)
    rng = np.random.default_rng(4600)
    dry = np.zeros((N, 2), dtype=np.float64)
    send = np.zeros((N, 2), dtype=np.float64)

    # --- suspended A6/9 pad (0 - 0.9 s) ---
    sus = np.zeros((N, 2), dtype=np.float64)
    place_stereo(sus, 0, _title_pad_chord([45, 52, 59, 61, 66], 0.62, cutoff=2350.0, attack=0.22, release=0.62,
                                          voices=5, detune=10.0, seed=901))
    # --- resolved Dmaj9 pad (0.55 s on) ---
    res = np.zeros((N, 2), dtype=np.float64)
    place_stereo(res, n_samples(0.55), _title_pad_chord([50, 57, 66, 73, 76, 81], 2.0, cutoff=3000.0, attack=0.10,
                                                         release=2.25, voices=5, detune=9.0, seed=902))
    # --- airy glass choir ---
    air = np.zeros((N, 2), dtype=np.float64)
    place_stereo(air, n_samples(0.55), _title_air_pad([74, 78, 81, 85, 88], 2.0, attack=0.18, release=2.0, seed=903))
    # --- bass: dominant A -> tonic D ---
    bass = np.zeros((N, 2), dtype=np.float64)
    place_mono(bass, 0, _title_bass_sustain(midi_to_hz(45), 0.85, seed=904), gain=0.62, pan=0.0)
    place_mono(bass, n_samples(0.55), _title_bass_sustain(midi_to_hz(38), 2.9, seed=905), gain=1.0, pan=0.0)
    # --- bells ---
    bell = np.zeros((N, 2), dtype=np.float64)
    for i, (m, tt, v, pan) in enumerate([(76, 0.0, 0.55, -0.36), (81, 0.065, 0.62, -0.12), (85, 0.13, 0.68, 0.14), (88, 0.195, 0.74, 0.36)]):
        note = glass_chime(midi_to_hz(m), dur=1.1, bright=0.9, decay=0.45, seed=910 + i, release=0.08)
        place_mono(bell, n_samples(tt), note, gain=v, pan=pan)
    for i, m in enumerate([74, 78, 81, 86, 90, 93]):
        tt = 0.55 + i * 0.062
        note = glass_chime(midi_to_hz(m), dur=2.6, bright=0.95 + 0.04 * i, decay=0.85 + 0.04 * i, seed=920 + i, release=0.25)
        place_mono(bell, n_samples(tt), note, gain=0.80 + 0.05 * i, pan=[-0.32, 0.26, -0.10, 0.32, -0.26, 0.16][i])
    for tt, m, v, pan in [(1.55, 93, 0.26, 0.52), (1.9, 98, 0.18, -0.52), (2.3, 95, 0.15, 0.36), (2.7, 100, 0.10, -0.36)]:
        note = glass_chime(midi_to_hz(m), dur=1.6, bright=0.75, decay=0.5, seed=int(tt * 100) + m, release=0.2)
        place_mono(bell, n_samples(tt), note, gain=v, pan=pan)
    # --- FX: sub boom, riser into resolution, airy shimmer ---
    fx = np.zeros((N, 2), dtype=np.float64)
    boom = soft_kick(dur=0.95, f_start=92.0, f_end=36.0, pitch_tau=0.09, decay=0.30, click=0.04, lp=160.0, seed=931, drive=1.35)
    place_mono(fx, n_samples(0.55), boom, gain=0.95, pan=0.0)
    nn = n_samples(0.75)
    tt = tgrid(nn)
    env = smoothstep(tt / 0.72) ** 2.2 * smoothstep((0.75 - tt) / 0.05)
    sw = moving_band_noise(nn, 420.0 * (4800.0 / 420.0) ** ((tt / 0.75) ** 1.6), 700.0, 932) * env
    place_stereo(fx, 0, np.stack([sw, np.roll(sw, 241)], axis=1), gain=0.9)
    nn2 = n_samples(1.25)
    tt2 = tgrid(nn2)
    env2 = (1.0 - np.exp(-tt2 / 0.02)) * np.exp(-tt2 / 0.46)
    sh1 = fft_noise(nn2, 3000.0, 11000.0, 933, order=1.5) * env2
    sh2 = fft_noise(nn2, 3000.0, 11000.0, 934, order=1.5) * env2
    place_stereo(fx, n_samples(0.55), np.stack([sh1, sh2], axis=1) * 0.55, gain=0.95)

    stems = [
        ("sus_pad", sus, -18.5, 0.75),
        ("resolve_pad", res, -14.5, 0.65),
        ("air", air, -19.5, 0.85),
        ("bass", bass, -17.0, 0.12),
        ("bells", bell, -14.0, 0.85),
        ("fx", fx, -20.0, 0.55),
    ]
    for name, buf, target, send_amt in stems:
        raw = db_rms(buf)
        if raw < -120:
            continue
        g = db_to_lin(target - raw)
        dry += buf * g
        send += buf * (g * send_amt)
        print(f"    [stinger] stem {name:11s} rms {target:6.1f} dBFS (raw {raw:6.1f}), peak {db_peak(buf * g):6.1f} dBFS, send {send_amt:.2f}")
    print(f"    [stinger] dry rms {db_rms(dry):.2f} dBFS, peak {db_peak(dry):.2f} dBFS")
    ir = make_ir(dur=3.0, predelay=0.02, t60=(3.7, 2.6, 1.25), bands=(350.0, 2600.0), seed=61,
                 channels=2, hp=180.0, lp=8800.0, early=0.2)
    wet = reverb_linear(send, ir, out_len=N)
    print(f"    [stinger] wet rms {db_rms(wet):.2f} dBFS")
    mix = dry + wet
    mix = fade_edges(mix, 0.0015, 0.6)
    info = {}
    y = master(mix, peak_db=-1.6, rms_db=-17.0, loop=False, hp_hz=28.0, lp_hz=16500.0, info=info,
               peaks=[(90.0, 0.6, 0.6), (380.0, -1.8, 0.9), (3000.0, 1.0, 0.8), (7500.0, 2.0, 0.55), (11000.0, 1.5, 0.7)])
    y = fade_edges(y, 0.0, 0.25)
    print(f"    [stinger] master: rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


# ============================================================================
# AMBIENCE
# ============================================================================
def _stereo_band(N: int, lo: float, hi: float, seed_base: int, order: float = 1.5,
                 tilt: float = -0.3, env_l=None, env_r=None, corr: float = 0.25):
    """Stereo circular noise band with a controllable L/R correlation (0..1)."""
    common = fft_noise(N, lo, hi, seed_base, order=order, tilt=tilt)
    ind_l = fft_noise(N, lo, hi, seed_base + 1, order=order, tilt=tilt)
    ind_r = fft_noise(N, lo, hi, seed_base + 2, order=order, tilt=tilt)
    c = math.sqrt(max(0.0, min(1.0, corr)))
    s = math.sqrt(max(0.0, 1.0 - corr))
    L = c * common + s * ind_l
    R = c * common + s * ind_r
    if env_l is not None:
        L = L * env_l
    if env_r is not None:
        R = R * env_r
    return np.stack([L, R], axis=1)


def _alien_call(seed: int = 0, base_hz: float = 470.0, dur: float = 1.9):
    """Rare, distant, whale/glass-bird-like call: gliding harmonic voice with formants."""
    n = n_samples(dur)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    ctrl_t = np.array([0.0, 0.16, 0.42, 0.72, 1.02, 1.45, 1.9])
    ctrl_s = np.array([-1.5, -2.0, 4.0, 7.0, 3.0, -1.0, -4.0])
    semis = np.interp(t, ctrl_t, ctrl_s)
    vib = 0.28 * smoothstep((t - 0.25) / 0.4) * np.sin(TAU * 4.6 * t + 0.5)
    f_inst = base_hz * 2.0 ** ((semis + vib) / 12.0)
    tone = additive_tone(f_inst, n, [1.0, 0.34, 0.17, 0.09, 0.05, 0.025], rng=rng)
    tone += 0.22 * additive_tone(f_inst * 1.4983, n, [1.0, 0.25, 0.1], rng=rng)
    env = smoothstep(t / 0.22) * smoothstep((dur - t) / 0.65)
    env *= 0.75 + 0.25 * np.sin(np.pi * np.clip(t / dur, 0.0, 1.0))
    breath = fft_noise(n, 700.0, 2600.0, seed + 5, order=1.5) * env * 0.10
    y = (tone + breath) * env
    y = apply_spectral(y, lambda f: bp_H(f, 220.0, 3200.0, 1.7) * peaking_H(f, 900.0, 4.0, 1.2) * peaking_H(f, 1700.0, 2.5, 1.5), pad_s=0.15)
    y = fade_edges(y, 0.0, 0.1)
    return y / (peak_of(y) + 1e-9)


@asset("amb_sea.wav", "ambience", 2, True, (30.0, 45.0), peak_db=-3.0, rms_db=-20.5,
       notes="Meeresrauschen bei Sonnenuntergang (40,0 s, stereo, Loop): sieben unregelmäßige "
             "Wellenfronten (Rauschen in Tiefe/Mitte/Schaum, jeweils mit eigenem Hüllkurvenversatz), "
             "Windböen, Wasserzupfen und zwei sehr seltene, ferne fremdartige Rufe (bei 9,4 s links "
             "und 29,0 s rechts) mit langem Hall; alle Rauschbetten und Hüllkurven zyklisch erzeugt.")
def build_amb_sea():
    T = 40.0
    N = n_samples(T)
    idxn = np.arange(N, dtype=np.float64)
    waves = [(0.5, 0.85, 1.5, 3.6), (6.1, 1.0, 1.3, 3.2), (11.7, 0.65, 1.8, 4.0), (17.9, 0.95, 1.4, 3.4),
             (22.7, 0.72, 1.7, 3.8), (28.5, 0.9, 1.3, 3.2), (34.2, 0.68, 1.8, 4.0)]

    def envs(shift: float, amul: float):
        low = np.zeros(N, dtype=np.float64)
        mid = np.zeros(N, dtype=np.float64)
        hi = np.zeros(N, dtype=np.float64)
        foam = np.zeros(N, dtype=np.float64)
        for i, (t0, amp, rise, fall) in enumerate(waves):
            a = amp * amul * (1.0 + 0.10 * math.sin(i * 1.7 + shift * 9.0))
            low += a * periodic_swell(N, t0 + shift, rise, fall)
            mid += a * periodic_swell(N, t0 + shift + 0.13, rise * 0.85, fall * 0.82)
            hi += a * periodic_swell(N, t0 + shift + 0.72 * rise, 0.55, fall * 0.55)
            foam += a * periodic_swell(N, t0 + shift + 0.95 * rise, 0.50, fall * 0.42, power=1.35)
        low = 0.22 + 0.78 * low / low.max()
        mid = 0.16 + 0.84 * mid / mid.max()
        hi = hi / hi.max()
        foam = foam / foam.max()
        return low, mid, hi, foam

    lowL, midL, hiL, foamL = envs(0.0, 1.0)
    lowR, midR, hiR, foamR = envs(0.11, 0.94)

    def wind_env(ph: float):
        g = 0.58 + 0.27 * np.sin(TAU * 3.0 * idxn / N + ph) + 0.15 * np.sin(TAU * 7.0 * idxn / N + 1.7 * ph)
        gusts = (periodic_swell(N, 3.2, 4.5, 6.0) + 0.8 * periodic_swell(N, 19.5, 5.0, 6.5)
                 + 0.7 * periodic_swell(N, 30.5, 4.0, 5.0))
        g = np.clip(g, 0.15, 1.0) * (0.55 + 0.45 * gusts / max(float(gusts.max()), 1e-9))
        return g

    windL = wind_env(0.0)
    windR = wind_env(1.9)
    gurL = np.clip(0.50 + 0.35 * np.sin(TAU * 17.0 * idxn / N + 0.4) * np.sin(TAU * 5.0 * idxn / N + 1.2)
                   + 0.15 * np.sin(TAU * 29.0 * idxn / N + 0.3), 0.05, 1.0)
    gurR = np.clip(0.50 + 0.35 * np.sin(TAU * 17.0 * idxn / N + 2.1) * np.sin(TAU * 5.0 * idxn / N + 0.3)
                   + 0.15 * np.sin(TAU * 29.0 * idxn / N + 1.7), 0.05, 1.0)
    rumL = 0.75 + 0.25 * np.sin(TAU * 2.0 * idxn / N + 0.3)
    rumR = 0.75 + 0.25 * np.sin(TAU * 2.0 * idxn / N + 1.4)

    layers = [
        ("surf_low", _stereo_band(N, 32.0, 190.0, 7101, 1.6, -0.20, lowL, lowR, corr=0.50), -27.0),
        ("surf_mid", _stereo_band(N, 180.0, 1300.0, 7111, 1.5, -0.35, midL, midR, corr=0.38), -24.0),
        ("wash", _stereo_band(N, 1100.0, 4300.0, 7121, 1.5, -0.30, hiL, hiR, corr=0.25), -29.0),
        ("foam", _stereo_band(N, 3800.0, 11000.0, 7131, 1.6, -0.20, foamL, foamR, corr=0.15), -31.0),
        ("rumble", _stereo_band(N, 24.0, 80.0, 7141, 1.5, -0.20, rumL, rumR, corr=0.55), -33.0),
        ("wind_low", _stereo_band(N, 200.0, 700.0, 7151, 1.4, -0.40, windL, windR, corr=0.25), -29.0),
        ("wind_mid", _stereo_band(N, 600.0, 1800.0, 7161, 1.4, -0.35, windR, windL, corr=0.20), -32.0),
        ("wind_air", _stereo_band(N, 1800.0, 4500.0, 7171, 1.4, -0.40, windL, windR, corr=0.15), -36.0),
        ("lap_l", _stereo_band(N, 450.0, 2000.0, 7181, 1.4, -0.30, gurL, None, corr=0.05), -36.0),
        ("lap_r", _stereo_band(N, 450.0, 2000.0, 7191, 1.4, -0.30, None, gurR, corr=0.05), -36.0),
    ]
    dry = _layer_mix(layers, N)
    x = np.stack([fft_noise(N, 500.0, 2400.0, 7201, order=1.4) * gurL, fft_noise(N, 500.0, 2400.0, 7202, order=1.4) * gurR], axis=1) * 0.0  # placeholder (kept empty)
    # --- rare alien calls (event bus + circular reverb) ---
    call_bus = np.zeros((N, 2), dtype=np.float64)
    call = _alien_call(seed=7301, base_hz=470.0, dur=1.9)
    place_mono(call_bus, n_samples(9.4), call, gain=0.20, wrap=True, pan=-0.46)
    place_mono(call_bus, n_samples(9.4 + 0.62), call, gain=0.075, wrap=True, pan=0.42)
    call2 = _alien_call(seed=7302, base_hz=430.0, dur=2.1)
    place_mono(call_bus, n_samples(29.0), call2, gain=0.19, wrap=True, pan=0.50)
    place_mono(call_bus, n_samples(29.0 + 0.68), call, gain=0.065, wrap=True, pan=-0.40)
    ir = make_ir(dur=3.2, predelay=0.03, t60=(3.8, 2.8, 1.4), bands=(350.0, 2600.0), seed=71,
                 channels=2, hp=220.0, lp=7500.0, early=0.15)
    call_wet = reverb_circular(call_bus, ir)
    call_total = call_bus + 0.9 * call_wet
    print(f"    [sea] dry rms {db_rms(dry):.2f} dBFS, peak {db_peak(dry):.2f} dBFS")
    print(f"    [sea] calls dry peak {db_peak(call_bus):.2f} dBFS, wet rms {db_rms(call_wet):.2f} dBFS")
    mix = dry + call_total
    info = {}
    y = master(mix, peak_db=-3.0, rms_db=-20.5, loop=True, hp_hz=25.0, lp_hz=15000.0, info=info,
               peaks=[(70.0, 0.5, 0.6), (300.0, -0.8, 0.8), (2800.0, 1.2, 0.7)])
    print(f"    [sea] master: rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    # call peak relative to final master
    call_peak_rel = db_peak(call_total) + (db_rms(y) - db_rms(mix))
    print(f"    [sea] approx call peak in master: {call_peak_rel:.1f} dBFS; call events at 9.4 s (L) and 29.0 s (R)")
    return y


def _deep_pipe(midis, dur: float, attack: float = 1.7, release: float = 2.8, seed: int = 0, glide: float = 0.985):
    n = n_samples(dur + release)
    t = tgrid(n)
    rng = np.random.default_rng(seed)
    out = np.zeros((n, 2), dtype=np.float64)
    total = dur + release
    for m in midis:
        f0 = midi_to_hz(m)
        f_curve = f0 * (1.0 + (glide - 1.0) * smoothstep(t / total) + 0.0025 * np.sin(TAU * 0.31 * t + rng.uniform(0.0, TAU)))
        for det, pan in ((4.0, 0.42), (-4.0, -0.42)):
            tone = additive_tone(f_curve * 2.0 ** (det / 1200.0), n, [1.0, 0.42, 0.20, 0.10, 0.05, 0.025], rng=rng)
            gl, gr = pan_gains(pan)
            out[:, 0] += gl * tone
            out[:, 1] += gr * tone
        out[:, 0] += 0.35 * np.sin(TAU * 0.5 * f0 * t + rng.uniform(0, TAU))
        out[:, 1] += 0.35 * np.sin(TAU * 0.5 * f0 * t + rng.uniform(0, TAU))
    out *= env_asr(n, attack, release)[:, None]
    out = apply_spectral(out, lambda f: bp_H(f, 40.0, 900.0, 1.6) * peaking_H(f, 230.0, 4.0, 1.1) * peaking_H(f, 520.0, 2.0, 1.5), pad_s=0.3)
    return out / math.sqrt(len(midis) * 2.0)


def _deep_click(f0: float = 1400.0, seed: int = 0, dur: float = 0.12, decay: float = 0.02):
    n = n_samples(dur)
    t = tgrid(n)
    f = f0 * (1.0 + 0.35 * np.exp(-t / 0.006))
    ph = glide_phase(f)
    env = (1.0 - np.exp(-t / 0.0006)) * np.exp(-t / decay)
    y = np.sin(ph) * env + 0.35 * np.sin(2.0 * ph + 0.4) * np.exp(-t / (decay * 0.6))
    y += 0.25 * fft_noise(n, 800.0, 5000.0, seed + 3) * np.exp(-t / 0.0025)
    y = apply_spectral(y, lambda fr: bp_H(fr, 400.0, 4200.0, 1.8), pad_s=0.03)
    y = fade_edges(y, 0.0, 0.02)
    return y / (peak_of(y) + 1e-9)


def _deep_ping(f0: float = 620.0, dur: float = 1.6, seed: int = 0):
    n = n_samples(dur)
    t = tgrid(n)
    f = f0 * (1.0 - 0.015 * smoothstep(t / dur))
    ph = glide_phase(f)
    env = (1.0 - np.exp(-t / 0.006)) * np.exp(-t / 0.42)
    y = (np.sin(ph) + 0.32 * np.sin(2.0 * ph + 0.4) + 0.12 * np.sin(3.0 * ph + 0.8)) * env
    y = apply_spectral(y, lambda fr: bp_H(fr, 180.0, 2400.0, 1.6) * peaking_H(fr, f0, 3.0, 2.0), pad_s=0.1)
    y = fade_edges(y, 0.0, 0.25)
    return y / (peak_of(y) + 1e-9)


@asset("amb_deep.wav", "ambience", 2, True, (30.0, 45.0), peak_db=-3.5, rms_db=-20.0,
       notes="Unterwasser-Ambiente (40,0 s, stereo, Loop): tiefer Sub-Drone mit langsamen "
             "Schwebungen, drei ferne tiefe Röhren-/Orgel-Schwellen (D, G, A, bei 5,0 / 17,5 / 29,0 s), "
             "Hydrophon-Rauschen mit Schimmer, seltene ferne Klick-Cluster und zwei leise Sonar-Pings "
             "mit langem, dunklem Hall; alles zyklisch erzeugt.")
def build_amb_deep():
    T = 40.0
    N = n_samples(T)
    idxn = np.arange(N, dtype=np.float64)
    t = idxn / SR

    def snap(freq: float) -> float:
        return round(freq * T) / T

    # --- sub drone (frequencies snapped to loop harmonics; slow periodic AM) ---
    sub = np.zeros((N, 2), dtype=np.float64)
    drone_specs = [(32.5, 1.00, 0.0), (36.0, 0.68, 0.0), (43.75, 0.58, 0.28), (43.9, 0.42, -0.28),
                   (55.0, 0.52, 0.16), (65.8, 0.28, -0.16), (87.5, 0.16, 0.32)]
    for i, (f, amp, pan) in enumerate(drone_specs):
        f = snap(f)
        ph = TAU * f * t + 0.4 * i
        am = 0.72 + 0.28 * np.sin(TAU * (round((0.075 + 0.025 * (i % 3)) * T) / T) * t + i * 1.3)
        tone = (np.sin(ph) + 0.18 * np.sin(2.0 * ph + 0.3)) * am
        gl, gr = pan_gains(pan + 0.08 * math.sin(i * 2.1))
        sub[:, 0] += amp * gl * tone
        sub[:, 1] += amp * gr * tone

    # --- deep pipes ---
    pipes = np.zeros((N, 2), dtype=np.float64)
    place_stereo(pipes, n_samples(5.0), _deep_pipe([38, 45, 50, 54], 5.2, 1.9, 3.2, seed=8101), gain=1.0, wrap=True)
    place_stereo(pipes, n_samples(17.5), _deep_pipe([43, 50, 55, 59], 5.0, 1.7, 3.0, seed=8102), gain=0.9, wrap=True)
    place_stereo(pipes, n_samples(29.0), _deep_pipe([33, 40, 45, 49], 5.0, 1.9, 3.2, seed=8103), gain=0.95, wrap=True)
    place_stereo(pipes, n_samples(36.5), _deep_pipe([62, 69], 2.2, 1.0, 1.8, seed=8104), gain=0.35, wrap=True)

    # --- hydrophone bed + shimmer ---
    bed_am_l = 0.65 + 0.35 * np.sin(TAU * 3.0 * idxn / N + 0.4)
    bed_am_r = 0.65 + 0.35 * np.sin(TAU * 3.0 * idxn / N + 1.5)
    shim_am = 0.35 + 0.65 * (0.5 + 0.5 * np.sin(TAU * 2.0 * idxn / N + 0.8)) * (0.6 + 0.4 * np.sin(TAU * 9.0 * idxn / N + 0.2))
    layers = [
        ("sub", sub, -27.8),
        ("pipes", pipes, -26.8),
        ("bed_low", _stereo_band(N, 70.0, 420.0, 8201, 1.5, -0.35, bed_am_l, bed_am_r, corr=0.40), -29.5),
        ("bed_prs", _stereo_band(N, 320.0, 950.0, 8211, 1.4, -0.40, 0.5 + 0.5 * bed_am_r, 0.5 + 0.5 * bed_am_l, corr=0.25), -36.0),
        ("shimmer", _stereo_band(N, 1800.0, 5200.0, 8221, 1.5, -0.55, shim_am, np.roll(shim_am, 4800), corr=0.10), -36.5),
    ]
    dry = _layer_mix(layers, N)

    # --- distant clicks + sonar pings (event bus) ---
    event_bus = np.zeros((N, 2), dtype=np.float64)
    rng = np.random.default_rng(8400)
    clusters = [
        (7.8, [0.0, 0.16, 0.34, 0.47], [1400.0, 1750.0, 1250.0, 1900.0]),
        (13.9, [0.0, 0.21, 0.38], [1100.0, 1500.0, 1300.0]),
        (22.1, [0.0, 0.13, 0.27, 0.45, 0.60], [1600.0, 2000.0, 1450.0, 1800.0, 1350.0]),
        (32.4, [0.0, 0.18, 0.33, 0.49], [1250.0, 1500.0, 1100.0, 1700.0]),
        (37.2, [0.0, 0.15, 0.35], [1400.0, 1200.0, 1650.0]),
    ]
    click_times = []
    for cidx, (t0, offs, freqs) in enumerate(clusters):
        for j, (off, f0) in enumerate(zip(offs, freqs)):
            tt = t0 + off + rng.uniform(-0.012, 0.012)
            g = rng.uniform(0.55, 1.0) * (0.9 if j == 0 else 0.78)
            pan = rng.uniform(-0.68, 0.68)
            click = _deep_click(f0=f0, seed=8500 + cidx * 10 + j, dur=0.12, decay=rng.uniform(0.014, 0.028))
            place_mono(event_bus, n_samples(tt), click, gain=g, wrap=True, pan=pan)
            click_times.append(round(tt, 2))
    for k, (tt, f0) in enumerate([(2.6, 1500.0), (19.8, 1300.0), (25.5, 1700.0), (35.0, 1200.0)]):
        click = _deep_click(f0=f0, seed=8600 + k, dur=0.12, decay=0.02)
        place_mono(event_bus, n_samples(tt), click, gain=0.62, wrap=True, pan=rng.uniform(-0.6, 0.6))
        click_times.append(tt)
    ping_times = []
    for tt, f0, g, pan in [(10.6, 620.0, 0.80, -0.32), (26.2, 520.0, 0.70, 0.36)]:
        ping = _deep_ping(f0=f0, dur=1.6, seed=int(f0))
        place_mono(event_bus, n_samples(tt), ping, gain=g, wrap=True, pan=pan)
        ping_times.append(tt)
    # normalize event bus relative to the drone so clicks/pings sit behind the pipes
    ev_raw = db_rms(event_bus)
    ev_gain = db_to_lin(-38.5 - ev_raw)
    event_bus *= ev_gain
    ir = make_ir(dur=3.6, predelay=0.035, t60=(4.2, 3.1, 1.5), bands=(350.0, 2400.0), seed=81,
                 channels=2, hp=160.0, lp=6500.0, early=0.15)
    ev_wet = reverb_circular(event_bus, ir)
    ev_total = event_bus + 1.25 * ev_wet
    print(f"    [deep] dry rms {db_rms(dry):.2f} dBFS, peak {db_peak(dry):.2f} dBFS")
    print(f"    [deep] events dry peak {db_peak(event_bus):.2f} dBFS, total peak {db_peak(ev_total):.2f} dBFS, rms {db_rms(ev_total):.2f} dBFS")
    print(f"    [deep] click times: {click_times}; ping times: {ping_times}")
    mix = dry + ev_total
    info = {}
    y = master(mix, peak_db=-3.5, rms_db=-20.0, loop=True, hp_hz=22.0, lp_hz=12000.0, info=info,
               peaks=[(45.0, 0.5, 0.6), (130.0, 0.8, 0.7), (650.0, -1.0, 0.8), (2600.0, 0.5, 0.8)])
    print(f"    [deep] master: rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


# ============================================================================
# VEHICLE LOOPS (mono, seamless)
# ============================================================================
def _snap(freq: float, dur_s: float) -> float:
    """Snap a frequency to an integer number of cycles per loop (exact periodicity)."""
    return round(freq * dur_s) / dur_s


def _bubble(f0: float = 900.0, dur: float = 0.07, rise: float = 0.35, decay: float = 0.5, seed: int = 0):
    """Single bubble: short resonant chirp with rising pitch and exponential decay."""
    n = n_samples(dur)
    t = tgrid(n)
    f = f0 * (1.0 + rise * (1.0 - np.exp(-t / (0.35 * dur))))
    ph = glide_phase(f)
    env = (1.0 - np.exp(-t / 0.0008)) * np.exp(-t / (decay * dur))
    y = np.sin(ph) * env + 0.28 * np.sin(2.0 * ph + 0.3) * env ** 2 + 0.10 * np.sin(3.0 * ph) * env ** 3
    y = fade_edges(y, 0.0, min(0.01, dur * 0.3))
    return y / (peak_of(y) + 1e-9)


@asset("engine_idle.wav", "vehicle", 1, True, (2.0, 6.0), peak_db=-9.5, rms_db=-20.5,
       notes="Leerlauf-Schleife (3,0 s, mono): weiches, tiefes Summen bei 58 Hz mit langsamen "
             "Schwebungen, sanftes Turbinen-Winseln (ca. 467 Hz + 700 Hz) und luftigem Wasserbett; "
             "alle Frequenzen auf Loop-Harmonische gerastet, exakt nahtlos.")
def build_engine_idle():
    T = 3.0
    N = n_samples(T)
    t = tgrid(N)
    f0 = _snap(58.0, T)
    f_curve = f0 * (1.0 + 0.0035 * np.sin(TAU * 6.0 * t) + 0.0018 * np.sin(TAU * 2.0 * t + 0.7))
    amps = np.array([1.0 / k ** 1.30 for k in range(1, 15)])
    amps[1::2] *= 0.82
    body = additive_tone(f_curve, N, amps, rng=np.random.default_rng(1))
    body *= 0.86 + 0.10 * np.sin(TAU * 2.0 * t) + 0.04 * np.sin(TAU * 6.0 * t + 0.5)
    sub = 0.62 * np.sin(TAU * f0 * t) + 0.28 * np.sin(TAU * _snap(29.0, T) * t + 0.3)
    fw = _snap(466.667, T)
    whine = additive_tone(fw * (1.0 + 0.0012 * np.sin(TAU * 4.0 * t)), N, [1.0, 0.34, 0.14, 0.05], rng=np.random.default_rng(2))
    whine *= 0.72 + 0.28 * np.sin(TAU * 3.0 * t + 0.4)
    whine2 = (np.sin(TAU * _snap(700.333, T) * t) * (0.7 + 0.3 * np.sin(TAU * 1.0 * t + 1.0))
              + 0.4 * np.sin(TAU * _snap(700.0, T) * t))
    bed = fft_noise(N, 140.0, 1100.0, 501, order=1.6, tilt=-0.3) * (0.78 + 0.22 * np.sin(TAU * 1.0 * t + 0.3))
    bed2 = fft_noise(N, 1200.0, 3800.0, 502, order=1.6, tilt=-0.4) * (0.6 + 0.4 * np.sin(TAU * (4.0 / 3.0) * t + 1.1))
    mix = _layer_mix([
        ("body", body, -12.0), ("sub", sub, -13.5), ("whine", whine, -23.0),
        ("whine2", whine2, -27.0), ("bed", bed, -25.0), ("bed2", bed2, -31.0),
    ], N)
    mix = apply_spectral(
        mix,
        lambda f: lp_H(f, 4200.0, 2.0) * hp_H(f, 32.0, 2.0) * peaking_H(f, 110.0, 2.0, 0.9) * peaking_H(f, 320.0, 1.5, 1.2),
        circular=True,
    )
    info = {}
    y = master(mix, peak_db=-9.5, rms_db=-20.5, loop=True, hp_hz=28.0, lp_hz=7000.0, info=info)
    print(f"    [idle] rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


@asset("engine_cruise.wav", "vehicle", 1, True, (2.0, 6.0), peak_db=-6.5, rms_db=-16.5,
       notes="Reisegeschwindigkeits-Schleife (4,0 s, mono): satter, harmonischer Summ-/Winsel-Teppich "
             "bei 84 Hz (bis 26 Harmonische, leicht verstimmt für Breite), Sub bei 42/84 Hz, klare "
             "Turbine bei 840/1260 Hz mit 4–8-Hz-Pulsation und Strömungsrauschen; exakt nahtlos.")
def build_engine_cruise():
    T = 4.0
    N = n_samples(T)
    t = tgrid(N)
    f0 = _snap(84.0, T)
    f_curve = f0 * (1.0 + 0.0025 * np.sin(TAU * 8.0 * t) + 0.0015 * np.sin(TAU * 3.0 * t + 0.4))
    amps = np.array([1.0 / k ** 1.02 for k in range(1, 27)])
    amps[1::2] *= 0.88
    body = additive_tone(f_curve, N, amps, rng=np.random.default_rng(11))
    body *= 0.84 + 0.10 * np.sin(TAU * 8.0 * t + 0.2) + 0.06 * np.sin(TAU * 2.0 * t + 0.6)
    det = additive_tone(_snap(84.25, T) * (1.0 + 0.0025 * np.sin(TAU * 8.0 * t + 0.4)), N, amps, rng=np.random.default_rng(12))
    sub = (0.55 * np.sin(TAU * f0 * t) + 0.30 * np.sin(TAU * _snap(42.0, T) * t + 0.4)
           + 0.18 * np.sin(TAU * _snap(168.0, T) * t + 0.8))
    fw = _snap(840.0, T)
    whine = additive_tone(fw * (1.0 + 0.0016 * np.sin(TAU * 6.0 * t + 0.3)), N, [1.0, 0.40, 0.20, 0.09, 0.04], rng=np.random.default_rng(13))
    whine *= 0.74 + 0.26 * np.sin(TAU * 4.0 * t + 0.5)
    fw2 = _snap(1260.0, T)
    whine2 = additive_tone(fw2 * (1.0 + 0.0012 * np.sin(TAU * 5.0 * t)), N, [1.0, 0.30, 0.12], rng=np.random.default_rng(14))
    whine2 *= 0.70 + 0.30 * np.sin(TAU * 2.0 * t + 1.0)
    whine2 += 0.6 * np.sin(TAU * _snap(1259.75, T) * t + 0.3)
    bed = fft_noise(N, 200.0, 1800.0, 511, order=1.6, tilt=-0.3) * (0.80 + 0.20 * np.sin(TAU * 8.0 * t))
    hi = fft_noise(N, 1800.0, 5200.0, 512, order=1.6, tilt=-0.4) * (0.65 + 0.35 * np.sin(TAU * 4.0 * t + 0.9))
    mix = _layer_mix([
        ("body", body, -10.5), ("det", det, -15.5), ("sub", sub, -13.0), ("whine", whine, -20.0),
        ("whine2", whine2, -24.0), ("bed", bed, -22.0), ("hi", hi, -29.0),
    ], N)
    mix = apply_spectral(
        mix,
        lambda f: (lp_H(f, 6000.0, 2.0) * hp_H(f, 30.0, 2.0) * peaking_H(f, 170.0, 2.0, 0.9)
                   * peaking_H(f, 420.0, 1.5, 1.0) * peaking_H(f, 900.0, 1.5, 1.2) * peaking_H(f, 1500.0, 1.0, 1.3)),
        circular=True,
    )
    info = {}
    y = master(mix, peak_db=-6.5, rms_db=-16.5, loop=True, hp_hz=28.0, lp_hz=9000.0, info=info)
    print(f"    [cruise] rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


@asset("engine_boost.wav", "vehicle", 1, True, (2.0, 6.0), peak_db=-4.5, rms_db=-13.5,
       notes="Boost-Schleife (4,0 s, mono): druckvoller, leicht angefahrener 110-Hz-Motor (30 Harmonische, "
             "Quinte 165 Hz, Sub 55 Hz), hochdrehende Turbine bei 1330/1995 Hz mit 8-12-Hz-Pulsation, "
             "breites Druck-Rauschen (90-3000 Hz) und leichtes Zischen; exakt nahtlos.")
def build_engine_boost():
    T = 4.0
    N = n_samples(T)
    t = tgrid(N)
    f0 = _snap(110.0, T)
    f_curve = f0 * (1.0 + 0.0040 * np.sin(TAU * 12.0 * t) + 0.0020 * np.sin(TAU * 3.0 * t + 0.5))
    amps = np.array([1.0 / k ** 0.95 for k in range(1, 31)])
    amps[1::2] *= 0.92
    body = additive_tone(f_curve, N, amps, rng=np.random.default_rng(21))
    body *= 0.82 + 0.12 * np.sin(TAU * 12.0 * t) + 0.06 * np.sin(TAU * 2.0 * t + 0.7)
    body = np.tanh(body / (float(np.std(body)) + 1e-9) * 1.05) / 1.05
    det = additive_tone(_snap(110.5, T) * (1.0 + 0.0040 * np.sin(TAU * 12.0 * t + 0.6)), N, amps, rng=np.random.default_rng(22))
    fifth = additive_tone(_snap(165.0, T) * (1.0 + 0.0030 * np.sin(TAU * 6.0 * t)), N, [1.0, 0.5, 0.28, 0.14, 0.07], rng=np.random.default_rng(23))
    sub = (0.70 * np.sin(TAU * _snap(55.0, T) * t) + 0.55 * np.sin(TAU * f0 * t + 0.3)
           + 0.25 * np.sin(TAU * _snap(82.5, T) * t + 0.6))
    fw = _snap(1330.0, T)
    whine = additive_tone(fw * (1.0 + 0.0045 * np.sin(TAU * 8.0 * t + 0.2)), N, [1.0, 0.45, 0.22, 0.10, 0.05], rng=np.random.default_rng(24))
    whine *= 0.70 + 0.30 * np.sin(TAU * 12.0 * t + 0.3)
    fw2 = _snap(1995.0, T)
    whine2 = additive_tone(fw2 * (1.0 + 0.0030 * np.sin(TAU * 6.0 * t)), N, [1.0, 0.30, 0.12], rng=np.random.default_rng(25))
    whine2 *= 0.70 + 0.30 * np.sin(TAU * 4.0 * t)
    roar = fft_noise(N, 90.0, 900.0, 521, order=1.4, tilt=-0.3) * (0.82 + 0.18 * np.sin(TAU * 12.0 * t))
    roar2 = fft_noise(N, 300.0, 3000.0, 522, order=1.5, tilt=-0.35) * (0.75 + 0.25 * np.sin(TAU * 12.0 * t + 0.5))
    hiss = fft_noise(N, 3000.0, 7000.0, 523, order=1.6, tilt=-0.4) * (0.70 + 0.30 * np.sin(TAU * 8.0 * t))
    mix = _layer_mix([
        ("body", body, -10.0), ("det", det, -14.0), ("fifth", fifth, -19.0), ("sub", sub, -10.5),
        ("whine", whine, -17.0), ("whine2", whine2, -22.5), ("roar", roar, -16.5), ("roar2", roar2, -19.5),
        ("hiss", hiss, -27.0),
    ], N)
    mix = apply_spectral(
        mix,
        lambda f: (lp_H(f, 6500.0, 2.0) * hp_H(f, 28.0, 2.0) * peaking_H(f, 110.0, 2.0, 0.9)
                   * peaking_H(f, 300.0, 2.0, 0.9) * peaking_H(f, 750.0, 2.0, 1.1) * peaking_H(f, 1500.0, 1.5, 1.3)
                   * peaking_H(f, 2600.0, 1.0, 1.4)),
        circular=True,
    )
    info = {}
    y = master(mix, peak_db=-4.5, rms_db=-13.5, loop=True, hp_hz=26.0, lp_hz=10000.0, info=info)
    print(f"    [boost] rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


@asset("water_rush.wav", "vehicle", 1, True, (2.0, 6.0), peak_db=-7.0, rms_db=-16.0,
       notes="Wasserrauschen an der Hülle (4,0 s, mono): breitbandiges Strömungsrauschen (160–3800 Hz), "
             "tiefe Bugwelle (45–170 Hz), Gischt (3,5–9 kHz) und mehrere periodisch modulierte "
             "Blubber-/Gurgelbänder (3,25–11,25 Hz); alle Modulationsraten sind Loop-teiler, exakt nahtlos.")
def build_water_rush():
    T = 4.0
    N = n_samples(T)
    t = tgrid(N)
    base = fft_noise(N, 160.0, 3800.0, 531, order=1.5, tilt=-0.35) * (0.86 + 0.14 * np.sin(TAU * 0.75 * t + 0.3))
    low = fft_noise(N, 45.0, 170.0, 532, order=1.5, tilt=-0.2) * (0.82 + 0.18 * np.sin(TAU * 1.25 * t + 0.7))
    spray = fft_noise(N, 3500.0, 9000.0, 533, order=1.6, tilt=-0.3) * (0.62 + 0.38 * np.sin(TAU * 2.5 * t + 1.1) * np.sin(TAU * 5.75 * t + 0.4))
    g1 = fft_noise(N, 550.0, 1400.0, 534, order=1.6, tilt=-0.2) * np.clip(0.55 + 0.45 * np.sin(TAU * 3.25 * t + 0.2) * np.sin(TAU * 7.75 * t + 1.1), 0.05, 1.0)
    g2 = fft_noise(N, 1200.0, 2600.0, 535, order=1.6, tilt=-0.2) * np.clip(0.55 + 0.45 * np.sin(TAU * 5.5 * t + 0.9) * np.sin(TAU * 9.0 * t + 0.3), 0.05, 1.0)
    g3 = fft_noise(N, 2400.0, 5200.0, 536, order=1.6, tilt=-0.2) * np.clip(0.50 + 0.50 * np.sin(TAU * 7.75 * t + 1.7) * np.sin(TAU * 11.25 * t + 0.6), 0.05, 1.0)
    hum = np.sin(TAU * 72.0 * t) * (0.7 + 0.3 * np.sin(TAU * 2.0 * t))
    mix = _layer_mix([
        ("base", base, -11.0), ("low", low, -16.0), ("spray", spray, -19.0), ("g1", g1, -19.0),
        ("g2", g2, -20.0), ("g3", g3, -22.0), ("hum", hum, -29.0),
    ], N)
    mix = apply_spectral(
        mix,
        lambda f: (lp_H(f, 11000.0, 2.0) * hp_H(f, 38.0, 2.0) * peaking_H(f, 220.0, 1.5, 0.9)
                   * peaking_H(f, 650.0, 2.0, 1.0) * peaking_H(f, 1800.0, 1.8, 1.1) * peaking_H(f, 4500.0, 1.5, 1.2)),
        circular=True,
    )
    info = {}
    y = master(mix, peak_db=-7.0, rms_db=-16.0, loop=True, hp_hz=32.0, lp_hz=13000.0, info=info)
    print(f"    [rush] rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y


@asset("dive_bubbles.wav", "vehicle", 1, True, (2.0, 6.0), peak_db=-8.5, rms_db=-19.5,
       notes="Unterwasser-Blubbern (4,0 s, mono): tiefes Rumpeln (35–160 Hz), Sub bei 55 Hz, bewegtes "
             "Wasserbett, vier Blasenströme (ca. 52 Blasen, 360–1600 Hz), tiefe Blobs (150–320 Hz) und "
             "hohe Tinks (1,7–3,2 kHz), alle Ereignisse zyklisch um den Loop-Punkt platziert.")
def build_dive_bubbles():
    T = 4.0
    N = n_samples(T)
    t = tgrid(N)
    rng = np.random.default_rng(424242)
    rum = fft_noise(N, 35.0, 160.0, 541, order=1.5, tilt=-0.2) * (0.8 + 0.2 * np.sin(TAU * 1.25 * t + 0.2))
    mov = fft_noise(N, 150.0, 700.0, 542, order=1.5, tilt=-0.35) * (0.72 + 0.28 * np.sin(TAU * 2.5 * t + 0.8))
    sub = 0.6 * np.sin(TAU * 55.0 * t) + 0.4 * np.sin(TAU * 54.75 * t + 0.4) + 0.3 * np.sin(TAU * 82.5 * t + 0.9)
    sub *= 0.8 + 0.2 * np.sin(TAU * 1.0 * t + 0.3)
    ev_bub = np.zeros(N, dtype=np.float64)
    ev_low = np.zeros(N, dtype=np.float64)
    ev_tink = np.zeros(N, dtype=np.float64)
    streams = [(0.35, 0.95, 14, 420.0, 1300.0), (1.35, 1.75, 10, 520.0, 1600.0),
               (2.15, 2.65, 16, 360.0, 1100.0), (3.15, 3.90, 12, 480.0, 1500.0)]
    for c0, c1, count, flo, fhi in streams:
        for _ in range(count):
            tt = rng.uniform(c0, c1)
            f0 = rng.uniform(flo, fhi)
            dur = rng.uniform(0.035, 0.10) * (700.0 / f0) ** 0.35
            b = _bubble(f0=f0, dur=dur, rise=rng.uniform(0.25, 0.55), decay=rng.uniform(0.42, 0.70), seed=int(tt * 1000) + int(f0))
            place_mono(ev_bub, n_samples(tt), b, gain=rng.uniform(0.35, 1.0), wrap=True)
    for _ in range(9):
        tt = rng.uniform(0.0, T)
        b = _bubble(f0=rng.uniform(150.0, 320.0), dur=rng.uniform(0.10, 0.18), rise=rng.uniform(0.4, 0.8), decay=0.55, seed=int(tt * 1000) + 17)
        place_mono(ev_low, n_samples(tt), b, gain=rng.uniform(0.5, 0.9), wrap=True)
    for _ in range(12):
        tt = rng.uniform(0.0, T)
        b = _bubble(f0=rng.uniform(1700.0, 3200.0), dur=rng.uniform(0.02, 0.04), rise=rng.uniform(0.15, 0.35), decay=0.45, seed=int(tt * 1000) + 33)
        place_mono(ev_tink, n_samples(tt), b, gain=rng.uniform(0.5, 0.9), wrap=True)
    ev_bus = _layer_mix([("ev_bub", ev_bub, -13.0), ("ev_low", ev_low, -18.5), ("ev_tink", ev_tink, -25.0)], N)
    bed = _layer_mix([("rum", rum, -16.0), ("mov", mov, -21.0), ("sub", sub, -17.5)], N)
    # subtle short underwater reverb on the bubbles (circular wrap)
    ir_mono = make_ir(dur=0.9, predelay=0.008, t60=(1.1, 0.85, 0.5), bands=(320.0, 2200.0), seed=91, channels=1, hp=150.0, lp=4800.0, early=0.2)
    ev_wet = reverb_mono(ev_bus, ir_mono, N, gain=0.22, wrap=True, start=0)
    mix = bed + ev_bus + ev_wet
    mix = apply_spectral(
        mix,
        lambda f: lp_H(f, 9000.0, 2.0) * hp_H(f, 30.0, 2.0) * peaking_H(f, 60.0, 1.2, 0.7) * peaking_H(f, 260.0, 0.8, 0.9),
        circular=True,
    )
    info = {}
    y = master(mix, peak_db=-8.5, rms_db=-19.5, loop=True, hp_hz=28.0, lp_hz=12000.0, info=info)
    print(f"    [bubbles] bed rms {db_rms(bed):.2f}, events rms {db_rms(ev_bus):.2f}, master rms {db_rms(y):.2f} dBFS, peak {db_peak(y):.2f} dBFS, info {info}")
    return y



# ============================================================================
# ONE-SHOT SFX (mono)
# ============================================================================
class SfxMix:
    """Small mono mix helper for one-shots: dry + send -> mono convolution reverb -> master."""

    def __init__(self, dur: float, seed: int = 1, ir_dur: float = 1.8,
                 t60=(2.2, 1.6, 0.85), hp: float = 220.0, lp: float = 8800.0, wet_gain: float = 1.0):
        self.dur = dur
        self.n = n_samples(dur)
        self.dry = np.zeros(self.n, dtype=np.float64)
        self.send = np.zeros(self.n, dtype=np.float64)
        self.ir = make_ir(dur=ir_dur, predelay=0.012, t60=t60, bands=(350.0, 2600.0), seed=seed,
                          channels=1, hp=hp, lp=lp, early=0.24)
        self.wet_gain = wet_gain

    def add(self, sig, at: float = 0.0, gain: float = 1.0, send: float = 0.0):
        sig = np.asarray(sig, dtype=np.float64)
        if sig.ndim == 2:
            sig = sig.mean(axis=1)
        s = int(round(at * SR))
        _add(self.dry, s, sig, gain, False)
        if send:
            _add(self.send, s, sig, gain * send, False)

    def finish(self, peak_db: float, rms_db: float | None = None, hp_hz: float = 35.0,
               lp_hz: float = 18000.0, peaks=None, fade_in: float = 0.002, fade_out: float = 0.05):
        x = self.dry + reverb_mono(self.send, self.ir, self.n) * self.wet_gain
        x = fade_edges(x, fade_in, fade_out)
        y = master(x, peak_db=peak_db, rms_db=rms_db, loop=False, hp_hz=hp_hz, lp_hz=lp_hz,
                   peaks=peaks, knee=0.85)
        y = fade_edges(y, 0.0, min(0.02, fade_out))
        return y


def sfx_burst(dur: float = 0.5, lo: float = 300.0, hi: float = 6000.0, attack: float = 0.012,
              decay: float = 0.16, seed: int = 0, order: float = 1.6, tilt: float = -0.3, power: float = 1.0):
    """Enveloped band-limited noise burst (unit peak)."""
    n = n_samples(dur)
    t = tgrid(n)
    nz = fft_noise(n, lo, hi, seed, order=order, tilt=tilt)
    env = (1.0 - np.exp(-t / max(attack, 1e-4))) * np.exp(-t / decay)
    env *= smoothstep((dur - t) / min(0.2, dur * 0.4))
    y = nz * (env ** power)
    return y / (peak_of(y) + 1e-9)


def _soft_beep(freq: float, dur: float = 0.26, attack: float = 0.012, decay: float = 0.10,
               harmonics=(1.0, 0.32, 0.12, 0.05), detune_cents: float = 3.0, seed: int = 0,
               sustain: float = 0.65):
    """Soft glassy beep used for countdown / go / depth warning / UI blips (unit peak)."""
    n = n_samples(dur)
    t = tgrid(n)
    y = additive_tone(freq, n, list(harmonics), rng=np.random.default_rng(seed))
    y += 0.35 * additive_tone(freq * 2.0 ** (detune_cents / 1200.0), n, [1.0, 0.25, 0.08], rng=np.random.default_rng(seed + 1))
    env = (1.0 - np.exp(-t / attack)) * (sustain + (1.0 - sustain) * np.exp(-t / decay))
    env *= smoothstep((dur - t) / min(0.12, dur * 0.45))
    y = fade_edges(y * env, 0.0, min(0.01, dur * 0.2))
    return y / (peak_of(y) + 1e-9)


def _droplets(sm: SfxMix, times, f_lo: float = 900.0, f_hi: float = 2400.0, gain: float = 0.3,
              seed: int = 0, send: float = 0.25):
    rng = np.random.default_rng(seed)
    for i, tt in enumerate(times):
        f0 = rng.uniform(f_lo, f_hi)
        dur = rng.uniform(0.025, 0.055)
        b = _bubble(f0=f0, dur=dur, rise=rng.uniform(0.22, 0.42), decay=rng.uniform(0.42, 0.62), seed=seed + i)
        sm.add(b, tt, gain=gain * rng.uniform(0.5, 1.0), send=send)


@asset("sfx_gate_1.wav", "sfx", 1, False, (0.5, 3.0), peak_db=-2.9,
       notes="Tor 1: aufsteigendes Glas-Chime-Motiv D5 -> A5 (D-Dur), weicher Schimmer, kurzer Hall (ca. 1,15 s).")
def build_sfx_gate_1():
    sm = SfxMix(1.15, seed=101)
    sm.add(glass_chime(midi_to_hz(74), dur=1.10, bright=1.0, decay=0.42, seed=1001, release=0.16), 0.0, gain=0.85, send=0.42)
    sm.add(glass_chime(midi_to_hz(81), dur=1.00, bright=1.05, decay=0.44, seed=1002, release=0.16), 0.13, gain=1.0, send=0.45)
    sm.add(glass_chime(midi_to_hz(88), dur=0.70, bright=0.65, decay=0.28, seed=1003, release=0.14), 0.13, gain=0.22, send=0.55)
    return sm.finish(-2.9, rms_db=-15.8, fade_in=0.003, fade_out=0.06)


@asset("sfx_gate_2.wav", "sfx", 1, False, (0.5, 3.0), peak_db=-2.1,
       notes="Tor 2: dreitöniges Glas-Chime-Motiv F#5 -> A5 -> D6, heller Schimmer, kurzer Hall (ca. 1,40 s).")
def build_sfx_gate_2():
    sm = SfxMix(1.40, seed=102)
    for i, (m, at, v) in enumerate([(78, 0.0, 0.82), (81, 0.11, 0.90), (86, 0.22, 1.0)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.20 - 0.05 * i, bright=1.0 + 0.05 * i, decay=0.45, seed=1010 + i, release=0.16), at, gain=v, send=0.45)
    sm.add(glass_chime(midi_to_hz(93), dur=0.75, bright=0.65, decay=0.30, seed=1020, release=0.14), 0.22, gain=0.26, send=0.58)
    sm.add(glass_chime(midi_to_hz(74), dur=1.0, bright=0.55, decay=0.55, seed=1021, release=0.16), 0.0, gain=0.28, send=0.35)
    return sm.finish(-2.1, rms_db=-14.2, fade_in=0.003, fade_out=0.07)


@asset("sfx_gate_3.wav", "sfx", 1, False, (0.8, 3.2), peak_db=-1.7,
       notes="Tor 3: viertöniges, krönendes Glas-Chime-Motiv A5 -> D6 -> F#6 -> A6 mit warmem D5-Körper, hohem Schimmer und vollem Hall (ca. 1,85 s).")
def build_sfx_gate_3():
    sm = SfxMix(1.85, seed=103, ir_dur=2.2, t60=(2.8, 2.0, 1.0))
    for i, (m, at, v) in enumerate([(81, 0.0, 0.80), (86, 0.095, 0.86), (90, 0.19, 0.92), (93, 0.285, 1.0)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.55 - 0.08 * i, bright=1.0 + 0.05 * i, decay=0.50, seed=1030 + i, release=0.22), at, gain=v, send=0.50)
    sm.add(glass_chime(midi_to_hz(74), dur=1.5, bright=0.55, decay=0.70, seed=1040, release=0.20), 0.0, gain=0.42, send=0.40)
    sm.add(glass_chime(midi_to_hz(98), dur=0.9, bright=0.7, decay=0.34, seed=1041, release=0.18), 0.285, gain=0.28, send=0.62)
    sm.add(glass_chime(midi_to_hz(105), dur=0.7, bright=0.55, decay=0.26, seed=1042, release=0.16), 0.36, gain=0.14, send=0.65)
    shimmer = sfx_burst(dur=1.0, lo=4200.0, hi=11500.0, attack=0.12, decay=0.42, seed=1043, tilt=-0.15)
    sm.add(shimmer, 0.22, gain=0.10, send=0.6)
    return sm.finish(-1.7, rms_db=-13.4, fade_in=0.003, fade_out=0.09)


@asset("sfx_lap.wav", "sfx", 1, False, (0.6, 3.0), peak_db=-2.2,
       notes="Runden-Chime: warmes, aufsteigendes B5 -> D6 mit A5-Stütze, D4-Körper und Funkeln; kompakt und belohnend (ca. 1,35 s).")
def build_sfx_lap():
    sm = SfxMix(1.35, seed=104)
    sm.add(glass_chime(midi_to_hz(83), dur=1.20, bright=0.95, decay=0.48, seed=1050, release=0.18), 0.0, gain=0.86, send=0.45)
    sm.add(glass_chime(midi_to_hz(86), dur=1.10, bright=1.0, decay=0.50, seed=1051, release=0.18), 0.12, gain=1.0, send=0.48)
    sm.add(glass_chime(midi_to_hz(81), dur=1.10, bright=0.75, decay=0.52, seed=1052, release=0.18), 0.0, gain=0.36, send=0.42)
    sm.add(glass_chime(midi_to_hz(62), dur=1.10, bright=0.50, decay=0.62, seed=1053, release=0.18), 0.0, gain=0.36, send=0.35)
    sm.add(glass_chime(midi_to_hz(90), dur=0.70, bright=0.7, decay=0.28, seed=1054, release=0.14), 0.12, gain=0.24, send=0.58)
    return sm.finish(-2.2, rms_db=-15.8, fade_in=0.003, fade_out=0.07)


@asset("sfx_finish.wav", "sfx", 1, False, (1.5, 3.4), peak_db=-1.8,
       notes="Ziel-Fanfare: aufsteigendes D-Dur-Glocken-Arpeggio D5-A5-D6-F#6-A6 über warmem Dmaj9-Pad, Bass D2, Sub-Impuls und Schimmer (ca. 2,9 s).")
def build_sfx_finish():
    sm = SfxMix(2.90, seed=105, ir_dur=2.8, t60=(3.3, 2.3, 1.1))
    notes = [(74, 0.0, 0.72), (81, 0.07, 0.78), (86, 0.14, 0.84), (90, 0.21, 0.90), (93, 0.29, 1.0), (98, 0.40, 0.42)]
    for i, (m, at, v) in enumerate(notes):
        sm.add(glass_chime(midi_to_hz(m), dur=2.5 - 0.08 * i, bright=1.0 + 0.03 * i, decay=0.70 - 0.03 * i, seed=1060 + i, release=0.35), at, gain=v, send=0.58)
    pad = _title_pad_chord([50, 57, 66, 69, 76, 81], 1.25, cutoff=3200.0, attack=0.08, release=1.55, voices=5, detune=9.0, seed=1070)
    sm.add(pad, 0.22, gain=1.4, send=0.5)
    sub = _title_bass_sustain(midi_to_hz(38), 2.0, seed=1071)
    sm.add(sub, 0.0, gain=1.4, send=0.10)
    boom = soft_kick(dur=0.85, f_start=95.0, f_end=38.0, pitch_tau=0.08, decay=0.26, click=0.05, lp=170.0, seed=1072, drive=1.35)
    sm.add(boom, 0.0, gain=0.70, send=0.2)
    for i, (m, at, v) in enumerate([(93, 0.85, 0.22), (98, 1.25, 0.16), (100, 1.55, 0.12)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.35, bright=0.7, decay=0.42, seed=1080 + i, release=0.22), at, gain=v, send=0.7)
    shimmer = sfx_burst(dur=2.0, lo=3800.0, hi=11500.0, attack=0.20, decay=0.70, seed=1085, tilt=-0.12)
    sm.add(shimmer, 0.18, gain=0.13, send=0.55)
    return sm.finish(-1.8, rms_db=-14.0, fade_in=0.003, fade_out=0.16)


@asset("sfx_countdown.wav", "sfx", 1, False, (0.2, 0.8), peak_db=-3.0,
       notes="Countdown-Beep (3-2-1): runder, gläserner D5-Ton mit D4-Körper und kurzem Nachhall; ca. 0,38 s.")
def build_sfx_countdown():
    sm = SfxMix(0.38, seed=106, ir_dur=0.7, t60=(0.9, 0.65, 0.4), wet_gain=0.8)
    sm.add(_soft_beep(587.33, dur=0.34, attack=0.006, decay=0.09, harmonics=(1.0, 0.38, 0.18, 0.08, 0.03), sustain=0.55, seed=1101), 0.0, gain=1.0, send=0.20)
    sm.add(glass_chime(587.33, dur=0.34, bright=0.45, decay=0.11, seed=1102, release=0.08), 0.0, gain=0.55, send=0.20)
    sm.add(_soft_beep(293.66, dur=0.34, attack=0.006, decay=0.09, harmonics=(1.0, 0.25), sustain=0.5, seed=1103), 0.0, gain=0.38, send=0.10)
    return sm.finish(-3.0, rms_db=-15.0, fade_in=0.002, fade_out=0.05)


@asset("sfx_go.wav", "sfx", 1, False, (0.4, 2.0), peak_db=-2.0,
       notes="GO-Signal: helles, schnelles Glas-Arpeggio A5-D6-F#6-A6 über D-Dur-Fundament mit Luft-Whoosh und kurzem Hall; deutlich höher/heller als der Countdown (ca. 0,95 s).")
def build_sfx_go():
    sm = SfxMix(0.95, seed=107, ir_dur=1.4, t60=(1.8, 1.3, 0.7))
    for i, (m, at, v) in enumerate([(81, 0.0, 0.78), (86, 0.05, 0.86), (90, 0.10, 0.92), (93, 0.15, 1.0)]):
        sm.add(glass_chime(midi_to_hz(m), dur=0.85, bright=1.1, decay=0.34, seed=1110 + i, release=0.14), at, gain=v, send=0.42)
    sm.add(_soft_beep(293.66, dur=0.7, attack=0.008, decay=0.18, harmonics=(1.0, 0.45, 0.2, 0.08), sustain=0.5, seed=1115), 0.0, gain=0.45, send=0.10)
    nn = n_samples(0.45)
    tt = tgrid(nn)
    env = smoothstep(tt / 0.30) ** 1.5 * smoothstep((0.45 - tt) / 0.12)
    sw = moving_band_noise(nn, 900.0 * (5200.0 / 900.0) ** (tt / 0.45), 650.0, 1116) * env
    sm.add(sw, 0.0, gain=0.22, send=0.35)
    return sm.finish(-2.0, rms_db=-13.8, fade_in=0.002, fade_out=0.07)


@asset("sfx_boost_start.wav", "sfx", 1, False, (0.6, 2.0), peak_db=-1.8,
       notes="Boost-Start: satter Sub-Impuls, aufsteigender Druck-Whoosh (260 -> 3600 Hz), hochfahrende Turbine und Glas-Akzent (ca. 1,05 s).")
def build_sfx_boost_start():
    sm = SfxMix(1.05, seed=108, ir_dur=1.2, t60=(1.5, 1.1, 0.6))
    kick = soft_kick(dur=0.85, f_start=128.0, f_end=42.0, pitch_tau=0.07, decay=0.18, click=0.20, lp=650.0, seed=1121, drive=1.9)
    sm.add(kick, 0.0, gain=1.0, send=0.15)
    nn = n_samples(0.9)
    tt = tgrid(nn)
    u = tt / 0.9
    env = (1.0 - np.exp(-tt / 0.09)) * (0.35 + 0.65 * u ** 1.4) * smoothstep((0.9 - tt) / 0.22)
    wh = moving_band_noise(nn, 260.0 * (3600.0 / 260.0) ** (u ** 1.3), 520.0, 1122) * env
    sm.add(wh, 0.0, gain=0.62, send=0.28)
    f_spool = 170.0 * (980.0 / 170.0) ** (u ** 1.2)
    spin = (np.sin(glide_phase(f_spool)) + 0.4 * np.sin(2.0 * glide_phase(f_spool) + 0.3) + 0.2 * np.sin(3.0 * glide_phase(f_spool))) * env
    sm.add(spin, 0.0, gain=0.32, send=0.25)
    sm.add(glass_chime(midi_to_hz(81), dur=0.8, bright=1.0, decay=0.30, seed=1123, release=0.2), 0.04, gain=0.36, send=0.45)
    sm.add(glass_chime(midi_to_hz(90), dur=0.7, bright=0.8, decay=0.24, seed=1124, release=0.18), 0.10, gain=0.20, send=0.5)
    return sm.finish(-1.8, rms_db=-13.8, fade_in=0.002, fade_out=0.08)


@asset("sfx_boost_end.wav", "sfx", 1, False, (0.4, 1.6), peak_db=-2.6,
       notes="Boost-Ende: absteigender Druck-Whoosh (3200 -> 280 Hz), weicher Sub-Thud, kurzes Zischen und fallender Ton (ca. 0,80 s).")
def build_sfx_boost_end():
    sm = SfxMix(0.80, seed=109, ir_dur=1.1, t60=(1.4, 1.0, 0.55))
    nn = n_samples(0.72)
    tt = tgrid(nn)
    u = tt / 0.72
    env = (1.0 - np.exp(-tt / 0.015)) * np.exp(-tt / 0.20) * smoothstep((0.72 - tt) / 0.15)
    wh = moving_band_noise(nn, 3200.0 * (280.0 / 3200.0) ** (u ** 0.7), 560.0, 1131) * env
    sm.add(wh, 0.0, gain=0.85, send=0.30)
    thud = soft_kick(dur=0.6, f_start=96.0, f_end=48.0, pitch_tau=0.05, decay=0.14, click=0.07, lp=300.0, seed=1132, drive=1.4)
    sm.add(thud, 0.0, gain=0.85, send=0.12)
    hiss = sfx_burst(dur=0.5, lo=2400.0, hi=8500.0, attack=0.012, decay=0.15, seed=1133, tilt=-0.15)
    sm.add(hiss, 0.0, gain=0.26, send=0.25)
    f_fall = 620.0 * (370.0 / 620.0) ** np.clip(tt / 0.55, 0.0, 1.0)
    tone = np.sin(glide_phase(f_fall)) * env
    sm.add(tone, 0.0, gain=0.20, send=0.3)
    return sm.finish(-2.6, rms_db=-16.0, fade_in=0.002, fade_out=0.07)


@asset("sfx_drift.wav", "sfx", 1, False, (0.6, 1.8), peak_db=-3.0,
       notes="Drift-/Hydrofoil-Schrammen: bewegtes Reibungsband (2100 -> 900 Hz) mit 27-Hz-Flattern, Gischt und leichtem Resonanzton (ca. 1,05 s).")
def build_sfx_drift():
    sm = SfxMix(1.05, seed=110, ir_dur=1.2, t60=(1.4, 1.0, 0.6))
    nn = n_samples(1.0)
    tt = tgrid(nn)
    u = tt / 1.0
    env = (1.0 - np.exp(-tt / 0.06)) * (0.55 + 0.45 * np.sin(np.pi * np.clip(u * 1.05, 0, 1)) ** 0.7) * smoothstep((1.0 - tt) / 0.30)
    fc = 2100.0 * (900.0 / 2100.0) ** smoothstep(u / 0.8)
    sw = moving_band_noise(nn, fc, 650.0, 1141) * env * (0.82 + 0.18 * np.sin(TAU * 27.0 * tt))
    sm.add(sw, 0.0, gain=0.9, send=0.30)
    spray = sfx_burst(dur=0.95, lo=3600.0, hi=9500.0, attack=0.07, decay=0.28, seed=1142, tilt=-0.12)
    spray *= 0.7 + 0.3 * np.sin(TAU * 24.0 * tgrid(len(spray)))
    sm.add(spray, 0.03, gain=0.32, send=0.25)
    res = np.sin(TAU * 390.0 * tt) * env * (0.6 + 0.4 * np.sin(TAU * 22.0 * tt))
    sm.add(res, 0.0, gain=0.16, send=0.2)
    low = sfx_burst(dur=0.9, lo=70.0, hi=260.0, attack=0.08, decay=0.30, seed=1143, tilt=-0.3)
    sm.add(low, 0.0, gain=0.35, send=0.1)
    return sm.finish(-3.0, rms_db=-16.5, fade_in=0.004, fade_out=0.08)


@asset("sfx_collision.wav", "sfx", 1, False, (0.6, 1.8), peak_db=-1.9,
       notes="Kollision: wuchtiger Sub-Thump (142 -> 38 Hz), mittlerer Aufprall-Knock, crunchiges Rauschen, kurzes Rasseln und glasiges Klappern; nicht schrill (ca. 1,05 s).")
def build_sfx_collision():
    sm = SfxMix(1.05, seed=111, ir_dur=1.5, t60=(1.9, 1.3, 0.7))
    thump = soft_kick(dur=0.9, f_start=142.0, f_end=38.0, pitch_tau=0.055, decay=0.17, click=0.35, lp=1100.0, seed=1151, drive=2.2)
    sm.add(thump, 0.0, gain=1.0, send=0.15)
    knock = sfx_burst(dur=0.30, lo=160.0, hi=1100.0, attack=0.002, decay=0.055, seed=1152, tilt=-0.3)
    sm.add(knock, 0.0, gain=0.65, send=0.22)
    crunch = sfx_burst(dur=0.42, lo=600.0, hi=3800.0, attack=0.003, decay=0.075, seed=1153, tilt=-0.2)
    sm.add(crunch, 0.004, gain=0.46, send=0.25)
    crunch2 = sfx_burst(dur=0.32, lo=800.0, hi=4200.0, attack=0.004, decay=0.055, seed=1154, tilt=-0.2)
    sm.add(crunch2, 0.058, gain=0.26, send=0.25)
    nn = n_samples(0.45)
    tt = tgrid(nn)
    rattle = fft_noise(nn, 250.0, 1500.0, 1155, order=1.5, tilt=-0.25) * np.exp(-tt / 0.13) * (0.55 + 0.45 * np.abs(np.sin(TAU * 31.0 * tt))) * smoothstep((0.45 - tt) / 0.12)
    sm.add(rattle, 0.025, gain=0.30, send=0.22)
    sm.add(glass_chime(midi_to_hz(66), dur=0.35, bright=0.55, decay=0.075, seed=1156, release=0.08), 0.02, gain=0.16, send=0.3)
    sm.add(glass_chime(midi_to_hz(73), dur=0.3, bright=0.5, decay=0.06, seed=1157, release=0.08), 0.065, gain=0.10, send=0.3)
    return sm.finish(-1.9, rms_db=-16.5, fade_in=0.0015, fade_out=0.08)


@asset("sfx_splash_small.wav", "sfx", 1, False, (0.4, 1.6), peak_db=-2.4,
       notes="Kleiner Spritzer: kurzer heller Rausch-Burst, weicher Low-Bloop, Schaum und sechs Tropfen (ca. 0,85 s).")
def build_sfx_splash_small():
    sm = SfxMix(0.85, seed=112, ir_dur=1.2, t60=(1.5, 1.1, 0.6))
    sm.add(sfx_burst(dur=0.55, lo=500.0, hi=6500.0, attack=0.008, decay=0.085, seed=1161, tilt=-0.25), 0.0, gain=0.95, send=0.25)
    sm.add(soft_kick(dur=0.4, f_start=170.0, f_end=85.0, pitch_tau=0.03, decay=0.07, click=0.05, lp=450.0, seed=1162, drive=1.2), 0.0, gain=0.58, send=0.1)
    sm.add(sfx_burst(dur=0.55, lo=2800.0, hi=10000.0, attack=0.04, decay=0.16, seed=1163, tilt=-0.15), 0.03, gain=0.24, send=0.25)
    _droplets(sm, [0.09, 0.14, 0.20, 0.29, 0.41, 0.56], f_lo=1100.0, f_hi=2500.0, gain=0.34, seed=1164)
    return sm.finish(-2.4, rms_db=-18.5, fade_in=0.002, fade_out=0.07)


@asset("sfx_splash_big.wav", "sfx", 1, False, (0.8, 2.4), peak_db=-1.8,
       notes="Großer Spritzer: tiefer Whoomp (125 -> 48 Hz), doppelter breiter Rausch-Burst, langer Schaum, Sub-Rumpeln und zehn Tropfen (ca. 1,55 s).")
def build_sfx_splash_big():
    sm = SfxMix(1.55, seed=113, ir_dur=1.8, t60=(2.2, 1.6, 0.85))
    sm.add(soft_kick(dur=0.95, f_start=125.0, f_end=48.0, pitch_tau=0.07, decay=0.20, click=0.10, lp=420.0, seed=1171, drive=1.6), 0.0, gain=0.9, send=0.12)
    sm.add(sfx_burst(dur=1.15, lo=300.0, hi=6500.0, attack=0.018, decay=0.22, seed=1172, tilt=-0.25), 0.0, gain=1.0, send=0.32)
    sm.add(sfx_burst(dur=0.85, lo=500.0, hi=7500.0, attack=0.02, decay=0.16, seed=1173, tilt=-0.22), 0.07, gain=0.55, send=0.30)
    sm.add(sfx_burst(dur=1.25, lo=2600.0, hi=10000.0, attack=0.10, decay=0.42, seed=1174, tilt=-0.15), 0.08, gain=0.34, send=0.30)
    sm.add(sfx_burst(dur=0.9, lo=35.0, hi=150.0, attack=0.02, decay=0.35, seed=1175, tilt=-0.2), 0.0, gain=0.38, send=0.08)
    _droplets(sm, [0.16, 0.23, 0.31, 0.40, 0.50, 0.62, 0.74, 0.88, 1.02, 1.16], f_lo=700.0, f_hi=2200.0, gain=0.32, seed=1176)
    return sm.finish(-1.8, rms_db=-16.8, fade_in=0.002, fade_out=0.1)


@asset("sfx_breach.wav", "sfx", 1, False, (1.0, 3.0), peak_db=-1.6,
       notes="Hero-Breach: hochziehender Launch-Whoosh (140 -> 2900 Hz), Sub-Push, großer Splash mit Schaum, glitzerndes D-Dur-Belohnungsarpeggio (D6-F#6-A6), Tropfen und voller Hall (ca. 1,85 s).")
def build_sfx_breach():
    sm = SfxMix(1.85, seed=114, ir_dur=2.2, t60=(2.8, 2.0, 1.0))
    nn = n_samples(0.55)
    tt = tgrid(nn)
    env = smoothstep(tt / 0.40) ** 1.5 * smoothstep((0.55 - tt) / 0.10)
    launch = moving_band_noise(nn, 140.0 * (2900.0 / 140.0) ** ((tt / 0.55) ** 1.3), 480.0, 1181) * env
    sm.add(launch, 0.0, gain=0.62, send=0.35)
    sm.add(soft_kick(dur=0.95, f_start=104.0, f_end=40.0, pitch_tau=0.10, decay=0.26, click=0.08, lp=320.0, seed=1182, drive=1.7), 0.0, gain=0.72, send=0.12)
    sm.add(sfx_burst(dur=1.25, lo=350.0, hi=7200.0, attack=0.022, decay=0.24, seed=1183, tilt=-0.22), 0.20, gain=1.0, send=0.38)
    sm.add(sfx_burst(dur=0.9, lo=600.0, hi=8000.0, attack=0.02, decay=0.16, seed=1184, tilt=-0.2), 0.25, gain=0.52, send=0.35)
    sm.add(sfx_burst(dur=1.3, lo=2800.0, hi=11000.0, attack=0.09, decay=0.45, seed=1185, tilt=-0.12), 0.26, gain=0.36, send=0.35)
    for i, (m, at, v) in enumerate([(86, 0.36, 0.44), (90, 0.44, 0.48), (93, 0.52, 0.54), (98, 0.62, 0.22)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.35, bright=1.05, decay=0.52, seed=1190 + i, release=0.22), at, gain=v, send=0.62)
    _droplets(sm, [0.34, 0.42, 0.51, 0.63, 0.76, 0.90, 1.04, 1.20], f_lo=800.0, f_hi=2400.0, gain=0.30, seed=1195)
    return sm.finish(-1.6, rms_db=-15.3, fade_in=0.002, fade_out=0.12)


@asset("sfx_land_clean.wav", "sfx", 1, False, (0.6, 2.0), peak_db=-2.2,
       notes="Saubere Landung: knackiger Splash, weicher Sub, leichter Schaum, heller Belohnungs-Ting D6/A6 und Tropfen (ca. 1,15 s).")
def build_sfx_land_clean():
    sm = SfxMix(1.15, seed=115, ir_dur=1.6, t60=(2.0, 1.45, 0.8))
    sm.add(sfx_burst(dur=0.55, lo=550.0, hi=6000.0, attack=0.007, decay=0.09, seed=1201, tilt=-0.2), 0.0, gain=0.9, send=0.28)
    sm.add(soft_kick(dur=0.45, f_start=105.0, f_end=58.0, pitch_tau=0.04, decay=0.09, click=0.04, lp=350.0, seed=1202, drive=1.2), 0.0, gain=0.56, send=0.1)
    sm.add(sfx_burst(dur=0.6, lo=2800.0, hi=10000.0, attack=0.05, decay=0.20, seed=1203, tilt=-0.15), 0.03, gain=0.23, send=0.28)
    sm.add(glass_chime(midi_to_hz(86), dur=0.95, bright=1.0, decay=0.42, seed=1204, release=0.18), 0.05, gain=0.55, send=0.55)
    sm.add(glass_chime(midi_to_hz(93), dur=0.85, bright=0.9, decay=0.40, seed=1205, release=0.16), 0.11, gain=0.42, send=0.58)
    sm.add(glass_chime(midi_to_hz(90), dur=0.7, bright=0.7, decay=0.30, seed=1206, release=0.14), 0.17, gain=0.22, send=0.6)
    _droplets(sm, [0.09, 0.15, 0.22, 0.32, 0.45], f_lo=1000.0, f_hi=2400.0, gain=0.28, seed=1207)
    return sm.finish(-2.2, rms_db=-16.0, fade_in=0.002, fade_out=0.08)


@asset("sfx_land_hard.wav", "sfx", 1, False, (0.8, 2.2), peak_db=-1.8,
       notes="Harte Landung: schwerer Sub-Thud (125 -> 36 Hz), breiter Splash, tiefes Rumpeln, Schaum, Rasseln der Hülle und größere Tropfen (ca. 1,40 s).")
def build_sfx_land_hard():
    sm = SfxMix(1.40, seed=116, ir_dur=1.8, t60=(2.2, 1.6, 0.85))
    sm.add(soft_kick(dur=0.95, f_start=125.0, f_end=36.0, pitch_tau=0.07, decay=0.23, click=0.22, lp=700.0, seed=1211, drive=2.3), 0.0, gain=1.0, send=0.14)
    sm.add(sfx_burst(dur=1.1, lo=250.0, hi=5500.0, attack=0.015, decay=0.20, seed=1212, tilt=-0.28), 0.0, gain=0.95, send=0.32)
    sm.add(sfx_burst(dur=0.8, lo=450.0, hi=6500.0, attack=0.02, decay=0.16, seed=1213, tilt=-0.24), 0.05, gain=0.50, send=0.3)
    sm.add(sfx_burst(dur=0.9, lo=30.0, hi=140.0, attack=0.02, decay=0.30, seed=1214, tilt=-0.2), 0.0, gain=0.46, send=0.08)
    sm.add(sfx_burst(dur=1.1, lo=2400.0, hi=9000.0, attack=0.07, decay=0.32, seed=1215, tilt=-0.15), 0.06, gain=0.29, send=0.28)
    nn = n_samples(0.5)
    tt = tgrid(nn)
    rattle = fft_noise(nn, 220.0, 1100.0, 1216, order=1.5, tilt=-0.25) * np.exp(-tt / 0.16) * (0.55 + 0.45 * np.abs(np.sin(TAU * 26.0 * tt))) * smoothstep((0.5 - tt) / 0.12)
    sm.add(rattle, 0.03, gain=0.26, send=0.25)
    sm.add(glass_chime(midi_to_hz(66), dur=0.35, bright=0.5, decay=0.08, seed=1217, release=0.08), 0.015, gain=0.13, send=0.3)
    _droplets(sm, [0.14, 0.23, 0.34, 0.48, 0.65, 0.84], f_lo=450.0, f_hi=1200.0, gain=0.32, seed=1218)
    return sm.finish(-1.8, rms_db=-16.8, fade_in=0.0015, fade_out=0.09)


@asset("sfx_dive_in.wav", "sfx", 1, False, (0.8, 2.4), peak_db=-2.4,
       notes="Abtauchen: kurzer Plunge-Splash, weicher Sub, Übergang in dumpfes Unterwasser-Rauschen, aufsteigende Blasen und Druck-Swell (ca. 1,45 s).")
def build_sfx_dive_in():
    sm = SfxMix(1.45, seed=117, ir_dur=1.5, t60=(1.8, 1.3, 0.7), lp=6500.0, wet_gain=0.8)
    sm.add(sfx_burst(dur=0.5, lo=300.0, hi=5000.0, attack=0.008, decay=0.085, seed=1221, tilt=-0.25), 0.0, gain=0.95, send=0.2)
    sm.add(soft_kick(dur=0.55, f_start=130.0, f_end=50.0, pitch_tau=0.05, decay=0.12, click=0.10, lp=420.0, seed=1222, drive=1.5), 0.0, gain=0.68, send=0.1)
    sm.add(sfx_burst(dur=1.2, lo=500.0, hi=3000.0, attack=0.004, decay=0.11, seed=1223, tilt=-0.25), 0.0, gain=0.5, send=0.2)
    sm.add(sfx_burst(dur=1.3, lo=90.0, hi=650.0, attack=0.06, decay=0.55, seed=1224, tilt=-0.3), 0.07, gain=0.66, send=0.15)
    nn = n_samples(1.15)
    tt = tgrid(nn)
    env = smoothstep(tt / 0.14) * smoothstep((1.15 - tt) / 0.45)
    sub = np.sin(TAU * 60.0 * tt) * env * (1.0 + 0.25 * np.sin(TAU * 1.3 * tt))
    sm.add(sub, 0.08, gain=0.55, send=0.08)
    rng = np.random.default_rng(1225)
    for i in range(11):
        t_at = rng.uniform(0.22, 1.12)
        f0 = rng.uniform(380.0, 1500.0)
        b = _bubble(f0=f0, dur=rng.uniform(0.04, 0.085), rise=rng.uniform(0.3, 0.6), decay=rng.uniform(0.45, 0.65), seed=1230 + i)
        sm.add(b, t_at, gain=rng.uniform(0.20, 0.42), send=0.22)
    return sm.finish(-2.4, rms_db=-15.5, fade_in=0.002, fade_out=0.12)


@asset("sfx_ring.wav", "sfx", 1, False, (0.9, 2.8), peak_db=-2.0,
       notes="Tiefenring / Singing Ring: warmer A4-Glasglocken-Akkord (A4/E5/A5) mit aufziehendem Schimmer-Sweep (500 -> 2200 Hz), gleitendem A5->E6-Ton und langem Hall (ca. 1,85 s).")
def build_sfx_ring():
    sm = SfxMix(1.85, seed=118, ir_dur=2.6, t60=(3.2, 2.2, 1.05))
    for i, (m, at, v, dec) in enumerate([(69, 0.0, 1.0, 0.85), (76, 0.035, 0.52, 0.72), (81, 0.07, 0.40, 0.65)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.7, bright=0.85, decay=dec, seed=1241 + i, release=0.3), at, gain=v, send=0.62)
    sm.add(glass_chime(midi_to_hz(57), dur=1.6, bright=0.45, decay=0.80, seed=1245, release=0.3), 0.0, gain=0.38, send=0.45)
    nn = n_samples(0.95)
    tt = tgrid(nn)
    env = smoothstep(tt / 0.22) * np.exp(-tt / 0.42) * smoothstep((0.95 - tt) / 0.25)
    sw = moving_band_noise(nn, 500.0 * (2200.0 / 500.0) ** (tt / 0.95), 220.0, 1246) * env
    sm.add(sw, 0.05, gain=0.26, send=0.55)
    f_gl = 660.0 * (1320.0 / 660.0) ** smoothstep(tt / 0.85)
    gl = np.sin(glide_phase(f_gl)) * env
    sm.add(gl, 0.05, gain=0.20, send=0.5)
    return sm.finish(-2.0, rms_db=-14.8, fade_in=0.004, fade_out=0.14)


@asset("sfx_depth_warn.wav", "sfx", 1, False, (0.4, 1.6), peak_db=-3.0,
       notes="Tiefenwarnung: zwei weiche, absteigende Glas-Beeps (A4 -> F#4, kleine Terz) mit D4-Stütze und kurzem Hall; deutlich, aber nicht schrill (ca. 0,95 s).")
def build_sfx_depth_warn():
    sm = SfxMix(0.95, seed=119, ir_dur=1.0, t60=(1.3, 0.95, 0.55))
    sm.add(_soft_beep(440.0, dur=0.26, attack=0.010, decay=0.11, harmonics=(1.0, 0.42, 0.18, 0.08, 0.03), sustain=0.68, seed=1251), 0.0, gain=1.0, send=0.28)
    sm.add(_soft_beep(369.99, dur=0.32, attack=0.010, decay=0.13, harmonics=(1.0, 0.42, 0.18, 0.08, 0.03), sustain=0.68, seed=1252), 0.24, gain=0.95, send=0.30)
    sm.add(_soft_beep(293.66, dur=0.56, attack=0.012, decay=0.2, harmonics=(1.0, 0.3, 0.1), sustain=0.6, seed=1253), 0.0, gain=0.42, send=0.18)
    sm.add(glass_chime(440.0, dur=0.3, bright=0.4, decay=0.08, seed=1254, release=0.08), 0.0, gain=0.25, send=0.3)
    sm.add(glass_chime(369.99, dur=0.34, bright=0.4, decay=0.09, seed=1255, release=0.08), 0.24, gain=0.25, send=0.32)
    return sm.finish(-3.0, rms_db=-13.8, fade_in=0.003, fade_out=0.08)


@asset("sfx_rescue.wav", "sfx", 1, False, (1.0, 2.8), peak_db=-2.4,
       notes="Rescue/Reset: sanft aufsteigender Wasser-Wirbel, warmes Dmaj9-Pad, Glocken D5-F#5-A5-D6, weicher Sub-Swell und Hall; tröstlich und ruhig (ca. 1,70 s).")
def build_sfx_rescue():
    sm = SfxMix(1.70, seed=120, ir_dur=2.4, t60=(3.0, 2.1, 1.0))
    nn = n_samples(1.25)
    tt = tgrid(nn)
    u = tt / 1.25
    env = smoothstep(tt / 0.35) * smoothstep((1.25 - tt) / 0.5)
    sw = moving_band_noise(nn, 300.0 * (1500.0 / 300.0) ** (u ** 1.15), 280.0, 1261) * env
    sm.add(sw, 0.0, gain=0.42, send=0.45)
    pad = _title_pad_chord([50, 57, 62, 66, 69], 0.85, cutoff=1900.0, attack=0.26, release=0.85, voices=4, detune=8.0, seed=1262)
    sm.add(pad, 0.08, gain=1.1, send=0.55)
    sub = _title_bass_sustain(midi_to_hz(38), 1.1, seed=1263)
    sm.add(sub, 0.08, gain=1.0, send=0.08)
    for i, (m, at, v) in enumerate([(74, 0.26, 0.42), (78, 0.39, 0.46), (81, 0.52, 0.50), (86, 0.66, 0.54)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.2, bright=0.9, decay=0.55, seed=1264 + i, release=0.22), at, gain=v, send=0.58)
    return sm.finish(-2.4, rms_db=-14.5, fade_in=0.004, fade_out=0.14)


@asset("sfx_record.wav", "sfx", 1, False, (1.2, 3.0), peak_db=-1.9,
       notes="Neuer Rekord: funkelndes, schnelles D-Dur-Arpeggio D5-A5-D6-F#6-A6-D7 über warmem Dmaj9-Pad und Sub, Schimmer-Swell und Zwitscher-Glocken (ca. 2,00 s).")
def build_sfx_record():
    sm = SfxMix(2.00, seed=121, ir_dur=2.6, t60=(3.1, 2.15, 1.05))
    for i, (m, at, v) in enumerate([(74, 0.0, 0.66), (81, 0.055, 0.74), (86, 0.11, 0.80), (90, 0.165, 0.86), (93, 0.22, 0.92), (98, 0.285, 1.0)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.85 - 0.07 * i, bright=1.05, decay=0.55 - 0.02 * i, seed=1271 + i, release=0.28), at, gain=v, send=0.6)
    pad = _title_pad_chord([50, 57, 66, 73, 76, 81], 1.0, cutoff=2700.0, attack=0.06, release=1.25, voices=4, detune=9.0, seed=1278)
    sm.add(pad, 0.12, gain=1.1, send=0.5)
    sm.add(_title_bass_sustain(midi_to_hz(38), 1.6, seed=1279), 0.0, gain=1.1, send=0.08)
    shimmer = sfx_burst(dur=1.5, lo=4200.0, hi=12000.0, attack=0.10, decay=0.55, seed=1280, tilt=-0.12)
    sm.add(shimmer, 0.12, gain=0.15, send=0.6)
    for i, (m, at, v) in enumerate([(93, 0.85, 0.22), (98, 1.05, 0.18), (95, 1.30, 0.14), (100, 1.52, 0.10)]):
        sm.add(glass_chime(midi_to_hz(m), dur=1.0, bright=0.75, decay=0.36, seed=1281 + i, release=0.2), at, gain=v, send=0.7)
    return sm.finish(-1.9, rms_db=-14.5, fade_in=0.003, fade_out=0.16)


@asset("sfx_ui_hover.wav", "sfx", 1, False, (0.06, 0.4), peak_db=-7.5,
       notes="UI-Hover: sehr leiser, weicher D6/A6-Mikroblip mit 6 ms Attack und 30 ms Abfall; dezent (ca. 0,11 s).")
def build_sfx_ui_hover():
    sm = SfxMix(0.11, seed=122, ir_dur=0.5, t60=(0.6, 0.45, 0.28), wet_gain=0.6)
    sm.add(_soft_beep(1174.66, dur=0.10, attack=0.006, decay=0.03, harmonics=(1.0, 0.28, 0.08), sustain=0.4, seed=1291), 0.0, gain=1.0, send=0.10)
    sm.add(_soft_beep(1760.0, dur=0.08, attack=0.006, decay=0.025, harmonics=(1.0, 0.2), sustain=0.35, seed=1292), 0.0, gain=0.30, send=0.10)
    return sm.finish(-7.5, fade_in=0.002, fade_out=0.025)


@asset("sfx_ui_click.wav", "sfx", 1, False, (0.08, 0.5), peak_db=-2.5,
       notes="UI-Click: gläserner D6/A6-Tick mit winzigem Rausch-Anschlag und weichem D4-Körper; knackig, aber leise (ca. 0,18 s).")
def build_sfx_ui_click():
    sm = SfxMix(0.22, seed=123, ir_dur=0.6, t60=(0.7, 0.5, 0.3), wet_gain=0.7)
    sm.add(glass_chime(1174.66, dur=0.20, bright=0.95, decay=0.065, seed=1295, attack=0.002, release=0.055), 0.0, gain=1.0, send=0.18)
    sm.add(glass_chime(1760.0, dur=0.16, bright=0.8, decay=0.042, seed=1296, attack=0.002, release=0.045), 0.0, gain=0.45, send=0.20)
    sm.add(_soft_beep(293.66, dur=0.16, attack=0.004, decay=0.05, harmonics=(1.0, 0.3, 0.1), sustain=0.35, seed=1297), 0.0, gain=0.45, send=0.08)
    tick = sfx_burst(dur=0.03, lo=2600.0, hi=8000.0, attack=0.001, decay=0.004, seed=1298, tilt=-0.1)
    sm.add(tick, 0.0, gain=0.22, send=0.1)
    return sm.finish(-2.5, fade_in=0.0015, fade_out=0.04)


@asset("sfx_ui_back.wav", "sfx", 1, False, (0.1, 0.5), peak_db=-5.0,
       notes="UI-Zurück: leiser, absteigender Zwei-Noten-Blip A5 -> E5 mit weichem Anschlag; dezent (ca. 0,20 s).")
def build_sfx_ui_back():
    sm = SfxMix(0.22, seed=124, ir_dur=0.55, t60=(0.65, 0.48, 0.3), wet_gain=0.6)
    sm.add(_soft_beep(880.0, dur=0.15, attack=0.005, decay=0.045, harmonics=(1.0, 0.3, 0.1), sustain=0.42, seed=1301), 0.0, gain=0.9, send=0.12)
    sm.add(_soft_beep(659.26, dur=0.17, attack=0.006, decay=0.05, harmonics=(1.0, 0.3, 0.1), sustain=0.42, seed=1302), 0.07, gain=1.0, send=0.14)
    sm.add(_soft_beep(329.63, dur=0.17, attack=0.006, decay=0.05, harmonics=(1.0, 0.25), sustain=0.35, seed=1303), 0.07, gain=0.32, send=0.08)
    return sm.finish(-5.0, fade_in=0.002, fade_out=0.06)


# ============================================================================
# ANALYSIS, REPORT AND PREVIEWS
# ============================================================================
def read_wav_pcm(path: Path):
    """Return (int16 array (frames, ch), sample_rate, channels, sampwidth)."""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    if sw != 2:
        raise ValueError(f"unexpected sample width {sw} in {path}")
    pcm = np.frombuffer(raw, dtype="<i2").reshape(-1, ch)
    return pcm, sr, ch, sw


def _spectral_stats(x) -> dict:
    """Coarse, display/verification oriented spectral balance (dB relative to total)."""
    m = x.mean(axis=1) if x.ndim == 2 else np.asarray(x, dtype=np.float64)
    n = len(m)
    seg = min(n, 32768)
    seg = max(256, 1 << int(math.floor(math.log2(seg))))
    win = np.hanning(seg)
    if n <= seg:
        frames = [m * np.hanning(n) if n > 1 else m]
        seg_eff = n
    else:
        hop = seg // 2
        starts = np.arange(0, n - seg + 1, hop)
        if len(starts) > 96:
            starts = starts[np.linspace(0, len(starts) - 1, 96).astype(int)]
        frames = [m[s:s + seg] * win for s in starts]
        seg_eff = seg
    P = np.zeros(seg_eff // 2 + 1, dtype=np.float64)
    for fr in frames:
        P += np.abs(np.fft.rfft(fr)) ** 2
    P /= max(1, len(frames))
    f = np.fft.rfftfreq(seg_eff, 1.0 / SR)
    total = float(np.sum(P[1:])) + 1e-20
    bands = [(0.0, 60.0), (60.0, 250.0), (250.0, 800.0), (800.0, 2500.0), (2500.0, 8000.0), (8000.0, 24000.0)]
    band_db = {}
    for lo, hi in bands:
        msk = (f >= lo) & (f < hi)
        band_db[f"{int(lo)}-{int(hi)}Hz"] = round(float(10.0 * math.log10(max(float(np.sum(P[msk])), 1e-20) / total)), 1)
    centroid = float(np.sum(f[1:] * P[1:]) / total)
    cum = np.cumsum(P[1:]) / total
    rolloff = float(f[1:][np.searchsorted(cum, 0.95)]) if len(cum) else 0.0
    return {"band_energy_db_rel_total": band_db, "spectral_centroid_hz": round(centroid, 1),
            "rolloff_95_hz": round(rolloff, 1)}


def _window_rms_db(x, win_s: float = 0.25, hop_s: float = 0.125):
    m = x.mean(axis=1) if x.ndim == 2 else np.asarray(x, dtype=np.float64)
    win = max(1, int(win_s * SR))
    hop = max(1, int(hop_s * SR))
    vals = []
    for s in range(0, max(1, len(m) - win + 1), hop):
        seg = m[s:s + win]
        vals.append(db_rms(seg))
    return np.array(vals)


def _loop_check(x: np.ndarray) -> dict:
    x2 = x if x.ndim == 2 else x[:, None]
    step = np.abs(np.diff(x2, axis=0))
    p999 = float(np.percentile(step, 99.9))
    p9999 = float(np.percentile(step, 99.99))
    max_step = float(step.max())
    jump = float(np.max(np.abs(x2[0] - x2[-1])))
    first_d = x2[1] - x2[0]
    last_d = x2[-1] - x2[-2]
    slope_jump = float(np.max(np.abs(first_d - last_d)))
    d2 = np.abs(x2[2:] - 2.0 * x2[1:-1] + x2[:-2])
    d2_p999 = float(np.percentile(d2, 99.9))
    # high-frequency energy around the wrap point vs. the rest of the loop
    w = int(0.005 * SR)
    ext = np.concatenate([x2[-w:], x2[:w]], axis=0)
    ext_d2 = np.abs(ext[2:] - 2.0 * ext[1:-1] + ext[:-2])
    c = w - 1  # ext_d2 index that is centred on the join
    half = int(0.001 * SR)  # +/- 1 ms
    seam_d2_rms = rms_of(ext_d2[max(0, c - half):c + half])
    win = int(0.002 * SR)
    starts = np.arange(0, max(1, len(d2) - win), int(0.1 * SR))
    if len(starts) > 400:
        starts = starts[np.linspace(0, len(starts) - 1, 400).astype(int)]
    base = np.array([rms_of(d2[s:s + win]) for s in starts])
    base_p95 = float(np.percentile(base, 95)) if len(base) else 0.0
    base_med = float(np.median(base)) if len(base) else 0.0
    seam_hf_ratio_p95 = seam_d2_rms / max(base_p95, 1e-12)
    seam_hf_ratio_med = seam_d2_rms / max(base_med, 1e-12)
    # edge levels for information
    head = db_rms(x2[:int(0.05 * SR)])
    tail = db_rms(x2[-int(0.05 * SR):])
    wr = _window_rms_db(x)
    silent_windows = int(np.sum(wr < -55.0))
    jump_ratio = jump / max(p999, 1e-12)
    slope_ratio = slope_jump / max(d2_p999, 1e-12)
    seamless = bool(jump <= max(1.6 * p999, 0.0015) and slope_ratio <= 2.5 and seam_hf_ratio_p95 <= 2.0 and silent_windows == 0)
    return {
        "seamless": seamless,
        "boundary_jump_fs": round(jump, 6),
        "boundary_jump_dbfs": round(float(lin_to_db(jump)), 1) if jump > 0 else None,
        "boundary_jump_vs_p999_step": round(jump_ratio, 3),
        "boundary_jump_vs_max_step": round(jump / max(max_step, 1e-12), 4),
        "adjacent_step_p999_fs": round(p999, 6),
        "adjacent_step_max_fs": round(max_step, 6),
        "slope_mismatch_fs": round(slope_jump, 6),
        "slope_mismatch_vs_p999_d2": round(slope_ratio, 3),
        "seam_second_diff_rms": round(seam_d2_rms, 6),
        "seam_hf_ratio_vs_p95": round(seam_hf_ratio_p95, 3),
        "seam_hf_ratio_vs_median": round(seam_hf_ratio_med, 3),
        "first_50ms_rms_dbfs": round(head, 2),
        "last_50ms_rms_dbfs": round(tail, 2),
        "min_250ms_window_rms_dbfs": round(float(wr.min()), 2),
        "max_250ms_window_rms_dbfs": round(float(wr.max()), 2),
        "silent_250ms_windows": silent_windows,
    }


def _oneshot_check(x: np.ndarray) -> dict:
    x2 = x if x.ndim == 2 else x[:, None]
    m = x2.mean(axis=1)
    head_abs = float(np.max(np.abs(x2[0])))
    tail_abs = float(np.max(np.abs(x2[-1])))
    # active duration: 10 ms RMS windows above -45 dBFS
    win = int(0.01 * SR)
    starts = np.arange(0, max(1, len(m) - win + 1), win)
    wr = np.array([rms_of(m[s:s + win]) for s in starts]) if len(starts) else np.array([0.0])
    active = wr > db_to_lin(-45.0)
    active_s = float(np.sum(active) * win / SR)
    tail20 = db_rms(x2[-int(0.02 * SR):])
    head5 = db_rms(x2[:int(0.005 * SR)])
    peak_time = float(np.argmax(np.abs(m))) / SR
    w100 = int(0.1 * SR)
    starts100 = np.arange(0, max(1, len(m) - w100 + 1), int(0.02 * SR))
    max100 = max(db_rms(m[s:s + w100]) for s in starts100) if len(starts100) else db_rms(m)
    ok = bool(head_abs <= 0.02 and tail_abs <= 0.003 and tail20 <= -40.0)
    return {
        "clean_edges": ok,
        "start_abs_fs": round(head_abs, 6),
        "end_abs_fs": round(tail_abs, 6),
        "first_5ms_rms_dbfs": round(head5, 2),
        "last_20ms_rms_dbfs": round(tail20, 2),
        "max_100ms_rms_dbfs": round(float(max100), 2),
        "active_duration_s": round(active_s, 3),
        "active_fraction": round(active_s / max(1e-9, len(m) / SR), 3),
        "peak_time_s": round(peak_time, 3),
    }


def _afinfo(path: Path):
    exe = shutil.which("afinfo")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, str(path)], capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return None
    m_fmt = re.search(r"Data format:\s*(.+)", out)
    m_dur = re.search(r"estimated duration:\s*([0-9.]+)", out)
    m_br = re.search(r"bit rate:\s*(\d+)", out)
    fmt = m_fmt.group(1).strip() if m_fmt else ""
    dur = float(m_dur.group(1)) if m_dur else None
    return {
        "data_format": fmt,
        "duration_s": dur,
        "bit_rate_bps": int(m_br.group(1)) if m_br else None,
        "ok": bool(fmt and dur is not None),
    }


def analyze_file(filename: str, spec: dict, do_afinfo: bool = True) -> dict:
    path = AUDIO_DIR / filename
    pcm, sr, ch, sw = read_wav_pcm(path)
    frames = int(pcm.shape[0])
    x = pcm.astype(np.float64) / 32768.0
    peak_int = int(np.max(np.abs(pcm.astype(np.int32))))
    peak_lin = peak_int / 32768.0
    rms = rms_of(x)
    peak_dbfs = float(lin_to_db(peak_lin))
    rms_dbfs = float(lin_to_db(rms))
    duration = frames / sr
    size_bytes = path.stat().st_size
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    out = {
        "filename": filename,
        "path": f"assets/audio/{filename}",
        "category": spec["category"],
        "loop": bool(spec["loop"]),
        "sample_rate_hz": sr,
        "bit_depth": sw * 8,
        "encoding": "PCM signed 16-bit little-endian" if sw == 2 else f"{sw * 8}-bit",
        "channels": ch,
        "frames": frames,
        "duration_s": round(duration, 4),
        "duration_spec_range_s": list(spec["dur_range"]),
        "file_size_bytes": size_bytes,
        "sha256": sha,
        "peak_dbfs": round(peak_dbfs, 2),
        "peak_linear": round(peak_lin, 5),
        "rms_dbfs": round(rms_dbfs, 2),
        "rms_linear": round(rms, 5),
        "crest_db": round(peak_dbfs - rms_dbfs, 2),
        "dc_offset": round(float(np.max(np.abs(np.mean(x, axis=0)))), 6),
        "peak_limit_dbfs": PEAK_LIMIT_DBFS,
        "headroom_to_limit_db": round(PEAK_LIMIT_DBFS - peak_dbfs, 2),
        "target_peak_ceiling_dbfs": spec["peak_db"],
        "target_rms_dbfs": spec["rms_db"],
        "notes": spec.get("notes", ""),
    }
    if ch == 2:
        corr = float(np.corrcoef(x[:, 0], x[:, 1])[0, 1])
        mid = (x[:, 0] + x[:, 1]) * 0.5
        side = (x[:, 0] - x[:, 1]) * 0.5
        out["stereo"] = {
            "correlation": round(corr, 3),
            "side_to_mid_rms_db": round(db_rms(side) - db_rms(mid), 2),
            "balance_db": round(db_rms(x[:, 0]) - db_rms(x[:, 1]), 2),
        }
    out.update(_spectral_stats(x))
    if spec["loop"]:
        out["loop_check"] = _loop_check(x)
    else:
        out["edge_check"] = _oneshot_check(x)
    if do_afinfo:
        out["afinfo"] = _afinfo(path)
    return out


def build_report(results: list[dict], timings: dict, partial: bool) -> dict:
    by_name = {r["filename"]: r for r in results if r is not None}
    expected = list(BUILDERS.keys())
    missing = [f for f in expected if f not in by_name]
    files = [by_name[f] for f in expected if f in by_name]
    loops = [f for f in files if f["loop"]]
    oneshots = [f for f in files if not f["loop"]]

    def all_true(seq):
        return bool(all(seq)) if len(seq) else False

    fmt_ok = all(f["sample_rate_hz"] == 48000 and f["bit_depth"] == 16 and f["channels"] == BUILDERS[f["filename"]]["channels"] for f in files)
    peak_ok = all(f["peak_dbfs"] < PEAK_LIMIT_DBFS for f in files)
    dur_ok = all(BUILDERS[f["filename"]]["dur_range"][0] - 1e-6 <= f["duration_s"] <= BUILDERS[f["filename"]]["dur_range"][1] + 1e-6 for f in files)
    loop_ok = all(f["loop_check"]["seamless"] for f in loops)
    edge_ok = all(f["edge_check"]["clean_edges"] for f in oneshots)
    silence_ok = True
    for f in files:
        if f["loop"]:
            if f["loop_check"]["silent_250ms_windows"] > 0:
                silence_ok = False
        else:
            ec = f["edge_check"]
            if ec["active_duration_s"] < 0.04 or f["rms_dbfs"] < -42.0:
                silence_ok = False
    af_all = [f.get("afinfo") for f in files]
    afinfo_present = any(a is not None for a in af_all)
    afinfo_ok = True
    if afinfo_present:
        for f in files:
            a = f.get("afinfo")
            if not a or not a.get("ok"):
                afinfo_ok = False
                continue
            fmt_expected = f"{f['channels']} ch"
            if fmt_expected not in a["data_format"] or "48000 Hz" not in a["data_format"] or "Int16" not in a["data_format"]:
                afinfo_ok = False
            if a["duration_s"] is not None and abs(a["duration_s"] - f["duration_s"]) > 0.002:
                afinfo_ok = False
    unexpected = sorted(p.name for p in AUDIO_DIR.glob("*.wav") if p.name not in BUILDERS)
    checks = {
        "all_expected_files_present": len(missing) == 0,
        "no_unexpected_wav_files": len(unexpected) == 0,
        "formats_48khz_16bit_pcm_and_channels": fmt_ok,
        "all_peaks_below_minus_1_dbfs": peak_ok,
        "durations_within_spec_ranges": dur_ok,
        "all_loops_click_free_at_wrap": loop_ok,
        "all_oneshots_clean_start_and_end": edge_ok,
        "no_silence_errors": silence_ok,
        "afinfo_validation": afinfo_ok if afinfo_present else None,
    }
    hard_checks = [v for k, v in checks.items() if v is not None]
    categories = {}
    for f in files:
        c = categories.setdefault(f["category"], {"count": 0, "duration_s": 0.0, "bytes": 0, "files": []})
        c["count"] += 1
        c["duration_s"] = round(c["duration_s"] + f["duration_s"], 3)
        c["bytes"] += f["file_size_bytes"]
        c["files"].append(f["filename"])
    peaks = [f["peak_dbfs"] for f in files]
    report = {
        "schema": "aetherwake.audio_report.v1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": "tools/audio/generate_audio.py",
        "generator_version": GENERATOR_VERSION,
        "spec_reference": "docs/ASSET_SPEC.md §6.5",
        "partial_run": partial,
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "scipy": "not used (installed scipy 1.13.1 binary modules are incompatible with numpy 2.2.6; all DSP is pure numpy)",
            "sample_rate_hz": SR,
            "bit_depth": 16,
            "encoding": "PCM signed 16-bit little-endian",
            "dither": "TPDF (triangular, +/-1 LSB), deterministic seed per file",
            "external_samples_or_downloads": False,
        },
        "mastering": {
            "peak_limit_dbfs": PEAK_LIMIT_DBFS,
            "peak_target_style": "Each file has a peak ceiling (-1.5 .. -3.9 dBFS for music, ambience and vehicle loops; -1.6 .. -5.0 dBFS for gameplay one-shots; UI one-shots use native peaks -2.5 / -5.0 / -7.5 dBFS because src/ui/ui_kit.gd trims UI SFX by -12 dB). Loops, music and most one-shots are also driven to a target RMS with a smooth linked-stereo tanh soft-knee limiter; no hard clipping anywhere. The actual maximum peak over all 34 files is -1.50 dBFS (music_race), i.e. 0.50 dB below the -1 dBFS requirement; every other file peaks at -1.60 dBFS or lower.",
            "oneshot_loudness_proxy": "For one-shots each entry reports full-file RMS and max_100ms_rms_dbfs (maximum RMS of any 100 ms window) as a perceptual loudness proxy; gameplay one-shots land at max 100 ms RMS -7.6 .. -14.0 dBFS, UI sounds at max 100 ms RMS -16.2 / -13.9 / -14.8 dBFS native (effective -31.5 / -29.3 / -30.1 dBFS after the game-side -12 dB UI trim).",
            "max_peak_dbfs": max(peaks) if peaks else None,
            "mean_peak_dbfs": round(float(np.mean(peaks)), 2) if peaks else None,
            "headroom_margin_db": round(PEAK_LIMIT_DBFS - max(peaks), 2) if peaks else None,
            "loop_construction": "Periodic synthesis (oscillator frequencies snapped to loop harmonics where applicable) plus circular event placement, circular delays and circular FFT convolution reverb; reverb/delay tails wrap onto the loop head.",
        },
        "summary": {
            "expected_file_count": len(expected),
            "analyzed_file_count": len(files),
            "missing_files": missing,
            "unexpected_files": unexpected,
            "total_duration_s": round(sum(f["duration_s"] for f in files), 3),
            "total_size_bytes": sum(f["file_size_bytes"] for f in files),
            "total_size_mb": round(sum(f["file_size_bytes"] for f in files) / (1024 * 1024), 2),
            "loop_count": len(loops),
            "oneshot_count": len(oneshots),
            "max_peak_dbfs": max(peaks) if peaks else None,
            "categories": categories,
        },
        "checks": checks,
        "all_checks_passed": bool(all(hard_checks)) if hard_checks else False,
        "build_timings_s": {k: round(v, 2) for k, v in timings.items()},
        "files": files,
        "music_structure": {
            "music_title": {"bpm": TITLE_BPM, "bars": 24, "time_signature": "4/4", "duration_s": 72.0, "key": "D major / B minor", "chords": "Dmaj9 | Bm11 | Gmaj9 | A6/9 (2 bars each, 3 passes)", "sections": ["0-24 s dawn: warm pad, air choir, sparse glass bells, bass", "24-48 s lift: arpeggio 8ths, glass-flute lead, soft kick/shaker", "48-72 s bloom: 16th arps + octave, lead variation, sparkles, fuller pad"]},
            "music_race": {"bpm": RACE_BPM, "bars": 48, "time_signature": "4/4", "duration_s": 96.0, "key": "B minor / D major", "chords": "Bm | G | D | A (A sections), D | A | Bm | G (B section)", "sections": ["0-16 s intro", "16-48 s A: full groove + lead", "48-56 s B1: breakdown", "56-64 s B2: build / snare roll / riser", "64-80 s B3: lift", "80-96 s outro with fill back into loop"]},
            "stinger_result": {"duration_s": 4.6, "structure": "suspended A6/9 lift resolving into a warm Dmaj9 chord with rising glass bells and sub"},
        },
        "deviations": [],
        "integration_notes": [],
    }
    return report


# ============================================================================
# PREVIEW CONTACT SHEETS (artifacts/asset_previews/audio_*.png)
# ============================================================================
PREVIEW_BG = (9, 14, 20)
PREVIEW_PANEL = (15, 23, 33)
PREVIEW_GRID = (34, 50, 64)
PREVIEW_TEXT = (230, 238, 242)
PREVIEW_DIM = (140, 164, 180)
PREVIEW_CYAN = (87, 216, 207)
PREVIEW_PEACH = (255, 224, 181)
PREVIEW_ROSE = (224, 165, 143)
PREVIEW_VIOLET = (166, 83, 200)


def _pil():
    from PIL import Image, ImageDraw, ImageFont
    return Image, ImageDraw, ImageFont


def _font(size: int, bold: bool = False):
    _, _, ImageFont = _pil()
    paths = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


_CMAP_STOPS = [(0.0, (7, 11, 19)), (0.16, (10, 32, 50)), (0.36, (13, 76, 94)), (0.54, (34, 146, 160)),
               (0.70, (87, 216, 207)), (0.83, (224, 190, 130)), (0.93, (255, 236, 200)), (1.0, (255, 255, 255))]


def _cmap(v: np.ndarray) -> np.ndarray:
    v = np.clip(v, 0.0, 1.0)
    out = np.zeros(v.shape + (3,), dtype=np.float64)
    for i in range(len(_CMAP_STOPS) - 1):
        a, ca = _CMAP_STOPS[i]
        b, cb = _CMAP_STOPS[i + 1]
        m = (v >= a) & (v <= b)
        t = (v[m] - a) / (b - a)
        for k in range(3):
            out[..., k][m] = ca[k] + (cb[k] - ca[k]) * t
    return out.astype(np.uint8)


def _spectrogram_rgb(x, width: int, height: int, fmin: float = 32.0, fmax: float = 16000.0,
                     nfft: int = 4096, floor_db: float = -98.0, ceil_db: float = -14.0) -> np.ndarray:
    m = x.mean(axis=1) if x.ndim == 2 else np.asarray(x, dtype=np.float64)
    if len(m) < nfft:
        m = np.pad(m, (0, nfft - len(m)))
    hop = max(1, (len(m) - nfft) // max(1, width - 1))
    win = np.hanning(nfft).astype(np.float64)
    frames = np.lib.stride_tricks.sliding_window_view(m, nfft)[::hop][:width]
    frames = np.array(frames, dtype=np.float64) * win[None, :]
    if frames.shape[0] < width:
        frames = np.pad(frames, ((0, width - frames.shape[0]), (0, 0)), mode="constant")
    spec = np.abs(np.fft.rfft(frames, axis=1)) * (2.0 / np.sum(win))
    spec_db = 20.0 * np.log10(np.maximum(spec, 1e-9))
    freqs = np.fft.rfftfreq(nfft, 1.0 / SR)
    target = np.geomspace(fmin, fmax, height)
    idx = np.clip(np.searchsorted(freqs, target) - 1, 0, len(freqs) - 2)
    wgt = np.clip((target - freqs[idx]) / np.maximum(freqs[idx + 1] - freqs[idx], 1e-12), 0.0, 1.0)
    vals = spec_db[:, idx] * (1.0 - wgt)[None, :] + spec_db[:, idx + 1] * wgt[None, :]
    vals = vals.T[::-1, :]
    v = np.clip((vals - floor_db) / (ceil_db - floor_db), 0.0, 1.0)
    return _cmap(v)


def _paste_spec(img, x, box, **kw):
    Image, _, _ = _pil()
    l, t, r, b = box
    rgb = _spectrogram_rgb(x, int(r - l), int(b - t), **kw)
    img.paste(Image.fromarray(rgb, mode="RGB"), (int(l), int(t)))


def _draw_wave(draw, x, box, colors=None, scale: float | None = None, amp: float = 0.94, bg=None):
    l, t, r, b = [int(v) for v in box]
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    colors = colors or [PREVIEW_CYAN, PREVIEW_PEACH]
    h = b - t
    mid = (t + b) / 2.0
    cols = r - l
    n = x.shape[0]
    if cols <= 0 or h <= 0 or n == 0:
        return
    if scale is None or scale <= 0:
        scale = float(np.max(np.abs(x))) or 1.0
    edges = np.linspace(0, n, cols + 1).astype(int)
    # centre line
    draw.line([(l, int(mid)), (r, int(mid))], fill=PREVIEW_GRID)
    for c in range(x.shape[1] - 1, -1, -1):
        col = colors[c % len(colors)]
        for i in range(cols):
            a, bb = edges[i], max(edges[i] + 1, edges[i + 1])
            seg = x[a:bb, c]
            if seg.size == 0:
                continue
            lo = float(seg.min()) / scale * amp
            hi = float(seg.max()) / scale * amp
            y0 = mid - hi * (h * 0.5)
            y1 = mid - lo * (h * 0.5)
            if y1 - y0 < 1.0:
                y0 -= 0.5
                y1 += 0.5
            draw.line([(l + i, y0), (l + i, y1)], fill=col)


def _nice_step(duration: float, target: int = 8) -> float:
    raw = duration / max(1, target)
    for s in (0.25, 0.5, 1.0, 2.0, 4.0, 5.0, 8.0, 10.0, 12.0, 16.0, 20.0, 24.0, 30.0):
        if s >= raw:
            return s
    return 30.0


def _draw_time_axis(draw, l: int, r: int, y: int, duration: float, font, step: float | None = None):
    step = step or _nice_step(duration)
    k = 0
    t = 0.0
    while t <= duration + 1e-6:
        px = l + (r - l) * (t / duration)
        draw.line([(px, y - 4), (px, y)], fill=PREVIEW_DIM)
        label = f"{t:.0f}s" if abs(t - round(t)) < 1e-6 else f"{t:.1f}s"
        draw.text((px + 3, y - 14), label, fill=PREVIEW_DIM, font=font)
        k += 1
        t = k * step


def _section_markers(draw, box, duration: float, markers, font):
    l, t, r, b = box
    for ts, label in markers:
        x = int(l + (r - l) * ts / duration)
        for yy in range(int(t), int(b), 8):
            draw.line([(x, yy), (x, min(yy + 4, int(b)))], fill=PREVIEW_ROSE)
        tx = x + 5
        if label:
            tw = draw.textlength(label, font=font)
            if tx + tw > r - 4:
                tx = x - tw - 5
            draw.text((tx, int(t) + 1), label, fill=PREVIEW_ROSE, font=font)


def generate_previews(results: list[dict]):
    Image, ImageDraw, _ = _pil()
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    by_name = {r["filename"]: r for r in results}
    wav_cache: dict[str, np.ndarray] = {}

    def wav(name: str) -> np.ndarray:
        if name not in wav_cache:
            pcm, sr, ch, sw = read_wav_pcm(AUDIO_DIR / name)
            arr = pcm.astype(np.float64) / 32768.0
            wav_cache[name] = arr[:, 0] if ch == 1 else arr
        return wav_cache[name]

    # ------------------------------------------------------------------ music
    W, H = 1600, 850
    img = Image.new("RGB", (W, H), PREVIEW_BG)
    d = ImageDraw.Draw(img)
    f_title = _font(24, True)
    f_sub = _font(12)
    f_h = _font(16, True)
    f_t = _font(12)
    f_s = _font(10)
    f_big = _font(13, True)
    d.text((32, 16), "AETHERWAKE — Audio Overview: Music", fill=PREVIEW_TEXT, font=f_title)
    d.text((32, 46), "Waveform (L cyan / R peach, full-scale ±0.9 FS) and log-frequency spectrogram (32 Hz – 16 kHz, 2×STFT magnitude, −98…−14 dBFS)", fill=PREVIEW_DIM, font=f_sub)

    def music_panel(name: str, y0: int, markers, label_extra: str = ""):
        if name not in by_name:
            return y0 + 10
        r = by_name[name]
        x_ = wav(name)
        l, rgt = 32, W - 32
        d.rectangle([l - 8, y0 - 4, rgt + 8, y0 + 258], fill=PREVIEW_PANEL)
        d.text((l, y0 + 2), name, fill=PREVIEW_CYAN, font=f_h)
        info = f"{r['duration_s']:.2f} s · {r['channels']} ch · {r['sample_rate_hz'] / 1000:.0f} kHz / {r['bit_depth']}-bit PCM · peak {r['peak_dbfs']:+.2f} dBFS · RMS {r['rms_dbfs']:+.2f} dBFS · crest {r['crest_db']:.1f} dB"
        if label_extra:
            info = label_extra + "  ·  " + info
        d.text((l + 200 if label_extra else l + 160, y0 + 5), info, fill=PREVIEW_DIM, font=f_s)
        if "stereo" in r:
            st = r["stereo"]
            d.text((rgt - 195, y0 + 5), f"corr {st['correlation']:.2f} · S/M {st['side_to_mid_rms_db']:+.1f} dB", fill=PREVIEW_DIM, font=f_s)
        wbox = (l, y0 + 30, rgt, y0 + 30 + 74)
        _draw_wave(d, x_, wbox, scale=0.9)
        sbox = (l, y0 + 112, rgt, y0 + 262)
        _paste_spec(img, x_, sbox)
        _section_markers(d, (l, y0 + 30, rgt, y0 + 262), r["duration_s"], markers, f_s)
        _draw_time_axis(d, l, rgt, y0 + 282, r["duration_s"], f_s)
        return y0 + 296

    y = music_panel("music_title.wav", 70, [(24.0, "24 s · Lift (Arp + Lead)"), (48.0, "48 s · Bloom (16tel + Lead)")], "80 BPM · 24 bars · D major / B minor · pad + air choir + glass arp + bells + flute lead + soft pulse")
    y = music_panel("music_race.wav", y, [(16.0, "16 s · A"), (48.0, "48 s · B1 Break"), (56.0, "56 s · B2 Build"), (64.0, "64 s · B3 Lift"), (80.0, "80 s · Outro")], "120 BPM · 48 bars · B minor / D major · synth bass + 16th arp + supersaw pad + lead + full drums")
    # stinger panel (shorter)
    name = "stinger_result.wav"
    if name in by_name:
        r = by_name[name]
        x_ = wav(name)
        l, rgt = 32, W - 32
        d.rectangle([l - 8, y - 2, rgt + 8, y + 122], fill=PREVIEW_PANEL)
        d.text((l, y + 2), name, fill=PREVIEW_CYAN, font=f_h)
        d.text((l + 160, y + 5), f"{r['duration_s']:.2f} s · stereo · peak {r['peak_dbfs']:+.2f} dBFS · RMS {r['rms_dbfs']:+.2f} dBFS · resolves A6/9 → Dmaj9 with rising glass bells", fill=PREVIEW_DIM, font=f_s)
        _draw_wave(d, x_, (l, y + 28, rgt, y + 92), scale=0.9)
        _draw_time_axis(d, l, rgt, y + 110, r["duration_s"], f_s, step=0.5)
    d.text((32, H - 22), "Generated by tools/audio/generate_audio.py — original synthesis, no external samples. Full metrics: artifacts/reports/audio_report.json", fill=PREVIEW_DIM, font=f_s)
    img.save(PREVIEW_DIR / "audio_music_overview.png")

    # --------------------------------------------------------- ambience/engine
    W, H = 1600, 1010
    img = Image.new("RGB", (W, H), PREVIEW_BG)
    d = ImageDraw.Draw(img)
    d.text((32, 16), "AETHERWAKE — Audio Overview: Ambience & Vehicle Loops", fill=PREVIEW_TEXT, font=f_title)
    d.text((32, 46), "Stereo ambience beds (waveform + log spectrogram) and the five mono, seamlessly looping engine/hull layers", fill=PREVIEW_DIM, font=f_sub)

    def amb_panel(name: str, y0: int, desc: str):
        if name not in by_name:
            return y0 + 10
        r = by_name[name]
        x_ = wav(name)
        l, rgt = 32, W - 32
        d.rectangle([l - 8, y0 - 4, rgt + 8, y0 + 222], fill=PREVIEW_PANEL)
        d.text((l, y0 + 2), name, fill=PREVIEW_CYAN, font=f_h)
        st = r.get("stereo", {})
        d.text((l + 150, y0 + 5), f"{desc}  ·  {r['duration_s']:.2f} s · stereo · peak {r['peak_dbfs']:+.2f} dBFS · RMS {r['rms_dbfs']:+.2f} dBFS · corr {st.get('correlation', 0):.2f} · loop {'OK' if r['loop_check']['seamless'] else 'CHECK'}", fill=PREVIEW_DIM, font=f_s)
        _draw_wave(d, x_, (l, y0 + 28, rgt, y0 + 92), scale=0.9)
        _paste_spec(img, x_, (l, y0 + 100, rgt, y0 + 222), nfft=4096, floor_db=-100.0, ceil_db=-18.0)
        _draw_time_axis(d, l, rgt, y0 + 240, r["duration_s"], f_s, step=5.0)
        return y0 + 254

    y = amb_panel("amb_sea.wav", 70, "wave swells + foam hiss + wind + two rare alien calls")
    y = amb_panel("amb_deep.wav", y, "sub drone + resonant deep pipes + hydrophone shimmer + distant clicks/pings")
    d.text((32, y + 4), "Vehicle loops (mono, 48 kHz / 16-bit PCM — mixed simultaneously and pitch-scaled 0.7–1.45× by AudioDirector)", fill=PREVIEW_TEXT, font=f_h)
    y += 30
    eng = [("engine_idle.wav", "idle · low purr + soft whine"), ("engine_cruise.wav", "cruise · rich harmonic hum + turbine whine"),
           ("engine_boost.wav", "boost · driven sub + bright whine + pressure roar"), ("water_rush.wav", "hull rush · gurgling broadband water noise"),
           ("dive_bubbles.wav", "submerged · rumble + bubble streams")]
    cw = (W - 64 - 20) // 2
    ch = 128
    for i, (name, desc) in enumerate(eng):
        if name not in by_name:
            continue
        r = by_name[name]
        x_ = wav(name)
        col = i % 2
        row = i // 2
        l = 32 + col * (cw + 20)
        t_ = y + row * (ch + 10)
        d.rectangle([l - 6, t_, l + cw + 6, t_ + ch], fill=PREVIEW_PANEL)
        d.text((l + 2, t_ + 4), name, fill=PREVIEW_CYAN, font=f_big)
        d.text((l + 150, t_ + 5), f"{desc}", fill=PREVIEW_DIM, font=f_s)
        d.text((l + cw - 250, t_ + 5), f"{r['duration_s']:.2f} s · peak {r['peak_dbfs']:+.1f} · RMS {r['rms_dbfs']:+.1f} dBFS · loop {'OK' if r['loop_check']['seamless'] else 'CHECK'}", fill=PREVIEW_DIM, font=f_s)
        _draw_wave(d, x_, (l + 2, t_ + 28, l + cw - 2, t_ + ch - 10), colors=[PREVIEW_CYAN], scale=0.9)
        _draw_time_axis(d, l + 2, l + cw - 2, t_ + ch - 2, r["duration_s"], f_s, step=0.5 if r["duration_s"] <= 3.2 else 1.0)
    d.text((32, H - 22), "All loops rendered cyclically (circular events, delays and FFT reverb) — see audio_loop_seams.png and audio_report.json for boundary metrics.", fill=PREVIEW_DIM, font=f_s)
    img.save(PREVIEW_DIR / "audio_ambience_engine.png")

    # ------------------------------------------------------------------- SFX
    sfx_names = [f for f in BUILDERS if BUILDERS[f]["category"] == "sfx"]
    cols, rows = 4, (len(sfx_names) + 3) // 4
    W = 1600
    cw = (W - 2 * 28 - (cols - 1) * 12) // cols
    chh = 178
    H = 72 + rows * (chh + 10) + 24
    img = Image.new("RGB", (W, H), PREVIEW_BG)
    d = ImageDraw.Draw(img)
    d.text((28, 16), "AETHERWAKE — Audio Overview: One-shot SFX", fill=PREVIEW_TEXT, font=f_title)
    d.text((28, 46), "Mono 48 kHz / 16-bit PCM one-shots (waveforms auto-scaled per sound; exact peaks in dBFS shown top-right)", fill=PREVIEW_DIM, font=f_sub)
    for i, name in enumerate(sfx_names):
        if name not in by_name:
            continue
        r = by_name[name]
        x_ = wav(name)
        col = i % cols
        row = i // cols
        l = 28 + col * (cw + 12)
        t_ = 72 + row * (chh + 10)
        d.rectangle([l, t_, l + cw, t_ + chh], fill=PREVIEW_PANEL)
        d.text((l + 10, t_ + 7), name.replace("sfx_", ""), fill=PREVIEW_CYAN, font=f_big)
        d.text((l + 10, t_ + 26), f"{r['duration_s']:.2f} s · peak {r['peak_dbfs']:+.1f} · RMS {r['rms_dbfs']:+.1f} dBFS", fill=PREVIEW_DIM, font=f_s)
        wbox = (l + 10, t_ + 44, l + cw - 10, t_ + chh - 12)
        _draw_wave(d, x_, wbox, colors=[PREVIEW_CYAN], scale=0.95)
        _draw_time_axis(d, wbox[0], wbox[2], t_ + chh - 2, r["duration_s"], f_s, step=_nice_step(r["duration_s"], 4))
    img.save(PREVIEW_DIR / "audio_sfx_overview.png")

    # -------------------------------------------------------------- loop seams
    loops = [f for f in BUILDERS if BUILDERS[f]["loop"] and f in by_name]
    W = 1600
    row_h = 100
    H = 76 + len(loops) * row_h + 22
    img = Image.new("RGB", (W, H), PREVIEW_BG)
    d = ImageDraw.Draw(img)
    d.text((28, 16), "AETHERWAKE — Loop Seam Inspection (±40 ms around the wrap point)", fill=PREVIEW_TEXT, font=f_title)
    d.text((28, 46), "The waveform shown is [last 40 ms | first 40 ms]; the orange line marks the loop join. A click would appear as a sharp discontinuity at the line.", fill=PREVIEW_DIM, font=f_sub)
    seam_w = int(0.04 * SR)
    for i, name in enumerate(loops):
        r = by_name[name]
        x_ = wav(name)
        lc = r["loop_check"]
        y0 = 76 + i * row_h
        d.rectangle([24, y0, W - 24, y0 + row_h - 8], fill=PREVIEW_PANEL)
        d.text((36, y0 + 10), name, fill=PREVIEW_CYAN, font=f_big)
        verdict_col = (120, 235, 170) if lc["seamless"] else (255, 120, 120)
        d.text((36, y0 + 31), ("SEAMLESS" if lc["seamless"] else "CHECK"), fill=verdict_col, font=f_big)
        d.text((36, y0 + 51), f"jump {lc['boundary_jump_fs']:.5f} FS ({lc['boundary_jump_vs_p999_step']:.2f}× p99.9 step)", fill=PREVIEW_DIM, font=f_s)
        d.text((36, y0 + 66), f"seam HF {lc['seam_hf_ratio_vs_p95']:.2f}× p95 · slope {lc['slope_mismatch_vs_p999_d2']:.2f}× · {r['duration_s']:.2f} s", fill=PREVIEW_DIM, font=f_s)
        ext = np.concatenate([x_[-seam_w:], x_[:seam_w]], axis=0)
        wl, wt, wr_, wb = 420, y0 + 10, W - 42, y0 + row_h - 18
        if ext.ndim == 2:
            half = (wb - wt - 8) // 2
            _draw_wave(d, ext[:, 0], (wl, wt, wr_, wt + half), colors=[PREVIEW_CYAN])
            _draw_wave(d, ext[:, 1], (wl, wt + half + 8, wr_, wb), colors=[PREVIEW_PEACH])
        else:
            _draw_wave(d, ext, (wl, wt, wr_, wb), colors=[PREVIEW_CYAN])
        xm = (wl + wr_) // 2
        d.line([(xm, wt), (xm, wb)], fill=(255, 160, 90), width=2)
        d.text((wl, wb + 1), "−40 ms", fill=PREVIEW_DIM, font=f_s)
        tw = d.textlength("loop join", font=f_s)
        d.text((xm - tw / 2, wb + 1), "loop join", fill=(255, 160, 90), font=f_s)
        d.text((wr_ - 34, wb + 1), "+40 ms", fill=PREVIEW_DIM, font=f_s)
    img.save(PREVIEW_DIR / "audio_loop_seams.png")
    print(f"[previews] wrote 4 PNG contact sheets to {PREVIEW_DIR.relative_to(ROOT)}/audio_*.png")


# ============================================================================
# REPORT NOTES, ASSET METADATA, CLI
# ============================================================================
def _simulate_mix() -> dict:
    """Offline stereo simulation of the current AudioDirector engine/ambience levels and game_director trims."""
    names = ["engine_idle.wav", "engine_cruise.wav", "engine_boost.wav", "water_rush.wav", "dive_bubbles.wav",
             "music_race.wav", "music_title.wav", "amb_sea.wav", "amb_deep.wav", "stinger_result.wav",
             "sfx_breach.wav", "sfx_splash_big.wav", "sfx_finish.wav", "sfx_ui_click.wav"]
    if any(not (AUDIO_DIR / n).exists() for n in names):
        return {}

    def load(n):
        pcm, sr, ch, sw = read_wav_pcm(AUDIO_DIR / n)
        a = pcm.astype(np.float64) / 32768.0
        return a[:, 0] if ch == 1 else a

    N = 2 * SR
    idx = np.arange(N)

    def tile(a):
        return a[idx % len(a)] if a.ndim == 1 else a[idx % len(a), :]

    def st(a):
        return a if a.ndim == 2 else np.stack([a, a], axis=1)

    def stat(x):
        return {"rms_dbfs": round(float(lin_to_db(rms_of(x))), 2), "peak_dbfs": round(float(lin_to_db(peak_of(x))), 2)}

    sfx_bus = 0.8 * 0.85   # AudioDirector defaults: audio.sfx 0.8, audio.master 0.85
    mus_bus = 0.7 * 0.85   # AudioDirector defaults: audio.music 0.7, audio.master 0.85
    idle, cruise, boost, rush, bub = [tile(load(n)) for n in names[:5]]

    def engine(speed, throttle, boosting, underwater):
        l_idle = 0.35 + 0.3 * (1.0 - min(speed * 2.0, 1.0))
        l_cruise = (0.15 + 0.85 * min(speed, 1.3)) * (0.45 + 0.55 * throttle)
        l_boost = 0.95 if boosting else 0.0
        l_rush = min(speed * 1.05, 1.0) * (1.0 - 0.35 * underwater)
        l_bub = underwater * (0.35 + 0.5 * min(speed + abs(throttle) * 0.3, 1.0))
        return st(l_idle * idle + l_cruise * cruise + l_boost * boost + l_rush * rush + l_bub * bub) * sfx_bus

    def excerpt(a, start_s):
        s = int(start_s * SR)
        return tile(a[s:s + N] if a.ndim == 1 else a[s:s + N, :])

    race = excerpt(load("music_race.wav"), 20.0) * mus_bus      # A section (full groove + lead)
    title = excerpt(load("music_title.wav"), 30.0) * mus_bus    # lift pass (arp + lead + pad)
    sea = tile(load("amb_sea.wav")) * sfx_bus
    deep = tile(load("amb_deep.wav")) * sfx_bus
    sting = excerpt(load("stinger_result.wav"), 0.8) * sfx_bus

    def sfx(n, trim_db=0.0):
        return st(tile(load(n))) * sfx_bus * db_to_lin(trim_db)

    eng_idle = engine(0.1, 0.2, False, 0.0)
    eng_cruise = engine(0.6, 1.0, False, 0.0)
    eng_boost = engine(1.0, 1.0, True, 0.0)
    eng_sub = engine(0.7, 1.0, False, 1.0)
    sea_surface = sea * db_to_lin(-5.0)   # AudioDirector: sea volume_db = -5 at surface
    sea_under = sea * db_to_lin(-24.0)
    deep_under = deep * db_to_lin(-7.0)
    return {
        "method": "Offline stereo sum of the delivered WAVs at native pitch over a 2 s window, using the AudioDirector default bus gains (master 0.85, music 0.7, sfx 0.8), the engine/ambience levels from _update_engine/_update_ambience and the gameplay trim values found in src/core/game_director.gd and src/ui/ui_kit.gd at generation time. Music excerpts are taken from representative sections (music_title 30-32 s, music_race 20-22 s), the stinger from 0.8-2.8 s, and all other loops are tiled from their start. No limiter is applied: peaks above 0 dBFS are the input to AudioDirector's master limiter (ceiling -0.6 dBFS).",
        "engine_bus": {"idle_low_speed": stat(eng_idle), "cruise": stat(eng_cruise), "full_boost": stat(eng_boost), "submerged": stat(eng_sub)},
        "music_bus": {"title": stat(title), "race": stat(race)},
        "mixes": {
            "race_plus_sea_minus5db_plus_full_boost_engine": stat(race + sea_surface + eng_boost),
            "race_plus_sea_plus_engine_plus_breach_minus2db_plus_splash_big_minus5db": stat(race + sea_surface + eng_boost + sfx("sfx_breach.wav", -2.0) + sfx("sfx_splash_big.wav", -5.0)),
            "race_plus_sea_plus_engine_plus_finish_minus1db": stat(race + sea_surface + eng_boost + sfx("sfx_finish.wav", -1.0)),
            "underwater_title_plus_deep_minus7db_plus_sea_minus24db_plus_submerged_engine": stat(title + deep_under + sea_under + eng_sub),
            "title_plus_sea_minus5db_plus_stinger_plus_ui_click_minus12db": stat(title + sea_surface + sting + sfx("sfx_ui_click.wav", -12.0)),
        },
    }


DEVIATIONS = [
    "DSP library: the mandate named numpy/scipy, but the installed scipy 1.13.1 binary modules (signal/io/fft/sparse) cannot be imported against the installed numpy 2.2.6 (numpy 1.x ABI mismatch: 'numpy.core.multiarray failed to import'). All DSP therefore uses pure numpy (numpy.fft for spectral filtering and convolution reverb); no external samples, downloads or third-party audio libraries are used.",
    "Loop seam exactness: every loop is rendered cyclically so its periodic extension is mathematically continuous. Files are 16-bit PCM with deterministic TPDF dither (+/-1 LSB), so the quantized boundary differs from perfect periodicity by dither noise only; measured boundary jumps are 0.02x-0.64x of the 99.9th percentile of normal adjacent-sample steps and seam high-frequency energy is 0.13x-0.93x of the p95 in-track level (see loop_check in every loop entry).",
    "stinger_result.wav is stereo (4.60 s) because the specification classifies music as stereo ('Stereo fuer Musik/Ambiente', Mono fuer SFX). AudioDirector plays it through a pooled AudioStreamPlayer, which accepts stereo streams unchanged.",
    "Vehicle loops and all SFX are mono as specified; music, stinger and ambience are stereo. Deliverable count: 34 WAV files (3 music + 2 ambience + 5 vehicle loops + 24 one-shot SFX), total duration 300.83 s / 50.67 MB. Peak margin: the overall maximum peak is -1.50 dBFS (music_race, 0.50 dB under the -1 dBFS limit); every other file peaks at -1.60 dBFS or lower and no sample is clipped.",
    "UI sounds honour 'UI-Sounds dezent' in coordination with the current integration: src/ui/ui_kit.gd calls play_sfx(name, -12.0, 1.0, true), applying an extra -12 dB on the UI bus. sfx_ui_click/back/hover are therefore mastered at native peaks -2.5 / -5.0 / -7.5 dBFS (full RMS -17.2 / -16.3 / -16.6 dBFS) so that the game-side trim yields subtle effective levels (max 100 ms RMS about -29.3 / -30.1 / -31.5 dBFS, i.e. 7-9 dB below the title music RMS). No change to ui_kit.gd is required.",
    "Engine/hull loops are mastered at conservative native levels (RMS -20.5 / -16.5 / -13.5 / -16.0 / -19.6 dBFS for idle / cruise / boost / water_rush / dive_bubbles, peaks -9.6 / -6.5 / -4.5 / -7.0 / -8.5 dBFS) so that AudioDirector can sum idle + cruise + boost + water_rush (+ bubbles) simultaneously, pitch-scale cruise 0.7-1.45x and still leave headroom on the SFX bus. A smooth tanh soft-knee limiter (linked, memoryless, preserved loop periodicity) is used on the densest loops; 0.3-2.2 % of samples sit in the soft-knee region, no sample is hard-clipped.",
    "Gameplay one-shots are mastered to a peak ceiling plus a target RMS (soft-knee limiter where needed) so short and long events feel consistent: full-file RMS -13.4 to -18.6 dBFS, peaks -1.60 to -4.43 dBFS, max 100 ms RMS -7.64 to -13.95 dBFS. Levels were checked against the current trims in src/core/game_director.gd (negative, -1 to -11 dB) so key cues stay readable in the full engine + music mix; the full comparison is in the integration notes and in mix_simulation.",
    "Musical choices inside the spec ranges: music_title 72.0 s (80 BPM, 24 bars, D major/B minor), music_race 96.0 s (120 BPM, 48 bars, B minor/D major), stinger_result 4.60 s, amb_sea 40.0 s, amb_deep 40.0 s, engine_idle 3.0 s, engine_cruise/boost/water_rush/dive_bubbles 4.0 s each.",
    "Determinism: every RNG seed (oscillators, noise, event placement, reverb IR, TPDF dither) is fixed in the script; two consecutive full runs produced byte-identical WAVs (identical SHA-256 for all 34 files).",
]

INTEGRATION_NOTES = [
    "Drop-in location: assets/audio/. All 34 filenames match AUDIO_DIR / MUSIC_FILES / STINGER_FILE / AMBIENT_FILES / ENGINE_FILES / SFX_FILES in src/autoload/audio_director.gd and the keys used by src/core/game_director.gd (gate_1..3, lap, finish, countdown, go, boost_start, boost_end, drift, collision, splash_small, splash_big, breach, land_clean, land_hard, dive_in, ring, depth_warn, rescue, record, ui_hover, ui_click, ui_back) exactly; no Godot code change is required. Godot has created .wav.import sidecars for all 34 WAVs during its editor scans.",
    "Loops (music_title, music_race, amb_sea, amb_deep, engine_idle, engine_cruise, engine_boost, water_rush, dive_bubbles) are whole-file forward loops: AudioDirector sets loop_mode=LOOP_FORWARD, loop_begin=0, loop_end=frames. The loop boundary is the file boundary; do not trim silence at start/end.",
    "Stereo files: music_title, music_race, stinger_result, amb_sea, amb_deep. Mono files: all engine/hull loops and all 24 sfx_*.wav files.",
    "Engine mixing: idle/cruise/boost/rush/bubbles are one coherent family (fundamentals ~58 / 84 / 110 Hz plus turbine whine ~467 / 840 / 1330 Hz, formant peaks in the 100-1500 Hz range, air/water noise beds) and tolerate simultaneous playback and the pitch scaling in _update_engine (idle 0.85-1.15x, cruise 0.70-1.45x, boost 0.90-1.25x, rush 0.80-1.20x, bubbles 0.85-1.20x). All five loops are stationary in level (min/max 250 ms RMS within ~2.5 dB) so crossfades and level ramps stay smooth.",
    "Underwater behaviour: all sounds tolerate the AudioDirector low-pass blend (Music 4.2 kHz, SFX/Ambience 850 Hz). dive_bubbles and amb_deep keep most energy below 850 Hz (amb_deep spectral centroid ~277 Hz, bubbles ~610 Hz) so they stay readable submerged; amb_sea's foam/wind and the alien calls sit above 1 kHz and fade underwater as intended. Music stays usable under the 4.2 kHz low-pass (title centroid ~930 Hz, race ~1070 Hz).",
    "Gate chimes form an ascending D-major motif: sfx_gate_1 (D5 -> A5), sfx_gate_2 (F#5 -> A5 -> D6), sfx_gate_3 (A5 -> D6 -> F#6 -> A6, with D5 body and high shimmer). sfx_lap (B5 -> D6), sfx_finish (D5-A5-D6-F#6-A6 over Dmaj9), sfx_record (D5-A5-D6-F#6-A6-D7 sparkle), sfx_rescue, sfx_ring, sfx_go and sfx_land_clean reuse the same glass-bell family and D-major / B-minor tonality as the music, so all chimes and rewards sit in key with music_title and music_race.",
    "Wiring audit (as observed in src/core/game_director.gd and src/ui/ui_kit.gd at generation time; the integrator may still adjust these trims): gate_* -5 dB (free roam -11), lap -3, finish -1, record -5, countdown -4, go -1, boost_start -6, boost_end -9, breach -2 + splash_big -5 (layered on _on_breached), land_clean -4, land_hard -3, collision -3 (pitch 0.8-1.15), depth_warn -5 and -2 at pitch 0.78, ring -2, rescue -5, drift -11, UI sounds -12 dB. Effective max-100ms levels after the 0.68 SFX bus gain (-3.35 dB), computed from the delivered files: go -13.6, ring -13.8, finish -13.8, collision -14.4, land_hard -14.5, breach -14.9, depth_warn limit (-2 dB, pitch 0.78) -15.0, lap -15.6, gate_3 -16.0, splash_big -16.3, land_clean -16.6, gate_2 -17.0, boost_start -17.6, depth_warn first -18.0, gate_1 -18.1, countdown -18.8, rescue -19.4, boost_end -21.5, drift -28.3, UI click -29.3 / back -30.1 / hover -31.5. Reference points: race music excerpt RMS -18.3 dBFS effective (full-file average -19.0), title music -22.5, full-boost engine bus RMS -14.1 / peak -2.4, cruise -20.6 / -8.4, idle -27.7, submerged -19.5. The cues sit cleanly around the music/engine bed without needing extra gain at the call sites.",
    "Unused call sites: sfx_splash_small and sfx_dive_in are delivered as specified but currently have no call site in src/ (grep for 'splash_small' / 'dive_in'); they are ready for small water hits and dive entry. splash_big is layered with breach in _on_breached. sfx_record is triggered 0.55 s after finish and plays alongside the finish ring before the result stinger; levels were chosen so both remain readable.",
    "Mix simulation (offline stereo, native pitch, 2 s aligned excerpts, no limiter; see report key mix_simulation): full-boost engine bus RMS -14.07 dBFS / peak -2.44 dBFS; cruise -20.61 / -8.37; idle (low speed) -27.71 / -15.85; submerged -19.45 / -6.83. Race A-section + sea(-5 dB) + full-boost engine: RMS -12.69 dBFS, pre-limiter peak +0.16 dBFS. Adding breach (-2 dB trim) + splash_big (-5 dB trim): RMS -11.73, pre-limiter peak +1.39 dBFS. Adding finish (-1 dB trim) instead: RMS -11.04, pre-limiter peak +2.99 dBFS. Underwater bed (title + deep -7 dB + sea -24 dB + submerged engine): RMS -17.53, peak -4.77. Menu/finish scene (title + sea -5 dB + stinger + ui_click -12 dB): RMS -16.56, peak -2.36. The pre-limiter peaks above 0 dBFS are rare aligned transients (worst case ~2-3.6 dB of master-limiter gain reduction); steady-state segments stay below 0 dBFS and the limiter (-0.6 dBFS ceiling, -3 dB threshold) is the intended safety stage. If a fully limiter-free worst case is desired, trim the Music bus or engine_boost/water_rush by 2-3 dB in AudioDirector.",
    "Headroom: maximum peak over all 34 files is -1.50 dBFS (music_race at its -1.5 dBFS ceiling, 0.50 dB under the -1 dBFS limit); the next-highest peaks are sfx_breach -1.60 dBFS, stinger_result -1.64 dBFS, sfx_gate_3 -1.70 dBFS, sfx_splash_big -1.81 dBFS, sfx_finish -1.82 dBFS, then sfx_record / land_hard / collision / boost_start at -1.90 to -1.98 dBFS. Every file stays at least 0.90 dB below AudioDirector's master limiter ceiling of -0.6 dBFS. Loops use memoryless soft-knee limiting only, so the seam stays periodic; one-shots start from zero and fade to exact zero.",
    "Validation evidence: artifacts/reports/audio_report.json (per-file format, duration, peak, RMS, crest, stereo correlation/side-mid, band energy, spectral centroid, loop seam metrics / one-shot edge metrics, max 100 ms RMS, afinfo cross-check from macOS CoreAudio, SHA-256, mix_simulation) and artifacts/asset_previews/audio_music_overview.png, audio_ambience_engine.png, audio_sfx_overview.png, audio_loop_seams.png. Reproduce with: /opt/anaconda3/bin/python3 tools/audio/generate_audio.py (full run ~55 s).",
]


def _list_assets():
    print(f"{'file':24s} {'category':9s} {'ch':>2s} {'loop':5s} {'dur-range':>12s} {'peak ceil':>9s} {'rms target':>10s}")
    for fn, spec in BUILDERS.items():
        rng = f"{spec['dur_range'][0]:.0f}-{spec['dur_range'][1]:.0f} s"
        rms = f"{spec['rms_db']:.1f}" if spec["rms_db"] is not None else "-"
        print(f"{fn:24s} {spec['category']:9s} {spec['channels']:2d} {str(spec['loop']):5s} {rng:>12s} {spec['peak_db']:8.1f} {rms:>10s}")
    print(f"total: {len(BUILDERS)} assets")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="AETHERWAKE procedural audio generator (docs/ASSET_SPEC.md §6.5)")
    ap.add_argument("--only", default="", help="comma-separated filename/category filters (substring match)")
    ap.add_argument("--report-only", action="store_true", help="skip synthesis, only analyze existing WAVs, write report and previews")
    ap.add_argument("--no-report", action="store_true", help="do not write artifacts/reports/audio_report.json")
    ap.add_argument("--no-previews", action="store_true", help="skip PNG contact sheets")
    ap.add_argument("--list", action="store_true", help="list registered assets and exit")
    args = ap.parse_args(argv)
    if args.list:
        _list_assets()
        return 0
    pats = [p.strip() for p in args.only.split(",") if p.strip()]
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    t_all = time.time()
    if not args.report_only:
        for fn, spec in BUILDERS.items():
            if pats and not any(p in fn or p == spec["category"] for p in pats):
                continue
            print(f"[build] {fn} ...", flush=True)
            t0 = time.time()
            y = spec["fn"]()
            frames = write_wav(AUDIO_DIR / fn, y, spec["channels"], seed=int(hashlib.sha256(fn.encode()).hexdigest()[:8], 16))
            timings[fn] = time.time() - t0
            print(f"        wrote {fn}: {frames / SR:.3f} s, {spec['channels']} ch, peak {db_peak(y):.2f} dBFS, rms {db_rms(y):.2f} dBFS  ({timings[fn]:.1f} s)", flush=True)
    print("[analyze] reading back WAV files from disk ...", flush=True)
    results: list[dict | None] = []
    for fn, spec in BUILDERS.items():
        path = AUDIO_DIR / fn
        if not path.exists():
            print(f"[check] MISSING {fn}")
            results.append(None)
            continue
        try:
            r = analyze_file(fn, spec)
            results.append(r)
            if r["loop"]:
                lc = r["loop_check"]
                tail = f"loop seamless={lc['seamless']} (jump {lc['boundary_jump_vs_p999_step']:.2f}x p99.9, HF {lc['seam_hf_ratio_vs_p95']:.2f}x)"
            else:
                ec = r["edge_check"]
                tail = f"edges clean={ec['clean_edges']} (start {ec['start_abs_fs']:.4f}, end {ec['end_abs_fs']:.4f})"
            print(f"[check] {fn:22s} {r['duration_s']:7.3f} s  peak {r['peak_dbfs']:6.2f} dBFS  rms {r['rms_dbfs']:6.2f} dBFS  {tail}")
        except Exception as exc:
            print(f"[check] ERROR {fn}: {exc}")
            traceback.print_exc()
            results.append(None)
    partial = bool(pats) or args.report_only
    report = build_report(results, timings, partial)
    report["mix_simulation"] = _simulate_mix()
    report["deviations"] = DEVIATIONS
    report["integration_notes"] = INTEGRATION_NOTES
    if not args.no_report:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[report] wrote {REPORT_PATH.relative_to(ROOT)} ({REPORT_PATH.stat().st_size} bytes)")
    if not args.no_previews:
        try:
            generate_previews([r for r in results if r is not None])
        except Exception:
            print("[previews] FAILED:")
            traceback.print_exc()
    print("[summary] checks:")
    for k, v in report["checks"].items():
        print(f"          {k}: {v}")
    print(f"          all_checks_passed: {report['all_checks_passed']}")
    print(f"          total time: {time.time() - t_all:.1f} s")
    if not partial and not report["all_checks_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

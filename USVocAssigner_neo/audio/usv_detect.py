"""Headless USVSEG-derived component detector for USVocAssigner.

USVSEG Python (MatsumotoJ/usvseg_python, v1.0.2, commit d8e8a510):
multitaper magnitude, cepstral liftering, median subtraction and noise histogram
threshold are adapted from usvseg/func.py (MIT, see USVSEG_LICENSE.txt).
Component segmentation and block stitching are new, not upstream USVSEG's
syllable/peak-tracking algorithm. All coordinates are seconds and Hz.
"""
from dataclasses import dataclass
from functools import lru_cache
from math import gcd, ceil
from pathlib import Path
import csv
import os
import tempfile

import numpy as np
from scipy import fft, ndimage
from scipy.signal import resample_poly
from scipy.signal.windows import dpss

from .data_load import USVEvent


@dataclass(frozen=True)
class DetectionConfig:
    sampling_rate: int = 300_000
    n_fft: int = 2048
    window_length: int = 2048
    hop_length: int = 128
    fmin_hz: float = 20_000.0  # adjustable search band; spectrum itself is 0–150 kHz
    fmax_hz: float = 150_000.0
    min_duration_ms: float = 10.0
    max_duration_ms: float = 3400.0
    threshold_sigma: float = 4.0  # dimensionless multiplier, NOT CNN confidence
    min_threshold_db: float = 3.0
    block_frames: int = 4096
    context_frames: int = 128
    lifter_cutoff: int = 3
    time_gap_frames: int = 2

    def validate(self):
        if (self.sampling_rate, self.n_fft, self.window_length, self.hop_length) != (300000, 2048, 2048, 128):
            raise ValueError("This detector uses the agreed 300 kHz / 2048 / 2048 / 128 grid.")
        numeric = (self.fmin_hz, self.fmax_hz, self.min_duration_ms,
                   self.max_duration_ms, self.threshold_sigma, self.min_threshold_db)
        if not np.isfinite(numeric).all():
            raise ValueError("Detection settings must be finite.")
        if not 0 <= self.fmin_hz < self.fmax_hz <= self.sampling_rate / 2:
            raise ValueError("Invalid detection frequency band (Hz).")
        if not 0 < self.min_duration_ms <= self.max_duration_ms:
            raise ValueError("Invalid duration range (ms).")
        if self.threshold_sigma <= 0 or self.min_threshold_db < 0:
            raise ValueError("Invalid detection threshold.")
        if not 64 <= self.block_frames <= 16384 or self.context_frames < self.time_gap_frames + 2:
            raise ValueError("Invalid chunk/context length.")
        if not 1 <= self.lifter_cutoff < self.n_fft // 2:
            raise ValueError("Invalid cepstral cutoff.")
        if not 0 <= self.time_gap_frames <= 16:
            raise ValueError("Invalid gap (frames).")


# Fixed NW and K match the original USVSEG taper design, regenerated for 2048.
@lru_cache(maxsize=4)
def _tapers(n):
    return dpss(n, 3, 6).astype(np.float32)


def _read_grid(audio, start, stop, fs):
    """Read just one tile on the global target-rate sample lattice.
    Polyphase filter context is present on both sides of interior cuts.
    Source audio remains untouched; outside recording edges use zero padding.
    """
    length = ceil(len(audio.samples) * fs / audio.sr)
    a, b = max(0, start), min(length, stop)
    out = np.zeros(stop - start, np.float32)
    if a >= b:
        return out
    if fs == audio.sr:
        out[a-start:b-start] = audio.slice_float(a, b)
        return out
    common = gcd(fs, audio.sr)
    up, down = fs // common, audio.sr // common
    # Align native read start to a whole down-sample block so target index
    # remains integral. Context covers SciPy's default FIR half-length.
    guard = 20 * max(up, down)
    native_start = max(0, ((a * down // up - guard) // down) * down)
    native_stop = min(len(audio.samples), ceil(b * down / up) + guard)
    raw = audio.slice_float(native_start, native_stop)
    converted = resample_poly(raw, up, down)
    origin = native_start * up // down
    segment = converted[a-origin:b-origin]
    if len(segment) != b-a:
        raise RuntimeError("Resampling failed to produce the requested target samples.")
    out[a-start:b-start] = segment
    return out


def _multitaper(audio, first, last, cfg):
    """USVSEG multitaperspec formula; bounded FFT batches and finite dB floor."""
    n, hop = cfg.n_fft, cfg.hop_length
    start = first * hop - n // 2
    stop = (last - 1) * hop + n // 2
    x = _read_grid(audio, start, stop, cfg.sampling_rate)
    if not np.isfinite(x).all():
        raise ValueError("Audio contains NaN or infinite samples.")
    if not np.any(x):
        return None
    windows = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    result = np.empty((n//2+1, last-first), np.float32)
    tapers = _tapers(n)
    scale = np.sqrt(1/(2*np.pi*n))
    for i in range(0, len(windows), 256):
        w = windows[i:i+256]
        magnitude = np.zeros((len(w), n//2+1), np.float32)
        for taper in tapers:
            magnitude += np.abs(fft.rfft(w*taper, n=n, axis=1))
        result[:, i:i+len(w)] = (
            20*np.log10(np.maximum(magnitude * (scale / len(tapers)), 1e-12))
        ).T
    return result


def _flatten(mtsp, cutoff):
    """USVSEG flattening: symmetrical cepstrum, liftering, time median,
    five-bin spectral median filter. Uses real FFT for equivalent computation.
    """
    mirrored = np.concatenate((mtsp, mtsp[-2:0:-1]), axis=0)
    cep = fft.fft(mirrored, axis=0)
    del mirrored
    cep[:cutoff] = 0
    cep[-cutoff:] = 0
    liftered = fft.ifft(cep, axis=0).real[:mtsp.shape[0]].copy()
    del cep
    liftered -= np.median(liftered, axis=1, keepdims=True)
    return ndimage.median_filter(liftered, size=(5, 1))


def _noise_threshold(cut, cfg):
    # USVSEG estimatethresh: positive histogram half-height -> FWHM / 2.35.
    # Degenerate histograms (including a silent tile) need a defined fallback.
    edges = np.arange(-.05, 10., .1)
    h, _ = np.histogram(cut, bins=edges)
    below = np.flatnonzero(h < h[0]/2)
    if h[0] and len(below) and below[0] > 1:
        sigma = (edges[below[0]-1]+edges[below[0]]) / 2 * 2 / 2.35
    else:
        sigma = 1.4826 * float(np.median(np.abs(cut - np.median(cut))))
    return max(cfg.min_threshold_db, cfg.threshold_sigma * sigma)


def _mask(audio, first, last, cfg, low, high):
    mtsp = _multitaper(audio, first, last, cfg)
    if mtsp is None:
        return np.zeros((high-low+1, last-first), dtype=bool)
    flat = _flatten(mtsp, cfg.lifter_cutoff)
    cut = flat[low:high+1]
    mask = cut > _noise_threshold(cut, cfg)
    # The thresholded 2-D components replace USVSEG's time-only onset detection.
    # Close small temporal holes, with context on both tile edges.
    if cfg.time_gap_frames:
        mask = ndimage.binary_closing(mask, structure=np.ones((1, cfg.time_gap_frames+1), bool))
    return mask


# A component is [first frame, last frame inclusive, low bin, high bin inclusive].
def _join(a, b):
    return (min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]))


def _connect_tiles(mask, first, low, previous, previous_boxes, min_frames):
    """8-neighbour connected components across adjacent tiles; only active
    boundary components survive in memory. No time-overlap-only merging."""
    labels, _ = ndimage.label(mask, structure=np.ones((3, 3), bool))
    objects = ndimage.find_objects(labels)
    left, right = labels[:, 0], labels[:, -1]
    border = set(np.unique(left)) | set(np.unique(right))
    boxes = {(-key): value for key, value in previous_boxes.items()}
    for i, sl in enumerate(objects, 1):
        f, t = sl
        if i in border or t.stop - t.start >= min_frames:
            boxes[i] = (first+t.start, first+t.stop-1, low+f.start, low+f.stop-1)
    parents = {k: k for k in boxes}
    def root(k):
        while parents[k] != k:
            parents[k] = parents[parents[k]]
            k = parents[k]
        return k
    for shift in (-1, 0, 1):
        if shift == -1:
            a, b = previous[1:], left[:-1]
        elif shift == 1:
            a, b = previous[:-1], left[1:]
        else:
            a, b = previous, left
        valid = (a > 0) & (b > 0)
        for old, new in np.unique(np.stack((a[valid], b[valid]), axis=1), axis=0):
            parents[root(int(new))] = root(-int(old))
    groups = {}
    for k, box in boxes.items():
        r = root(k)
        groups[r] = _join(groups[r], box) if r in groups else box
    next_boundary = np.zeros_like(right)
    next_boxes = {}
    alive = {}
    for label in np.unique(right):
        if label == 0:
            continue
        r = root(int(label))
        if r not in alive:
            alive[r] = len(alive)+1
            next_boxes[alive[r]] = groups[r]
        next_boundary[right == label] = alive[r]
    done = [box for r, box in groups.items() if r not in alive]
    return next_boundary, next_boxes, done


def detect_usv(audio, config=None, cancel_event=None, progress=None):
    """Return candidate USVEvent rectangles; no harmonic grouping or CNN yet."""
    cfg = config or DetectionConfig()
    cfg.validate()
    if audio.sr <= 0 or audio.duration_s <= 0 or audio.duration_s > 3600 + 1e-9:
        raise ValueError("Detection requires a nonempty recording of at most 60 min.")
    fs, hop, n = cfg.sampling_rate, cfg.hop_length, cfg.n_fft
    fmax = min(cfg.fmax_hz, audio.sr/2, fs/2)
    if fmax <= cfg.fmin_hz:
        raise ValueError("Source Nyquist frequency is below the selected USV band.")
    df, dt = fs/n, hop/fs
    low, high = ceil(cfg.fmin_hz/df), int(fmax/df)
    if high < low:
        raise ValueError("Detection band contains no FFT bins.")
    frames = ceil(audio.duration_s/dt)
    min_frames = max(1, ceil(cfg.min_duration_ms / (1000*dt)))
    prev = np.zeros(high-low+1, dtype=np.int32)
    active = {}
    results = []
    def finish(box):
        a,b,f0,f1 = box
        start = max(0., (a-.5)*dt)
        end = min(audio.duration_s, (b+.5)*dt)
        if cfg.min_duration_ms <= (end-start)*1000 <= cfg.max_duration_ms:
            flo = max(cfg.fmin_hz, (f0-.5)*df)
            fhi = min(fmax, (f1+.5)*df)
            if fhi > flo:
                results.append(USVEvent(start, end, flo, fhi))
    for first in range(0, frames, cfg.block_frames):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("USV detection canceled.")
        last = min(frames, first+cfg.block_frames)
        ext_first = max(0, first-cfg.context_frames)
        ext_last = min(frames, last+cfg.context_frames)
        ext = _mask(audio, ext_first, ext_last, cfg, low, high)
        core = ext[:, first-ext_first:last-ext_first]
        prev, active, done = _connect_tiles(core, first, low, prev, active, min_frames)
        for box in done:
            finish(box)
        if progress:
            progress(round(100*last/frames))
    for box in active.values():
        finish(box)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("USV detection canceled.")
    return sorted(results, key=lambda e: (e.onset_s, e.fmin_hz, e.offset_s))


LABEL_SPEC = {"delimiter": ",", "encoding": "utf-8-sig", "header_row": 0,
              "time_unit": "s", "onset_col": 0, "offset_col": 1,
              "fmin_col": 2, "fmax_col": 3, "frequency_unit": "Hz"}


def save_detection_csv(path, events):
    """Write a label file compatible with load_labels; atomic replacement."""
    path = Path(path)
    if path.suffix.lower() != ".csv":
        raise ValueError("Detector output must be a CSV file.")
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8-sig", newline="",
                                         dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            writer = csv.writer(handle)
            writer.writerow(["onset_s", "offset_s", "fmin_hz", "fmax_hz"])
            for event in events:
                writer.writerow([event.onset_s, event.offset_s, event.fmin_hz, event.fmax_hz])
        os.replace(temp, path)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()


def detect_and_save(audio, config, path, cancel_event, progress):
    events = detect_usv(audio, config, cancel_event, progress)
    if cancel_event.is_set():
        raise InterruptedError("USV detection canceled.")
    save_detection_csv(path, events)
    return events

# Experimental automatic USV detection

In Default Analyzing, load a mono audio channel, then choose **Detect USVs and create labels…**.
Select a channel and tune the settings. Save to a new CSV path. Candidate rectangles
appear in the existing spectrogram and can be used as that channel's input labels.
Existing manual CSV/TXT import, assignment, audio/video and analysis settings remain
available. A separate CSV is created for each channel; no original audio is changed.

## Default detection settings

| Parameter | Value |
|---|---:|
| Analysis sample rate | 300,000 Hz |
| Window length / FFT points | 2048 / 2048 samples |
| Hop | 128 samples (0.426667 ms) |
| Window | DPSS multitaper, NW=3, K=6 |
| Frequency grid | 0–150,000 Hz; 146.484375 Hz/bin |
| Search band | 20–150 kHz, capped by source Nyquist |
| Duration range | 10–3400 ms |
| USVSEG noise threshold | 4 × estimated sigma; floor 3 dB |
| Chunk | 4096 frames (~1.748 s) |
| Context | 128 frames each side (~54.6 ms) |
| Temporal gap in mask | 2 frames (~0.853 ms) |
| Max recording duration | 60 min |

The analysis grid is fixed, independent of existing display/assignment STFT controls.
Source WAVs at other sampling rates are resampled in bounded tiles by polyphase FIR
with globally aligned sample indices. Upsampling does **not** recover missing high
frequencies. The detector processes numeric spectra, not PNG/JPEG files.

## Algorithm and provenance

Adapted from [USVSEG Python](https://github.com/MatsumotoJ/usvseg_python)
v1.0.2 (commit d8e8a510297d6adbb9aec72d7b70527a971a4d13),
specifically the multitaper log magnitude, flattening (cepstral liftering and
time median subtraction) and histogram-based threshold estimation methods.
See audio/USVSEG_LICENSE.txt. The adapted headless functions use existing NumPy
and SciPy dependencies, with no additional PyQt5, OpenCV, or audio-package import.
Unlike upstream USVSEG's onset/offset and peak-tracking algorithm, this detector
uses 8-connected components of the frequency-time threshold mask and stitches
across tile boundaries. Boxes represent **candidate spectral components**;
they are not CNN predictions or verified calls. The threshold multiplier is not
a probability or a CNN confidence. Short, simultaneously present harmonic bands
remain distinct as long as they are disconnected in the mask.

CSV columns: onset_s, offset_s, fmin_hz, fmax_hz. Seconds relative to recording
start and absolute Hz. A header-only CSV is valid when no candidates are found.
The existing multi-channel assignment stage still follows its own event-dedup logic.

## Limitations and validation

- The 20 kHz lower limit, 4 sigma, 3 dB floor, gap and chunk size are initial
  test values, not validated on mouse USVs. Tune using independently reviewed
  annotations. The per-chunk median can attenuate sustained calls occupying much
  of a chunk; adjust chunk size and benchmark especially long calls.
- Connected masks can merge intersecting calls or fragment steep/weak calls.
  A detection can include surrounding noise. No harmonic event grouping,
  classification, CNN training, confidence scoring or manually verified labels.
- Each channel is processed separately. Runtime is CPU dependent; long files
  may take substantial time. Cancellation is checked between tiles.
- Existing AudioData loading can allocate a full array for some non-mappable
  WAV formats or CSV. The detector itself works in bounded STFT tiles.
- Validate detector output before quantitative individual assignment. Labels
  are not physical sound pressure levels or proof of different calling mice.

Test with Python from the USVocAssigner_neo source folder:

```powershell
python -m unittest discover -s tests -p test_usv_detect.py -v
python -m executor.main
```

Synthetic tests check simultaneous 45/90 kHz tones at 300 and 250 kHz,
tile boundaries, resampling alignment, silence/empty CSV, CSV roundtrip,
Nyquist rejection and cancellation. These are implementation tests, not
empirical USV accuracy validation.

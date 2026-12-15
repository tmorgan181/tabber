"""Which drum was hit, and when, from a drum track. A simple listener: it watches how fast the low, middle and
high parts of the sound jump. Good for a plain beat; it will miss or confuse busy playing and doesn't find toms."""

KICK, SNARE, HAT, OPEN_HAT, TOM, CRASH, RIDE = 36, 38, 42, 46, 45, 49, 51

def hits(path, progress=lambda message, fraction=None: None):
    """[(start, end, pitch, loudness 0-1)] using General MIDI drum pitches."""
    import librosa, numpy as np
    progress("Listening to the drums", 0)
    y, sr = librosa.load(str(path), sr=44100, mono=True)
    if not len(y) or np.abs(y).max() < 0.01: return []
    hop, size = 256, 1024
    bands = {"low": (30, 130), "body": (150, 400), "mid": (1500, 5000), "high": (8000, 16000)}
    level = {k: [] for k in bands}
    freqs = librosa.fft_frequencies(sr=sr, n_fft=size)
    piece = sr * 30                                    # half a minute at a time, to spare memory
    for i in range(0, len(y), piece):
        S = np.abs(librosa.stft(y[i:i + piece + size - hop], n_fft=size, hop_length=hop, center=False)) ** 2
        for k, (lo, hi) in bands.items():
            level[k].append(np.sqrt(S[(freqs >= lo) & (freqs < hi)].sum(axis=0))[:piece // hop])
        progress("Listening to the drums", min(0.8, (i + piece) / len(y)))
    level = {k: np.concatenate(v) for k, v in level.items()}
    fps = sr / hop
    rise = {k: np.maximum(0, v - np.concatenate([v[:1], v[:1], v[:-2]])) for k, v in level.items()}
    def peaks(k):
        """(frames where this band jumps, the size of a full-strength jump in it)"""
        d = rise[k]
        near = int(0.05 * fps)
        at = [t for t in np.flatnonzero(d > 0) if d[t] == d[max(0, t - near):t + near + 1].max()]
        if not at: return [], 1.0
        full = float(np.percentile([d[t] for t in at if d[t] > 0.1 * d.max()], 80))
        floor = max(0.25 * full, 0.04 * float(level[k].max()))
        return [t for t in at if d[t] >= floor], full
    found = {k: peaks(k) for k in bands}
    def jump(k, t, reach=int(0.03 * fps)): return float(rise[k][max(0, t - reach):t + reach + 1].max())
    out = []
    with_snare = [t for t in found["mid"][0] if jump("body", t) >= 0.3 * found["body"][1]]
    def add(t, pitch, strength):
        start = max(0.0, (t + 1) / fps)                # frames are read from their start
        out.append((round(start, 3), round(start + 0.1, 3), pitch, round(float(min(1.0, max(0.2, strength))), 3)))
    for t in found["low"][0]:
        strength = rise["low"][t] / found["low"][1]
        if strength < 0.4 and any(abs(t - s) <= 0.03 * fps for s in with_snare): continue   # the snare's own thump
        add(t, KICK, strength)
    snares = []
    for t in found["mid"][0]:
        # a snare has wires (middle) and a shell tone (body); a hi-hat leaking into the middle has no shell
        if jump("body", t) >= 0.3 * found["body"][1]:
            snares.append(t); add(t, SNARE, rise["mid"][t] / found["mid"][1])
    for t in found["high"][0]:
        d = rise["high"][t]
        # a snare's own wires reach up here too: count a hat as well only if there is clearly more top than that
        if any(abs(t - s) <= 0.03 * fps for s in snares) and d < 1.1 * jump("mid", t) * 0.6: continue
        before = float(level["high"][max(0, t - 3)])    # a cymbal may still be ringing from earlier
        top = level["high"][t:t + int(0.02 * fps) + 1].max() - before
        def left(after):                               # how much is still ringing this long afterwards
            i = t + int(after * fps)
            if top <= 0 or i + 8 >= len(level["high"]): return 0.0
            return float(np.median(level["high"][i:i + 8]) - before) / top
        # a closed hat dies at once; an open hat or a cymbal is still ringing when the next one comes
        later = [s for s in found["high"][0] if t < s <= t + 0.7 * fps]
        wait = (later[0] - t) / fps - 0.04 if later else 0.6
        pitch = HAT
        if wait >= 0.12 and left(min(wait, 0.2)) > 0.2:
            pitch = OPEN_HAT
        if left(min(max(wait, 0.1), 0.2)) > 0.3 and any(abs(t - k) <= 0.04 * fps for k in found["low"][0] + found["mid"][0]):
            pitch = CRASH                              # cymbals are struck with a drum, and ring on
        add(t, pitch, d / found["high"][1])
    crashes = [h[0] for h in out if h[2] == CRASH]
    out = [h for h in out if not (h[2] == SNARE and any(abs(h[0] - c) <= 0.03 for c in crashes))]
    progress("Listening to the drums", 1)
    return sorted(out)

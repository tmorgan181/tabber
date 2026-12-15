"""Guess a recording's tempo, a guitar's tuning, and sung words. All are estimates."""
import collections

def tempo(path):
    """[(start, end, bpm)] in whole BPM, a new section wherever the speed changes. [] if there's no steady beat."""
    import librosa, numpy as np
    y, sr = librosa.load(str(path), sr=22050, mono=True)
    local = librosa.feature.tempo(y=y, sr=sr, aggregate=None, ac_size=8.0)    # a tempo for every frame
    _, beats = librosa.beat.beat_track(y=y, sr=sr, bpm=local, units="time", trim=False)
    return sections(beats)

def fit(beats):
    """BPM of a run of beats. One frame is ~23 ms, too coarse for one gap, so fit a line through them all."""
    import numpy as np
    gaps = np.diff(beats)
    index = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(gaps / np.median(gaps))))])
    return 60 / np.polyfit(index, beats, 1)[0]

def sections(beats, window=8, change=0.05):
    import numpy as np
    beats = np.asarray(beats, float)
    if len(beats) < window: return []
    gaps = np.diff(beats)
    cuts, start = [0], 0
    i = window
    while i + window <= len(gaps):
        here = np.median(gaps[start:i])
        ahead = gaps[i:i + window]
        if abs(np.median(ahead) - here) / here > change:
            # put the boundary on the first gap that really differs
            j = next((k for k in range(i, i + window) if abs(gaps[k] - here) / here > change), i)
            cuts.append(j); start = j; i = j + window
        else:
            i += 1
    cuts.append(len(beats) - 1)
    out = []
    for a, b in zip(cuts, cuts[1:]):
        bpm = int(round(fit(beats[a:b + 1])))
        if not 20 <= bpm <= 400: continue
        if out and abs(bpm - out[-1][2]) <= out[-1][2] * change: continue     # same speed: keep one section
        out.append([float(beats[a]), None, bpm])
    for this, after in zip(out, out[1:]): this[1] = after[0]
    if out: out[0][0], out[-1][1] = 0.0, 99999.0
    return [tuple(x) for x in out]

def spec(found):
    """The same text the tempo box takes."""
    if len(found) == 1: return str(found[0][2])
    return ",".join(f"{a:.1f}-{b:.1f}:{bpm}" for a, b, bpm in found)

# lowest open string -> (name shown, tuning spec understood by parse_guitar_tuning)
TUNINGS = {39: ("Half step down", "D#2,G#2,C#3,F#3,A#3,D#4"), 38: ("Drop D", "drop_d"),
           37: ("Drop C#", "C#2,G#2,C#3,F#3,A#3,D#4"), 36: ("Drop C", "C2,G2,C3,F3,A3,D4")}

def tuning(notes):
    """From the lowest note that turns up repeatedly and clearly. notes: (start, end, pitch, amplitude)."""
    if not notes: return "Standard", "standard"
    loud = sorted(n[3] for n in notes)[len(notes) // 2] * 0.6
    seen = collections.Counter(n[2] for n in notes if n[3] >= loud)
    need = max(2, len(notes) // 100)
    low = min((p for p, c in seen.items() if p in TUNINGS and c >= need), default=None)
    return TUNINGS.get(low, ("Standard", "standard"))

def lyrics(path, progress):
    """[{start, end, text}] heard in a vocal track, using Whisper on this computer."""
    from faster_whisper import WhisperModel
    progress("Loading the lyrics model (the first time downloads about 500 MB)", None)
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, info = model.transcribe(str(path), beam_size=5, condition_on_previous_text=False,
                                      vad_filter=True, vad_parameters=dict(min_silence_duration_ms=2000, threshold=0.25))
    progress("Writing down the lyrics", 0)
    lines = []
    for s in segments:                      # decoded as we go, so this is real progress
        if s.text.strip(): lines.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
        progress("Writing down the lyrics", min(1.0, s.end / info.duration) if info.duration else None)
    return lines

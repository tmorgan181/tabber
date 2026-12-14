"""Local audio -> notes / tab.   python tabber.py song.wav --source guitar|bass|vocals|band"""
import argparse, collections, hashlib, itertools, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

NAMES = "C C# D D# E F F# G G# A A# B".split()
TUNINGS = {  # open strings as MIDI numbers, low to high
    "guitar": [40, 45, 50, 55, 59, 64],
    "guitar_drop_d": [38, 45, 50, 55, 59, 64],
    "bass":   [28, 33, 38, 43],
    "bass5":  [23, 28, 33, 38, 43],
}
# pitch range in Hz, shortest note kept (ms), how sure the model must be
PROFILES = {
    "guitar": dict(lo=75,  hi=1400, min_ms=80,  onset=0.5, frame=0.3),
    "bass":   dict(lo=28,  hi=400,  min_ms=100, onset=0.5, frame=0.3),
    "vocals": dict(lo=80,  hi=1100, min_ms=150, onset=0.6, frame=0.3),
}

# the web app swaps this in to drive its progress bar: (message, fraction 0-1 or None)
progress = lambda message, fraction=None: None

def demucs(args):
    """Run Demucs, passing its percentage on as it goes."""
    exe = sys.executable.replace("pythonw", "python")
    proc = subprocess.Popen([exe, "-m", "demucs", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    tail, buf, shown = collections.deque(maxlen=15), b"", -1
    for ch in iter(lambda: proc.stdout.read(1), b""):
        if ch not in b"\r\n":
            buf += ch
            continue
        line, buf = buf.decode("utf-8", "replace").strip(), b""
        bar = re.match(r"(\d+)%\|", line)
        if bar:
            pct = int(bar.group(1))
            progress("Separating instruments", pct / 100)
            if pct // 10 != shown: shown = pct // 10; print(f"separating: {pct}%", flush=True)
        elif line:
            tail.append(line); print(line, flush=True)
    if proc.wait():
        raise RuntimeError("Separating the instruments failed:\n" + "\n".join(tail))

def name(p): return f"{NAMES[p % 12]}{p // 12 - 1}"

def parse_guitar_tuning(spec="standard"):
    """Resolve a preset or comma-separated custom open-string notes, low to high."""
    presets = {"standard": TUNINGS["guitar"], "drop_d": TUNINGS["guitar_drop_d"]}
    if spec in presets:
        return presets[spec].copy()
    if not isinstance(spec, str):
        raise ValueError("guitar tuning must be standard, drop_d, or comma-separated notes")
    notes = [part.strip() for part in spec.split(",")]
    if not 4 <= len(notes) <= 8:
        raise ValueError("custom guitar tuning must have 4 to 8 notes, low to high")
    pitches = []
    for note in notes:
        match = re.fullmatch(r"([A-G])(#?)(-?[0-8])", note)
        if not match:
            raise ValueError(f"invalid tuning note: {note!r} (use notes like D2,A2,D3,G3,B3,E4)")
        pitch = NAMES.index(match[1] + match[2]) + 12 * (int(match[3]) + 1)
        pitches.append(pitch)
    if any(low >= high for low, high in zip(pitches, pitches[1:])):
        raise ValueError("custom guitar tuning notes must ascend from lowest string to highest")
    return pitches

def transcribe(path, source, short_notes=False, guitar_tuning="standard"):
    from basic_pitch.inference import predict
    from basic_pitch import ICASSP_2022_MODEL_PATH
    c = PROFILES[source].copy()
    if source == "guitar":
        lowest = min(parse_guitar_tuning(guitar_tuning))
        lowest_hz = 440 * 2 ** ((lowest - 1 - 69) / 12)
        c["lo"] = min(c["lo"], lowest_hz)
    if short_notes:
        c["min_ms"] = min(c["min_ms"], 45 if source == "guitar" else 60 if source == "bass" else 80)
    _, _, events = predict(str(path), ICASSP_2022_MODEL_PATH,
        onset_threshold=c["onset"], frame_threshold=c["frame"],
        minimum_note_length=c["min_ms"], minimum_frequency=c["lo"],
        maximum_frequency=c["hi"])
    return [(float(s), float(e), int(p), float(a)) for s, e, p, a, _ in events]

def clean(notes, source, gap=0.06, quiet=0.35):
    """Join stuttered notes, drop faint strays, and keep a voice to one note at a time."""
    if not notes: return []
    merged, last = [], {}
    for s, e, p, a in sorted(notes):
        i = last.get(p)
        if i is not None and s - merged[i][1] <= gap and a <= merged[i][3] * 1.15:
            merged[i][1] = max(merged[i][1], e)   # same note flickering, not re-picked
        else:
            last[p] = len(merged); merged.append([s, e, p, a])
    typical = sorted(n[3] for n in merged)[len(merged) // 2]
    out = [n for n in merged if n[3] >= typical * quiet]
    if source in ("vocals", "bass"):
        # drop overtones: a note sitting on a harmonic of a lower note that is still sounding
        out = [n for n in out if not any(
            n[2] - m[2] in (12, 19, 24, 28, 31) and n[3] < m[3]
            and min(n[1], m[1]) - max(n[0], m[0]) > 0.5 * (n[1] - n[0]) for m in out)]
        mono = []
        for n in out:
            if mono and n[0] < mono[-1][1] - 0.03:        # overlap
                if n[0] - mono[-1][0] < 0.05:             # same attack: keep the louder
                    if n[3] > mono[-1][3]: mono[-1] = n
                    continue
                mono[-1][1] = n[0]
            mono.append(n)
        out = mono
    return [tuple(n) for n in out]

def group(notes, window=0.05):
    groups = []
    for n in notes:
        if groups and n[0] - groups[-1][0][0] <= window: groups[-1].append(n)
        else: groups.append([n])
    return groups

def shapes(pitches, tuning, max_fret=22):
    """Every playable way to fret these pitches: list of ((string, fret), ...)."""
    opts = [[(i, p - o) for i, o in enumerate(tuning) if 0 <= p - o <= max_fret] for p in pitches]
    found = []
    for combo in itertools.product(*opts):
        frets = [f for _, f in combo if f]
        if len({s for s, _ in combo}) == len(combo) and (not frets or max(frets) - min(frets) <= 4):
            found.append(combo)
    return found

def fingering(groups, tuning):
    """Pick the path with the least hand movement."""
    layers, skipped = [], 0
    for g in groups:
        ps = sorted({n[2] for n in sorted(g, key=lambda n: -n[3])})
        loud = [n[2] for n in sorted(g, key=lambda n: -n[3])]
        keep = list(dict.fromkeys(loud))[:len(tuning)]
        found = shapes(keep, tuning)
        while not found and keep:                 # unplayable: drop the faintest note
            keep.pop(); found = shapes(keep, tuning)
        skipped += len(ps) - len(keep)
        if keep: layers.append((g[0][0], found))   # skip groups with nothing playable
    if not layers: return [], skipped
    def pos(c):
        fr = [f for _, f in c if f]
        return sum(fr) / len(fr) if fr else None
    def own(c): return sum(f for _, f in c) / len(c) * 0.15
    # state: (cost, hand position, path)
    states = [(own(c), pos(c) or 0, [c]) for c in layers[0][1]]
    for _, cands in layers[1:]:
        new = []
        for c in cands:
            p = pos(c)
            cost, hand, path = min(
                ((k + (abs(p - h) if p is not None else 0) + own(c), h, path) for k, h, path in states),
                key=lambda t: t[0])
            new.append((cost, p if p is not None else hand, path + [c]))
        states = new
    best = min(states, key=lambda t: t[0])[2]
    return [(t, c) for (t, _), c in zip(layers, best)], skipped

def ascii_tab(placed, tuning, width=76, step=0.125):
    if not placed: return "No notes detected."
    labels = [NAMES[o % 12] for o in tuning]
    cols, t_prev = [], placed[0][0]
    for t, combo in placed:
        rest = min(max(round((t - t_prev) / step) - 1, 0), 8)   # spacing follows time
        cols += [["-"] * len(tuning)] * rest
        cell = dict(combo)
        w = max(len(str(f)) for f in cell.values())
        cols.append([str(cell.get(s, "")).ljust(w, "-") + "-" for s in range(len(tuning))])
        t_prev = t
    blocks, cur, size = [], [], 0
    for col in cols:
        if size + len(col[0]) > width: blocks.append(cur); cur, size = [], 0
        cur.append(col); size += len(col[0])
    blocks.append(cur)
    return "\n\n".join("\n".join(f"{labels[s]:2}|" + "".join(c[s] for c in b)
                       for s in reversed(range(len(tuning)))) for b in blocks)

def parse_tempo(spec):
    """'120' = whole song. '30-75:92' = 92 BPM from second 30 to second 75. -> (start, end, bpm)"""
    span, _, bpm = spec.strip().rpartition(":")
    a, b = (float(x) for x in span.split("-")) if span else (0.0, float("inf"))
    bpm = float(bpm)
    if not (20 <= bpm <= 400 and a < b): raise ValueError(f"bad tempo: {spec!r}")
    return a, b, bpm

def sections(notes, tempos):
    """Split notes into (tempo or None, notes) runs, in time order."""
    runs = []
    for n in sorted(notes):
        # half a 16th of slack so a slightly early downbeat stays in its section
        hit = next((t for t in reversed(tempos) if t[0] - 7.5 / t[2] <= n[0] < t[1] - 7.5 / t[2]), None)
        if not runs or runs[-1][0] != hit: runs.append((hit, []))
        runs[-1][1].append(n)
    return runs

def anchors(tracks, tempos):
    """Earliest note per tempo section across all instruments = that section's beat one."""
    first = {}
    for notes in tracks:
        for tempo, run_ in sections(notes, tempos):
            if tempo: first[tempo] = min(first.get(tempo, run_[0][0]), run_[0][0])
    return first

def snap(notes, bpm, grid, t0=None):
    """Move starts and ends onto the beat grid, counting from the section's first note."""
    step = 60 / bpm / grid
    t0 = notes[0][0] if t0 is None else t0
    out = []
    for s, e, p, a in notes:
        i = round((s - t0) / step); j = max(round((e - t0) / step), i + 1)
        out.append((t0 + i * step, t0 + j * step, p, a))
    return out

def grid_tab(placed, tuning, bpm, grid, beats=4, width=76, t0=None):
    """One column per grid slot, bar lines every `beats` beats."""
    step = 60 / bpm / grid
    t0 = placed[0][0] if t0 is None else t0
    slots = {round((t - t0) / step): dict(c) for t, c in placed}
    per_bar = grid * beats
    w = max(len(str(f)) for c in slots.values() for f in c.values()) + 1
    bars = [[[str(slots.get(i, {}).get(s, "")).ljust(w, "-") for i in range(b, b + per_bar)]
             for s in range(len(tuning))] for b in range(0, max(slots) + 1, per_bar)]
    n = max(1, width // (per_bar * w + 1))
    return "\n\n".join("\n".join(
        f"{NAMES[tuning[s] % 12]:2}|" + "".join("".join(bar[s]) + "|" for bar in bars[i:i + n])
        for s in reversed(range(len(tuning)))) for i in range(0, len(bars), n))

def render(notes, source, tuning_name=None, tempos=(), grid=4, beats=4, first=None,
           guitar_tuning="standard"):
    first = first or {}
    if not notes: return "No notes detected."
    tuning = (None if source == "vocals" else
              parse_guitar_tuning(guitar_tuning) if source == "guitar" else TUNINGS[tuning_name or source])
    parts, skipped = [], 0
    for tempo, run_ in sections(notes, tempos):
        bpm = tempo[2] if tempo else None
        if bpm: run_ = snap(run_, bpm, grid, first.get(tempo))
        head = f"--- {run_[0][0]:.1f}s" + (f", {bpm:g} BPM" if bpm else ", free time") + "\n" if tempos else ""
        if tuning is None:
            unit = (60 / bpm, " beats") if bpm else (1, "s")
            body = "\n".join(f"{s:7.2f}s  {name(p):4} held {(e - s) / unit[0]:.2f}{unit[1]}" for s, e, p, _ in run_)
        else:
            placed, lost = fingering(group(run_), tuning); skipped += lost
            if not placed: continue
            body = grid_tab(placed, tuning, bpm, grid, beats, t0=first.get(tempo)) if bpm else ascii_tab(placed, tuning)
        parts.append(head + body)
    note = f"\n\n({skipped} notes did not fit the neck and were left out)" if skipped else ""
    return ("\n\n".join(parts) or "No notes detected.") + note

def write_midi(tracks, out, tempos=(), grid=4):
    """One MIDI track per instrument. With a tempo, the first note lands on bar 1."""
    import pretty_midi
    bpm = tempos[0][2] if tempos else 120.0
    first = anchors([n for _, n in tracks.values()], tempos)
    start = min((n[0] for _, t in tracks.values() for n in t), default=0) if tempos else 0
    midi = pretty_midi.PrettyMIDI(initial_tempo=bpm)
    programs = {"guitar": 27, "bass": 33, "vocals": 53}
    for label, (kind, notes) in tracks.items():
        inst = pretty_midi.Instrument(program=programs[kind], name=label)
        for tempo, run_ in sections(notes, tempos):
            if tempo: run_ = snap(run_, tempo[2], grid, first[tempo])
            for s, e, p, a in run_:
                vel = max(1, min(127, round(a * 127)))
                inst.notes.append(pretty_midi.Note(vel, p, max(0, s - start), max(0.01, e - start)))
        midi.instruments.append(inst)
    midi.write(str(out))

CACHE = Path(__file__).with_name("stems")   # separated parts, kept for next time
KEEP = 5                                    # songs; delete the folder any time

def split(path, outdir):
    """Full band -> stems with Demucs. The same recording is only separated once."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    saved = CACHE / h.hexdigest()[:24]
    stems = {s: saved / f"{s}.wav" for s in ("guitar", "bass", "vocals")}
    if all(p.exists() for p in stems.values()):
        print("Reusing the saved split for this recording.", flush=True)
        progress("Using the saved split", 1)
        os.utime(saved)
        return stems
    progress("Separating instruments", 0)
    demucs(["-n", "htdemucs_6s", "-o", str(outdir), str(path)])
    made = Path(outdir) / "htdemucs_6s" / Path(path).stem
    CACHE.mkdir(exist_ok=True)
    part = Path(tempfile.mkdtemp(dir=CACHE, prefix="new-"))   # half-written splits never count
    for s in stems: shutil.move(str(made / f"{s}.wav"), str(part / f"{s}.wav"))
    shutil.rmtree(saved, ignore_errors=True)
    part.rename(saved)
    songs = sorted((d for d in CACHE.iterdir() if d.is_dir() and not d.name.startswith("new-")),
                   key=lambda d: d.stat().st_mtime, reverse=True)
    for old in songs[KEEP:]: shutil.rmtree(old, ignore_errors=True)
    return stems

def positions(notes, out, tuning):
    """Add string/fret to each note, for the fretboard view."""
    groups = group(notes)
    placed = dict(fingering(groups, tuning)[0])
    at = {}
    for g in groups:
        for s, f in placed.get(g[0][0], ()):
            at[(g[0][0], tuning[s] + f)] = (s, f)
    i = 0
    for g in groups:                      # groups keep the order of `notes`
        for n in g:
            if (g[0][0], n[2]) in at:
                out[i]["string"], out[i]["fret"] = at[(g[0][0], n[2])]
            i += 1
    return {"tuning": tuning}

def pick(source):
    """'guitar', 'guitar,vocals' or 'band' -> list of parts, in a fixed order."""
    asked = {x.strip() for x in source.split(",") if x.strip()}
    if "band" in asked: asked = (asked - {"band"}) | set(PROFILES)
    if not asked or asked - set(PROFILES): raise ValueError(f"unknown source: {source!r}")
    return [s for s in PROFILES if s in asked]

def lead_rhythm(notes):
    """A guess: notes struck together are rhythm, single notes are lead."""
    lead, rhythm = [], []
    for g in group(notes):
        (rhythm if len(g) > 1 else lead).extend(g)
    return lead, rhythm

def lead_harmony(notes):
    """A guess: the top voice is the lead, anything sung underneath it is harmony."""
    lead, harmony = [], []
    for n in notes:
        under = any(m[2] > n[2] and min(n[1], m[1]) - max(n[0], m[0]) > 0.5 * (n[1] - n[0]) for m in notes)
        (harmony if under else lead).append(n)
    return lead, harmony

def finish(tracks, bass5, tempos, grid, beats, midi, guitar_tuning="standard"):
    """tracks: {label: (kind, notes)} -> tab, note list and fretboard positions for each."""
    progress("Writing tab", None)
    first = anchors([n for _, n in tracks.values()], tempos)
    if midi: write_midi(tracks, midi, tempos, grid)
    result = {}
    for label, (kind, notes) in tracks.items():
        tun = "bass5" if kind == "bass" and bass5 else None
        tuning = (None if kind == "vocals" else
                  parse_guitar_tuning(guitar_tuning) if kind == "guitar" else TUNINGS[tun or kind])
        result[label] = {"kind": kind, "note_count": len(notes),
                         "output": render(notes, kind, tun, tempos, grid, beats, first, guitar_tuning),
                         "notes": [{"start": round(s, 3), "end": round(e, 3), "pitch": name(q)} for s, e, q, _ in notes]}
        if kind != "vocals":
            result[label].update(positions(notes, result[label]["notes"], tuning))
    return result

def check(tempo, grid, beats):
    if grid < 1 or beats < 1: raise ValueError("grid and beats must be at least 1")
    return [parse_tempo(t) for t in tempo]

def run(path, source, bass5=False, tempo=(), grid=4, beats=4, midi=None, mix=False,
        split_guitar=False, split_vocals=False, guitar_tuning="standard", short_notes=False):
    """One recording. mix=True: other instruments are in it, so separate even for a single part."""
    wanted = pick(source)
    tempos = check(tempo, grid, beats)
    with tempfile.TemporaryDirectory() as tmp:
        if mix or len(wanted) > 1:
            stems = split(path, tmp)
            files = {s: stems[s] for s in wanted}
        else:
            files = {wanted[0]: path}
        tracks = {}
        for i, (kind, p) in enumerate(files.items()):
            progress(f"Converting {kind} to notes ({i + 1} of {len(files)})", i / len(files) if len(files) > 1 else None)
            raw = transcribe(p, kind, short_notes, guitar_tuning)
            merge_gap = 0.02 if short_notes else 0.06
            if kind == "guitar" and split_guitar:
                lead, rhythm = lead_rhythm(clean(raw, kind, gap=merge_gap))
                tracks["Lead guitar"], tracks["Rhythm guitar"] = (kind, lead), (kind, rhythm)
            elif kind == "vocals" and split_vocals:
                lead, harmony = lead_harmony(clean(raw, "voices", gap=merge_gap))   # keep simultaneous voices
                tracks["Lead vocal"], tracks["Harmony"] = (kind, lead), (kind, harmony)
            else:
                tracks[{"guitar": "Guitar", "bass": "Bass", "vocals": "Singing"}[kind]] = (
                    kind, clean(raw, kind, gap=merge_gap))
        return finish(tracks, bass5, tempos, grid, beats, midi, guitar_tuning)

def run_tracks(files, bass5=False, tempo=(), grid=4, beats=4, midi=None,
               guitar_tuning="standard", short_notes=False):
    """Separate recordings of one song: [(label, kind, path)]. They should start at the same moment."""
    tempos = check(tempo, grid, beats)
    tracks = {}
    for n, (label, kind, p) in enumerate(files):
        progress(f"Converting {label} to notes ({n + 1} of {len(files)})", n / len(files))
        if kind not in PROFILES: raise ValueError(f"unknown kind: {kind!r}")
        label = label.strip() or kind
        base, i = label, 2
        while label in tracks or label == "midi_base64": label, i = f"{base} {i}", i + 1
        merge_gap = 0.02 if short_notes else 0.06
        tracks[label] = (kind, clean(transcribe(p, kind, short_notes, guitar_tuning), kind, gap=merge_gap))
    return finish(tracks, bass5, tempos, grid, beats, midi, guitar_tuning)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("file"); ap.add_argument("--source", default="guitar", help="guitar, bass, vocals, band, or a list: guitar,vocals")
    ap.add_argument("--mix", action="store_true", help="other instruments are playing too: split first")
    ap.add_argument("--bass5", action="store_true")
    ap.add_argument("--tempo", action="append", default=[], metavar="BPM or START-END:BPM",
                    help="align to a tempo; repeat for several sections (times in seconds)")
    ap.add_argument("--grid", type=int, default=4, help="slots per beat: 2=8ths, 3=triplets, 4=16ths")
    ap.add_argument("--beats", type=int, default=4, help="beats per bar")
    ap.add_argument("--midi", metavar="OUT.mid", help="also save a MIDI file for your DAW")
    ap.add_argument("--split-guitar", action="store_true", help="guess lead and rhythm parts")
    ap.add_argument("--split-vocals", action="store_true", help="guess lead and harmony")
    a = ap.parse_args()
    for src, r in run(a.file, a.source, a.bass5, a.tempo, a.grid, a.beats, a.midi, a.mix, a.split_guitar, a.split_vocals).items():
        print(f"\n== {src} ({r['note_count']} notes)\n{r['output']}")

"""Local audio -> notes / tab.   python tabber.py song.wav --source guitar|bass|vocals|band"""
import math
import argparse, collections, hashlib, importlib, itertools, os, re, shutil, subprocess, sys, tempfile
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
    "drums":  {},          # not pitched: drums.py listens for the hits instead
}
NECKLESS = ("vocals", "drums")
# drum tab rows, top to bottom: (label, {General MIDI pitch: mark})
KIT = [("CC", {49: "X", 57: "X", 55: "X", 52: "X", 51: "r", 53: "r", 59: "r"}),
       ("HH", {42: "x", 44: "x", 46: "o"}),
       ("TM", {41: "o", 43: "o", 45: "o", 47: "o", 48: "o", 50: "o"}),
       ("SD", {37: "x", 38: "o", 39: "x", 40: "o"}),
       ("BD", {35: "o", 36: "o"})]

# the web app swaps this in to drive its progress bar: (message, fraction 0-1 or None)
progress = lambda message, fraction=None: None
# what the last run worked out for itself: tuning, lyrics, lyrics_error
detected = {}
RESERVED = ("midi_base64", "lyrics", "detected", "edited", "cuts")   # result keys a part can't be named

def settle_tuning(tracks, spec):
    """"auto" -> a real tuning, picked from the guitar notes. Strays below it are dropped."""
    if spec != "auto": return spec
    import detect
    guitar = [label for label, (kind, _) in tracks.items() if kind == "guitar"]
    if not guitar: return "standard"
    detected["tuning"], spec = detect.tuning([n for label in guitar for n in tracks[label][1]])
    low = min(parse_guitar_tuning(spec))
    for label in guitar:
        tracks[label] = ("guitar", [n for n in tracks[label][1] if n[2] >= low])
    return spec

def write_lyrics(path, step):
    """A lyrics failure is reported, not allowed to lose the notes."""
    import detect
    try:
        detected["lyrics"] = detect.lyrics(path, lambda message, fraction=None: progress(step + message, fraction))
    except Exception as err:
        print(f"lyrics failed: {type(err).__name__}: {err}", flush=True)
        detected["lyrics_error"] = f"{type(err).__name__}: {err}"

class Cancelled(BaseException):
    """Raised out of the progress callback. BaseException, so error handling along the way doesn't swallow it."""

separating = None   # the Demucs process while one is running, so it can be stopped

def stop_separating():
    if separating: separating.kill()

def demucs(args, step=""):
    """Run Demucs, passing its percentage on as it goes."""
    exe = sys.executable.replace("pythonw", "python")
    proc = subprocess.Popen([exe, "-m", "demucs", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    global separating
    separating = proc
    try:
        follow(proc, step)
    finally:
        separating = None
        if proc.poll() is None: proc.kill(); proc.wait()

def follow(proc, step):
    tail, buf = collections.deque(maxlen=15), b""
    for ch in iter(lambda: proc.stdout.read(1), b""):
        if ch not in b"\r\n":
            buf += ch
            continue
        line, buf = buf.decode("utf-8", "replace").strip(), b""
        bar = re.match(r"(\d+)%\|", line)
        if bar:
            # the first run also draws a bar for the model download; don't pass that off as separating
            what = "Downloading the separation model" if "B/s" in line else step + "Separating instruments"
            progress(what, int(bar.group(1)) / 100)
        elif line:
            tail.append(line); print(line, flush=True)
    if proc.wait():
        raise RuntimeError("Separating the instruments failed:\n" + "\n".join(tail))

def name(p): return f"{NAMES[p % 12]}{p // 12 - 1}"

def midi_number(text):
    """The reverse of name(): "E2" -> 40."""
    m = re.fullmatch(r"([A-G]#?)(-?\d+)", text)
    return NAMES.index(m[1]) + 12 * (int(m[2]) + 1)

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

def counted(inference, label):
    """basic-pitch runs the model over a recording in short chunks. Count them off as they're done."""
    read = inference.get_audio_input
    def chunks(*args):
        todo = list(read(*args))
        for i, chunk in enumerate(todo):
            progress(label, i / len(todo))
            yield chunk
        progress(label + ": picking out the notes", None)   # no way to measure this part
    return read, chunks

def transcribe(path, source, short_notes=False, guitar_tuning="standard", label="Converting to notes"):
    if source == "drums":
        import drums
        progress(label, 0)
        return drums.hits(path, lambda _, fraction=None: progress(label, fraction))
    from basic_pitch.inference import predict
    from basic_pitch import ICASSP_2022_MODEL_PATH
    c = PROFILES[source].copy()
    if source == "guitar":
        lowest = 36 if guitar_tuning == "auto" else min(parse_guitar_tuning(guitar_tuning))   # 36: drop C
        lowest_hz = 440 * 2 ** ((lowest - 1 - 69) / 12)
        c["lo"] = min(c["lo"], lowest_hz)
    if short_notes:
        c["min_ms"] = min(c["min_ms"], 45 if source == "guitar" else 60 if source == "bass" else 80)
    inference = importlib.import_module("basic_pitch.inference")
    read = None
    if hasattr(inference, "get_audio_input"):
        read, inference.get_audio_input = counted(inference, label)
    try:
        _, _, events = predict(str(path), ICASSP_2022_MODEL_PATH,
            onset_threshold=c["onset"], frame_threshold=c["frame"],
            minimum_note_length=c["min_ms"], minimum_frequency=c["lo"],
            maximum_frequency=c["hi"])
    finally:
        if read: inference.get_audio_input = read
    return [(float(s), float(e), int(p), float(a)) for s, e, p, a, _ in events]

def clean(notes, source, gap=0.06, quiet=0.35):
    """Join stuttered notes, drop faint strays, and keep a voice to one note at a time."""
    if not notes: return []
    if source == "drums": return sorted(tuple(n) for n in notes)   # hits are short and separate already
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

def group(notes, tuning=None, window=0.05, roll=0.12):
    """Notes struck together are one chord, and a chord never uses a string twice. With a tuning, a quickly rolled
    chord counts too: starts within `roll` seconds, still ringing together, and playable as one shape."""
    groups = []
    for n in notes:
        g = groups[-1] if groups else None
        gap = n[0] - g[0][0] if g else None
        if g and (gap <= window or tuning and gap <= roll and min(n[1], *(m[1] for m in g)) - n[0] >= 0.1
                  and n[2] not in {m[2] for m in g} and shapes(sorted({m[2] for m in g} | {n[2]}), tuning)):
            g.append(n)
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

def distance(fret):
    """How far up the neck a fret really is, counted in widths of the first fret. Frets get closer as they go up,
    so a five-fret jump costs less at the top of the neck than at the bottom."""
    return (1 - 2 ** (-fret / 12)) / (1 - 2 ** (-1 / 12))

# how strongly each pitch class belongs to a major / minor key (Krumhansl's listening-test profiles)
MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

def scale_box(notes, tuning):
    """Guess the key, and return the fret where its usual scale box starts: the minor (or relative minor) root
    on the lowest string. None when there is too little to go on."""
    weight = [0.0] * 12
    for s, e, p, _ in notes: weight[p % 12] += e - s
    if sum(w > 0 for w in weight) < 4: return None
    mean = sum(weight) / 12
    def fit(profile, root):
        middle = sum(profile) / 12
        return sum((weight[(root + i) % 12] - mean) * (profile[i] - middle) for i in range(12))
    _, root, minor = max((fit(prof, r), r, prof is MINOR) for prof in (MAJOR, MINOR) for r in range(12))
    return ((root if minor else root - 3) - tuning[0]) % 12

# Neighbouring strings are about a quarter as far apart as the first two frets (about 9 mm against 36 mm)
STRING_GAP = 0.25

def place(shape):
    """Where the fretting hand is for a chord: (along the neck, across it), in widths of the first fret.
    None when it is all open strings."""
    held = [(s, f) for s, f in shape if f]
    if not held: return None
    return (distance(sum(f for _, f in held) / len(held)), sum(s for s, _ in held) / len(held) * STRING_GAP)

# Chord shapes guitarists already know, low string to high, "x" = not played
OPEN_SHAPES = ("022100 022000 020100 022030 020000 x02220 x02210 x02020 x02010 x02200 x02230 x02120 "       # E and A chords
               "xx0232 xx0231 xx0212 xx0230 xx0233 xx0222 x32010 x32000 x32310 x32030 320003 320033 320001 "  # D, C and G
               "xx3210 xx3211 x21202").split()                                                                # F and B7
MOVABLE = ("022100 022000 020100 020000 0x110x x02220 x02210 x02020 x02010 x02120 xx0232 xx0231 xx0212 xx0222").split()
POWER = ("022xxx x022xx xx023x xxx023 02xxxx x02xxx xx03xx xxx03x 0x2xxx x0x2xx xx0x3x xxx0x3").split()     # fifths, octaves
def _shape(text): return {s: int(c) for s, c in enumerate(text) if c != "x"}
OPEN_SHAPES, MOVABLE, POWER = [[_shape(t) for t in kind] for kind in (OPEN_SHAPES, MOVABLE, POWER)]

def familiar(shape, tuning):
    """How much easier a chord is for being one the hand already knows. Only for standard string intervals
    (any pitch), since the patterns assume them."""
    if [b - a for a, b in zip(tuning, tuning[1:])] != [5, 5, 5, 4, 5]: return 0.0
    def fits(pattern, movable):
        if any(s not in pattern for s, _ in shape): return False
        up = {f - pattern[s] for s, f in shape}                  # how far the pattern has been slid up the neck
        return len(up) == 1 and (min(up) >= 0 if movable else up == {0})
    if len(shape) >= 3 and any(fits(p, False) for p in OPEN_SHAPES): return 0.8
    if any(len(shape) == len(p) and fits(p, True) for p in POWER): return 0.6
    if len(shape) >= 3 and any(fits(p, True) for p in MOVABLE): return 0.5
    return 0.0

def fingers_needed(shape):
    """-> (fingers, whether the first finger lies flat across strings). One finger can hold every note on the
    lowest fret, unless an open string has to ring in between them."""
    held = [(s, f) for s, f in shape if f]
    if not held: return 0, False
    low = min(f for _, f in held)
    flat = [s for s, f in held if f == low]
    barre = len(flat) > 1 and not any(not f and min(flat) < s < max(flat) for s, f in shape)
    return (1 if barre else len(flat)) + sum(f > low for _, f in held), barre

def split_hand(f, g):
    """An open string together with a note far up the neck: the same pitches sit closer together lower down."""
    return min(f, g) == 0 and max(f, g) >= 6

def awkwardness(shape, tuning):
    """How hard one chord is to hold, in the same units as moving the hand (widths of the first fret). Looks at
    all its notes together: how far apart the fingers are, how many it takes, skipped strings and barres."""
    if len(shape) < 2: return 0.0
    held = [(distance(f), s * STRING_GAP) for s, f in shape if f]
    pairs = list(itertools.combinations(held, 2))
    cost = 0.3 * sum(math.dist(a, b) for a, b in pairs) / len(pairs) if pairs else 0.0      # fingers close together
    if held: cost += 0.6 * max(0, max(x for x, _ in held) - min(x for x, _ in held) - 2.5)   # a stretch
    fingers, barre = fingers_needed(shape)
    cost += 0.12 * fingers + (0.3 if barre else 0) + (20 if fingers > 4 else 0)
    strings = sorted(s for s, _ in shape)
    cost += 0.25 * (strings[-1] - strings[0] + 1 - len(strings))                             # strings to keep quiet
    if any(split_hand(f, g) for (_, f), (_, g) in itertools.combinations(shape, 2)):
        cost += 8                                   # only when there is no other way to play these notes
    return cost - familiar(shape, tuning)

def fingering(groups, tuning, box=None, home=None, locks=None, prior=None, around=None):
    """Pick the path with the least hand movement, leaning towards the usual scale positions.
    `home` is the fret of the last hand mark, `locks` = {pitch: (string, fret)} for notes already set by hand, and
    `prior` the shape played just before, `around` = {group index: the middle of where the neighbouring notes sit}.
    -> ({group index: shape}, {group index: {pitch: next best spot}}, skipped)"""
    locks = locks or {}
    layers, skipped, where = [], 0, []
    for index, g in enumerate(groups):
        ps = sorted({n[2] for n in sorted(g, key=lambda n: -n[3])})
        loud = [n[2] for n in sorted(g, key=lambda n: -n[3])]
        keep = list(dict.fromkeys(loud))[:len(tuning)]
        found = shapes(keep, tuning)
        while not found and keep:                 # unplayable: drop the faintest note
            keep.pop(); found = shapes(keep, tuning)
        skipped += len(ps) - len(keep)
        if keep:                                  # skip groups with nothing playable
            layers.append((g[0][0], found))
            where.append(index)
    if not layers: return {}, {}, skipped
    def pos(c):
        fr = [f for _, f in c if f]
        return sum(fr) / len(fr) if fr else None
    def string(c): return sum(s for s, _ in c) / len(c)
    grips = {}
    def grip(c):
        if c not in grips: grips[c] = awkwardness(c, tuning)
        return grips[c]
    def own(c, k):
        if home is None:
            cost = sum(distance(f) for _, f in c) / len(c) * 0.12          # lower is a little easier
            if box is not None:                                            # open position or the key's box
                cost += sum(min(max(0, distance(f) - distance(3)) if f else 0,
                                max(0, distance(box) - distance(f), distance(f) - distance(box + 3)))
                            for _, f in c) / len(c) * 0.3
            cost += grip(c)
            # stay close to where the few notes either side are played, not only the very next and last
            if around and where[k] in around and place(c):
                cost += math.dist(place(c), around[where[k]]) * 0.35
            return cost
        # a hand at fret `home` comfortably covers one fret below to three above; open strings are outside unless home is low
        cost = sum(max(0, home - 1 - f, f - home - 3) * 5 + abs(f - home) * 0.05 for _, f in c) / len(c) + grip(c)
        # a note set by hand is always played where it was set
        return cost + 1000 * sum(locks.get(tuning[s] + f, (s, f)) != (s, f) for s, f in c)
    def move(hand, previous, c):
        p = pos(c)
        if p is None: return 0                              # open strings leave the hand where it is
        return math.hypot(distance(p) - distance(hand), (string(c) - string(previous)) * STRING_GAP)
    # A state is (which shape, where the hand is). Cheapest way there from the start...
    def first(c):
        if prior is None: return own(c, 0)
        return own(c, 0) + move(pos(prior) or 0, prior, c)
    ahead = [{(i, pos(c) or 0): (first(c), None) for i, c in enumerate(layers[0][1])}]
    for k in range(1, len(layers)):
        before, now = layers[k - 1][1], {}
        best_states = sorted(ahead[-1].items(), key=lambda t: t[1][0])[:40]
        for i, c in enumerate(layers[k][1]):
            p, mine = pos(c), own(c, k)
            for (j, hand), (cost, _) in best_states:
                state = (i, p if p is not None else hand)
                total = cost + move(hand, before[j], c) + mine
                if state not in now or total < now[state][0]: now[state] = (total, (j, hand))
        ahead.append(now)
    state = min(ahead[-1], key=lambda s: ahead[-1][s][0])
    chosen = []
    for k in range(len(layers) - 1, -1, -1):
        chosen.append(layers[k][1][state[0]])
        state = ahead[k][state][1]
    chosen.reverse()
    others = {}
    # ...and the cheapest way from each state to the end, so every shape can be priced as part of a whole run
    rest = [None] * len(layers)
    rest[-1] = {s: 0 for s in ahead[-1]}
    for k in range(len(layers) - 2, -1, -1):
        after = layers[k + 1][1]
        onward = sorted(rest[k + 1], key=rest[k + 1].get)[:40]
        rest[k] = {}
        for j, hand in ahead[k]:
            rest[k][(j, hand)] = min(
                (move(hand, layers[k][1][j], after[i]) + own(after[i], k + 1) + rest[k + 1][(i, h)]
                 for i, h in onward if h == (pos(after[i]) if pos(after[i]) is not None else hand)),
                default=float("inf"))
    for k, (_, cands) in enumerate(layers):
        price = {}
        for (i, hand), (cost, _) in ahead[k].items():
            total = cost + rest[k].get((i, hand), float("inf"))
            if total < price.get(i, float("inf")): price[i] = total
        other = {}
        for i in sorted(price, key=price.get):
            if price[i] >= 1000: break               # would contradict a hand mark
            for s, f in cands[i]:
                pitch = tuning[s] + f
                if (s, f) not in chosen[k]: other.setdefault(pitch, (s, f))
        others[where[k]] = other
    return dict(zip(where, chosen)), others, skipped

def home_spot(pitch, tuning, max_fret=22):
    """Where a note belongs: the lowest fret that gives it."""
    return min(((s, pitch - o) for s, o in enumerate(tuning) if 0 <= pitch - o <= max_fret), key=lambda c: c[1], default=None)

def lowest_first(groups, tuning):
    """Every note on its own lowest fret, the same every time. In a chord where two notes want one string (or the
    stretch is too wide) as few as possible move, and the lower notes get their place first."""
    placed, chosen = {}, {}
    for i, g in enumerate(groups):
        keep = list(dict.fromkeys(n[2] for n in sorted(g, key=lambda n: -n[3])))[:len(tuning)]
        key = tuple(sorted(keep))
        if key not in chosen:
            found = shapes(keep, tuning)
            while not found and keep:                 # unplayable: drop the faintest note
                keep.pop(); found = shapes(keep, tuning)
            def rank(c):
                at = sorted((tuning[s] + f, (s, f)) for s, f in c)
                moved = [spot != home_spot(p, tuning) for p, spot in at]
                return (any(split_hand(f, h) for (_, f), (_, h) in itertools.combinations(c, 2)),
                        sum(moved), moved, sum(f for _, f in c), awkwardness(c, tuning))
            chosen[key] = min(found, key=rank) if keep else None
        if chosen[key]: placed[i] = chosen[key]
    return placed

def let_ring(groups, tuning, placed, until=float("inf"), hold=0.1):
    """A note still sounding keeps its string. Where a later note was put on that string, or the two would be an open
    string against a high fret, move whichever of them can go elsewhere with the hand still reaching everything that's ringing. Changes nothing from `until` on."""
    ends = {}                                   # (group, pitch) -> when that note stops
    for i, g in enumerate(groups):
        for s, e, p, _ in g: ends[(i, p)] = max(e, ends.get((i, p), 0))
    spots = {(i, tuning[s] + f): (s, f) for i, combo in placed.items() for s, f in combo}
    order = sorted(spots, key=lambda k: (groups[k[0]][0][0], k[1]))
    def together(a, b):                         # sounding at once long enough to need two strings
        first, then = sorted((a, b), key=lambda k: groups[k[0]][0][0])
        return first[0] == then[0] or min(ends[first], ends[then]) - groups[then[0]][0][0] >= hold
    near = {}
    for n, a in enumerate(order):
        for b in order[n + 1:]:
            if groups[b[0]][0][0] - groups[a[0]][0][0] > 12: break
            if together(a, b):
                near.setdefault(a, []).append(b); near.setdefault(b, []).append(a)
    def elsewhere(k):
        """The lowest other fret for note k that clashes with nothing ringing alongside it."""
        if groups[k[0]][0][0] >= until: return None
        s0 = spots[k][0]
        found = []
        for s, open_ in enumerate(tuning):
            f = k[1] - open_
            if s == s0 or not 0 <= f <= 22: continue
            others = [spots[o] for o in near.get(k, ())]
            if any(t == s or split_hand(f, g) for t, g in others) or f and any(g and abs(f - g) > 4 for _, g in others):
                continue
            found.append((f, abs(s - s0), (s, f)))
        return min(found) if found else None
    for k in order:
        for o in near.get(k, ()):
            if (groups[o[0]][0][0], o[1]) >= (groups[k[0]][0][0], k[1]) or o[1] == k[1]: continue
            if spots[o][0] != spots[k][0] and not split_hand(spots[o][1], spots[k][1]): continue
            for which in sorted((k, o), key=lambda n: (-n[1], -n[0])):      # the lower note keeps its place
                found = elsewhere(which)
                if found:
                    spots[which] = found[2]
                    break
    return {i: tuple(spots[(i, tuning[s] + f)] for s, f in combo) for i, combo in placed.items()}

def arrange(groups, tuning, pins=(), box=None):
    """Fingering with hand marks, pins = [(time, pitch, string)]. A mark changes nothing before it. From its time on
    that note is always played where it was set. Every other note gets one spot near that hand position and keeps it
    until the next mark (or the end)."""
    def middle(points):
        return tuple(sum(v) / len(points) for v in zip(*points))
    rough = fingering(groups, tuning, box)[0]
    order, around = sorted(rough), {}
    for n, i in enumerate(order):
        near = [place(rough[j]) for j in order[max(0, n - 3):n] + order[n + 1:n + 4]]
        near = [x for x in near if x]
        if near: around[i] = middle(near)
    _, others, skipped = fingering(groups, tuning, box, around=around)
    placed = lowest_first(groups, tuning)
    locks = {}
    for t, pitch, string in sorted(pins):
        if not (0 <= string < len(tuning) and 0 <= pitch - tuning[string] <= 22): continue   # note was moved off that string
        fret = pitch - tuning[string]
        locks[pitch] = (string, fret)
        near = [(abs(g[0][0] - t), i) for i, g in enumerate(groups) if any(n[2] == pitch for n in g)]
        start = groups[min(near)[1]][0][0] if near and min(near)[0] <= 0.5 else t       # snapping moves notes a little
        begin = next((i for i, g in enumerate(groups) if g[0][0] >= start - 1e-9), len(groups))
        before = [i for i in placed if i < begin]
        def reach(spot):              # how far outside a hand at this mark's fret: index finger there, one fret of slack
            return max(0, fret - 1 - spot[1], spot[1] - fret - 3) * 1.0 + abs(spot[1] - fret) * 0.05
        def candidates(p):
            return sorted(((s, p - o) for s, o in enumerate(tuning) if 0 <= p - o <= 22), key=reach)
        # one spot per note from here on. Start with the spot nearest the hand, then move notes one at a time to
        # wherever makes the whole run of notes travel least, until nothing improves.
        pitches = [sorted({n[2] for n in g}) for g in groups]
        heard = {}                                        # pitch -> the groups it is in
        for i in range(begin, len(groups)):
            for p in pitches[i]: heard.setdefault(p, []).append(i)
        spots = dict(locks)
        def fits(p, spot):                                # room for the rest of any chord it is part of
            return all(spot[0] != spots[q][0] and (not spot[1] or not spots[q][1] or abs(spot[1] - spots[q][1]) <= 4)
                       for i in heard[p] for q in pitches[i] if q != p and q in spots)
        for p in heard:
            if p not in spots and candidates(p):
                spots[p] = next((c for c in candidates(p) if fits(p, c)), candidates(p)[0])
        def shape(i): return [spots[p] for p in pitches[i] if p in spots]
        points = {i: place(shape(i)) if i >= begin else place(placed.get(i, ())) for i in range(max(0, begin - 3), len(groups))}
        def term(i):
            """What group i costs: hand travel from the note before, distance from the notes around it, and the pull
            of the mark."""
            cost = sum(map(reach, shape(i))) / max(1, len(shape(i)))
            here = points[i]
            if not here: return cost
            before = next((points[j] for j in range(i - 1, i - 4, -1) if points.get(j)), None)
            if before: cost += math.dist(before, here)
            near = [points[j] for j in range(i - 3, i + 4) if j != i and points.get(j)]
            if near: cost += math.dist(here, middle(near)) * 0.4
            return cost
        def price(p, spot):
            """Cost of everything that depends on where note p is played, if it were at `spot`."""
            was = spots[p]; spots[p] = spot
            for i in heard[p]: points[i] = place(shape(i))
            total = sum(term(i) for i in {j for i in heard[p] for j in range(i - 3, i + 4) if begin <= j < len(groups)})
            spots[p] = was
            for i in heard[p]: points[i] = place(shape(i))
            return total
        free = [p for p in heard if p in spots and p not in locks]
        for _ in range(6):
            moved = False
            for p in free:
                best = min((c for c in candidates(p) if c == spots[p] or fits(p, c)), key=lambda c: price(p, c))
                if best != spots[p] and price(p, best) < price(p, spots[p]) - 1e-9:
                    spots[p] = best; moved = True
                    for i in heard[p]: points[i] = place(shape(i))
            if not moved: break
        second = {}
        for p in free:
            rest = [c for c in candidates(p) if c != spots[p]]
            if rest: second[p] = min(rest, key=lambda c: price(p, c))
        later, _, _ = fingering(groups[begin:], tuning, box, fret, spots,
                                placed[max(before)] if before else None)
        placed.update({begin + i: c for i, c in later.items()})
        for i, g in enumerate(groups[begin:], begin):
            others[i] = {n[2]: second[n[2]] for n in g if n[2] in second}
    marked = min((t for t, _, _ in pins), default=None)   # after a hand mark, a note keeps the one spot it was given
    placed = let_ring(groups, tuning, placed, float("inf") if marked is None else marked - 0.05)
    return placed, others, skipped

def ascii_tab(placed, tuning, width=136, step=0.125):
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

def grid_tab(placed, tuning, bpm, grid, beats=4, width=76, t0=None, w=None):
    """One column per grid slot, bar lines every `beats` beats."""
    step = 60 / bpm / grid
    t0 = placed[0][0] if t0 is None else t0
    slots = {}
    for t, c in placed: slots.setdefault(round((t - t0) / step), {}).update(dict(c))   # two notes in one slot both show
    per_bar = grid * beats
    w = w or max(len(str(f)) for c in slots.values() for f in c.values()) + 1
    bars = [[[str(slots.get(i, {}).get(s, "")).ljust(w, "-") for i in range(b, b + per_bar)]
             for s in range(len(tuning))] for b in range(0, max(slots) + 1, per_bar)]
    bar = per_bar * w + 1
    n = max(1, min(2 * max(1, width // bar), 140 // bar))   # twice as many bars, if the page can hold them
    return "\n\n".join("\n".join(
        f"{NAMES[tuning[s] % 12]:2}|" + "".join("".join(bar[s]) + "|" for bar in bars[i:i + n])
        for s in reversed(range(len(tuning)))) for i in range(0, len(bars), n))

def join(blocks, width=140):
    """Run every section's bars together as one tab, wrapped at bar lines."""
    labels, rows = [], []
    for block in blocks:
        for lines in block.split("\n\n"):
            for i, line in enumerate(lines.split("\n")):
                if i == len(rows): labels.append(line[:3]); rows.append("")
                rows[i] += line[3:] + ("" if line.endswith("|") else "|")
    out, start, end = [], 0, 0
    for i, ch in enumerate(rows[0]):
        if ch != "|": continue
        if end > start and i + 1 - start > width: out.append((start, end)); start = end
        end = i + 1
    out.append((start, len(rows[0])))
    return "\n\n".join("\n".join(label + row[a:b] for label, row in zip(labels, rows)) for a, b in out)

def average_tempo(tempos, end):
    """BPM over the whole song, each section counting for as long as it lasts."""
    spans = [(max(0.0, min(b, end) - a), bpm) for a, b, bpm in tempos]
    total = sum(length for length, _ in spans)
    return round(sum(length * bpm for length, bpm in spans) / total if total else tempos[0][2])

def drum_tab(notes, bpm, grid, beats=4, width=76, t0=None):
    """One row per part of the kit. With a tempo: one column per grid slot, with bar lines."""
    def cells(hit):
        return [next((marks[p] for p in hit if p in marks), "-") for _, marks in KIT]
    slots = {}
    if bpm:
        step = 60 / bpm / grid
        t0 = notes[0][0] if t0 is None else t0
        for s, _, p, _ in notes: slots.setdefault(max(0, round((s - t0) / step)), set()).add(p)
        per_bar = grid * beats
        bars = [["".join(column) for column in zip(*(cells(slots.get(i, ())) for i in range(b, b + per_bar)))]
                for b in range(0, max(slots) + 1, per_bar)]
        n = max(1, min(2 * max(1, width // (per_bar + 1)), 140 // (per_bar + 1)))
        return "\n\n".join("\n".join(f"{label}|" + "".join(bar[r] + "|" for bar in bars[i:i + n])
                                      for r, (label, _) in enumerate(KIT)) for i in range(0, len(bars), n))
    hits = []                                        # free time: one column per moment something is struck
    for s, _, p, _ in notes:
        if hits and s - hits[-1][0] <= 0.04: hits[-1][1].add(p)
        else: hits.append((s, {p}))
    columns = [cells(h) for _, h in hits]
    return "\n\n".join("\n".join(f"{label}|" + "".join(c[r] + "-" for c in columns[i:i + width // 2])
                                  for r, (label, _) in enumerate(KIT)) for i in range(0, len(columns), width // 2))

def render(notes, source, tuning_name=None, tempos=(), grid=4, beats=4, first=None,
           guitar_tuning="standard", pins=()):
    first = first or {}
    if not notes: return "No notes detected."
    tuning = (None if source in NECKLESS else
              parse_guitar_tuning(guitar_tuning) if source == "guitar" else TUNINGS[tuning_name or source])
    parts, skipped = [], 0
    box = scale_box(notes, tuning) if tuning else None          # from the whole part, so every section agrees
    runs = []
    for tempo, run_ in sections(notes, tempos):
        bpm = tempo[2] if tempo else None
        if bpm: run_ = snap(run_, bpm, grid, first.get(tempo))
        runs.append((tempo, bpm, run_, group(run_, tuning)))
    if tuning is not None:
        every = [g for r in runs for g in r[3]]
        spots, _, skipped = arrange(every, tuning, pins, box)
    done = 0
    changes = len({bpm for _, bpm, _, _ in runs}) > 1
    wide = max((len(str(f)) for c in spots.values() for _, f in c), default=1) + 1 if tuning is not None else None
    for tempo, bpm, run_, groups in runs:
        if source == "drums":
            body = drum_tab(run_, bpm, grid, beats, t0=first.get(tempo))
        elif tuning is None:
            unit = (60 / bpm, " beats") if bpm and not changes else (1, "s")
            body = "\n".join(f"{s:7.2f}s  {name(p):4} held {(e - s) / unit[0]:.2f}{unit[1]}" for s, e, p, _ in run_)
        else:
            placed = [(g[0][0], spots[done + i]) for i, g in enumerate(groups) if done + i in spots]
            done += len(groups)
            if not placed: continue
            body = grid_tab(placed, tuning, bpm, grid, beats, t0=first.get(tempo), w=wide) if bpm else ascii_tab(placed, tuning)
        parts.append(body)
    note = f"\n\n({skipped} notes did not fit the neck and were left out)" if skipped else ""
    if not parts: return "No notes detected." + note
    if source == "drums": body = join(parts) if tempos else parts[0]
    elif tuning is None: body = "\n".join(parts)
    else: body = join(parts) if tempos else parts[0]
    if tempos:                    # one tempo line for the whole song, which importing a .txt tab reads back
        t0 = first.get(runs[0][0], runs[0][2][0][0])
        body = f"Average tempo: {average_tempo(tempos, max(e for _, e, _, _ in notes))} BPM, starts at {t0:.1f}s\n\n{body}"
    return body + note

def write_midi(tracks, out, tempos=(), grid=4, snapping=True):
    """One MIDI track per instrument. With a tempo, the first note lands on bar 1."""
    import pretty_midi
    bpm = tempos[0][2] if tempos else 120.0
    first = anchors([n for _, n in tracks.values()], tempos)
    start = min((n[0] for _, t in tracks.values() for n in t), default=0) if tempos else 0
    midi = pretty_midi.PrettyMIDI(initial_tempo=bpm)
    programs = {"guitar": 27, "bass": 33, "vocals": 53, "drums": 0}
    for label, (kind, notes) in tracks.items():
        inst = pretty_midi.Instrument(program=programs[kind], name=label, is_drum=kind == "drums")
        for tempo, run_ in sections(notes, tempos):
            if tempo and snapping: run_ = snap(run_, tempo[2], grid, first[tempo])
            for s, e, p, a in run_:
                vel = max(1, min(127, round(a * 127)))
                inst.notes.append(pretty_midi.Note(vel, p, max(0, s - start), max(0.01, e - start)))
        midi.instruments.append(inst)
    midi.write(str(out))

CACHE = Path(__file__).with_name("stems")   # separated parts, kept for next time
KEEP = 5                                    # songs; delete the folder any time

def split(path, outdir, step="", need=("guitar", "bass", "vocals")):
    """Full band -> stems with Demucs. The same recording is only separated once."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    saved = CACHE / h.hexdigest()[:24]
    stems = {s: saved / f"{s}.wav" for s in ("guitar", "bass", "vocals", "drums")}
    if all(stems[s].exists() for s in need):          # splits saved before drums were kept still serve the rest
        print("Reusing the saved split for this recording.", flush=True)
        progress(step + "Using the saved split", 1)
        os.utime(saved)
        return stems
    progress(step + "Separating instruments", 0)
    demucs(["-n", "htdemucs_6s", "-o", str(outdir), str(path)], step)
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

# after a mark, another spot is only worth showing if it is hardly any farther from the note before, and from the note
# after, than the chosen one (in first-fret widths: half is about 18 mm)
NEARLY = 0.5

def positions(notes, out, tuning, pins=()):
    """Add string/fret to each note, for the fretboard view, and "alt": the next most likely spot."""
    groups = group(notes, tuning)
    path, others, _ = arrange(groups, tuning, pins, scale_box(notes, tuning))
    placed = {groups[i][0][0]: c for i, c in path.items()}
    second = {(groups[i][0][0], p): spot for i, other in others.items() for p, spot in other.items()}
    at = {}
    for g in groups:
        for s, f in placed.get(g[0][0], ()):
            at[(g[0][0], tuning[s] + f)] = (s, f)
    i = 0
    for g in groups:                      # groups keep the order of `notes`
        for n in g:
            if (g[0][0], n[2]) in at:
                out[i]["string"], out[i]["fret"] = at[(g[0][0], n[2])]
            for t, pitch, string in pins:          # kept on the note, so the mark is saved with it
                if pitch == n[2] and abs(t - n[0]) < 0.002: out[i]["pin"] = string
            i += 1
    marks = [(t, p) for t, p, st in pins if 0 <= st < len(tuning) and 0 <= p - tuning[st] <= 22]
    where = [place(placed.get(g[0][0], ())) for g in groups]
    def point(spot): return (distance(spot[1]), spot[0] * STRING_GAP)
    i = 0
    for k, g in enumerate(groups):
        beside = [x for x in (next((w for w in reversed(where[:k]) if w), None),
                              next((w for w in where[k + 1:] if w), None)) if x]
        for n in g:
            note = out[i]; i += 1
            if "fret" not in note or any(p == n[2] and n[0] >= t - 0.05 for t, p in marks): continue   # set by hand
            mine = (note["string"], note["fret"])
            spots = [(st, n[2] - open_) for st, open_ in enumerate(tuning)
                     if 0 <= n[2] - open_ <= 22 and (st, n[2] - open_) != mine]
            if not spots: continue
            if not marks or n[0] < min(marks)[0] - 0.05:      # before any mark: always offer the runner-up
                runner = second.get((g[0][0], n[2]))
                note["alt"] = list(runner if runner and tuple(runner) != mine else min(spots, key=lambda c: c[1]))
                continue
            def farther(spot):            # by how much, on the worse side: one good side must not excuse a bad one
                return max(math.dist(point(spot), x) - math.dist(point(mine), x) for x in beside)
            taken = {st for st, _ in placed.get(g[0][0], ())}
            free = [c for c in spots if c[0] not in taken]
            if beside and free:
                best = min(free, key=farther)
                if farther(best) <= NEARLY: note["alt"] = list(best)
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

def finish(tracks, bass5, tempos, grid, beats, midi, guitar_tuning="standard",
           snap_notes=True, tunings=None, quiet=False, pins=None):
    """tracks: {label: (kind, notes)} -> tab, note list and fretboard positions for each."""
    if not quiet: progress("Writing tab", 1)
    tracks = {label: (kind, sorted(notes)) for label, (kind, notes) in tracks.items()}
    first = anchors([n for _, n in tracks.values()], tempos)
    if snap_notes and tempos:   # what's shown and played is what goes in the MIDI file
        tracks = {label: (kind, sorted(n for tempo, run_ in sections(notes, tempos)
                                       for n in (snap(run_, tempo[2], grid, first[tempo]) if tempo else run_)))
                  for label, (kind, notes) in tracks.items()}
    if midi: write_midi(tracks, midi, tempos, grid, snapping=False)
    result = {}
    for label, (kind, notes) in tracks.items():
        tun = "bass5" if kind == "bass" and bass5 else None
        own = (tunings or {}).get(label) or guitar_tuning
        tuning = (None if kind in NECKLESS else
                  parse_guitar_tuning(own) if kind == "guitar" else TUNINGS[tun or kind])
        marks = (pins or {}).get(label, ())
        result[label] = {"kind": kind, "note_count": len(notes),
                         "output": render(notes, kind, tun, tempos, grid, beats, first, own, marks),
                         "notes": [{"start": round(s, 3), "end": round(e, 3), "pitch": name(q), "vel": round(a, 3)} for s, e, q, a in notes]}
        if kind not in NECKLESS:
            result[label].update(positions(notes, result[label]["notes"], tuning, marks))
    return result

def check(tempo, grid, beats):
    if grid < 1 or beats < 1: raise ValueError("grid and beats must be at least 1")
    return [parse_tempo(t) for t in tempo]

def run(path, source, bass5=False, tempo=(), grid=4, beats=4, midi=None, mix=False,
        split_guitar=False, split_vocals=False, guitar_tuning="standard", short_notes=False, lyrics=False):
    """One recording. mix=True: other instruments are in it, so separate even for a single part."""
    wanted = pick(source)
    tempos = check(tempo, grid, beats)
    detected.clear()
    lyrics = lyrics and "vocals" in wanted
    with tempfile.TemporaryDirectory() as tmp:
        separate = mix or len(wanted) > 1
        steps = len(wanted) + separate + lyrics
        def step(n): return f"Step {n} of {steps}: " if steps > 1 else ""
        if separate:
            stems = split(path, tmp, step(1), wanted)
            files = {s: stems[s] for s in wanted}
        else:
            files = {wanted[0]: path}
        tracks = {}
        for i, (kind, p) in enumerate(files.items()):
            label = step(i + 1 + separate) + f"Converting {kind} to notes"
            progress(label, 0)
            raw = transcribe(p, kind, short_notes, guitar_tuning, label)
            merge_gap = 0.02 if short_notes else 0.06
            if kind == "guitar" and split_guitar:
                lead, rhythm = lead_rhythm(clean(raw, kind, gap=merge_gap))
                tracks["Lead guitar"], tracks["Rhythm guitar"] = (kind, lead), (kind, rhythm)
            elif kind == "vocals" and split_vocals:
                lead, harmony = lead_harmony(clean(raw, "voices", gap=merge_gap))   # keep simultaneous voices
                tracks["Lead vocal"], tracks["Harmony"] = (kind, lead), (kind, harmony)
            else:
                tracks[{"guitar": "Guitar", "bass": "Bass", "vocals": "Singing", "drums": "Drums"}[kind]] = (
                    kind, clean(raw, kind, gap=merge_gap))
        if len(tracks) > 1 and not tracks.get("Drums", (0, True))[1]: del tracks["Drums"]   # nobody drumming
        if lyrics: write_lyrics(files["vocals"], step(steps))
        guitar_tuning = settle_tuning(tracks, guitar_tuning)
        return finish(tracks, bass5, tempos, grid, beats, midi, guitar_tuning)

def run_tracks(files, bass5=False, tempo=(), grid=4, beats=4, midi=None,
               guitar_tuning="standard", short_notes=False, lyrics=False):
    """Separate recordings of one song: [(label, kind, path)]. They should start at the same moment."""
    tempos = check(tempo, grid, beats)
    tracks = {}
    detected.clear()
    sung = next((p for _, kind, p in files if kind == "vocals"), None) if lyrics else None
    steps = len(files) + bool(sung)
    for n, (label, kind, p) in enumerate(files):
        if kind not in PROFILES: raise ValueError(f"unknown kind: {kind!r}")
        label = label.strip() or kind
        base, i = label, 2
        while label in tracks or label in RESERVED: label, i = f"{base} {i}", i + 1
        doing = (f"Step {n + 1} of {steps}: " if steps > 1 else "") + f"Converting {label} to notes"
        progress(doing, 0)
        merge_gap = 0.02 if short_notes else 0.06
        tracks[label] = (kind, clean(transcribe(p, kind, short_notes, guitar_tuning, doing), kind, gap=merge_gap))
    if sung: write_lyrics(sung, f"Step {steps} of {steps}: ")
    guitar_tuning = settle_tuning(tracks, guitar_tuning)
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

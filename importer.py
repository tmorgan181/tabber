"""Load existing MIDI or tab files into the same shape a transcription produces."""
import re
from pathlib import Path
import tabber

VOICE = re.compile(r"vox|vocal|voice|sing|harmon|choir", re.I)
REFERENCE = {4: tabber.TUNINGS["bass"], 5: tabber.TUNINGS["bass5"], 6: tabber.TUNINGS["guitar"], 7: [35] + tabber.TUNINGS["guitar"]}
STRING = re.compile(r"^\s*([A-Ga-g][#b]?)?\s*[|:](.*-.*)$")
SUNG = re.compile(r"^\s*([\d.]+)s\s+([A-G]#?-?\d+)\s+held\s+([\d.]+)(s| beats)")

def unique(tracks, label):
    base, i = label, 2
    while label in tracks or label in tabber.RESERVED: label, i = f"{base} {i}", i + 1
    return label

def midi_tracks(path, tracks):
    """One part per MIDI track."""
    import pretty_midi
    for inst in pretty_midi.PrettyMIDI(str(path)).instruments:
        if not inst.notes: continue
        name = inst.name.strip()
        if inst.is_drum: kind = "drums"
        elif re.search("bass", name, re.I) or 32 <= inst.program <= 39: kind = "bass"
        elif VOICE.search(name) or 52 <= inst.program <= 54: kind = "vocals"
        else: kind = "guitar"
        label = unique(tracks, name or {"guitar": "Guitar", "bass": "Bass", "vocals": "Singing", "drums": "Drums"}[kind])
        tracks[label] = (kind, sorted((n.start, n.end, n.pitch, n.velocity / 127) for n in inst.notes))

def tuning_for(labels):
    """Octaves aren't written in tabs: take the pitch of each name nearest to standard. Low to high."""
    reference = REFERENCE[len(labels)]
    out = []
    for text, ref in zip(reversed(labels), reference):
        if not text: out.append(ref); continue
        pc = (tabber.NAMES.index(text[0].upper()) + {"#": 1, "b": -1}.get(text[1:], 0)) % 12
        out.append(ref + (pc - ref + 6) % 12 - 6)
    return out

def columns(rows, style, slot_width):
    """Walk a block of tab left to right -> [(time in steps, {string: fret})], total steps."""
    n = max(len(r) for r in rows)
    rows = [r.ljust(n, "-") for r in rows]
    found, i, steps = [], 0, 0.0
    while i < n:
        if all(r[i] == "|" for r in rows): i += 1; continue
        cell = {}
        for s, r in enumerate(rows):                       # rows are high to low
            m = re.match(r"\d{1,2}", r[i:])
            if m and not (i and r[i - 1].isdigit()): cell[len(rows) - 1 - s] = int(m.group())
        if cell: found.append((steps, cell))
        width = 1
        if style == "grid": width = slot_width
        elif style == "free" and cell: width = max(len(str(f)) for f in cell.values()) + 1
        i += width; steps += 1
    return found, steps

def tab_tracks(path, bpm, grid):
    """-> {label: (kind, notes, extra)} from a .txt tab, Tabber's own or a typical one from the web."""
    text = Path(path).read_text(encoding="utf-8", errors="replace").replace("\r", "")
    parts = re.split(r"(?m)^== (.+)$", text)
    named = list(zip(parts[1::2], parts[2::2])) or [(Path(path).stem, text)]
    out = {}
    for label, body in named:
        notes, frets, tuning, clock, tempo, block = [], [], None, 0.0, None, []
        # grid slots are one width for the whole tab: 3 characters if any fret has two digits, else 2
        slot = 3 if any(re.search(r"\d\d", m.group(2)) for m in map(STRING.match, body.split("\n")) if m) else 2
        def finish_block():
            nonlocal tuning, clock
            if len(block) in REFERENCE:
                labels, rows = [b[0] for b in block], [b[1] for b in block]
                tuning = tuning or tuning_for(labels)
                ours = all(len(raw.split("|")[0]) == 2 and not raw.rstrip().endswith("|") for _, _, raw in block)
                style = "grid" if tempo else "free" if ours else "plain"
                step = 60 / tempo / grid if tempo else 0.125 if ours else 60 / bpm / 4
                found, length = columns(rows, style, slot)
                for at, cell in found:
                    for s, f in cell.items():
                        if s < len(tuning): frets.append((clock + at * step, s, f))
                clock += length * step
            block.clear()
        for line in body.split("\n") + [""]:
            head = re.match(r"^--- ([\d.]+)s(?:, ([\d.]+) BPM)?", line)
            m, sung = STRING.match(line), SUNG.match(line)
            average = re.match(r"^Average tempo: ([\d.]+) BPM, starts at ([\d.]+)s", line)
            if m:
                block.append((m.group(1), m.group(2), line)); continue
            finish_block()
            if average:
                tempo, clock = float(average.group(1)), float(average.group(2))
            elif head:
                clock, tempo = float(head.group(1)), float(head.group(2)) if head.group(2) else None
            elif sung:
                start, pitch, held = float(sung.group(1)), sung.group(2), float(sung.group(3))
                if sung.group(4) == " beats": held *= 60 / (tempo or bpm)
                note = re.match(r"([A-G]#?)(-?\d+)", pitch)
                notes.append((start, start + held, tabber.NAMES.index(note[1]) + 12 * (int(note[2]) + 1), 0.8))
        if frets:
            onsets = sorted({t for t, _, _ in frets})
            after = {t: min(u - t, 1.0) for t, u in zip(onsets, onsets[1:])}   # tabs have no note lengths
            frets.sort(key=lambda x: (x[0], x[1]))
            notes = [(t, t + after.get(t, 0.6), tuning[s] + f, 0.8) for t, s, f in frets]
            kind = "bass" if len(tuning) < 6 else "guitar"
            out[unique(out, label.strip())] = (kind, notes, {"tuning": tuning, "frets": [(s, f) for _, s, f in frets]}, body.strip("\n"))
        elif notes:
            out[unique(out, label.strip())] = ("vocals", notes, {}, body.strip("\n"))
    return out

def load(files, out_midi, bass5=False, tempo=(), grid=4, beats=4, guitar_tuning="standard"):
    """files: [(original name, path)] -> (result, whether the MIDI written was shifted to start at bar 1)."""
    tempos = tabber.check(tempo, grid, beats)
    midis, result, tracks = {}, {}, {}
    for original, path in files:
        if Path(original).suffix.lower() in (".mid", ".midi"):
            midi_tracks(path, midis)
        else:
            for label, (kind, notes, extra, text) in tab_tracks(path, tempos[0][2] if tempos else 120, grid).items():
                if label == Path(path).stem: label = Path(original).stem
                label = unique(result, label)
                entry = {"kind": kind, "note_count": len(notes), "output": text,   # keep the tab as written
                         "notes": [{"start": round(s, 3), "end": round(e, 3), "pitch": tabber.name(p), "vel": round(a, 3)} for s, e, p, a in notes]}
                if extra:
                    entry["tuning"] = extra["tuning"]
                    for note, (s, f) in zip(entry["notes"], extra["frets"]): note["string"], note["fret"] = s, f
                result[label], tracks[label] = entry, (kind, notes)
    if midis:
        guitar_tuning = tabber.settle_tuning(midis, guitar_tuning)
        made = tabber.finish(midis, bass5, tempos, grid, beats, None, guitar_tuning, quiet=True)
        for label, entry in made.items():
            name = unique(result, label)                      # keep the notes exactly as they were laid out
            result[name] = entry
            tracks[name] = (entry["kind"], [(n["start"], n["end"], tabber.midi_number(n["pitch"]), n["vel"]) for n in entry["notes"]])
    if not result: raise ValueError("no notes or tab found in that file")
    shifted = bool(tempos and midis)
    tabber.write_midi(tracks, out_midi, tempos if shifted else (), grid, snapping=False)
    return result, shifted

"""The web app. Start it with start.bat (or `python run.py`)."""
import asyncio, base64, hashlib, json, logging, os, re, secrets, shutil, subprocess, sys, tempfile, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import Body, FastAPI, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
import detect, importer, tabber

app = FastAPI(title="Local audio to tab")
log = logging.getLogger("tabber")
SAVED = Path(__file__).with_name("saved")   # finished results, so a file is only processed once
EXAMPLES = Path(__file__).with_name("examples") / "saved"   # the sample song that comes with the app

def seed_saved(dest=SAVED, src=EXAMPLES):
    """First run only: put the sample song in Saved so the menu is not empty. Once the folder exists,
    whatever is in it (or has been deleted from it) is the user's, so this never adds to it again."""
    if dest.exists() or not src.is_dir(): return False
    try: shutil.copytree(src, dest)
    except OSError as e:
        log.warning("couldn't add the sample song: %s", e); shutil.rmtree(dest, ignore_errors=True); return False
    return True

seed_saved()

def fingerprint(paths):
    """Same audio -> same key, whatever the files are called. The page computes this too."""
    each = []
    for p in paths:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
        each.append(h.hexdigest())
    return hashlib.sha256(",".join(sorted(each)).encode()).hexdigest()

def audio_dir(key): return SAVED / f"{key}.audio"

def stored_names(key):
    try: return json.loads((audio_dir(key) / "names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return []

def title_of(key):
    """The name given with Rename, if any. Kept in its own file so transcribing again doesn't lose it."""
    try: return (SAVED / f"{key}.title").read_text(encoding="utf-8")
    except OSError: return ""

def keep_audio(key, paths, names):
    """A copy of the recording, so a saved song can be reopened from the Saved menu."""
    if len(names) != len(paths) or stored_names(key): return
    folder = audio_dir(key)
    folder.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(paths): shutil.copyfile(p, folder / f"{i}{Path(p).suffix}")
    (folder / "names.json").write_text(json.dumps(names), encoding="utf-8")   # last: marks the copy complete

@app.get("/saved")
def saved_list():
    """Every saved song, most recently used first."""
    out = []
    for path in sorted(SAVED.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))["result"]
        except (OSError, ValueError, KeyError):
            continue
        parts = {k: v["note_count"] for k, v in result.items() if isinstance(v, dict) and "note_count" in v}
        source = json.loads(path.read_text(encoding="utf-8")).get("version_of")
        out.append({"key": path.stem, "when": path.stat().st_mtime * 1000, "names": stored_names(source or path.stem),
                    "version": bool(source),
                    "number": next((n for n, key, _ in versions(source) if key == path.stem), None) if source else None, "title": title_of(path.stem) or (title_of(source) if source else ""),
                    "renamed": bool(title_of(path.stem)),
                    "parts": list(parts), "notes": sum(parts.values()), "counts": parts,
                    "edited": bool(result.get("edited")), "lyrics": bool(result.get("lyrics"))})
    return out

def read_entry(key):
    path = SAVED / f"{key}.json"
    if not re.fullmatch("[0-9a-f]{64}", key) or not path.exists(): raise HTTPException(404, "nothing saved for this song")
    return json.loads(path.read_text(encoding="utf-8"))

def write_entry(key, entry):
    part = SAVED / f"{key}.tmp"
    part.write_text(json.dumps(entry), encoding="utf-8")
    os.replace(part, SAVED / f"{key}.json")

def versions(source):
    """Saved versions of a song, oldest first, as (number, key, entry)."""
    found = []
    for path in sorted(SAVED.glob("*.json"), key=lambda p: p.stat().st_mtime):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("version_of") == source:
            found.append((entry.get("number") or len(found) + 1, path.stem, entry))
    return found

def content(result):
    """What counts as a change: notes, fret marks, tunings, cut time, lyrics and tempo."""
    parts = {name: (part.get("tuning"), sorted((round(n["start"], 2), round(n["end"], 2), n["pitch"], n.get("pin", -1))
                                               for n in part["notes"]))
             for name, part in result.items() if isinstance(part, dict) and "notes" in part}
    return (parts, result.get("cuts") or [], result.get("lyrics") or [], (result.get("detected") or {}).get("tempo") or "")

def keep_version(key, entry):
    """A numbered copy under its own name, which nothing writes to again. If a version already holds the same
    content, no new one is made. -> (number, whether it was made)"""
    existing = versions(key)
    for number, _, old in reversed(existing):
        if content(old["result"]) == content(entry["result"]): return number, False
    number = max((n for n, _, _ in existing), default=0) + 1
    write_entry(secrets.token_hex(32), {**entry, "version_of": key, "number": number})
    return number, True

@app.get("/saved/{key}")
def saved(key: str):
    path = SAVED / f"{key}.json"
    if not re.fullmatch("[0-9a-f]{64}", key) or not path.exists(): raise HTTPException(404, "not processed before")
    os.utime(path)                                      # opening it makes it the most recent
    return FileResponse(path, media_type="application/json", headers={"X-Has-Audio": "1" if stored_names(key) else "0"})

@app.get("/saved/{key}/audio/{i}")
def saved_audio(key: str, i: int):
    found = list(audio_dir(key).glob(f"{i}.*")) if re.fullmatch("[0-9a-f]{64}", key) else []
    if not found: raise HTTPException(404, "no recording stored")
    return FileResponse(found[0])

BOOT = uuid.uuid4().hex                     # changes on every start, so the page knows when to begin fresh
seen = threading.Event()                    # an open page has connected; run.py then doesn't open another

@app.get("/alive")
def alive():
    """Every open page holds this connection. The browser reconnects by itself after a restart."""
    async def beat():
        seen.set()
        yield f"retry: 1000\ndata: {BOOT}\n\n"
        while True:
            await asyncio.sleep(15)
            yield ":\n\n"
    return StreamingResponse(beat(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

@app.get("/boot")
def boot():
    return {"id": BOOT}

@app.get("/")
def page():
    return FileResponse(Path(__file__).with_name("index.html"))

def save(upload, folder, stem):
    path = Path(folder) / (stem + Path(upload.filename or "x.wav").suffix)
    with open(path, "wb") as f:
        shutil.copyfileobj(upload.file, f)
    return path

jobs = {}                                   # id -> state; the newest few are kept
worker = ThreadPoolExecutor(max_workers=1)  # one transcription at a time

def overall(message, fraction, lead):
    """How far the whole job is, 0-1, counting each "Step i of n" equally. Not a time estimate."""
    if message.startswith("Listening"): return 0.0
    if message == "Writing tab": return 0.98
    step = re.match(r"Step (\d+) of (\d+): ", message)
    i, n = (int(step[1]), int(step[2])) if step else (1, 1)
    if "Downloading" in message: part = 0
    elif fraction is None: part = 0.9 if "picking out" in message else 0
    else: part = 0.9 * fraction if "Converting" in message else fraction
    return lead + (0.98 - lead) * (i - 1 + part) / n

def work(job_id, folder, paths, o):
    job = jobs[job_id]
    logged = [None, -1.0]                   # last message and fraction written to the log
    def report(message, fraction=None):     # one source for both the page's bar and the log
        if job.get("cancel"): raise tabber.Cancelled
        job.update(message=message, fraction=fraction,     # max(): the whole-job bar never goes backwards
                   overall=max(job.get("overall", 0), overall(message, fraction, 0.05 if o["auto_tempo"] else 0)))
        done = -1.0 if fraction is None else fraction
        if message != logged[0] or done >= logged[1] + 0.05 or (done == 1 and logged[1] != 1):
            logged[:] = message, done
            log.info("job %s: %s%s", job_id, message, "" if fraction is None else f" {fraction:.0%}")
    tabber.progress = report
    started = time.time()
    try:
        if job.get("cancel"): raise tabber.Cancelled   # cancelled while still waiting
        job.update(state="running", message="Starting", fraction=None)
        log.info("job %s: %d file(s), source=%s", job_id, len(paths), o["source"])
        out = Path(folder) / "out.mid"
        tempos = o["tempos"]
        if o["auto_tempo"]:
            report("Listening for the tempo")
            try:
                found = detect.tempo(paths[0])
                tempos = detect.spec(found).split(",") if found else []
            except Exception:
                log.exception("job %s: tempo detection failed", job_id)
        if len(paths) == 1:
            result = tabber.run(paths[0], o["source"], o["bass5"], tempos, o["grid"], o["beats"], out,
                                o["mix"], o["split_guitar"], o["split_vocals"],
                                o["guitar_tuning"], o["short_notes"], o["lyrics"])
        else:
            result = tabber.run_tracks(list(zip(o["name"], o["kind"], paths)), o["bass5"], tempos,
                                       o["grid"], o["beats"], out, o["guitar_tuning"], o["short_notes"], o["lyrics"])
        result["midi_base64"] = base64.b64encode(out.read_bytes()).decode()
        result["detected"] = {"auto_tempo": o["auto_tempo"], "tempo": ",".join(tempos), "snapped": bool(tempos),
                              "tuning": tabber.detected.get("tuning"), "lyrics_error": tabber.detected.get("lyrics_error")}
        result["lyrics"] = tabber.detected.get("lyrics", [])
        try:
            SAVED.mkdir(exist_ok=True)
            part = SAVED / f"{job_id}.tmp"
            part.write_text(json.dumps({"settings": o, "result": result}), encoding="utf-8")
            os.replace(part, SAVED / f"{fingerprint(paths)}.json")
            keep_audio(fingerprint(paths), paths, o.get("files", []))
        except OSError:
            log.exception("job %s: couldn't save the result for later", job_id)
        if job.get("cancel"): raise tabber.Cancelled
        job.update(state="done", result=result)
        log.info("job %s: done in %.0fs", job_id, time.time() - started)
    except tabber.Cancelled:
        log.info("job %s: cancelled", job_id)
        job.update(state="cancelled")
    except Exception as err:
        if job.get("cancel"):                           # killing Demucs shows up as its failure
            log.info("job %s: cancelled", job_id)
            job.update(state="cancelled")
            return
        log.exception("job %s failed", job_id)
        job.update(state="failed", error=f"{type(err).__name__}: {err}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)

def lyrics_file(key): return SAVED / f"{key}.lyrics"   # not .json, so it isn't listed as a song

def lyrics_work(job_id, folder, paths, voice, separate):
    """Only the words: the notes aren't touched."""
    job = jobs[job_id]
    steps = 1 + separate
    def step(n): return f"Step {n} of {steps}: " if steps > 1 else ""
    def report(message, fraction=None):
        if job.get("cancel"): raise tabber.Cancelled
        job.update(message=message, fraction=fraction,
                   overall=max(job.get("overall", 0), overall(message, fraction, 0)))
    tabber.progress = report
    try:
        if job.get("cancel"): raise tabber.Cancelled
        job.update(state="running", message="Starting", fraction=None)
        log.info("job %s: lyrics only, separate=%s", job_id, separate)
        path = paths[voice]
        if separate: path = tabber.split(path, folder, step(1), ("vocals",))["vocals"]
        lines = detect.lyrics(path, lambda message, fraction=None: report(step(steps) + message, fraction))
        if job.get("cancel"): raise tabber.Cancelled
        if lines:
            try:
                SAVED.mkdir(exist_ok=True)
                lyrics_file(fingerprint(paths)).write_text(json.dumps(lines), encoding="utf-8")
            except OSError:
                log.exception("job %s: couldn't save the lyrics for later", job_id)
        job.update(state="done", result={"lyrics": lines})
        log.info("job %s: %d lines of lyrics", job_id, len(lines))
    except tabber.Cancelled:
        log.info("job %s: cancelled", job_id)
        job.update(state="cancelled")
    except Exception as err:
        if job.get("cancel"):
            job.update(state="cancelled")
            return
        log.exception("job %s failed", job_id)
        job.update(state="failed", error=f"{type(err).__name__}: {err}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)

def new_job():
    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {"state": "queued", "message": "Waiting for the job ahead of this one", "fraction": None}
    for old in list(jobs)[:-5]:
        if jobs[old]["state"] in ("done", "failed"): del jobs[old]
    return job_id

def from_this_app(x_tabber: str = Header("")):
    """Other websites open in the browser can't send this header, so they can't drive the app."""
    if not x_tabber: raise HTTPException(403, "missing X-Tabber header")

@app.post("/transcribe", dependencies=[Depends(from_this_app)])
def transcribe(file: list[UploadFile] = File(...), name: list[str] = Form([]), kind: list[str] = Form([]),
               source: str = "guitar", mix: bool = False, split_guitar: bool = False, split_vocals: bool = False,
               bass5: bool = False, tempo: str = "", grid: int = 4, beats: int = 4,
               guitar_tuning: str = "standard", short_notes: bool = False, lyrics: bool = False):
    """Starts a job and returns its id. One file: pick `source` parts. Several: give each a `name` and `kind`."""
    auto_tempo = tempo.strip().lower() == "auto"
    tempos = [] if auto_tempo else [t for t in tempo.split(",") if t.strip()]
    try:
        tabber.check(tempos, grid, beats)
        if guitar_tuning != "auto": tabber.parse_guitar_tuning(guitar_tuning)
        if len(file) == 1: tabber.pick(source)
        elif not len(file) == len(name) == len(kind) or set(kind) - set(tabber.PROFILES):
            raise ValueError("each file needs a name and a kind (guitar, bass, vocals or drums)")
    except ValueError as err:
        raise HTTPException(422, str(err))
    folder = tempfile.mkdtemp(prefix="tabber-")
    paths = [save(f, folder, f"input{i}") for i, f in enumerate(file)]
    job_id = new_job()
    worker.submit(work, job_id, folder, paths, dict(
        files=[f.filename or f"input{i}" for i, f in enumerate(file)],
        source=source, name=name, kind=kind, mix=mix, split_guitar=split_guitar, split_vocals=split_vocals,
        bass5=bass5, tempos=tempos, grid=grid, beats=beats,
        guitar_tuning=guitar_tuning, short_notes=short_notes,
        auto_tempo=auto_tempo, lyrics=lyrics))
    return {"job": job_id}

@app.post("/lyrics", dependencies=[Depends(from_this_app)])
def transcribe_lyrics(file: list[UploadFile] = File(...), voice: int = 0, separate: bool = True):
    """Starts a lyrics-only job. `voice` is which file has the singing; `separate` pulls the vocals out of a mix."""
    if not 0 <= voice < len(file): raise HTTPException(422, "no such file")
    folder = tempfile.mkdtemp(prefix="tabber-")
    paths = [save(f, folder, f"input{i}") for i, f in enumerate(file)]
    job_id = new_job()
    worker.submit(lyrics_work, job_id, folder, paths, voice, separate)
    return {"job": job_id}

@app.get("/lyrics/{key}")
def kept_lyrics(key: str):
    if not re.fullmatch("[0-9a-f]{64}", key) or not lyrics_file(key).exists(): raise HTTPException(404, "no lyrics kept")
    return json.loads(lyrics_file(key).read_text(encoding="utf-8"))

@app.post("/import", dependencies=[Depends(from_this_app)])
def import_notes(file: list[UploadFile] = File(...), bass5: bool = False, tempo: str = "", grid: int = 4,
                 beats: int = 4, guitar_tuning: str = "standard"):
    """MIDI or .txt tab files -> the same result a transcription gives, without any audio processing.
    Any recording opened with them is sent too. The whole set gets a saved entry, so edits are kept as they're made,
    and opening the same files again brings the edited notes back."""
    with tempfile.TemporaryDirectory(prefix="tabber-") as folder:
        sent = [(f.filename or "notes.mid", save(f, folder, f"import{i}")) for i, f in enumerate(file)]
        files = [(n, p) for n, p in sent if Path(n).suffix.lower() in (".mid", ".midi", ".txt")]
        audio = [(n, p) for n, p in sent if (n, p) not in files]
        key = fingerprint([p for _, p in sent])
        with saving:
            if (SAVED / f"{key}.json").exists():
                os.utime(SAVED / f"{key}.json")
                kept = read_entry(key)["result"]
                return {"key": key, "restored": True, "shifted": False, "result": kept}
        out = Path(folder) / "out.mid"
        try:
            result, shifted = importer.load(files, out, bass5, [t for t in tempo.split(",") if t.strip()],
                                            grid, beats, guitar_tuning)
        except Exception as err:
            log.exception("import failed")
            raise HTTPException(422, f"{type(err).__name__}: {err}")
        result["midi_base64"] = base64.b64encode(out.read_bytes()).decode()
        log.info("imported %s", ", ".join(n for n, _ in files))
        settings = dict(source="guitar,bass,vocals,drums", mix=False, split_guitar=False, split_vocals=False, bass5=bass5,
                        auto_tempo=not tempo.strip(), tempos=[t for t in tempo.split(",") if t.strip()], grid=grid,
                        beats=beats, guitar_tuning=guitar_tuning, short_notes=False, lyrics=True)
        try:
            with saving:
                SAVED.mkdir(exist_ok=True)
                write_entry(key, {"settings": settings, "result": result})
                both = audio + files                      # recording first: it names the song in the Saved menu
                keep_audio(key, [p for _, p in both], [n for n, _ in both])
        except OSError:
            log.exception("couldn't save the imported song")
            key = None
        return {"key": key, "restored": False, "shifted": shifted, "result": result}

saving = threading.Lock()

@app.post("/saved/{key}/version", dependencies=[Depends(from_this_app)])
def save_version(key: str):
    with saving: number, created = keep_version(key, read_entry(key))
    return {"number": number, "created": created}

@app.post("/saved/{key}/rename", dependencies=[Depends(from_this_app)])
def rename(key: str, body: dict = Body(...)):
    with saving:
        read_entry(key)                                   # 404 if there is no such song
        title = str(body.get("title") or "").strip()[:120]
        if title: (SAVED / f"{key}.title").write_text(title, encoding="utf-8")
        else: (SAVED / f"{key}.title").unlink(missing_ok=True)
    return {"ok": True}

@app.delete("/saved/{key}", dependencies=[Depends(from_this_app)])
def delete_saved(key: str):
    with saving:
        source = read_entry(key).get("version_of") or key
        (SAVED / f"{key}.json").unlink()
        (SAVED / f"{key}.title").unlink(missing_ok=True)
        # the stored recording is shared with a song's versions, so it goes only with the last of them
        others = (p for p in SAVED.glob("*.json") if p.stem == source
                  or json.loads(p.read_text(encoding="utf-8")).get("version_of") == source)
        if next(others, None) is None: shutil.rmtree(audio_dir(source), ignore_errors=True)
    return {"ok": True}

@app.post("/saved/{key}/restore", dependencies=[Depends(from_this_app)])
def restore_version(key: str):
    """Make a saved version the current work. Edits that exist nowhere else are kept as a version first."""
    with saving:
        version = read_entry(key)
        source = version.pop("version_of", None)
        version.pop("number", None)
        if not source: raise HTTPException(422, "that isn't a saved version")
        backed_up = False
        if (SAVED / f"{source}.json").exists():
            current = read_entry(source)
            if current["result"].get("edited"):
                backed_up = keep_version(source, current)[1]
        write_entry(source, version)
    return {"key": source, "backed_up": backed_up}

@app.post("/saved/{key}/audio", dependencies=[Depends(from_this_app)])
def attach_audio(key: str, file: list[UploadFile] = File(...)):
    """Songs saved before recordings were kept get theirs the next time the file is opened."""
    with tempfile.TemporaryDirectory(prefix="tabber-") as folder:
        paths = [save(f, folder, f"input{i}") for i, f in enumerate(file)]
        if fingerprint(paths) != key or not (SAVED / f"{key}.json").exists():
            raise HTTPException(422, "that isn't the recording this was made from")
        keep_audio(key, paths, [f.filename or f"input{i}" for i, f in enumerate(file)])
    return {"ok": True}

@app.post("/render", dependencies=[Depends(from_this_app)])
def render_edits(body: dict = Body(...)):
    """Edited notes -> fresh tab, fret positions and MIDI. Saved with the file's earlier result, if it has one."""
    try:
        grid, beats = int(body.get("grid", 4)), int(body.get("beats", 4))
        tempos = tabber.check([t for t in str(body.get("tempo") or "").split(",") if t.strip()], grid, beats)
        tracks, tunings, pins, bass5 = {}, {}, {}, False
        for label, part in body["parts"].items():
            kind = part["kind"]
            if kind not in tabber.PROFILES or label in tabber.RESERVED: raise ValueError(f"bad part: {label!r}")
            notes = [(float(s), float(e), int(p), float(v)) for s, e, p, v in part["notes"]]
            if not all(0 <= s < e and 0 <= p <= 127 for s, e, p, _ in notes): raise ValueError("bad note")
            tracks[label] = (kind, notes)
            pins[label] = [(float(t), int(p), int(s)) for t, p, s in part.get("pins") or []]
            if kind == "guitar" and part.get("tuning"): tunings[label] = part["tuning"]
            if kind == "bass" and part.get("tuning"): bass5 = len(part["tuning"].split(",")) == 5
        cuts = [[float(a), float(b)] for a, b in body.get("cuts") or []]
        lyrics = [{**line, "start": float(line["start"]), "end": float(line["end"]), "text": str(line["text"])}
                  for line in body.get("lyrics") or []]
        with tempfile.TemporaryDirectory(prefix="tabber-") as folder:
            out = Path(folder) / "out.mid"
            result = tabber.finish(tracks, bass5, tempos, grid, beats, out, snap_notes=False, tunings=tunings, quiet=True, pins=pins)
            result["midi_base64"] = base64.b64encode(out.read_bytes()).decode()
    except (KeyError, TypeError, ValueError) as err:
        raise HTTPException(422, f"{type(err).__name__}: {err}")
    key = str(body.get("key") or "")
    path = SAVED / f"{key}.json"
    if re.fullmatch("[0-9a-f]{64}", key):
        with saving:
            if path.exists():
                kept = json.loads(path.read_text(encoding="utf-8"))
                old = kept["result"]
                kept["result"] = {**{k: old[k] for k in ("lyrics", "detected", "cuts") if k in old}, **result,
                                  # "refresh" = the page only recalculated a saved song on opening it; nothing was edited
                                  "edited": old.get("edited", False) if body.get("refresh") else True}
                if "cuts" in body:          # time cut out of the song: the page shortens the recording to match
                    kept["result"].update(cuts=cuts, lyrics=lyrics)
                    if kept["result"].get("detected"):
                        kept["result"]["detected"] = {**kept["result"]["detected"], "tempo": str(body.get("tempo") or "")}
                part_file = SAVED / f"{key}.tmp"
                part_file.write_text(json.dumps(kept), encoding="utf-8")
                os.replace(part_file, path)
    return result

@app.get("/jobs/{job_id}")
def status(job_id: str):
    if job_id not in jobs: raise HTTPException(404, "That job is gone. The app may have restarted; try again.")
    return jobs[job_id]

@app.post("/jobs/{job_id}/cancel", dependencies=[Depends(from_this_app)])
def cancel(job_id: str):
    job = jobs.get(job_id)
    if job and job["state"] in ("queued", "running"):
        job["cancel"] = True
        if job["state"] == "running": tabber.stop_separating()
    return {"ok": True}

@app.post("/restart", dependencies=[Depends(from_this_app)])
def restart():
    """Start a fresh copy of the app, which waits for this one to let go of the port."""
    log.info("restart requested")
    tabber.stop_separating()
    command = [sys.executable, str(Path(__file__).with_name("run.py")), "--restart"]
    options = {"cwd": Path(__file__).parent}
    if "--console" in sys.argv:
        command.append("--console")
        options["creationflags"] = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    else:
        options.update(creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.Popen(command, **options)
    threading.Timer(0.5, os._exit, [0]).start()
    return {"ok": True}

@app.post("/quit", dependencies=[Depends(from_this_app)])
def quit():
    log.info("quit requested")
    threading.Timer(0.5, os._exit, [0]).start()
    return {"ok": True}

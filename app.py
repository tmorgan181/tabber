"""The web app. Start it with start.bat (or `python run.py`)."""
import base64, logging, os, shutil, tempfile, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import FastAPI, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
import tabber

app = FastAPI(title="Local audio to tab")
log = logging.getLogger("tabber")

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

def work(job_id, folder, paths, o):
    job = jobs[job_id]
    tabber.progress = lambda message, fraction=None: job.update(message=message, fraction=fraction)
    started = time.time()
    try:
        job.update(state="running", message="Starting", fraction=None)
        log.info("job %s: %d file(s), source=%s", job_id, len(paths), o["source"])
        out = Path(folder) / "out.mid"
        if len(paths) == 1:
            result = tabber.run(paths[0], o["source"], o["bass5"], o["tempos"], o["grid"], o["beats"], out,
                                o["mix"], o["split_guitar"], o["split_vocals"],
                                o["guitar_tuning"], o["short_notes"])
        else:
            result = tabber.run_tracks(list(zip(o["name"], o["kind"], paths)), o["bass5"], o["tempos"],
                                       o["grid"], o["beats"], out, o["guitar_tuning"], o["short_notes"])
        result["midi_base64"] = base64.b64encode(out.read_bytes()).decode()
        job.update(state="done", result=result)
        log.info("job %s: done in %.0fs", job_id, time.time() - started)
    except Exception as err:
        log.exception("job %s failed", job_id)
        job.update(state="failed", error=f"{type(err).__name__}: {err}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)

def from_this_app(x_tabber: str = Header("")):
    """Other websites open in the browser can't send this header, so they can't drive the app."""
    if not x_tabber: raise HTTPException(403, "missing X-Tabber header")

@app.post("/transcribe", dependencies=[Depends(from_this_app)])
def transcribe(file: list[UploadFile] = File(...), name: list[str] = Form([]), kind: list[str] = Form([]),
               source: str = "guitar", mix: bool = False, split_guitar: bool = False, split_vocals: bool = False,
               bass5: bool = False, tempo: str = "", grid: int = 4, beats: int = 4,
               guitar_tuning: str = "standard", short_notes: bool = False):
    """Starts a job and returns its id. One file: pick `source` parts. Several: give each a `name` and `kind`."""
    tempos = [t for t in tempo.split(",") if t.strip()]
    try:
        tabber.check(tempos, grid, beats)
        tabber.parse_guitar_tuning(guitar_tuning)
        if len(file) == 1: tabber.pick(source)
        elif not len(file) == len(name) == len(kind) or set(kind) - set(tabber.PROFILES):
            raise ValueError("each file needs a name and a kind (guitar, bass or vocals)")
    except ValueError as err:
        raise HTTPException(422, str(err))
    folder = tempfile.mkdtemp(prefix="tabber-")
    paths = [save(f, folder, f"input{i}") for i, f in enumerate(file)]
    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {"state": "queued", "message": "Waiting for the job ahead of this one", "fraction": None}
    for old in list(jobs)[:-5]:
        if jobs[old]["state"] in ("done", "failed"): del jobs[old]
    worker.submit(work, job_id, folder, paths, dict(
        source=source, name=name, kind=kind, mix=mix, split_guitar=split_guitar, split_vocals=split_vocals,
        bass5=bass5, tempos=tempos, grid=grid, beats=beats,
        guitar_tuning=guitar_tuning, short_notes=short_notes))
    return {"job": job_id}

@app.get("/jobs/{job_id}")
def status(job_id: str):
    if job_id not in jobs: raise HTTPException(404, "That job is gone. The app may have restarted; try again.")
    return jobs[job_id]

@app.post("/quit", dependencies=[Depends(from_this_app)])
def quit():
    log.info("quit requested")
    threading.Timer(0.5, os._exit, [0]).start()
    return {"ok": True}

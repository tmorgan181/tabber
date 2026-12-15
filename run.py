"""Runs the app. Everything it prints goes to logs/tabber.log; --console also shows it in the terminal."""
import logging, socket, sys, threading, time, webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

HERE, PORT = Path(__file__).parent, 8000
URL = f"http://127.0.0.1:{PORT}"

class ToLog:
    """Stands in for stdout/stderr, which don't exist without a terminal."""
    def __init__(self, level): self.level, self.buf = level, ""
    def write(self, text):
        *lines, self.buf = (self.buf + text).replace("\r", "\n").split("\n")
        for line in lines:
            if line.strip(): logging.getLogger("output").log(self.level, line)
        return len(text)
    def flush(self): pass
    def isatty(self): return False

def follow(path):
    """Print new log lines as they arrive. Closing this window leaves the app running."""
    print("Tabber is already running. Showing its log; closing this window won't stop it.\n")
    pos = max(0, path.stat().st_size - 3000) if path.exists() else 0
    while True:
        if path.exists():
            if path.stat().st_size < pos: pos = 0           # the log was rotated
            with open(path, "rb") as f:                     # reopened each time so rotation isn't blocked
                f.seek(pos); new = f.read(); pos = f.tell()
            if new: print(new.decode("utf-8", "replace").replace("\r", ""), end="", flush=True)
        time.sleep(0.5)

def listening():
    with socket.socket() as s: return s.connect_ex(("127.0.0.1", PORT)) == 0

def show(seen):
    """Once the server is up, give an already open tab a moment to reconnect. Open one only if none does."""
    for _ in range(300):
        if listening(): break
        time.sleep(0.1)
    if not seen.wait(5): webbrowser.open(URL)

def main():
    console = "--console" in sys.argv
    if console: sys.stdout.reconfigure(errors="replace"); sys.stderr.reconfigure(errors="replace")
    if "--restart" in sys.argv:                           # the old copy is on its way out
        for _ in range(100):
            if not listening(): break
            time.sleep(0.2)
    if listening():                                       # already running: just show it
        webbrowser.open(URL)
        if console:
            try: follow(HERE / "logs" / "tabber.log")
            except KeyboardInterrupt: pass
        return
    (HERE / "logs").mkdir(exist_ok=True)
    handler = RotatingFileHandler(HERE / "logs" / "tabber.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handlers = [handler] + ([logging.StreamHandler(sys.__stderr__)] if console else [])
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.stdout, sys.stderr = ToLog(logging.INFO), ToLog(logging.WARNING)

    class NoPolling(logging.Filter):                     # progress checks would drown the log
        def filter(self, record): return "/jobs/" not in record.getMessage()
    logging.getLogger("uvicorn.access").addFilter(NoPolling())

    try:
        import uvicorn
        from app import app, seen
        logging.getLogger("tabber").info("starting on %s", URL)
        threading.Thread(target=show, args=[seen], daemon=True).start()
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_config=None, timeout_graceful_shutdown=1)
    except BaseException:
        logging.getLogger("tabber").exception("the app stopped with an error")
        raise

if __name__ == "__main__":
    main()

"""Runs the app with no window. Everything it prints goes to logs/tabber.log."""
import logging, socket, sys, threading, webbrowser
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

def main():
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:       # already running: just show it
            webbrowser.open(URL)
            return
    (HERE / "logs").mkdir(exist_ok=True)
    handler = RotatingFileHandler(HERE / "logs" / "tabber.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.stdout, sys.stderr = ToLog(logging.INFO), ToLog(logging.WARNING)

    class NoPolling(logging.Filter):                     # progress checks would drown the log
        def filter(self, record): return "/jobs/" not in record.getMessage()
    logging.getLogger("uvicorn.access").addFilter(NoPolling())

    try:
        import uvicorn
        from app import app
        logging.getLogger("tabber").info("starting on %s", URL)
        threading.Timer(2, webbrowser.open, [URL]).start()
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_config=None)
    except BaseException:
        logging.getLogger("tabber").exception("the app stopped with an error")
        raise

if __name__ == "__main__":
    main()

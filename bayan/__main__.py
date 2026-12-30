"""Start Bayān Studio and open it in the browser: `python -m bayan`."""

import logging
import sys
import threading
import webbrowser

import httpx
import uvicorn

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    browser = "--no-browser" not in sys.argv
    try:
        running = httpx.get(f"{URL}/api/options", timeout=2).status_code == 200
    except httpx.TransportError:
        running = False
    if running:
        if browser:
            webbrowser.open(URL)
        return
    if browser:
        threading.Timer(1.5, webbrowser.open, [URL]).start()
    print(f"Bayān Studio is running at {URL}\nKeep this window open. Close it to stop.", flush=True)
    uvicorn.run("bayan.server:app", host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()

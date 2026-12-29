import threading
import webbrowser

import uvicorn

HOST = "127.0.0.1"
PORT = 8765


def _open_browser() -> None:
    webbrowser.open(f"http://{HOST}:{PORT}")


def main() -> None:
    timer = threading.Timer(1.2, _open_browser)
    timer.daemon = True
    timer.start()
    uvicorn.run("src.server:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()

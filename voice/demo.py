"""Rehearse the claims desk on synthetic data, on this machine only.

One process, two loopback servers:
  * the real /ask app (create_app and AskService from app/service.py) over the synthetic world in
    eval/app/fixtures/synthetic_world.json, with the rules planner only: no model, no key, no network call;
  * the claims desk page (voice/server.py) in front of it, labelled "Synthetic data".

The page reaches /ask the same way it reaches any other: POST /voice/ask -> this adapter -> HTTP POST /ask, with the
reply checked against the /ask contract. Nothing under data/ is read. The synthetic database is a throwaway SQLite
file that the service opens read-only, and it is deleted on exit.

Run (from the repository folder):
       pip install -r app/requirements.txt
       python voice/demo.py                       page on http://127.0.0.1:8010, /ask on http://127.0.0.1:8011/ask
       python voice/demo.py --port 8010 --ask-port 8011
"""
from __future__ import annotations

import argparse
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

VOICE = Path(__file__).resolve().parent
ROOT = VOICE.parent
for _sub in (VOICE, ROOT / "tools", ROOT / "app"):
    if str(_sub) not in sys.path:
        sys.path.insert(0, str(_sub))

import server as desk  # noqa: E402  (voice/server.py)

DEFAULT_PORT = desk.DEFAULT_PORT
DEFAULT_ASK_PORT = 8011  # not 8000, so a running app/app.py on real data is never mistaken for this one
START_TIMEOUT_S = 15.0


def port_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def build_synthetic_service(workdir: Path):
    """The same AskService the tests and the offline harness use, over the synthetic fixtures only."""
    import ask_harness

    return ask_harness.build_service(ask_harness.load_world(), workdir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the claims desk page in front of a synthetic /ask, on loopback.")
    parser.add_argument("--host", default="127.0.0.1", help="loopback address for both servers (default %(default)s)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="the page (default %(default)s)")
    parser.add_argument("--ask-port", type=int, default=DEFAULT_ASK_PORT, help="the synthetic /ask (default %(default)s)")
    args = parser.parse_args(argv)
    if not desk.is_loopback_host(args.host):
        parser.error("the demo listens on loopback only (127.0.0.1, ::1 or localhost)")
    if args.port == args.ask_port:
        parser.error("--port and --ask-port must differ")
    for port in (args.ask_port, args.port):
        if not port_free(args.host, port):
            parser.error(f"port {port} on {args.host} is already in use; choose another with --port or --ask-port")

    import uvicorn
    from service import create_app

    with tempfile.TemporaryDirectory(prefix="claims-desk-synthetic-") as tmp:
        service = build_synthetic_service(Path(tmp))
        ask_server = uvicorn.Server(uvicorn.Config(create_app(lambda: service), host=args.host, port=args.ask_port,
                                                   access_log=False, log_level="warning"))
        thread = threading.Thread(target=ask_server.run, name="synthetic-ask", daemon=True)
        thread.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not ask_server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                print("The synthetic /ask did not start.", file=sys.stderr)
                return 1
            time.sleep(0.05)

        client = desk.HttpAskClient(f"http://{url_host(args.host)}:{args.ask_port}/ask")
        print(f"Synthetic /ask:   {client.url}  (synthetic fixtures, rules planner, read-only, no network)", flush=True)
        print(f"Claims desk page: http://{url_host(args.host)}:{args.port}/  (Ctrl+C stops both)", flush=True)
        try:
            uvicorn.run(desk.create_voice_app(client, world="synthetic"), host=args.host, port=args.port,
                        access_log=False, log_level="warning")
        finally:
            ask_server.should_exit = True
            thread.join(timeout=5)
            service.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

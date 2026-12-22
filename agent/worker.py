"""Restate worker process serving ResearchWorkflow over HTTP/2 (hypercorn)."""

from __future__ import annotations

import os

from agent.workflow import build_restate_app

app = build_restate_app()


def main() -> None:
    # Hypercorn speaks cleartext HTTP/2 which Restate expects.
    from hypercorn.asyncio import serve
    from hypercorn.config import Config
    import asyncio

    host = os.environ.get("DRA_WORKER_HOST", "0.0.0.0")
    port = int(os.environ.get("DRA_WORKER_PORT", os.environ.get("PORT", "9080")))
    config = Config()
    config.bind = [f"{host}:{port}"]
    # Restate uses h2c (HTTP/2 cleartext).
    config.alpn_protocols = ["h2", "http/1.1"]
    print(f"Restate worker listening on {host}:{port}", flush=True)
    asyncio.run(serve(app, config))


if __name__ == "__main__":
    main()

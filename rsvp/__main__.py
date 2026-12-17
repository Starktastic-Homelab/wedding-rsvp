"""python -m rsvp serve | migrate | purge-health"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys

import uvicorn

from . import config, db
from .admin import create_admin_app
from .web import create_public_app

log = logging.getLogger("rsvp")


class _Server(uvicorn.Server):
    # Two servers share one loop, so signals are handled once in serve() for both.
    @contextlib.contextmanager
    def capture_signals(self):
        yield


async def _serve(settings: config.Settings, public_port: int, admin_port: int) -> None:
    pool = db.open_pool()
    try:
        with pool.connection() as conn:
            for name in db.migrate(conn):
                log.info("applied migration %s", name)
        servers = [
            _Server(uvicorn.Config(app, host="0.0.0.0", port=port, server_header=False, proxy_headers=False,  # noqa: S104
                                   log_config=None, lifespan="off"))
            for app, port in (
                (create_public_app(settings, pool), public_port),
                (create_admin_app(settings, pool), admin_port),
            )
        ]  # fmt: skip
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: [setattr(s, "should_exit", True) for s in servers])
        await asyncio.gather(*(s.serve() for s in servers))
    finally:
        pool.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="rsvp")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--public-port", type=int, default=int(os.environ.get("RSVP_PUBLIC_PORT", "8080")))
    serve.add_argument("--admin-port", type=int, default=int(os.environ.get("RSVP_ADMIN_PORT", "8081")))
    sub.add_parser("migrate")
    sub.add_parser("purge-health", help="blank every dietary note (run after the wedding)")
    args = parser.parse_args(argv)

    if args.command == "serve":
        try:
            settings = config.from_env()
        except config.ConfigError as exc:
            log.error("%s", exc)
            return 2
        asyncio.run(_serve(settings, args.public_port, args.admin_port))
        return 0

    pool = db.open_pool()
    try:
        with pool.connection() as conn:
            if args.command == "migrate":
                for name in db.migrate(conn):
                    log.info("applied migration %s", name)
            else:
                log.info("blanked %d dietary notes", db.purge_health(conn))
    finally:
        pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

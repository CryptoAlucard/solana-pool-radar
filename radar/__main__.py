from __future__ import annotations

import argparse
import logging
import threading
from urllib.parse import urlparse

import uvicorn
from dotenv import load_dotenv

from radar.client import OnchainClient
from radar.collector import run_cycle
from radar.config import ROOT, from_env
from radar.db import Database
from radar.runtime import CURRENT, Runtime
from radar.server import app
from radar.solana_mint import read_mint_authorities, rpc_host
from radar.table import format_table

log = logging.getLogger("radar")


def make_reader(settings):
    if not settings.solana_rpc_url:
        return None

    def read(address: str):
        return read_mint_authorities(settings.solana_rpc_url, address)

    return read


def _loop(runtime: Runtime) -> None:
    reader = make_reader(runtime.settings)
    while not runtime.stop.is_set():
        run_cycle(runtime.db, runtime.client, solana_reader=reader)
        if runtime.stop.wait(3):
            break


def bootstrap() -> Runtime:
    load_dotenv(ROOT / ".env")
    settings = from_env()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(settings.db_path)
    client = OnchainClient(settings)
    runtime = Runtime(settings, db, client)
    if settings.ignored_demo:
        log.info("COINGECKO_DEMO_API_KEY is set and ignored because COINGECKO_API_KEY is set")
    log.info("api mode=%s host=%s", settings.mode, urlparse(settings.base_url).hostname)
    if settings.solana_rpc_url:
        log.info("solana rpc host=%s", rpc_host(settings.solana_rpc_url))
    else:
        log.info("solana rpc disabled")
    return runtime


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Solana Pool Radar")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "serve", "collect"])
    parser.add_argument("--once", action="store_true", help="with collect: run one cycle and exit")
    args = parser.parse_args(argv)

    runtime = bootstrap()
    global_runtime = runtime
    import radar.runtime as runtime_module

    runtime_module.CURRENT = global_runtime

    if args.command == "collect" and args.once:
        run_cycle(runtime.db, runtime.client, solana_reader=make_reader(runtime.settings))
        print(format_table(runtime.db.list_pools(40)))
        return

    if args.command in {"run", "collect"}:
        thread = threading.Thread(target=_loop, args=(runtime,), name="radar-collector", daemon=True)
        thread.start()

    if args.command == "collect":
        runtime.stop.wait()
        return

    host = "127.0.0.1" if runtime.settings.host in {"0.0.0.0", "::"} else runtime.settings.host
    print(
        f"Solana Pool Radar  http://{host}:{runtime.settings.port}  api={runtime.settings.mode}",
        flush=True,
    )
    uvicorn.run(app, host=runtime.settings.host, port=runtime.settings.port, log_level="info")


if __name__ == "__main__":
    main()

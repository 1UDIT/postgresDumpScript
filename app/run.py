from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime

if __package__ in {None, ""}:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.utility.DbConfig import load_config


def _display_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _resolve_dump_dir(config: dict) -> pathlib.Path:
    dump_dir = pathlib.Path(config["DUMP_DIR"]).expanduser()
    if not dump_dir.is_absolute():
        dump_dir = config["CONFIG_PATH"].parent / dump_dir
    return dump_dir.resolve()


def _read_pg_dump_output(stream, messages: list[str]) -> None:
    for line in iter(stream.readline, ""):
        message = line.rstrip()
        if message:
            messages.append(message)
            print(f"\n[pg_dump] {message}", flush=True)
    stream.close()


def create_dump(config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    config = load_config(config_path)
    pg_dump_setting = str(config["PG_DUMP_PATH"])
    pg_dump = shutil.which(pg_dump_setting)
    if pg_dump is None:
        candidate = pathlib.Path(pg_dump_setting).expanduser()
        if candidate.is_file():
            pg_dump = str(candidate.resolve())
        else:
            raise FileNotFoundError(
                f"pg_dump was not found: {pg_dump_setting}. "
                "Set PG_DUMP_PATH in config.properties."
            )

    dump_dir = _resolve_dump_dir(config)
    dump_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dump_file = dump_dir / f"{config['DB_NAME']}_{timestamp}.dump"

    command = [
        pg_dump,
        "--host", str(config["HOST"]),
        "--port", str(config["PORT"]),
        "--username", str(config["USER"]),
        "--dbname", str(config["DB_NAME"]),
        "--format", "custom",
        "--verbose",
        "--file", str(dump_file),
    ]
    environment = os.environ.copy()
    environment["PGPASSWORD"] = str(config["PASSWORD"])

    print(f"Starting dump of database '{config['DB_NAME']}'")
    print(f"Output: {dump_file}")
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    messages: list[str] = []
    assert process.stderr is not None
    reader = threading.Thread(
        target=_read_pg_dump_output,
        args=(process.stderr, messages),
        daemon=True,
    )
    reader.start()

    while process.poll() is None:
        elapsed = int(time.monotonic() - started)
        size = dump_file.stat().st_size if dump_file.exists() else 0
        print(
            f"\rDump in progress | elapsed {elapsed}s | written {_display_size(size)}",
            end="",
            flush=True,
        )
        time.sleep(1)

    reader.join()
    elapsed = int(time.monotonic() - started)
    print()
    if process.returncode != 0:
        detail = messages[-1] if messages else "No error details were returned."
        raise RuntimeError(f"pg_dump failed with exit code {process.returncode}: {detail}")

    size = dump_file.stat().st_size
    print(f"Dump completed in {elapsed}s ({_display_size(size)})")
    print(f"Saved to: {dump_file}")
    return dump_file


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a PostgreSQL database dump")
    parser.add_argument("--config", help="Path to the .properties config file")
    args = parser.parse_args()
    try:
        create_dump(args.config)
        return 0
    except (FileNotFoundError, ValueError, OSError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

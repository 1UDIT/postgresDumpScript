from __future__ import annotations

import pathlib
import sys
from typing import Any


def _base_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parents[2]


BASE_DIR = _base_dir()
DEFAULT_CONFIG_PATH = BASE_DIR / "config.properties"


def _clean(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    text = str(value).strip().strip('"').strip("'")
    return default if text == "" else text


def _as_bool(value: Any, default: bool) -> bool:
    text = str(_clean(value, str(default))).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {value}")


def load_config(path: str | pathlib.Path | None = None) -> dict[str, Any]:
    config_path = pathlib.Path(path or DEFAULT_CONFIG_PATH).expanduser().resolve()
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw: dict[str, str] = {}
    with config_path.open("r", encoding="utf-8-sig") as handle:
        for original_line in handle:
            line = original_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
            elif ":" in line:
                key, value = line.split(":", 1)
            else:
                continue
            raw[key.strip().upper()] = value.strip()

    # DB_NAMES was used by the original properties file.  Keep accepting it so
    # an existing installation does not silently connect to the fallback DB.
    db_name = _clean(
        raw.get("DB_NAME") or raw.get("DB_NAMES") or raw.get("DATABASE")
    )
    if db_name is None:
        raise ValueError(
            "Database name is missing. Set DB_NAME in the config properties file."
        )
    cfg: dict[str, Any] = {
        "CONFIG_PATH": config_path,
        "KEY": _clean(raw.get("KEY"), "default"),
        "HOST": _clean(raw.get("HOST"), "127.0.0.1"),
        "PORT": int(_clean(raw.get("PORT"), 5432)),
        "USER": _clean(raw.get("USER"), "postgres"),
        "PASSWORD": _clean(raw.get("PASSWORD"), ""),
        "DB_NAME": db_name,
        "DUMP_DIR": _clean(raw.get("DUMP_DIR"), "dumps"),
        "PG_DUMP_PATH": _clean(raw.get("PG_DUMP_PATH"), "pg_dump"),
        "TARGET_TABLE": _clean(raw.get("TARGET_TABLE"), "masstech_object_instance_details"),
        "STAGE_TABLE": _clean(
            raw.get("STAGE_TABLE"),
            "masstech_object_instance_details_complexsize_stage",
        ),
        "BACKUP_TABLE_PREFIX": _clean(
            raw.get("BACKUP_TABLE_PREFIX"),
            "masstech_object_instance_details_size_backup",
        ),
        "CSV_PATH": _clean(raw.get("CSV_PATH")),
        "LOCAL_INFILE": _as_bool(raw.get("LOCAL_INFILE"), True),
        "RECREATE_STAGE": _as_bool(raw.get("RECREATE_STAGE"), True),
        "CREATE_BACKUP": _as_bool(raw.get("CREATE_BACKUP"), True),
        "CHARSET": _clean(raw.get("CHARSET"), "utf8mb4"),
        "CSV_LINE_ENDING": str(_clean(raw.get("CSV_LINE_ENDING"), "LF")).upper(),
        "UPDATE_BATCH_SIZE": int(_clean(raw.get("UPDATE_BATCH_SIZE"), 5000)),
    }
    return cfg

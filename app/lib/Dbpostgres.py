from __future__ import annotations

import pathlib

import psycopg2
from psycopg2.extensions import connection as PostgreSQLConnection

from app.utility.DbConfig import load_config


def create_connection(
    config_path: str | pathlib.Path | None = None,
) -> PostgreSQLConnection:
    """Create a PostgreSQL connection using values from config.properties."""
    config = load_config(config_path)
    return psycopg2.connect(
        host=config["HOST"],
        port=config["PORT"],
        database=config["DB_NAME"],
        user=config["USER"],
        password=config["PASSWORD"],
    )


# Retain the existing module-level API used by app/run-OldWorking.py.
connection = create_connection()

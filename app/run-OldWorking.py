# python .\main.py --skip-import --execute  --batch-size 25000
# python .\main.py --csv "C:\Users\udits\OneDrive\Desktop\Python script\readCSV\CSV\data-ComplexSize_Size-Barcode.csv" --batch-size 25000

from __future__ import annotations

import argparse
import pathlib
import re
import sys
from datetime import datetime
import csv
from pathlib import Path
from mysql.connector import Error as MySQLError
import logging
from app.lib.Dbpostgres import connection
from app.utility.DbConfig import DEFAULT_CONFIG_PATH, load_config
from app.utility.logger import LOGGER, LOG_HANDLERS

LOGGER.setLevel(logging.INFO)

if not LOGGER.handlers:
    for h in LOG_HANDLERS:
        LOGGER.addHandler(h)

EXPECTED_CSV_COLUMNS = [
    "program_id",
    "display_name",
    "program_instance_num",
    "file_instance_num",
    "file_name",
    "tape_barcode",
    "media_type",
    "group_id",
    "additional_info",
    "media_library_identifier",
    "file_size_bytes",
    "file_size_mb",
    "complex_total_size_bytes",
    "create_dttm",
    "storage_unit_num",
    "block_size_bytes",
    "start_address",
    "end_address",
    "element_row_count",
    "checksum_type",
    "checksum",
]

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

DUPLICATE_PROGRAM_TEMP_TABLE = "`duplicate_program_ids_tmp`"


def quote_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"Unsafe SQL identifier: {value!r}")
    return f"`{value}`"


def qualified(schema: str, table: str) -> str:
    return f"{quote_identifier(schema)}.{quote_identifier(table)}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Load PostgreSQL CSV data and update MySQL instanceSizeBytes efficiently."
    )
    parser.add_argument(
        "-c",
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Config.properties path",
    )
    parser.add_argument("--csv", help="CSV path; overrides CSV_PATH from config")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply the target update. Without this flag only import/validation/preview runs.",
    )
    parser.add_argument(
        "--keep-stage",
        action="store_true",
        help="Do not recreate the staging table before import.",
    )
    parser.add_argument(
        "--skip-import",
        action="store_true",
        help="Use the existing staging table without importing the CSV.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Do not create a backup table before update.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Stage rows per committed update batch; overrides UPDATE_BATCH_SIZE.",
    )
    return parser.parse_args()


def create_stage_table(cursor, stage: str, recreate: bool) -> None:
    if recreate:
        LOGGER.info(f"DROP TABLE IF EXISTS {stage}")
        cursor.execute(f"DROP TABLE IF EXISTS {stage}")

    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {stage} (
            stage_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            program_id VARCHAR(300) NULL,
            display_name VARCHAR(512) NULL,
            program_instance_num BIGINT NULL,
            file_instance_num BIGINT NULL,
            file_name TEXT NULL,
            tape_barcode VARCHAR(128) NULL,
            media_type VARCHAR(100) NULL,
            group_id VARCHAR(255) NULL,
            additional_info VARCHAR(255) NULL,
            media_library_identifier VARCHAR(255) NULL,
            file_size_bytes BIGINT NULL,
            file_size_mb DECIMAL(24,2) NULL,
            complex_total_size_bytes BIGINT NULL,
            create_dttm DATETIME NULL,
            storage_unit_num BIGINT NULL,
            block_size_bytes BIGINT NULL,
            start_address BIGINT NULL,
            end_address BIGINT NULL,
            element_row_count BIGINT NULL,
            checksum_type VARCHAR(64) NULL,
            checksum VARCHAR(128) NULL,
            PRIMARY KEY (stage_id),
            KEY idx_stage_match (file_instance_num, program_instance_num, tape_barcode),
            KEY idx_stage_program_id (program_id),
            KEY idx_stage_barcode (tape_barcode)
        ) ENGINE=InnoDB
        """
    )
    LOGGER.info("Done Execute")


def validate_csv_header(csv_path: str | Path) -> None:
    path = Path(csv_path)

    if not path.is_file():
        raise FileNotFoundError(f"CSV file not found: {path}")

    # utf-8-sig automatically removes a UTF-8 BOM when present.
    with path.open(
        mode="r",
        encoding="utf-8-sig",
        newline="",
    ) as csv_file:
        reader = csv.reader(
            csv_file,
            delimiter=",",
            quotechar='"',
            skipinitialspace=True,
        )

        try:
            raw_header = next(reader)
        except StopIteration as exc:
            raise ValueError("CSV file is empty.") from exc

    actual_columns = [
        column.strip().strip('"').strip("'")
        for column in raw_header
    ]

    expected_columns = [
        column.strip()
        for column in EXPECTED_CSV_COLUMNS
    ]

    if actual_columns != expected_columns:
        missing_columns = [
            column
            for column in expected_columns
            if column not in actual_columns
        ]

        unexpected_columns = [
            column
            for column in actual_columns
            if column not in expected_columns
        ]

        problems: list[str] = ["CSV header mismatch."]

        problems.append(
            "Expected: " + ",".join(expected_columns)
        )
        problems.append(
            "Actual:   " + ",".join(actual_columns)
        )

        if missing_columns:
            problems.append(
                "Missing columns: " + ", ".join(missing_columns)
            )

        if unexpected_columns:
            problems.append(
                "Unexpected columns: "
                + ", ".join(unexpected_columns)
            )

        if len(actual_columns) != len(expected_columns):
            problems.append(
                f"Expected column count: {len(expected_columns)}"
            )
            problems.append(
                f"Actual column count: {len(actual_columns)}"
            )

        raise ValueError("\n".join(problems))

def load_csv(cursor, stage: str, csv_path: pathlib.Path, line_ending: str) -> None:
    path_sql = str(csv_path.resolve()).replace("\\", "/").replace("'", "''")
    terminator = "\\r\\n" if line_ending == "CRLF" else "\\n"

    variables = ",\n            ".join(f"@{column}" for column in EXPECTED_CSV_COLUMNS)
    nullable_columns = [
        "program_id",
        "display_name",
        "program_instance_num",
        "file_instance_num",
        "file_name",
        "tape_barcode",
        "media_type",
        "group_id",
        "additional_info",
        "media_library_identifier",
        "file_size_bytes",
        "file_size_mb",
        "complex_total_size_bytes",
        "create_dttm",
        "storage_unit_num",
        "block_size_bytes",
        "start_address",
        "end_address",
        "element_row_count",
        "checksum_type",
        "checksum",
    ]
    assignments = ",\n            ".join(
        f"{quote_identifier(column)} = NULLIF(TRIM(TRAILING '\\r' FROM @{column}), '')"
        for column in nullable_columns
    )

    cursor.execute(
        f"""
        LOAD DATA LOCAL INFILE '{path_sql}'
        INTO TABLE {stage}
        CHARACTER SET utf8mb4
        FIELDS TERMINATED BY ','
        OPTIONALLY ENCLOSED BY '"'
        LINES TERMINATED BY '{terminator}'
        IGNORE 1 LINES
        (
            {variables}
        )
        SET
            {assignments}
        """
    )


def ensure_target_index(cursor, schema: str, target_table: str) -> None:
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.statistics
        WHERE table_schema = %s
          AND table_name = %s
          AND index_name = 'idx_moid_complex_size_match'
        """,
        (schema, target_table),
    )
    exists = int(cursor.fetchone()[0]) > 0
    if not exists:
        target = qualified(schema, target_table)
        LOGGER.info("Creating target matching index...")
        cursor.execute(
            f"""
            ALTER TABLE {target}
            ADD INDEX idx_moid_complex_size_match
                (programID, fileInstanceNum, programInstanceNum, tapeBarcode)
            """
        )


def stage_summary(cursor, stage: str) -> dict[str, int]:
    cursor.execute(
        f"""
        SELECT
            COUNT(*),
            COUNT(DISTINCT tape_barcode),
            COUNT(DISTINCT file_instance_num),
            COALESCE(SUM(complex_total_size_bytes IS NULL), 0)
        FROM {stage}
        """
    )
    row = cursor.fetchone()
    return {
        "rows": int(row[0]),
        "barcodes": int(row[1]),
        "files": int(row[2]),
        "missing_sizes": int(row[3]),
    }


def conflicting_stage_keys(cursor, stage: str) -> int:
    cursor.execute(
        f"""
        SELECT COUNT(*)
        FROM (
            SELECT file_instance_num, program_instance_num, tape_barcode
            FROM {stage}
            WHERE complex_total_size_bytes IS NOT NULL
            GROUP BY file_instance_num, program_instance_num, tape_barcode
            HAVING COUNT(DISTINCT complex_total_size_bytes) > 1
        ) conflicts
        """
    )
    return int(cursor.fetchone()[0])



def prepare_duplicate_program_ids(cursor, stage: str) -> int:
    """
    Build a session-local list of duplicate program IDs.

    Any program_id occurring more than once in the staging table is excluded
    from backup, update, and verification queries.
    """
    cursor.execute(
        f"DROP TEMPORARY TABLE IF EXISTS {DUPLICATE_PROGRAM_TEMP_TABLE}"
    )
    cursor.execute(
        f"""
        CREATE TEMPORARY TABLE {DUPLICATE_PROGRAM_TEMP_TABLE} (
            program_id VARCHAR(300) NOT NULL,
            occurrence_count BIGINT NOT NULL,
            program_instance_count BIGINT NOT NULL,
            file_instance_count BIGINT NOT NULL,
            different_complex_sizes BIGINT NOT NULL,
            minimum_complex_size BIGINT NULL,
            maximum_complex_size BIGINT NULL,
            PRIMARY KEY (program_id)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        f"""
        INSERT INTO {DUPLICATE_PROGRAM_TEMP_TABLE} (
            program_id,
            occurrence_count,
            program_instance_count,
            file_instance_count,
            different_complex_sizes,
            minimum_complex_size,
            maximum_complex_size
        )
        SELECT
            program_id,
            COUNT(*) AS occurrence_count,
            COUNT(DISTINCT program_instance_num) AS program_instance_count,
            COUNT(DISTINCT file_instance_num) AS file_instance_count,
            COUNT(DISTINCT complex_total_size_bytes) AS different_complex_sizes,
            MIN(complex_total_size_bytes) AS minimum_complex_size,
            MAX(complex_total_size_bytes) AS maximum_complex_size
        FROM {stage}
        WHERE program_id IS NOT NULL
          AND TRIM(program_id) <> ''
        GROUP BY program_id
        HAVING COUNT(*) > 1
        """
    )
    cursor.execute(
        f"SELECT COUNT(*) FROM {DUPLICATE_PROGRAM_TEMP_TABLE}"
    )
    return int(cursor.fetchone()[0])


def write_duplicate_program_log(
    cursor,
    log_directory: pathlib.Path,
) -> pathlib.Path:
    """
    Stream duplicate program IDs to a CSV log without loading all rows in memory.
    """
    log_directory.mkdir(parents=True, exist_ok=True)
    output_path = (
        log_directory
        / f"duplicate_program_ids_{datetime.now():%Y%m%d_%H%M%S}.csv"
    )

    cursor.execute(
        f"""
        SELECT
            program_id,
            occurrence_count,
            program_instance_count,
            file_instance_count,
            different_complex_sizes,
            minimum_complex_size,
            maximum_complex_size
        FROM {DUPLICATE_PROGRAM_TEMP_TABLE}
        ORDER BY occurrence_count DESC, program_id
        """
    )

    with output_path.open(
        mode="w",
        encoding="utf-8-sig",
        newline="",
    ) as log_file:
        writer = csv.writer(log_file)
        writer.writerow(
            [
                "program_id",
                "occurrence_count",
                "program_instance_count",
                "file_instance_count",
                "different_complex_sizes",
                "minimum_complex_size",
                "maximum_complex_size",
                "reason",
            ]
        )

        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            writer.writerows(
                [
                    *row,
                    "SKIPPED: program_id occurs more than once",
                ]
                for row in rows
            )

    return output_path


def match_subquery(stage: str) -> str:
    return f"""
        SELECT
            source.program_id,
            source.file_instance_num,
            source.program_instance_num,
            source.tape_barcode,
            MAX(source.complex_total_size_bytes) AS complex_total_size_bytes
        FROM {stage} source
        LEFT JOIN {DUPLICATE_PROGRAM_TEMP_TABLE} duplicate_program
          ON duplicate_program.program_id = source.program_id
        WHERE source.complex_total_size_bytes IS NOT NULL
          AND source.program_id IS NOT NULL
          AND TRIM(source.program_id) <> ''
          AND source.file_instance_num IS NOT NULL
          AND source.program_instance_num IS NOT NULL
          AND source.tape_barcode IS NOT NULL
          AND duplicate_program.program_id IS NULL
        GROUP BY
            source.program_id,
            source.file_instance_num,
            source.program_instance_num,
            source.tape_barcode
        HAVING COUNT(DISTINCT source.complex_total_size_bytes) = 1
    """


def count_updates(cursor, target: str, stage: str) -> int:
    cursor.execute(
        f"""
        SELECT COUNT(*)
        FROM {target} target
        JOIN ({match_subquery(stage)}) stage
          ON stage.file_instance_num = target.fileInstanceNum
         AND stage.program_instance_num = target.programInstanceNum
         AND stage.program_id = target.programID 
        WHERE NOT (target.instanceSizeBytes <=> stage.complex_total_size_bytes)
        """
    )
    return int(cursor.fetchone()[0])


def create_backup(cursor, schema: str, prefix: str, target: str, stage: str) -> str:
    suffix = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"{prefix}_{suffix}"
    backup = qualified(schema, backup_name)
    cursor.execute(
        f"""
        CREATE TABLE {backup} AS
        SELECT target.*
        FROM {target} target
        JOIN ({match_subquery(stage)}) stage
          ON stage.file_instance_num = target.fileInstanceNum
         AND stage.program_instance_num = target.programInstanceNum
         AND stage.program_id = target.programID
         AND stage.tape_barcode = target.tapeBarcode
        WHERE NOT (target.instanceSizeBytes <=> stage.complex_total_size_bytes)
        """
    )
    cursor.execute(f"ALTER TABLE {backup} ADD PRIMARY KEY (id)")
    return backup_name


def get_stage_id_range(cursor, stage: str) -> tuple[int, int]:
    cursor.execute(
        f"""
        SELECT
            COALESCE(MIN(stage_id), 0),
            COALESCE(MAX(stage_id), 0)
        FROM {stage}
        """
    )
    row = cursor.fetchone()
    return int(row[0]), int(row[1])


def update_target_batch(
    cursor,
    target: str,
    stage: str,
    start_stage_id: int,
    end_stage_id: int,
) -> int:
    cursor.execute(
        f"""
        UPDATE {target} target
        JOIN (
            SELECT
                source.program_id,
                source.file_instance_num,
                source.program_instance_num,
                source.tape_barcode,
                MAX(source.complex_total_size_bytes)
                    AS complex_total_size_bytes
            FROM {stage} source
            LEFT JOIN {DUPLICATE_PROGRAM_TEMP_TABLE} duplicate_program
              ON duplicate_program.program_id = source.program_id
            WHERE source.stage_id BETWEEN %s AND %s
              AND source.complex_total_size_bytes IS NOT NULL
              AND source.program_id IS NOT NULL
              AND TRIM(source.program_id) <> ''
              AND source.file_instance_num IS NOT NULL
              AND source.program_instance_num IS NOT NULL
              AND source.tape_barcode IS NOT NULL
              AND duplicate_program.program_id IS NULL
            GROUP BY
                source.program_id,
                source.file_instance_num,
                source.program_instance_num,
                source.tape_barcode
            HAVING COUNT(DISTINCT source.complex_total_size_bytes) = 1
        ) stage
          ON stage.program_id = target.programID
         AND stage.file_instance_num = target.fileInstanceNum
         AND stage.program_instance_num = target.programInstanceNum 
        SET target.instanceSizeBytes = stage.complex_total_size_bytes
        WHERE NOT (
            target.instanceSizeBytes
            <=>
            stage.complex_total_size_bytes
        )
        """,
        (start_stage_id, end_stage_id),
    )
    LOGGER.info(f"Query:-{cursor.statement} , start_stage_id={start_stage_id}, end_stage_id={end_stage_id}")
    return int(cursor.rowcount)


def update_target_in_batches(
    conn,
    cursor,
    target: str,
    stage: str,
    batch_size: int,
) -> int:
    if batch_size <= 0:
        raise ValueError("UPDATE_BATCH_SIZE must be greater than zero.")

    minimum_id, maximum_id = get_stage_id_range(cursor, stage)
    if maximum_id == 0:
        return 0

    total_updated = 0
    batch_number = 0
    current_start = minimum_id

    LOGGER.info(
        f"Starting batched update: stage_id={minimum_id}..{maximum_id} batch_size={batch_size}"
    )

    while current_start <= maximum_id:
        current_end = min(current_start + batch_size - 1, maximum_id)
        batch_number += 1

        try:
            updated = update_target_batch(
                cursor,
                target,
                stage,
                current_start,
                current_end,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            LOGGER.exception(
                f"Batch {batch_number}  failed and rolled back:{current_start} stage_id={current_end}"
            )
            raise

        total_updated += updated
        LOGGER.info(
            f"Batch {batch_number}  committed:{current_start} stage_id={current_end} updated={updated} total_updated={total_updated}"
        )
        current_start = current_end + 1

    return total_updated


def main() -> int:
    args = parse_args()
    try:
        cfg = load_config(args.config)
        schema = cfg["DB_NAME"]
        stage = qualified(schema, cfg["STAGE_TABLE"])
        target = qualified(schema, cfg["TARGET_TABLE"])
        LOGGER.info("Target: %s", target)

        csv_value = args.csv or cfg.get("CSV_PATH")
        csv_path = pathlib.Path(csv_value).expanduser().resolve() if csv_value else None
        if not args.skip_import:
            if csv_path is None or not csv_path.is_file():
                raise FileNotFoundError(f"CSV file not found: {csv_path}")
            validate_csv_header(csv_path)

        LOGGER.info("Database: %s:%s/%s", cfg["HOST"], cfg["PORT"], schema)
        print("Database: %s:%s/%s", cfg["HOST"], cfg["PORT"], schema)
        LOGGER.info("Target: %s", target)
        LOGGER.info("Stage: %s", stage)

        with connection(cfg) as conn:
            cursor = conn.cursor()
            try:
                create_stage_table(
                    cursor,
                    stage,
                    recreate=bool(cfg["RECREATE_STAGE"]) and not args.keep_stage and not args.skip_import,
                )
                conn.commit()

                if not args.skip_import:
                    LOGGER.info("Loading CSV using LOAD DATA LOCAL INFILE: %s", csv_path)
                    load_csv(cursor, stage, csv_path, cfg["CSV_LINE_ENDING"])
                    conn.commit()
                    LOGGER.info(f"CSV import completed; affected rows reported by MySQL: {cursor.rowcount}")

                summary = stage_summary(cursor, stage)
                LOGGER.info(
                    f"Stage summary rows={summary["rows"]} barcodes={summary["barcodes"]} files={summary["files"]} missing_sizes={summary["missing_sizes"]}"
                )
                if summary["rows"] == 0:
                    raise RuntimeError("Staging table is empty; update cancelled.")

                conflicts = conflicting_stage_keys(cursor, stage)
                LOGGER.info(f"Conflicting stage keys:  {conflicts}")
                if conflicts:
                    raise RuntimeError("Conflicting complex sizes found; update cancelled.")

                duplicate_programs = prepare_duplicate_program_ids(cursor, stage)
                LOGGER.info(
                    f"Duplicate program IDs excluded from update:{duplicate_programs}"
                )
                if duplicate_programs:
                    duplicate_log = write_duplicate_program_log(
                        cursor,
                        pathlib.Path("logs"),
                    )
                    LOGGER.warning(
                        "Duplicate program IDs were not updated. Log file: %s",
                        duplicate_log.resolve(),
                    )

                ensure_target_index(cursor, schema, cfg["TARGET_TABLE"])
                conn.commit()

                rows_to_update = count_updates(cursor, target, stage)
                LOGGER.info(f"Rows requiring update:, {rows_to_update}")

                if not args.execute:
                    LOGGER.info("Preview completed. Re-run with --execute to apply changes.")
                    return 0
                if rows_to_update == 0:
                    LOGGER.info("No target rows require an update.")
                    return 0

                create_backup_enabled = bool(cfg["CREATE_BACKUP"]) and not args.no_backup
                if create_backup_enabled:
                    backup_name = create_backup(
                        cursor,
                        schema,
                        cfg["BACKUP_TABLE_PREFIX"],
                        target,
                        stage,
                    )
                    LOGGER.info("Backup created: %s.%s", schema, backup_name)

                batch_size = (
                    args.batch_size
                    if args.batch_size is not None
                    else int(cfg.get("UPDATE_BATCH_SIZE", 50000))
                )

                updated = update_target_in_batches(
                    conn,
                    cursor,
                    target,
                    stage,
                    batch_size,
                )

                remaining = count_updates(cursor, target, stage)
                LOGGER.info(f"Updated rows: {updated}")
                LOGGER.info(f"Remaining eligible mismatches:, {remaining}")

                if remaining != 0:
                    raise RuntimeError(
                        f"Batch update finished, but {remaining:,} eligible "
                        "mismatches remain. Previously committed batches "
                        "were not rolled back."
                    )

                LOGGER.info("All update batches committed successfully.")
                return 0
            finally:
                cursor.close()

    except (OSError, ValueError, RuntimeError, MySQLError) as exc:
        LOGGER.exception("Operation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

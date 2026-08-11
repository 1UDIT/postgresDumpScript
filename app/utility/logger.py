import atexit
import datetime
import logging
from logging.handlers import RotatingFileHandler
import pathlib
import sys
import zipfile


MAX_LOG_SIZE = 50 * 1024 * 1024  # 50 MB
MAX_LOG_FILES = 10


def _resolve_base_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).parent
    return pathlib.Path(__file__).resolve().parents[2]


def _make_log_dir(base: pathlib.Path) -> pathlib.Path:
    try:
        log_dir = base / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir
    except Exception:
        fallback = pathlib.Path.home() / "migration_utility_logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _log_path(log_dir: pathlib.Path) -> pathlib.Path:
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return log_dir / f"log_{timestamp}.log"


def _archive_previous_logs(log_dir: pathlib.Path) -> pathlib.Path | None:
    previous_logs = sorted(log_dir.glob("*.log"))
    if not previous_logs:
        return None

    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    zip_path = log_dir / f"logs_{timestamp}.zip"
    counter = 1
    while zip_path.exists():
        zip_path = log_dir / f"logs_{timestamp}_{counter}.zip"
        counter += 1

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for log_path in previous_logs:
            archive.write(log_path, log_path.name)

    for log_path in previous_logs:
        log_path.unlink()

    archives = sorted(
        log_dir.glob("*.zip"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for old_archive in archives[MAX_LOG_FILES:]:
        try:
            old_archive.unlink()
        except OSError:
            pass

    return zip_path


class RenameRotatingFileHandler(RotatingFileHandler):
    """Rename full logs during a run; archive them only on the next start."""

    def doRollover(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None

        base = pathlib.Path(self.baseFilename)
        if base.exists():
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
            rotated = base.with_name(f"{base.stem}_{timestamp}{base.suffix}")
            base.rename(rotated)

        self.stream = self._open()


def get_logger() -> logging.Logger:
    base_dir = _resolve_base_dir()
    log_dir = _make_log_dir(base_dir)
    archived_logs = _archive_previous_logs(log_dir)
    log_file = _log_path(log_dir)

    logger = logging.getLogger("migration_util")
    if logger.handlers:
        return logger

    logger.setLevel(logging.NOTSET)
    logger.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s"
    )

    file_handler = RenameRotatingFileHandler(
        log_file,
        maxBytes=MAX_LOG_SIZE,
        backupCount=MAX_LOG_FILES,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.NOTSET)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    if archived_logs is not None:
        logger.info("Previous logs archived to: %s", archived_logs)
    logger.info("Logger initialized: %s", log_file)

    @atexit.register
    def _flush_handlers() -> None:
        for handler in logger.handlers:
            try:
                handler.flush()
            except Exception:
                pass

    return logger


LOGGER = get_logger()
LOG_HANDLERS = LOGGER.handlers

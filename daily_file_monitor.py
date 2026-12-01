#!/usr/bin/env python3
"""Daily file monitor: report files whose modification time falls on a local calendar day."""

from __future__ import annotations

import argparse
import configparser
import csv
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import tempfile
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

APP_NAME = "daily-file-monitor"
CSV_FIELDS = [
    "directory",
    "modified_files_today",
    "total_files_scanned",
]


def load_config(path: Path) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    if not cfg.read(path):
        raise FileNotFoundError(f"Configuration file not found or unreadable: {path}")
    return cfg


def setup_logging(log_path: Path, level: str, max_bytes: int, backups: int) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(APP_NAME)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.handlers.clear()
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z"
    )
    file_handler = RotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def day_bounds(target_day: date, timezone: ZoneInfo) -> tuple[float, float]:
    start = datetime.combine(target_day, time.min, tzinfo=timezone)
    end = datetime.combine(target_day + timedelta(days=1), time.min, tzinfo=timezone)
    return start.timestamp(), end.timestamp()


def iter_files(root: Path, recursive: bool, pattern: str):
    iterator = root.rglob(pattern) if recursive else root.glob(pattern)
    for path in iterator:
        yield path


def generate_report(
    target_dir: Path,
    report_dir: Path,
    log_path: Path,
    report_day: date,
    timezone_name: str,
    recursive: bool,
    pattern: str,
    include_hidden: bool,
    logger: logging.Logger,
) -> Path:
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Unknown timezone '{timezone_name}'. Install/update system tzdata "
            "or choose a valid IANA timezone."
        ) from exc

    if not target_dir.exists():
        raise FileNotFoundError(f"Target directory does not exist: {target_dir}")
    if not target_dir.is_dir():
        raise NotADirectoryError(f"Target path is not a directory: {target_dir}")

    start_ts, end_ts = day_bounds(report_day, tz)
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"daily_file_report_{report_day:%Y%m%d}.csv"

    counts = {"matched": 0, "errors": 0, "scanned": 0}
    directories = [target_dir]
    if recursive:
        directories.extend(
            path for path in target_dir.rglob("*")
            if not path.is_symlink()
            and path.is_dir()
            and (
                include_hidden
                or not any(part.startswith(".") for part in path.relative_to(target_dir).parts)
            )
        )
    directory_counts = {
        directory: {"matched": 0, "scanned": 0}
        for directory in directories
    }
    # Write to a temporary file in the destination directory, then atomically replace.
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{report_path.name}.", suffix=".tmp", dir=report_dir
    )
    os.close(fd)
    temp_path = Path(temp_name)

    try:
        with temp_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_FIELDS)

            for path in iter_files(target_dir, recursive, pattern):
                try:
                    # Do not follow symlinks: avoids scanning outside the configured tree.
                    if path.is_symlink() or not path.is_file():
                        continue
                    if not include_hidden and any(part.startswith(".") for part in path.relative_to(target_dir).parts):
                        continue

                    stat = path.lstat()
                    counts["scanned"] += 1
                    directory_counts.setdefault(path.parent, {"matched": 0, "scanned": 0})
                    directory_counts[path.parent]["scanned"] += 1

                    if start_ts <= stat.st_mtime < end_ts:
                        counts["matched"] += 1
                        directory_counts[path.parent]["matched"] += 1
                except (OSError, ValueError) as exc:
                    counts["errors"] += 1
                    logger.exception("Unable to inspect %s", path)

            for directory in sorted(directory_counts, key=lambda path: str(path)):
                writer.writerow([
                    directory.name,
                    directory_counts[directory]["matched"],
                    directory_counts[directory]["scanned"],
                ])

            generated = datetime.now(tz).isoformat(timespec="seconds")
            writer.writerow([])
            writer.writerow([
                f"Report summary: generated at {generated}; "
                f"modified files today={counts['matched']}; "
                f"files scanned={counts['scanned']}; errors={counts['errors']}"
            ])

        os.replace(temp_path, report_path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    logger.info(
        "Report complete: date=%s scanned=%d matched=%d errors=%d output=%s",
        report_day.isoformat(), counts["scanned"], counts["matched"],
        counts["errors"], report_path
    )
    return report_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate a CSV report of files modified on a given local calendar date."
    )
    parser.add_argument("--config", default="/etc/daily-file-monitor/config.ini")
    parser.add_argument("--date", help="Report date YYYY-MM-DD; defaults to today in configured timezone.")
    args = parser.parse_args()

    try:
        cfg = load_config(Path(args.config))
        target_dir = Path(cfg.get("paths", "target_dir")).expanduser()
        report_dir = Path(cfg.get("paths", "report_dir")).expanduser()
        log_path = Path(cfg.get("paths", "log_file")).expanduser()
        timezone_name = cfg.get("monitor", "timezone", fallback="UTC")
        recursive = cfg.getboolean("monitor", "recursive", fallback=True)
        pattern = cfg.get("monitor", "file_pattern", fallback="*.txt")
        include_hidden = cfg.getboolean("monitor", "include_hidden", fallback=False)
        log_level = cfg.get("logging", "level", fallback="INFO")
        max_bytes = cfg.getint("logging", "max_bytes", fallback=5_000_000)
        backups = cfg.getint("logging", "backup_count", fallback=5)

        logger = setup_logging(log_path, log_level, max_bytes, backups)
        tz = ZoneInfo(timezone_name)
        report_day = date.fromisoformat(args.date) if args.date else datetime.now(tz).date()

        report = generate_report(
            target_dir, report_dir, log_path, report_day, timezone_name,
            recursive, pattern, include_hidden, logger
        )
        print(f"CSV report: {report}")
        return 0
    except Exception as exc:
        logging.basicConfig(level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s")
        logging.exception("Daily file monitor failed: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

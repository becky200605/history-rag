"""Install a verified, team-authorized SQLite release snapshot without overwriting a local DB."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3


def verify(db):
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if db.execute("PRAGMA user_version").fetchone() != (1,):
        raise ValueError("Unsupported fiscal database schema")
    row = db.execute(
        "SELECT release.id FROM current_release JOIN release ON current_release.id = release.id WHERE singleton = 1"
    ).fetchone()
    if row is None:
        raise ValueError("No published release in snapshot")


def install(source, dest):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as incoming:
        verify(incoming)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(dest)) as target:
                incoming.backup(target)
                verify(target)
        except BaseException:
            dest.unlink()
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    install(args.source.resolve(strict=True), args.destination.resolve())
    print("Reviewed fiscal release installed.")

"""Durable events, with a compact portable representation of the same stream."""
import base64
import hashlib
import io
from itertools import chain
import sqlite3
import zlib

from fleet import Fleet
from validation import Error, decode, encode, fields, require, reset


FORMAT = "exposure-3"
MAX_UNPACKED = 512 * 1024 * 1024


class History:
    def __init__(self, config):
        if config is not None:
            reset(config)
        self.fleet = Fleet(config)
        self.compressor = zlib.compressobj(1)
        self.packed = bytearray()
        self.pack(encode(config))

    def pack(self, row):
        self.packed.extend(self.compressor.compress(row + b"\n"))

    def record(self, event, row):
        if isinstance(event, dict):
            # A legacy journal ends at the earliest historical read we can serve.
            fields(event, "history_floor")
            require(event["history_floor"] == self.fleet.day)
            self.fleet.history_floor = self.fleet.day
            self.pack(row)
            return
        caller, key, path, digest, status, reply, day, token = event
        if status in (200, 201):
            self.fleet.apply(day, reply, token)
        response = status, encode(reply)
        self.fleet.completed[caller, key] = path, digest, response
        self.pack(row)
        return response

    def export(self):
        # Finalize a copy so repeated exports never change future bytes.
        data = self.packed + self.compressor.copy().flush()
        return {"format": FORMAT, "sha256": checksum(FORMAT, data),
                "events": base64.b64encode(data).decode("ascii")}

    @classmethod
    def replay(cls, rows):
        rows = iter(rows)
        history = cls(decode(next(rows)))
        for row in rows:
            history.record(decode(row), row)
        return history


def checksum(fmt, packed):
    digest = hashlib.sha256()
    if fmt != "exposure-1":
        digest.update(fmt.encode("ascii"))
    digest.update(packed)
    return digest.hexdigest()


def unpack(document):
    fields(document, "format sha256 events")
    require(document["format"] in ("exposure-1", "exposure-2", FORMAT)
            and isinstance(document["events"], str))
    try:
        packed = base64.b64decode(document["events"], validate=True)
        require(base64.b64encode(packed).decode("ascii") == document["events"])
        require(document["sha256"] == checksum(document["format"], packed))
        stream = zlib.decompressobj()
        decoded = stream.decompress(packed, MAX_UNPACKED)
        require(stream.eof and not stream.unused_data and decoded.endswith(b"\n"))
        source = io.BytesIO(decoded)
        restored = History.replay(line[:-1] for line in source)
        source.seek(0)
        rows = (line[:-1] for line in source)
        if document["format"] != FORMAT:
            marker = {"history_floor": restored.fleet.day}
            row = encode(marker)
            restored.record(marker, row)
            rows = chain(rows, [row])
        return restored, rows
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, StopIteration,
            RecursionError, OverflowError, zlib.error):
        raise Error() from None


class Journal:
    """Access serialized by the service lock, including restart and replacement."""
    def __init__(self, path):
        db = self.db = sqlite3.connect(path, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, row BLOB NOT NULL)")
        if db.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            self.history = History.replay(row for row, in db.execute("SELECT row FROM events ORDER BY id"))
        else:
            self.reset(None)

    def replace(self, history, rows):
        with self.db:
            self.db.execute("DELETE FROM events")
            self.db.executemany("INSERT INTO events(row) VALUES (?)", ((r,) for r in rows))
        self.history = history

    def reset(self, config):
        self.replace(History(config), [encode(config)])

    def restore(self, document):
        self.replace(*unpack(document))

    def append(self, event):
        row = encode(event)
        with self.db:
            self.db.execute("INSERT INTO events(row) VALUES (?)", (row,))
        return self.history.record(event, row)

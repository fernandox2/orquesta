"""A small JSON file store: one file per collection."""

import json
import os
import tempfile
from pathlib import Path

from .errors import StorageError


class JsonStore:
    """Collections of records keyed by identifier.

    Each write replaces the collection's file atomically. The store does not
    lock, so one process should own a data directory at a time.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, collection):
        return self.root / f"{collection}.json"

    def load(self, collection):
        """Return the whole collection, empty if it was never written."""
        path = self._path(collection)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            raise StorageError(f"{path} is damaged")
        if not isinstance(data, dict):
            raise StorageError(f"{path} is damaged")
        return data

    def save(self, collection, data):
        """Replace the collection."""
        handle, temporary = tempfile.mkstemp(dir=str(self.root), suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
        os.replace(temporary, str(self._path(collection)))

    def get(self, collection, key):
        """Return one record or None."""
        return self.load(collection).get(key)

    def put(self, collection, key, record):
        """Insert or replace one record."""
        data = self.load(collection)
        data[key] = record
        self.save(collection, data)

    def all(self, collection):
        """Return the records ordered by key."""
        data = self.load(collection)
        return [data[key] for key in sorted(data)]

    def next_id(self, prefix):
        """Return the next identifier of a sequence, such as ``O0007``."""
        sequences = self.load("sequences")
        value = sequences.get(prefix, 0) + 1
        sequences[prefix] = value
        self.save("sequences", sequences)
        return f"{prefix}{value:04d}"

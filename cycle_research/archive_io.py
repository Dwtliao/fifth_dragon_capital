"""Publish an archive file and its provenance sidecar: owner-only, atomic, exclusive, recoverable."""

import hashlib
import json
import logging
import os
from pathlib import Path

from .history import require_private
from .registry import require

LICENSE = "Private archive only. Provider terms may restrict redistribution; do not commit or share this extract."


def write_private(path, data):
    """Create a file that is owner-only from its first byte."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def quarantine_incomplete(path, sidecar_path):
    """Move aside a half-published pair so a retry can proceed. Nothing is deleted."""
    if path.exists() != sidecar_path.exists():
        for orphan in (path, sidecar_path):
            if orphan.exists():
                target = orphan.with_name(orphan.name + ".incomplete")
                for counter in range(2, 100):
                    if not target.exists():
                        break
                    target = orphan.with_name(f"{orphan.name}.incomplete{counter}")
                orphan.rename(target)
                logging.warning("Moved incomplete archive file aside: %s", target.name)


def publish_pair(directory, stem, data, make_sidecar):
    """Publish `data` as `<stem>.csv` with its sidecar, atomically and exclusively.

    `make_sidecar(filename, sha256)` returns the sidecar dict. The sidecar's arrival marks a complete extract.
    """
    directory = Path(directory)
    require_private(directory)
    path = directory / f"{stem}.csv"
    sidecar_path = path.with_suffix(".json")
    temporaries = [directory / f".tmp-{path.name}.partial", directory / f".tmp-{sidecar_path.name}.partial"]
    for stale in temporaries:
        stale.unlink(missing_ok=True)
    quarantine_incomplete(path, sidecar_path)
    require(not path.exists() and not sidecar_path.exists(), f"{path} exists; archived extracts are immutable")
    sidecar = make_sidecar(path.name, hashlib.sha256(data).hexdigest())
    try:
        write_private(temporaries[0], data)
        write_private(temporaries[1], (json.dumps(sidecar, indent=2) + "\n").encode("utf-8"))
        os.link(temporaries[0], path)  # atomic, and fails if the name already exists
        os.link(temporaries[1], sidecar_path)
    finally:
        for temporary in temporaries:
            temporary.unlink(missing_ok=True)
    return path, sidecar

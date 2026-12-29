"""Immutable local storage for auditable provider payloads."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class StoredPayload:
    path: Path
    sha256: str


def store_json_payload(
    payload: dict[str, Any],
    *,
    root: Path,
    provider: str,
    symbol: str,
    retrieved_at: datetime,
) -> StoredPayload:
    """Write canonical JSON once and address it by SHA-256.

    A same-filesystem temporary file plus ``os.replace`` prevents a partial
    payload if the process is interrupted.
    """

    canonical_json = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(canonical_json).hexdigest()
    destination_dir = (
        root
        / provider
        / retrieved_at.date().isoformat()
        / symbol.strip().upper()
    )
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / f"{digest}.json"
    if destination.exists():
        return StoredPayload(path=destination, sha256=digest)

    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination_dir,
        prefix=f".{digest}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as temporary_file:
            temporary_file.write(canonical_json + b"\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return StoredPayload(path=destination, sha256=digest)


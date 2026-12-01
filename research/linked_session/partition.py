"""Deterministic, pre-registered participant partitioning (dev / test).

A participant is assigned once, from a salt that is fixed before recruitment,
so the assignment cannot be tuned after seeing data and can be recomputed by
anyone holding the salt.  The same function is used by the collection server
(to refuse cross-partition sessions at collection time) and by the evaluator
(to verify every recorded session).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

CONFIG = json.loads((Path(__file__).with_name("protocol_config.json")).read_text())


def assign(participant: str, salt: str, dev_fraction: float | None = None) -> str:
    if not participant or not salt:
        raise ValueError("participant and salt are required")
    f = CONFIG["partition"]["dev_fraction"] if dev_fraction is None else dev_fraction
    u = int(hashlib.sha256(f"{salt}:{participant}".encode()).hexdigest()[:15], 16) / 16 ** 15
    return "dev" if u < f else "test"


def session_partition(record: dict, salt: str) -> str:
    """Partition of a session, or raise if its identities straddle partitions."""
    claimed = assign(record["claimed_identity"], salt)
    acting = record.get("acting_identity")
    if acting:
        a = assign(acting, salt)
        if a != claimed:
            raise ValueError(f"cross-partition session {record.get('session_id')}: "
                             f"acting {acting} in {a}, claimed {record['claimed_identity']} in {claimed}")
    return claimed

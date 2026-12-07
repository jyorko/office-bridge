"""Outlook operations that need durable coordination across Action Server workers."""

import hashlib
import json
import sqlite3
from contextlib import closing

from office_bridge import desktop
from office_bridge.outlook import ledger
from office_bridge.outlook.models import (
    ArchiveItem,
    ArchiveOutcome,
    ArchiveReceipt,
    BulkArchiveResult,
    MessageRef,
    SendReceipt,
)


def send_draft(draft: MessageRef, expected_digest: str) -> SendReceipt:
    """Submit once and require the persistent host's Sent Items observation."""
    if "send_draft" not in desktop.OUTLOOK_SUPPORTED:
        raise desktop.BridgeError("outlook_operation_unavailable")
    reference = draft.model_dump(mode="json")

    def submit() -> dict:
        return desktop.invoke(
            "send_draft", {"draft": reference, "expected_digest": expected_digest}
        )

    try:
        result = ledger.send_once(reference, expected_digest, submit)
    except ledger.SendLedgerError as error:
        raise desktop.BridgeError(error.code) from None
    return SendReceipt.model_validate(result)


def bulk_archive(items: list[ArchiveItem], confirmation_digest: str | None) -> BulkArchiveResult:
    """Preview an exact batch and reserve each confirmed archive before invocation."""
    identities = {(item.message.store_id, item.message.entry_id) for item in items}
    if len(identities) != len(items) or len({store for store, _ in identities}) != 1:
        raise desktop.BridgeError("invalid_request")
    payload = [item.model_dump(mode="json") for item in items]
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    result = BulkArchiveResult(confirmation_digest=digest, items=items)
    if confirmation_digest is None:
        return result
    if confirmation_digest != digest:
        raise desktop.BridgeError("invalid_request")
    try:
        path = ledger._root() / "archive.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS archives (item TEXT PRIMARY KEY, outcome TEXT)")
            for item in items:
                key = hashlib.sha256(
                    json.dumps(
                        [
                            item.message.store_id,
                            item.message.entry_id,
                            item.expected_source.version_digest,
                        ]
                    ).encode()
                ).hexdigest()
                reserved = db.execute(
                    "INSERT OR IGNORE INTO archives(item) VALUES (?)", (key,)
                ).rowcount
                if not reserved:
                    (saved,) = db.execute(
                        "SELECT outcome FROM archives WHERE item = ?", (key,)
                    ).fetchone()
                    result.outcomes.append(
                        ArchiveOutcome.model_validate_json(saved)
                        if saved
                        else ArchiveOutcome(
                            message=item.message, status="uncertain", code="archive_reserved"
                        )
                    )
                    continue
                outcome = ArchiveOutcome(message=item.message, status="uncertain")
                try:
                    receipt = desktop.invoke(
                        "archive",
                        {
                            "message": item.message.model_dump(mode="json"),
                            "expected_source": item.expected_source.model_dump(mode="json"),
                        },
                    )
                    outcome.receipt = ArchiveReceipt.model_validate(receipt)
                    outcome.status = "archived"
                except desktop.BridgeError as error:
                    outcome.code = error.code
                    if error.code == "stale_message":
                        outcome.status = "stale"
                    elif error.code != "mutation_outcome_unknown":
                        outcome.status = "failed"
                except ValueError:
                    outcome.code = "invalid_response"
                db.execute(
                    "UPDATE archives SET outcome = ? WHERE item = ?",
                    (outcome.model_dump_json(), key),
                )
                result.outcomes.append(outcome)
    except (OSError, sqlite3.Error, ledger.SendLedgerError):
        raise desktop.BridgeError("archive_ledger_unavailable") from None
    return result

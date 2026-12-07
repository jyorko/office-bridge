from datetime import datetime, timezone

import pytest
from actions import ActionError

from office_bridge import desktop
from office_bridge.outlook import ledger
from office_bridge.outlook.models import ArchiveItem, MessageRef, MessageVersion
from outlook_actions import outlook_bulk_archive


def test_bulk_archive_resumes_after_interrupted_item(tmp_path, monkeypatch):
    version = MessageVersion(
        version_digest="a" * 64,
        content_complete=True,
        subject="Synthetic mail",
        unread=False,
        folder_entry_id="inbox",
        flagged=False,
        importance="normal",
    )
    items = [
        ArchiveItem(
            message=MessageRef(entry_id=key, conversation_id=key, store_id="store"),
            expected_source=version,
        )
        for key in ["done", "interrupted", "stale", "failed"]
    ]
    called = []

    def invoke(operation, arguments):
        assert operation == "archive"
        message = arguments["message"]
        entry = message["entry_id"]
        called.append(entry)
        if entry == "interrupted":
            raise KeyboardInterrupt
        if entry == "stale":
            raise desktop.BridgeError("stale_message")
        if entry == "failed":
            raise desktop.BridgeError("archive_protected")
        return {
            "original": message,
            "archived": {**message, "entry_id": "archived"},
            "archived_at": datetime.now(timezone.utc),
        }

    monkeypatch.setattr(ledger, "_root", lambda: tmp_path)
    monkeypatch.setattr(desktop, "invoke", invoke)
    preview = outlook_bulk_archive(items).result
    assert called == []
    with pytest.raises(ActionError):
        outlook_bulk_archive(items[::-1], preview.confirmation_digest)
    with pytest.raises(KeyboardInterrupt):
        outlook_bulk_archive(items, preview.confirmation_digest).result
    result = outlook_bulk_archive(items, preview.confirmation_digest).result
    assert [outcome.status for outcome in result.outcomes] == [
        "archived",
        "uncertain",
        "stale",
        "failed",
    ]
    assert called == ["done", "interrupted", "stale", "failed"]
    assert outlook_bulk_archive(items, preview.confirmation_digest).result == result
    assert called == ["done", "interrupted", "stale", "failed"]

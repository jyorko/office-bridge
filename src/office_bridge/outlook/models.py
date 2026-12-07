"""Outlook request, message, draft, and attachment schemas."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from office_bridge.mail_body import safe_mail_html
from office_bridge.models import Identifier, Model


class MessageRef(Model):
    entry_id: Identifier | None = None
    conversation_id: Identifier | None = None
    store_id: Identifier

    @model_validator(mode="after")
    def require_identity(self):
        if self.entry_id is None and self.conversation_id is None:
            raise ValueError("A message or conversation identity is required.")
        return self


class MessageVersion(Model):
    modified_at: datetime | None = None
    version_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    content_complete: bool
    subject: str
    unread: bool
    folder_entry_id: Identifier
    flagged: bool
    importance: Literal["low", "normal", "high"]


class MailAddress(Model):
    display_name: str
    smtp_address: str | None
    recipient_type: int = 1


class MessageSummary(Model):
    ref: MessageRef
    version: MessageVersion
    sender: MailAddress
    subject: str
    received_at: datetime
    unread: bool
    flagged: bool
    importance: Literal["low", "normal", "high"]


class MessageDetail(MessageSummary):
    recipients: list[MailAddress]
    body_text: str
    body_html: str = ""
    body_truncated: bool
    can_create_reply_draft: bool = False

    _safe_html = field_validator("body_html")(safe_mail_html)


class InboxQuery(Model):
    subject_contains: Annotated[str, Field(max_length=500)] | None = None
    sender_contains: Annotated[str, Field(max_length=500)] | None = None
    received_after: datetime | None = None
    unread_only: bool = False


class InboxPage(Model):
    items: list[MessageSummary]
    truncated: bool
    scanned_count: int
    matched_count: int | None = None
    offset: int = 0
    scan_complete: bool | None = None
    scan_in_progress: bool = False
    next_cursor: str | None = None


class ReplyDraft(Model):
    ref: MessageRef
    source: MessageRef
    recipients: list[MailAddress]
    subject: str
    body_text: str
    sending_account: str
    digest: str


class MailDraft(Model):
    ref: MessageRef
    recipients: list[MailAddress]
    subject: str
    body_text: str
    sending_account: str
    digest: str


class SendReceipt(Model):
    draft: MessageRef
    status: Literal["submitted", "already_submitted"]
    submitted_at: datetime
    subject: Annotated[str, Field(max_length=250)] | None = None
    body_text: Annotated[str, Field(max_length=20000)] | None = None
    body_truncated: bool = False
    account_verified: bool | None = None
    sent_items_verified: bool | None = None


class ArchiveReceipt(Model):
    original: MessageRef
    archived: MessageRef
    archived_at: datetime


class ArchiveItem(Model):
    message: MessageRef
    expected_source: MessageVersion

    @model_validator(mode="after")
    def require_exact_source(self):
        if (
            not self.message.entry_id
            or not self.message.conversation_id
            or not self.expected_source.content_complete
            or self.expected_source.folder_entry_id != "inbox"
        ):
            raise ValueError(
                "Each archive item requires an exact inbox message and complete version."
            )
        return self


class ArchiveOutcome(Model):
    message: MessageRef
    status: Literal["archived", "stale", "failed", "uncertain"]
    code: str | None = None
    receipt: ArchiveReceipt | None = None


class BulkArchiveResult(Model):
    confirmation_digest: str
    items: list[ArchiveItem]
    outcomes: list[ArchiveOutcome] = Field(default_factory=list)


class AttachmentDownload(Model):
    index: Annotated[int, Field(ge=1, le=500)]
    filename: str
    size_bytes: Annotated[int, Field(ge=0, le=52_428_800)]
    local_path: Annotated[str, Field(min_length=1)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AttachmentDownloads(Model):
    ref: MessageRef
    items: Annotated[list[AttachmentDownload], Field(max_length=25)]

"""An in-memory stand-in for GmailClient, shared by the tests that drive sync_mailbox without a network.

Unit and integration tests both use it; the contract tests use the mock Google server instead.
"""

from __future__ import annotations

import base64
from email import policy
from email.parser import BytesParser

from services.gmail_client import HistoryExpired
from services.google_api import GoogleRetriesExhausted


class FakeMailbox:
    """Implements the GmailClient methods sync_mailbox uses, over an in-memory mailbox.

    page_size makes multi-page listings; fail_on_list_call injects a failure on that call number; fail_on_fetch
    injects one on downloading that message; history_expired simulates Gmail having dropped the stored cursor.
    messages.list returns newest first and history.list oldest first, as Gmail does.
    """

    def __init__(self, address: str, page_size: int = 2):
        self.address = address
        self.page_size = page_size
        self.messages: dict[str, dict] = {}
        self.history_id = 100
        self.added_since: dict[int, list[str]] = {}  # history_id at add time -> ids
        self.fail_on_list_call: int | None = None
        self.fail_on_fetch: str | None = None
        self.history_expired = False
        self.list_calls = 0
        self.fetched: list[str] = []  # raw downloads
        self.metadata_fetched: list[str] = []
        self.queries: list[tuple] = []

    def add(self, message: dict) -> None:
        self.messages[message["id"]] = message
        self.added_since.setdefault(self.history_id, []).append(message["id"])
        self.history_id += 1

    def get_profile(self):
        return {"emailAddress": self.address, "historyId": str(self.history_id)}

    def list_message_ids(self, query, label_id, page_token):
        self.queries.append(("list", query, label_id))
        return self._page(list(reversed(self.messages)), page_token)

    def list_history(self, start_history_id, label_id, page_token):
        if self.history_expired:
            raise HistoryExpired("expired")
        self.queries.append(("history", start_history_id, label_id))
        ids = [i for h, batch in sorted(self.added_since.items()) if h >= int(start_history_id) for i in batch]
        page, next_token = self._page(ids, page_token)
        return page, next_token, str(self.history_id)

    def get_raw_message(self, message_id):
        if message_id == self.fail_on_fetch:
            raise GoogleRetriesExhausted("injected failure")
        self.fetched.append(message_id)
        return self.messages.get(message_id)

    def get_message_metadata(self, message_id, headers):
        """format=metadata: labels and the named headers (case-insensitive), read from the stored raw bytes.

        A test message whose raw bytes are deliberately broken carries its headers as "metadata_headers" instead:
        Gmail still returns metadata for a message its full download cannot be parsed from.
        """
        self.metadata_fetched.append(message_id)
        message = self.messages.get(message_id)
        if message is None:
            return None
        wanted = {name.lower() for name in headers}
        if "metadata_headers" in message:
            pairs = list(message["metadata_headers"].items())
        else:
            raw = base64.urlsafe_b64decode(message["raw"] + "=" * (-len(message["raw"]) % 4))
            pairs = list(BytesParser(policy=policy.default).parsebytes(raw, headersonly=True).items())
        return {
            "id": message["id"],
            "threadId": message["threadId"],
            "labelIds": list(message["labelIds"]),
            "payload": {"headers": [{"name": n, "value": str(v)} for n, v in pairs if n.lower() in wanted]},
        }

    def _page(self, ids, page_token):
        self.list_calls += 1
        if self.list_calls == self.fail_on_list_call:
            raise GoogleRetriesExhausted("injected failure")
        start = int(page_token or 0)
        end = start + self.page_size
        return ids[start:end], (str(end) if end < len(ids) else None)

"""Prove OAuth and inspect one synthetic Gmail thread without exposing its contents.

Since SNX-72 it also consents to read-only Calendar access, which calendar ingestion needs, and its --calendar-check
mode is the calendar live check: it reads the connected account's real calendar and prints only redacted evidence
(form-field labels, never their values) about what the master's calendar parser assumes.

Since SNX-77 its --category-check mode is the Gmail selection live check: whether Gmail applies its CATEGORY_* labels
on this account (rule 6 of the selection contract depends on it). It prints counts only.

Run through the Compose gmail-spike service; see this directory's README.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


# Message bodies are needed for this spike; metadata-only access cannot provide them. Calendar ingestion (SNX-72)
# reads events with the same token, so one consent covers both. Read-only, both of them.
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
]
# Calendly ends every description it writes with this line (the master's calendar_parsing relies on it too).
CALENDLY_MARKER = "Powered by Calendly.com"
# The form labels the master's calendar parser reads today (assumed until this check confirms them).
# Gmail's category labels, which selection rule 6 (gmail_category) skips on (docs/contracts/gmail-selection-v1.md).
CATEGORY_LABELS = ("CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS")
# How many recent inbox messages the category check samples: enough to see the labels, few enough for the quota.
CATEGORY_SAMPLE_SIZE = 100
EXPECTED_CALENDLY_LABELS = {"Invitee", "Invitee Email", "Clinic/Hospital Name", "Cellphone/Contact Number"}
# Docker mounts only this ignored directory into the probe container. These paths
# are environment-driven so the image never contains credentials or user tokens.
SECRET_DIR = Path(os.environ.get("SNX_21_SECRET_DIR", "/run/snx-21-secrets"))
CLIENT_FILE = SECRET_DIR / "gmail-oauth-client.json"
TOKEN_FILE = SECRET_DIR / "gmail-token.json"
CALLBACK_PORT = 8765


class OAuthCallbackHandler(BaseHTTPRequestHandler):
    """Ignore unrelated localhost requests instead of ending the OAuth flow."""

    def do_GET(self):
        query = parse_qs(urlsplit(self.path).query)
        supplied_state = query.get("state", [""])
        valid_state = len(supplied_state) == 1 and hmac.compare_digest(
            supplied_state[0], self.server.expected_state
        )
        has_result = len(query.get("code", [])) == 1 or len(query.get("error", [])) == 1
        if not valid_state or not has_result:
            self.send_error(400, "This is not the current OAuth callback")
            return

        # Construct the URI ourselves: a hostile Host header must not change
        # the redirect URI passed to the OAuth library's token exchange.
        self.server.callback_uri = f"https://localhost:{CALLBACK_PORT}{self.path}"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Authorization received. Return to the terminal.")

    def log_message(self, format, *args):
        # The callback path can contain an authorization code; never log it.
        pass


def authorize_test_mailbox():
    """Wait for a matching local OAuth callback and exchange its code for tokens."""
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    flow.redirect_uri = f"http://localhost:{CALLBACK_PORT}/"
    auth_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    server = HTTPServer(("0.0.0.0", CALLBACK_PORT), OAuthCallbackHandler)
    server.expected_state = state
    server.callback_uri = None
    server.timeout = 1
    try:
        print("Open this URL in a browser on the Docker host:", auth_url, flush=True)
        deadline = time.monotonic() + 300
        while server.callback_uri is None and time.monotonic() < deadline:
            server.handle_request()
        if server.callback_uri is None:
            raise RuntimeError("Timed out waiting for OAuth consent")
        flow.fetch_token(authorization_response=server.callback_uri)
        return flow.credentials
    finally:
        server.server_close()


def credentials(force_refresh=False):
    """Authorize the test mailbox and optionally prove the refresh-token exchange."""
    if not CLIENT_FILE.is_file():
        raise RuntimeError("OAuth client JSON is missing from the mounted secrets directory")
    # A saved token avoids prompting the mailbox owner again on ordinary reruns, unless it was consented for fewer
    # scopes (a Gmail-only token from before SNX-72): then consent is asked again, once, for both.
    creds = (
        Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        if TOKEN_FILE.is_file() and _saved_scopes_cover(SCOPES)
        else None
    )
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif not creds or not creds.valid:
        # The human grants consent in a browser, then Google redirects to the
        # temporary callback published only on the Docker host's loopback port.
        creds = authorize_test_mailbox()
    if not creds.refresh_token:
        raise RuntimeError("No refresh token was issued; consent must request offline access")
    if force_refresh:
        # Refresh immediately so the spike proves more than a one-time access token.
        creds.refresh(Request())
        print("refresh_succeeded: true")
    # Create the token file with owner-only permissions before any token bytes are written.
    TOKEN_FILE.touch(mode=0o600, exist_ok=True)
    TOKEN_FILE.chmod(0o600)
    TOKEN_FILE.write_text(creds.to_json())
    return creds


def _saved_scopes_cover(scopes):
    """Whether the saved token file was consented for every scope needed now (it records them as "scopes")."""
    try:
        saved = set(json.loads(TOKEN_FILE.read_text()).get("scopes") or [])
    except (OSError, ValueError):
        return False
    return set(scopes) <= saved


def calendar_check(creds):
    """The calendar live check: what the master's calendar ingestion assumes, measured on the real calendar.

    Prints only counts, booleans and Calendly form-field LABELS (the questions SolTech's form asks), never
    titles, attendees, answers or addresses. Paste the output into the SNX-72 Jira ticket as evidence.
    """
    calendar = build("calendar", "v3", credentials=creds, cache_discovery=False)
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    account = gmail.users().getProfile(userId="me").execute()["emailAddress"].lower()
    # The same bounded full sync the master runs first: 90 days back, expanded occurrences, cancellations included.
    time_min = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    events, page_token, page = [], None, {}
    while True:
        page = calendar.events().list(
            calendarId="primary", singleEvents=True, showDeleted=True, timeMin=time_min,
            maxResults=250, pageToken=page_token,
        ).execute()
        events += page.get("items", [])
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    summary = page.get("summary") or ""
    bookings = [e for e in events if CALENDLY_MARKER in (e.get("description") or "")]
    labels = set()
    html = False
    for event in bookings:
        description = event["description"]
        html = html or bool(re.search(r"<br|<p|<a ", description, re.IGNORECASE))
        text = re.sub(r"<[^>]+>", "\n", re.sub(r"<br\s*/?>", "\n", description, flags=re.IGNORECASE))
        for line in text.splitlines():
            label, sep, _value = line.strip().partition(": ")
            # A label is short question text; anything longer is likely a value, not printed.
            if sep and 0 < len(label) <= 40:
                labels.add(label)
        if "Guests:" in text:
            labels.add("Guests: (list)")
    print("bounded_full_sync_returned_sync_token:", str(bool(page.get("nextSyncToken"))).lower())
    print("primary_calendar_title_is_an_address:", str("@" in summary).lower())
    print("primary_calendar_title_is_this_account:", str(summary.lower() == account).lower())
    print("events_in_window:", len(events))
    print("calendly_bookings:", len(bookings))
    print("calendly_descriptions_are_html:", str(html).lower())
    print("calendly_labels_seen:", sorted(labels))
    print("expected_labels_missing:", sorted(EXPECTED_CALENDLY_LABELS - labels))


def category_check(creds):
    """The Gmail selection live check (SNX-77): are CATEGORY_* labels applied on this account?

    Prints counts only: the mailbox-wide total per category label, and how many of the latest inbox messages
    (format=minimal, so labels and IDs only, never headers or bodies) carry each one. Run it with the inbox's
    category tabs as they will be in production, and paste the output into the SNX-77 Jira ticket as evidence.
    """
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    for label in ("INBOX", *CATEGORY_LABELS):
        # users.labels.get reports a system label's message total without listing any message.
        total = gmail.users().labels().get(userId="me", id=label).execute().get("messagesTotal", 0)
        print(f"mailbox_total_{label.lower()}:", total)
    listed = gmail.users().messages().list(userId="me", labelIds=["INBOX"], maxResults=CATEGORY_SAMPLE_SIZE).execute()
    sample = [m["id"] for m in listed.get("messages", [])]
    counts = dict.fromkeys(CATEGORY_LABELS, 0)
    uncategorized = 0
    for message_id in sample:
        labels = set(gmail.users().messages().get(userId="me", id=message_id, format="minimal").execute()
                     .get("labelIds", []))
        found = labels.intersection(CATEGORY_LABELS)
        uncategorized += not found
        for label in found:
            counts[label] += 1
    print("recent_inbox_sampled:", len(sample))
    for label, count in counts.items():
        print(f"recent_with_{label.lower()}:", count)
    print("recent_without_any_category:", uncategorized)
    print("categories_applied:", str(any(counts.values())).lower())


def has_text(part):
    """Check nested MIME parts for nonempty plain text without displaying the body."""
    if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
        data = part["body"]["data"]
        # Gmail sends body bytes as URL-safe base64, sometimes without padding.
        return bool(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).strip())
    return any(has_text(child) for child in part.get("parts", []))


def fingerprint(value):
    """Expose a stable comparison value without printing Google's raw identifier."""
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def main():
    """Read one matching thread and print only redacted evidence for the spike."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", help="Gmail search query for one synthetic thread")
    parser.add_argument("--verify-refresh", action="store_true", help="Force a refresh-token exchange")
    parser.add_argument(
        "--calendar-check",
        action="store_true",
        help="Instead of reading a thread, run the calendar live check (SNX-72) and print redacted evidence",
    )
    parser.add_argument(
        "--category-check",
        action="store_true",
        help="Instead of reading a thread, run the Gmail category live check (SNX-77) and print counts only",
    )
    args = parser.parse_args()
    if args.calendar_check:
        calendar_check(credentials(args.verify_refresh))
        return
    if args.category_check:
        category_check(credentials(args.verify_refresh))
        return
    if not args.query:
        parser.error("--query is required unless --calendar-check or --category-check is given")

    service = build("gmail", "v1", credentials=credentials(args.verify_refresh), cache_discovery=False)
    # Bound the search so an ambiguous query cannot silently select the wrong thread.
    result = service.users().threads().list(userId="me", q=args.query, maxResults=2).execute()
    threads = result.get("threads", [])
    if len(threads) != 1 or result.get("nextPageToken"):
        raise RuntimeError(f"Expected exactly one matching thread; found {len(threads)} or more")

    thread = service.users().threads().get(
        userId="me", id=threads[0]["id"], format="full"
    ).execute()
    messages = thread.get("messages", [])
    print("thread_fingerprint:", fingerprint(thread["id"]))
    print("message_count:", len(messages))
    for message in messages:
        labels = set(message.get("labelIds", []))
        # These labels describe the authorized mailbox's view of each message.
        direction = "outbound" if "SENT" in labels else "inbound" if "INBOX" in labels else "unknown"
        millis = message.get("internalDate")
        # Gmail's internalDate is epoch milliseconds; retain it as a UTC event time.
        event_at = datetime.fromtimestamp(int(millis) / 1000, timezone.utc).isoformat() if millis else "missing"
        print(
            "message:",
            "id_fingerprint=" + fingerprint(message["id"]),
            "direction=" + direction,
            "event_at=" + event_at,
            "text_present=" + str(has_text(message.get("payload", {}))).lower(),
        )


if __name__ == "__main__":
    main()

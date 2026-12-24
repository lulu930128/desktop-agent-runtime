"""Local, non-MCP adapter. Credentials, MIME parsing and transport stay with Kuro Mail."""
import contextlib
import hashlib
import json
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import mail_tools_server as mail

MODIFY = "https://www.googleapis.com/auth/gmail.modify"
FILTERS = {"focus": "in:inbox {is:important is:starred category:primary}",
           "unread": "in:inbox is:unread", "all": "in:inbox"}


def message(mid, full=False):
    if not re.fullmatch("[0-9a-f]{1,64}", mid):
        raise ValueError()
    raw = mail._get_full_message(mid) if full else mail._get_message(mid)
    row = mail._normalize_message(raw)
    if row["id"] != mid:
        raise ValueError()
    result = {k: row[k] for k in ("id", "from", "date", "subject", "snippet", "unread")}
    if full:
        parts = mail._extract_message_detail_parts(raw, max_body_chars=80000)
        result.update(body=parts["bodyText"], truncated=parts["bodyTruncated"])
    return result


def account(profile=None):
    return hashlib.sha256((profile or mail._gmail_profile())["emailAddress"].casefold().encode()).hexdigest()


def list_page(args, owner, modify, unread, summaries):
    params = {"maxResults": 10, "q": FILTERS[args["filter"]]}
    if args.get("cursor"):
        params["pageToken"] = args["cursor"]
    page = mail._gmail_get("messages", params=params)
    ids = [item["id"] for item in page.get("messages", [])]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda mid: summaries.get(mid) or message(mid), ids))
    return dict(rows=rows, cursor=page.get("nextPageToken"), owner=owner, modify=modify, unread=unread)


def run(op, args):
    owner = account()
    if (op != "inbox.list" or args.get("cursor")) and args.get("owner") != owner:
        return {"problem": "changed"}
    modify = MODIFY in (mail._load_token() or {}).get("scope", "").split()
    if op == "inbox.list":
        result = list_page(args, owner, modify, mail._gmail_get("labels/INBOX")["messagesUnread"], {})
    elif op == "inbox.detail":
        result = message(args["mid"], True)
    elif op == "inbox.mark":
        if not modify:
            return {"problem": "readonly"}
        mid, unread = args["mid"], args["unread"]
        if not re.fullmatch("[0-9a-f]{1,64}", mid) or type(unread) is not bool:
            raise ValueError()
        token = mail._access_token()
        if account() != owner or token != mail._access_token():
            return {"problem": "changed"}
        response = mail.httpx.post(f"{mail.GMAIL_API_ROOT}/messages/{mid}/modify",
            headers={"Authorization": "Bearer " + token}, timeout=mail.HTTP_TIMEOUT,
            json={"addLabelIds" if unread else "removeLabelIds": ["UNREAD"]})
        mail._provider_body(response)
        result = message(mid)
        if result["unread"] != unread:
            raise ValueError()
    else:
        raise ValueError()
    return result if account() == owner else {"problem": "changed"}


class InboxCache:
    """Bounded, process-local snapshots. Never cache tokens or mail bodies."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.grant = self.owner = self.history = self.unread = None
        self.checked = 0
        self.pages = {}

    def request(self, op, args):
        try:
            return self._request(op, args)
        except (mail.MailProviderError, mail.MailConfigError) as exc:
            if (isinstance(exc, mail.MailProviderError) and not isinstance(exc, mail.MailAuthError)
                    and exc.code not in ("mail_permission_denied", "oauth_state_changed", "mail_configuration")):
                raise
            self.reset()
            return {"problem": "authorization"}

    def _request(self, op, args):
        if op == "inbox.mark":
            self.reset()
            return run(op, args)
        # A replaced or removed local grant invalidates every cached category
        # before a hit can be served, even if the previous TTL has not expired.
        token = mail._load_token()
        if not token:
            self.reset()
            return {"problem": "authorization"}
        grant = hashlib.sha256(json.dumps(token, sort_keys=True).encode()).digest()
        if mail._token_is_expiring(token):
            self.reset()
            mail._access_token()
            token = mail._load_token()
            grant = hashlib.sha256(json.dumps(token, sort_keys=True).encode()).digest()
        if grant != self.grant:
            self.reset()
        if args.get("owner") and self.owner and args["owner"] != self.owner:
            return {"problem": "changed"}
        if op == "inbox.detail":
            return run(op, args)
        if op == "inbox.list" and args.get("cursor"):
            return run(op, args)

        now = time.monotonic()
        category = args.get("filter")
        cached = self.pages.get(category)
        force = args.get("refresh", False)
        if not force and self.owner and now - self.checked < 60:
            if op == "inbox.unread":
                return dict(owner=self.owner, unread=self.unread)
            if cached and now - cached[0] < 180:
                return dict(cached[1], unread=self.unread)

        profile = mail._gmail_profile()
        owner = account(profile)
        if (self.owner and self.owner != owner) or (args.get("owner") and args["owner"] != owner):
            self.reset()
            return {"problem": "changed"}
        history = profile.get("historyId")
        if not history or history != self.history:
            self.pages.clear()
        if force:
            self.pages.clear()
        unread = mail._gmail_get("labels/INBOX")["messagesUnread"]
        if op == "inbox.unread":
            result = dict(owner=owner, unread=unread)
        elif op == "inbox.list":
            # A matching Gmail history ID means no remote messages/labels
            # changed. Reuse metadata across the three inbox filters.
            summaries = {row["id"]: row for _, page in self.pages.values() for row in page["rows"]}
            if category in self.pages:
                result = dict(self.pages[category][1], unread=unread)
            else:
                result = list_page(args, owner, MODIFY in token.get("scope", "").split(), unread, summaries)
        else:
            raise ValueError()
        if mail._load_token() != token:
            self.reset()
            return {"problem": "changed"}
        self.owner, self.grant, self.history = owner, grant, history
        self.unread, self.checked = unread, time.monotonic()
        if op == "inbox.list":
            self.pages[category] = (self.checked, result)
        return result


def serve():
    cache = InboxCache()
    # This process is dedicated to the workspace. The normal MCP continues
    # using its original transport and OAuth renewal logic.
    with mail.httpx.Client(timeout=mail.HTTP_TIMEOUT) as client:
        mail._workspace_client = client
        try:
            for line in sys.stdin:
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        value = cache.request(**json.loads(line))
                    print(json.dumps(dict(ok=True, value=value), ensure_ascii=True), flush=True)
                except Exception:
                    print('{"ok":false}', flush=True)
        finally:
            mail._workspace_client = None


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    if sys.argv[1:] == ["--worker"]:
        serve()
    elif sys.argv[1:] == ["--authorize-modify"]:
        # Explicit local user action only. No grant links or codes enter the website.
        from getpass import getpass
        start = json.loads(mail._start_oauth(True, MODIFY))
        print(start["auth_url"])
        reply = json.loads(mail.mail_auth_finish(authorization_response=getpass("Callback URL: ")))
        print("Authorized" if reply.get("ok") and MODIFY in reply["scope"].split() else "Not authorized")
    else:
        try:
            with contextlib.redirect_stdout(sys.stderr):
                value = run(**json.load(sys.stdin))
            print(json.dumps(value, ensure_ascii=True))
        except Exception:
            sys.exit(1)

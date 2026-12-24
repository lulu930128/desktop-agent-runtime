"""Local, non-MCP adapter. Credentials, MIME parsing and transport stay with Kuro Mail."""
import contextlib
import hashlib
import json
import logging
import re
import sys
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


def account():
    return hashlib.sha256(mail._gmail_profile()["emailAddress"].casefold().encode()).hexdigest()


def run(op, args):
    owner = account()
    if (op != "inbox.list" or args.get("cursor")) and args.get("owner") != owner:
        return {"problem": "changed"}
    modify = MODIFY in (mail._load_token() or {}).get("scope", "").split()
    if op == "inbox.list":
        params = {"maxResults": 10, "q": FILTERS[args["filter"]]}
        if args.get("cursor"):
            params["pageToken"] = args["cursor"]
        page = mail._gmail_get("messages", params=params)
        with ThreadPoolExecutor(4) as pool:
            rows = list(pool.map(message, [m["id"] for m in page.get("messages", [])]))
        result = dict(rows=rows, cursor=page.get("nextPageToken"), owner=owner, modify=modify,
                      unread=mail._gmail_get("labels/INBOX")["messagesUnread"])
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


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    if sys.argv[1:] == ["--authorize-modify"]:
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

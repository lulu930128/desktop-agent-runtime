"""One-time Schedule source selection. Remote effects always use Calendar.mutate."""

from datetime import datetime, timedelta, time
import json, uuid
from functools import lru_cache
from . import calendar_store as cache
from .calendar_google import Failure, segment
from .schedule_store import encoded
from .schedule_contract import UTC, day, zone, localize, anchor_date, occurrence, matches, aware


def fields(item):
    def instant(key):
        return (
            {"date": item[key]} if item["allDay"] else {"dateTime": item[key], "timeZone": item["timezone"]}
        )

    return dict(
        summary=item["title"], description=item.get("notes", ""), start=instant("start"), end=instant("end")
    )


@lru_cache(maxsize=None)
def transition_days(tz, year):
    # Compare adjacent local midnights over Schedule's representable dates.
    # IANA civil offset transitions are separated by more than one day.
    current = datetime(year, 1, 1, tzinfo=tz)
    delta = timedelta(days=1)
    result = []
    while current.year == year:
        following = current + delta
        if current.utcoffset() != following.utcoffset():
            result.append(current.date())
        current = following
    return result


def check_open_duration(item, first, duration):
    # A single native unbounded rule cannot encode a changing elapsed
    # duration or an imaginary END. Examine only starts that can touch
    # a timezone transition, plus the next ordinary occurrence.
    tz = zone(item["timezone"])
    start, end = (aware(item[k]).replace(tzinfo=None) for k in ("start", "end"))
    span = (end.date() - start.date()).days
    days = timedelta(days=1)

    def check(date):
        if date < first or not matches(item, date):
            return
        shift = date - start.date()
        try:
            begin = localize(start + shift, tz)
        except ValueError:
            return  # RFC omits nonexistent starts too
        try:
            finish = localize(end + shift, tz)
        except ValueError:
            raise Failure("infinite_end_gap@" + date.isoformat())
        if finish.astimezone(UTC) - begin.astimezone(UTC) != duration:
            raise Failure("infinite_duration_change@" + date.isoformat())

    # When the master itself crosses an offset change, an ordinary
    # candidate can disagree even far away from the next transition.
    if duration != end - start:
        candidate = first + days
        while candidate.year <= 9998 and (candidate + timedelta(days=span)).year <= 9998:
            check(candidate)
            candidate += days
        return
    for year in range(first.year, 9999):
        for transition in transition_days(tz, year):
            for offset in range(span, -2, -1):
                candidate = transition - timedelta(days=offset)
                if candidate.toordinal() + span < datetime(9999, 1, 1).toordinal():
                    check(candidate)


def convert(item, cutoff, exceptions):
    rule = item.get("recurrence")
    if not rule:
        return fields(exceptions[0]["item"] if exceptions else item)
    first = anchor_date(item)
    while not matches(item, first):
        if (rule.get("until") and first >= day(rule["until"])) or (cutoff and first >= day(cutoff)):
            raise Failure("empty_series")
        first += timedelta(days=1)
    parts = ["FREQ=" + rule["frequency"].upper(), "INTERVAL=" + str(rule["interval"]), "WKST=MO"]
    if rule["frequency"] == "weekly":
        parts.append("BYDAY=" + ",".join("MO TU WE TH FR SA SU".split()[i] for i in rule["weekdays"]))
    last = day(rule["until"]) if rule.get("until") else None
    if cutoff:
        bound = day(cutoff) - timedelta(days=1)
        last = min(last, bound) if last else bound
    if last and last < first:
        raise Failure("empty_series")

    def stamp(date):
        if item["allDay"]:
            return date.strftime("%Y%m%d")
        start = localize(datetime.combine(date, aware(item["start"]).time()), zone(item["timezone"]))
        return start.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    if rule.get("count"):
        # Schedule consumes an ordinal even for a DST gap. Bound the Google
        # rule by the last local calendar candidate, never by Google's COUNT.
        date = first
        remaining = rule["count"]
        while remaining and (last is None or date <= last):
            if matches(item, date):
                remaining -= 1
                if not remaining:
                    last = date
                    break
            date += timedelta(days=rule["interval"] if rule["frequency"] == "daily" else 1)
    if last:
        if item["allDay"]:
            until = stamp(last)
        else:
            until = (
                datetime.combine(last, time(23, 59, 59), zone(item["timezone"]))
                .astimezone(UTC)
                .strftime("%Y%m%dT%H%M%SZ")
            )
        parts.append("UNTIL=" + until)
    # Local Schedule localizes both endpoints independently. Google expands
    # with the master duration. Preserve finite gaps and duration exceptions.
    explicit = {x["date"] for x in exceptions if x.get("exception")}
    skipped = set()
    result = None
    date = first
    while last is None or date <= last:
        if matches(item, date):
            try:
                actual = occurrence(item, date)
            except ValueError as exc:
                if "DST gap" not in str(exc):
                    raise
                try:
                    skipped.add(stamp(date))
                except ValueError:
                    pass  # invalid DTSTART already skipped by RFC 5545
            else:
                if result is None:
                    result = fields(actual)
                    if not item["allDay"]:
                        duration = aware(actual["end"]).astimezone(UTC) - aware(actual["start"]).astimezone(
                            UTC
                        )
                    if last is None and not item["allDay"]:
                        check_open_duration(item, date, duration)
                    if last is None or item["allDay"]:
                        break
                if not item["allDay"] and date.isoformat() not in explicit:
                    span = aware(actual["end"]).astimezone(UTC) - aware(actual["start"]).astimezone(UTC)
                    if span != duration:
                        exceptions.append(
                            dict(date=date.isoformat(), item=actual, cancelled=False, adjustDuration=True)
                        )
        date += timedelta(days=rule["interval"] if rule["frequency"] == "daily" else 1)
    if not result:
        raise Failure("no_valid_occurrences")
    result["recurrence"] = ["RRULE:" + ";".join(parts)]
    skipped.update(stamp(day(x["date"])) for x in exceptions if x["cancelled"])
    for value in sorted(skipped):
        result["recurrence"].append(("EXDATE;VALUE=DATE:" if item["allDay"] else "EXDATE:") + value)
    return result


def source(db, row, s):
    key = row["id"]
    item = json.loads(row["payload"])
    exceptions = [
        dict(
            date=r["original_date"],
            exception=bool(r["exception"]),
            reason=r["reason"],
            cancelled=bool(r["cancelled"]),
            item=json.loads(r["payload"]),
            state=r["state"],
        )
        for r in db.execute(
            "SELECT * FROM schedule_occurrences WHERE item_id=? AND (exception=1 OR state!='pending' OR reason IS NOT NULL) ORDER BY original_date",
            (key,),
        )
    ]
    info = dict(
        source=key,
        revision=row["revision"],
        kind=item["kind"],
        title=item["title"],
        original=item,
        cutoff=row["cutoff"],
        lineage=row["lineage"],
        exceptions=exceptions,
        account=s.get("account"),
        calendarId=s.get("calendarId"),
        notification=item["notification"],
        completionLocal=item["trackCompletion"],
    )
    if not item.get("recurrence") and exceptions:
        effective = exceptions[0]["item"]
        info.update(
            kind=effective["kind"],
            title=effective["title"],
            notification=effective["notification"],
            completionLocal=effective["trackCompletion"],
        )
    if info["kind"] != "event":
        return dict(info, state="retain_local", reason="local_task")
    if item.get("recurrence") and any(
        not x["cancelled"] and x["item"]["kind"] != "event" for x in exceptions
    ):
        return dict(info, state="needs_review", reason="mixed_local_task_exception")
    if not item.get("recurrence") and any(x["cancelled"] for x in exceptions):
        return dict(info, state="cancelled_occurrence")
    try:
        changes = convert(item, row["cutoff"], exceptions)
    except (Failure, ValueError, OverflowError, KeyError, TypeError) as exc:
        reason, _, date = getattr(exc, "code", "date_or_rule_out_of_range").partition("@")
        return dict(info, state="needs_review", reason=reason, differenceDate=date or None)
    info.update(changes=changes, state="eligible")
    info["digest"] = cache.digest(info)
    info["operationId"] = str(uuid.uuid5(uuid.NAMESPACE_URL, "kuro-transfer:" + info["digest"]))
    return info


def preview(owner):
    with owner.store.connect() as db:
        db.execute("BEGIN")
        s = cache.state(db)
        mapped = {
            r["source"]: json.loads(r["payload"]) for r in db.execute("SELECT * FROM schedule_transfers")
        }
        peaks = [json.loads(r[0]) for r in db.execute("SELECT payload FROM schedule_google_events")]
        items = []
        for row in db.execute(
            "SELECT * FROM schedule_items WHERE cancelled=0 AND id NOT GLOB 'google-*' ORDER BY id"
        ):
            if row["id"] in mapped:
                continue
            try:
                info = source(db, row, s)
            except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
                info = dict(
                    source=row["id"],
                    revision=row["revision"],
                    title="本機安排",
                    state="needs_review",
                    reason="invalid_source_record",
                )
            if info["state"] == "eligible":
                info["possibleDuplicates"] = [
                    e["id"]
                    for e in peaks
                    if e.get("summary") == info["title"]
                    and (e.get("start", {}).get("date") or e.get("start", {}).get("dateTime", "")[:10])
                    == info["original"]["start"][:10]
                ]
                info["manifest"] = cache.digest(info)
            items.append(info)
        return dict(
            account=s.get("account"),
            calendarId=s.get("calendarId"),
            status=s["status"],
            items=items + list(mapped.values()),
        )


def save(db, r):
    db.execute(
        "UPDATE schedule_transfers SET active=?,payload=? WHERE source=?",
        (r["active"], encoded(r), r["source"]),
    )


def submit(owner, body):
    with owner.lock:
        current = preview(owner)
        s = owner.read()
        owner.target(s, body)
        if s["role"] not in ("writer", "owner"):
            raise Failure("read_only_calendar")
        chosen = body["selected"]
        if not isinstance(chosen, dict) or not chosen:
            raise Failure("selection_required")
        by_id = {r["source"]: r for r in current["items"]}
        with owner.store.connect(write=True) as db:
            for key, fingerprint in chosen.items():
                r = by_id.get(key)
                if not r or not fingerprint or r.get("manifest") != fingerprint:
                    raise Failure("preview_changed")
                if r["state"] != "eligible":
                    continue
                if not unchanged(db, r):
                    raise Failure("source_changed")
                remote = cache.digest([s["account"], s["calendarId"], r["operationId"]])
                r.update(active="local", state="pending", remote=remote, steps={}, approved=True)
                db.execute(
                    "INSERT INTO schedule_transfers VALUES(?,?,?,?,?,?)",
                    (key, s["account"], s["calendarId"], remote, "local", encoded(r)),
                )
        owner.recovery_due.set()
        owner.wake.set()
        return dict(state="submitted", selected=len(chosen))


def unchanged(db, r):
    row = db.execute("SELECT revision,cancelled FROM schedule_items WHERE id=?", (r["source"],)).fetchone()
    return bool(row and not row["cancelled"] and row["revision"] == r["revision"])


def command(owner, r, body):
    with owner.store.connect(write=True) as db:
        if not unchanged(db, r):
            # A queued step has never crossed the dispatch boundary. Preserve
            # any earlier ambiguous or applied operation for reconciliation.
            for op in [r["operationId"], *(x["operationId"] for x in r["steps"].values())]:
                row = db.execute(
                    "SELECT payload FROM schedule_google_operations WHERE id=?", (op,)
                ).fetchone()
                if row:
                    entry = json.loads(row[0])
                    if entry["state"] in ("queued", "retryable"):
                        entry.update(state="failed", reason="source_changed", applied=False)
                        db.execute(
                            "UPDATE schedule_google_operations SET payload=? WHERE id=?", (encoded(entry), op)
                        )
            changed = True
        else:
            changed = False
    if changed:
        raise Failure("source_changed")
    result = owner.mutate(dict(body, confirmed=True, account=r["account"], calendarId=r["calendarId"]))
    if result["state"] in ("unknown", "accepted", "queued", "retryable"):
        raise Failure("awaiting_receipt")
    if not result.get("applied") or result.get("readback") != "present":
        raise Failure(result.get("reason", "missing_readback"))
    return result


def instance(owner, r, date):
    item = r["original"]
    original = occurrence(item, day(date))["start"]
    tz = zone(owner.read()["timezone"] if item["allDay"] else item["timezone"])
    start = datetime.combine(day(date), time.min, tz)
    path = owner.google.events(r["calendarId"]) + "/" + segment(r["remote"]) + "/instances"
    queries = [dict(originalStart=start.isoformat() if item["allDay"] else original)]
    if item["allDay"]:
        queries.append(dict(timeMin=start.isoformat(), timeMax=(start + timedelta(days=1)).isoformat()))
    for query in queries:
        for page in owner.google.pages(path, query):
            for e in page.get("items", []):
                v = e.get("originalStartTime", {})
                if e.get("recurringEventId") == r["remote"] and (
                    v.get("date") == original
                    or (not item["allDay"] and v.get("dateTime") and aware(v["dateTime"]) == aware(original))
                ):
                    return e
    raise Failure("instance_not_available")


def process(owner, s):
    with owner.store.connect() as db:
        jobs = [
            json.loads(x[0])
            for x in db.execute(
                "SELECT payload FROM schedule_transfers WHERE account=? AND calendar=?",
                (s["account"], s["calendarId"]),
            )
        ]
    for r in jobs:
        if owner.stop_event.is_set():
            return
        if r["state"] not in ("pending", "waiting", "projecting"):
            continue
        try:
            master = command(
                owner, r, dict(action="create", operationId=r["operationId"], changes=r["changes"])
            )
            if master["eventId"] != r["remote"]:
                raise Failure("identity_mismatch")
            if not master.get("stateMatches"):
                raise Failure("master_changed")
            r["etag"] = master["event"]["etag"]
            for x in r["exceptions"]:
                if x["cancelled"] or x.get("reason") or not r["original"].get("recurrence"):
                    continue
                date = x["date"]
                # Completed-only occurrences retain their local audit without a remote edit.
                if not x.get("adjustDuration") and not x.get("exception"):
                    continue
                if date not in r["steps"]:
                    e = instance(owner, r, date)
                    r["steps"][date] = dict(
                        action="update",
                        operationId=str(uuid.uuid5(uuid.UUID(r["operationId"]), date)),
                        changes=fields(x["item"]),
                        scope="instance",
                        originalStartTime=e["originalStartTime"],
                        eventId=e["id"],
                        etag=e["etag"],
                    )
                    with owner.store.connect(write=True) as db:
                        save(db, r)
                receipt = command(owner, r, r["steps"][date])
                r.setdefault("stepEtags", {})[date] = receipt["event"]["etag"]
                if not receipt.get("stateMatches"):
                    raise Failure("exception_changed")
            r.update(state="projecting", reason="awaiting_projection")
        except Exception as exc:
            reason = exc.code if isinstance(exc, Failure) else "transfer_error"
            r.update(
                state="waiting"
                if reason
                in (
                    "awaiting_receipt",
                    "transport_or_response_unknown",
                    "rate_limited",
                    "authorization_expired",
                )
                else "needs_review",
                reason=reason,
            )
        with owner.store.connect(write=True) as db:
            save(db, r)


def finish(db, s):
    for row in db.execute(
        "SELECT payload FROM schedule_transfers WHERE account=? AND calendar=?",
        (s["account"], s["calendarId"]),
    ).fetchall():
        r = json.loads(row[0])
        if r["state"] != "projecting":
            continue
        master = db.execute(
            "SELECT payload FROM schedule_google_events WHERE id=?", (r["remote"],)
        ).fetchone()
        if not unchanged(db, r):
            r.update(state="needs_review", reason="source_changed")
        elif not master:
            r.update(state="needs_review", reason="remote_missing")
        else:
            event = json.loads(master[0])
            from .calendar_service import matches as matches_changes

            if not matches_changes(event, r["changes"]):
                r.update(state="needs_review", reason="remote_changed")
                save(db, r)
                continue
            if not event.get("recurrence"):
                key = "google-" + cache.digest([r["account"], r["calendarId"], r["remote"]])
                if not db.execute("SELECT 1 FROM schedule_occurrences WHERE item_id=?", (key,)).fetchone():
                    continue
            # A moved exception must be present in the durable feed even
            # outside the currently expanded range.
            mismatch = None
            for date, step in r["steps"].items():
                saved = db.execute(
                    "SELECT payload FROM schedule_google_events WHERE id=?", (step["eventId"],)
                ).fetchone()
                if not saved:
                    mismatch = "exception_missing"
                    break
                current = json.loads(saved[0])
                if current.get("recurringEventId") != r["remote"] or not matches_changes(
                    current, step["changes"]
                ):
                    mismatch = "exception_changed"
                    break
                # Prove this exception can be projected even if it moved outside
                # the active window. The same transaction publishes the switch.
                cache.project(db, s, current)
                r["stepEtags"][date] = current["etag"]
            if mismatch:
                r.update(state="needs_review", reason=mismatch)
                save(db, r)
                continue
            r.update(
                active="google", state="transferred", reason="readback_and_projection", etag=event["etag"]
            )
        save(db, r)


def compare(owner, key, *, rollback=False):
    with owner.lock:
        with owner.store.connect() as db:
            row = db.execute("SELECT payload FROM schedule_transfers WHERE source=?", (key,)).fetchone()
        if not row:
            raise Failure("mapping_missing")
        r = json.loads(row[0])
        owner.target(owner.read(), r)
        try:
            current = owner.google.get(r["calendarId"], r["remote"])
        except Failure as exc:
            if exc.status not in (404, 410):
                raise
            current = None
        missing = not current or current.get("status") == "cancelled"
        result = dict(
            source=key,
            changed=missing or current.get("etag") != r.get("etag"),
            remote={"status": "remote_missing"} if missing else cache.public(owner.read(), current),
            local=r["original"],
        )
        result["localExceptions"] = r["exceptions"]
        result["remoteExceptions"] = {}
        for date, step in r["steps"].items():
            try:
                instance_now = None if missing else owner.google.get(r["calendarId"], step["eventId"])
            except Failure as exc:
                if exc.status not in (404, 410):
                    raise
                instance_now = None
            if not instance_now or instance_now.get("status") == "cancelled":
                result["remoteExceptions"][date] = {"status": "remote_missing"}
                result["changed"] = True
            else:
                result["remoteExceptions"][date] = cache.public(owner.read(), instance_now)
                result["changed"] |= instance_now.get("etag") != r.get("stepEtags", {}).get(date)
        if rollback:
            if r["active"] != "google":
                raise Failure("not_transferred")
            r.update(
                active="local",
                state="rolled_back",
                reason="local_display_restored",
                remoteChanged=result["changed"],
            )
            with owner.store.connect(write=True) as db:
                save(db, r)
        return result


def approved_source(db, operation):
    for row in db.execute("SELECT payload FROM schedule_transfers WHERE active='local'"):
        r = json.loads(row[0])
        ids = [r["operationId"]] + [x["operationId"] for x in r["steps"].values()]
        if operation in ids:
            return (
                r.get("approved") and r["state"] in ("pending", "waiting", "projecting") and unchanged(db, r)
            )
    return True


def reminder_history(db, item_id, date, item):
    """Keep handled local occurrences handled after switching either direction."""
    g = item.get("google")
    if g:
        row = db.execute(
            """SELECT source FROM schedule_instance_metadata WHERE projection=? AND original=? AND local_date=?""",
            (item_id, item.get("localSlot"), date),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT m.projection FROM schedule_instance_metadata m JOIN schedule_transfers t ON t.source=m.source
            WHERE m.source=? AND m.local_date=? AND t.active='local' AND json_extract(t.payload,'$.state')='rolled_back'""",
            (item_id, date),
        ).fetchone()
    if not row:
        return None
    old = row[0]
    handled = db.execute(
        """SELECT 1 FROM schedule_notification_deliveries WHERE item_id=? AND original_date=?
                          AND state IN ('delivered','dismissed','dispatching','unknown')""",
        (old, date),
    ).fetchone()
    if handled:
        return "handled"
    snooze = db.execute(
        "SELECT MAX(snooze_until) FROM schedule_notification_deliveries WHERE item_id=? AND original_date=?",
        (old, date),
    ).fetchone()
    return snooze[0] if snooze else None

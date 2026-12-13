"""Extractive episodic context. Keep speakers and source offsets attached to every excerpt."""

import re
from .character_memory_retriever import keyword_terms


def owner_only(message):
    return bool(message.get("central_grant") or message.get("memory_excluded")) or "experience_refs" in message


def history_title(first, title):
    # An automatic title is a copy of the first human message. Never attach it
    # to a different scope or propagate an owner-only statement via a later hit.
    if first and (owner_only(first) or first.get("project_id")):
        return ""
    return title


def _turn_episodes(messages, *, legacy=False):
    """Pair completed turns. Legacy adjacency is conversation evidence of unknown completion."""
    pending = None
    for index, message in enumerate(messages):
        if message.get("role") in {"human", "user"}:
            pending = (index, message)
            continue
        if not pending or message.get("role") not in {"ai", "assistant"}:
            pending = None
            continue
        first, human = pending
        pending = None
        # Exclude protected messages before extraction, including *interior*
        # turns of a continuation. A reply may have references without a grant.
        if (owner_only(human) or owner_only(message)
                or human.get("project_id", "") != message.get("project_id", "")):
            continue
        identity = human.get("turn_id", "")
        if identity:
            if identity != message.get("turn_id") or message.get("completion") not in {
                "complete",
                "legacy_unknown",
            }:
                continue
        elif not legacy:
            continue
        # The next question is unknown at write time. Early compression
        # dropped facts in the middle and split decimals, URLs and names.
        # Excerpt only after retrieval; preserve the speaker boundaries.
        fragments = []
        for role, source in (("user", human), ("assistant claim", message)):
            content = source.get("content")
            if isinstance(content, str) and content.strip():
                fragments.append(role + ": " + " ".join(content.split()))
        if len(fragments) == 2:
            yield (
                index,
                {
                    "role": "episode",
                    "content": "\n".join(fragments),
                    "timestamp": human.get("timestamp", ""),
                    "turn_id": identity,
                    "project_id": human.get("project_id", ""),
                    "source_span": [first, index],
                    "completion": message.get("completion") or "legacy_unknown",
                    "source_times": [human.get("timestamp"), message.get("timestamp")],
                    "summary_version": 3,
                },
            )


def episode_messages(messages, *, legacy=False):
    """Ground an explicit continuation in its immediately preceding completed turn."""
    previous = None
    for index, episode in _turn_episodes(messages, legacy=legacy):
        current = episode
        start = current["source_span"][0]
        query = messages[start].get("content", "").strip()
        continuation = re.match(
            r"^(?:那後來|那後續|後來呢|接著呢|那個呢|然後呢|それから|その後|what happened next|and then|what about that)",
            query,
            re.I,
        )
        if (
            continuation
            and previous
            and start == previous["source_span"][-1] + 1
            and current["project_id"] == previous["project_id"]
            and previous["turn_id"]
            and current["turn_id"]
        ):
            episode = dict(
                current,
                content=previous["content"] + "\n" + current["content"],
                source_span=[previous["source_span"][0], index],
                source_turns=[previous["turn_id"], current["turn_id"]],
                source_times=previous["source_times"] + current["source_times"],
                summary_version=4,
            )
        yield index, episode
        previous = current

def _focus(text, words, limit):
    if len(text) <= limit:
        return text
    lowered = text.lower()
    match = next((i for word in words if (i := lowered.find(word)) >= 0), 0)
    start = max(0, min(match - limit // 3, len(text) - limit + 2))
    prefix = "… " if start else ""
    end = start + limit - len(prefix)
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end - len(suffix)].strip() + suffix


def excerpt_episode(content, query, limit):
    """Retain speaker labels and a query-centred window for every source.

    Only projection-generated newlines delimit speakers. Redistribution lets a
    short question keep its entire text and leaves the remainder to the reply.
    A continuation may include two pairs. Each source has its own window.
    """
    if len(content) <= limit:
        return content
    lines = content.split("\n")
    if len(lines) not in (2, 4):
        return content
    labels = ["user: ", "assistant claim: "] * (len(lines) // 2)
    if any(not line.startswith(label) for label, line in zip(labels, lines)):
        return content
    texts = [line[len(label):] for label, line in zip(labels, lines)]
    room = limit - sum(map(len, labels)) - (len(lines) - 1)
    if room < 3 * len(lines):
        return content
    words = sorted(keyword_terms(query), key=lambda t: (-len(t), t))
    windows = [""] * len(texts)
    for order, i in enumerate(sorted(range(len(texts)), key=lambda k: len(texts[k]))):
        budget = room // (len(texts) - order)
        windows[i] = _focus(texts[i], words, budget)
        room -= len(windows[i])
    return "\n".join(label + window for label, window in zip(labels, windows))

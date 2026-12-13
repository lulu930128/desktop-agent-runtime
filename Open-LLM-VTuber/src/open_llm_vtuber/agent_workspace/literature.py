"""Metadata and abstracts from fixed public APIs. Never dereference returned links."""
from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import html
import math
import re
import time
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from .store import WorkError, stamp

ENDPOINTS = {
    "arxiv": "https://export.arxiv.org/api/query",
    "openalex": "https://api.openalex.org/works",
    "crossref": "https://api.crossref.org/works",
}
INTERVAL = {"arxiv": 3.0, "crossref": 1.0, "openalex": .1}
ATOM = "{http://www.w3.org/2005/Atom}"


def text(value):
    if not isinstance(value, str):
        return ""
    return " ".join(html.unescape(re.sub(r"<[^<>]+>", " ", value)).split())


def params(source, query, focus=""):
    if source == "arxiv":
        if focus:
            facets = " OR ".join(f'all:"{term}"' for term in dict.fromkeys(focus.split()))
            expression = f'all:"{query}" AND ({facets})'
        else:
            expression = " AND ".join(f'all:"{term}"' for term in query.split())
        return dict(search_query=expression, max_results=10, sortBy="relevance")
    query = (query + " " + focus).strip()
    if source == "openalex":
        return {"search":query, "per_page":10, "filter":"has_abstract:true,is_retracted:false",
                "select":"id,doi,title,publication_date,authorships,abstract_inverted_index"}
    return {"query.bibliographic":query, "rows":10, "filter":"has-abstract:true",
            "select":"DOI,title,author,published,abstract"}


def entry(source, identifier, title, authors, date, abstract, doi=""):
    title = text(title)
    authors = [text(a) for a in authors if text(a)]
    if not title or not identifier:
        return None
    if source == "arxiv":
        if not re.fullmatch(r"(?:[a-z.-]+/[0-9]{7}|[0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?", identifier, re.I):
            return None
        url = "https://arxiv.org/abs/" + identifier
    elif source == "openalex":
        if not re.fullmatch(r"W\d+", identifier):
            return None
        url = "https://openalex.org/" + identifier
    else:
        url = ""
    if not isinstance(doi, str) or not re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", doi):
        doi = ""
    if doi:
        url = "https://doi.org/" + quote(doi, safe="/():-._")
    if not url:
        return None
    abstract = text(abstract)
    return dict(ref=("doi:" + doi.lower() if doi else source + ":" + identifier), source=source, id=identifier,
                title=title, authors=authors, date=text(date), url=url, abstract=abstract,
                level="abstract" if abstract else "metadata")


def parse(source, response):
    if source == "arxiv":
        xml = response.content
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise WorkError("paper_xml_invalid")
        for row in ElementTree.fromstring(xml).findall(ATOM + "entry"):
            uid = (row.findtext(ATOM+"id") or "").split("/abs/")[-1]
            yield entry(source, uid, row.findtext(ATOM+"title"),
                        [a.findtext(ATOM+"name") for a in row.findall(ATOM+"author")],
                        row.findtext(ATOM+"published"), row.findtext(ATOM+"summary"),
                        row.findtext("{http://arxiv.org/schemas/atom}doi") or "")
    elif source == "openalex":
        for row in response.json()["results"]:
            words = [(pos, word) for word, positions in (row.get("abstract_inverted_index") or {}).items()
                     for pos in positions if type(pos) is int]
            abstract = " ".join(word for pos, word in sorted(words))
            yield entry(source, row["id"].rsplit("/", 1)[-1], row.get("title"),
                        [(a.get("author") or {}).get("display_name") for a in row.get("authorships", [])],
                        row.get("publication_date"), abstract,
                        (row.get("doi") or "").removeprefix("https://doi.org/"))
    else:
        for row in response.json()["message"]["items"]:
            date = (row.get("published", {}).get("date-parts") or [[]])[0]
            yield entry(source, row.get("DOI"), (row.get("title") or [""])[0],
                        [a.get("name") or " ".join(a.get(k, "") for k in ("given", "family"))
                         for a in row.get("author", [])], "-".join(map(str, date)), row.get("abstract"), row.get("DOI"))


class Papers:
    def __init__(self, cooldowns=None):
        self.locks = {key: asyncio.Lock() for key in ENDPOINTS}
        self.after = {}
        self.cooldowns = dict(cooldowns or {})
        self.spacing = dict(INTERVAL)
        self.client = httpx.AsyncClient(timeout=30, follow_redirects=False,
                                        headers={"User-Agent":"Kuro-Research/1.0 (personal research)"})

    async def close(self):
        await self.client.aclose()

    async def _get(self, source, query, focus, evidence):
        # One in-flight request per public source. A provider asking us to back
        # off must not hold another author's work behind that entire cooldown.
        async with self.locks[source]:
            if self.cooldowns.get(source, 0) > stamp():
                return None
            await asyncio.sleep(max(0, self.after.get(source, 0)-time.monotonic()))
            evidence["sent"] = stamp()
            try:
                response = await self.client.get(ENDPOINTS[source], params=params(source, query, focus))
                self._cooldown(source, response)
                return response
            finally:
                # A slow TLS setup can put two server arrivals in the same
                # window even when our client starts were a second apart.
                self.after[source] = time.monotonic() + self.spacing[source]

    def _cooldown(self, source, response):
        retry = response.headers.get("retry-after")
        if source == "crossref":
            rate = response.headers.get("x-rate-limit-limit", "")
            interval = response.headers.get("x-rate-limit-interval", "")
            if re.fullmatch(r"[1-9]\d*", rate) and re.fullmatch(r"\d+(?:\.\d+)?s", interval):
                seconds = float(interval[:-1]) / int(rate)
                if seconds > 0 and math.isfinite(seconds):
                    self.spacing[source] = seconds
            if response.status_code == 429 and not retry:
                # List rate in the public pool is 1/s. Crossref asks clients
                # to pause and resume more slowly when no reset is supplied.
                retry = str(math.ceil(2 * self.spacing[source]))
        if response.status_code == 429 and source == "openalex":
            try:
                if response.json().get("reason") == "daily_budget":
                    retry = response.headers.get("x-ratelimit-reset") or retry
            except (ValueError, AttributeError):
                pass
        if not retry:
            return
        try:
            until = (stamp() + int(retry) * 1000 if retry.isdigit()
                     else int(parsedate_to_datetime(retry).timestamp() * 1000))
        except (ValueError, TypeError, OverflowError, OSError):
            return
        if stamp() < until < 253402300800000:
            self.cooldowns[source] = max(self.cooldowns.get(source, 0), until)

    async def search(self, query, source, index=0, *, focus="", preferred=""):
        # Only an English subject phrase leaves the host. A private prompt, a retrieved
        # URL, an abstract, a note, a path or user-supplied endpoint is never the request.
        validate_keywords(query)
        if focus:
            validate_keywords(focus)
        # Older checkpoints did not specify a discipline. Keep their source order.
        order = list(ENDPOINTS)
        i = index % len(order)
        if source != "auto":
            order = [source]
        elif preferred in ENDPOINTS:
            order = [preferred] + [s for s in ("arxiv", "crossref", "openalex") if s != preferred]
        else:
            order = order[i:] + order[:i]
        attempts = []
        variants = [(s, f) for s in order for f in ([focus, ""] if s == "arxiv" and focus else [focus])]
        for selected, terms in variants:
            if selected == "arxiv" and not terms and focus and attempts[-1].get("error") != "paper_no_matches":
                continue
            start = stamp()
            evidence = dict(source=selected, started=start, query=query, focus=terms)
            attempts.append(evidence)
            try:
                response = await self._get(selected, query, terms, evidence)
                if self.cooldowns.get(selected, 0) > stamp():
                    evidence["retryAt"] = self.cooldowns[selected]
                if response is None:
                    evidence.update(error="paper_source_cooling", received=stamp())
                    continue
                evidence.update(http=response.status_code, received=stamp())
                if response.status_code != 200:
                    evidence["error"] = "paper_http_" + str(response.status_code)
                    continue
                items = {item["ref"]:item for item in parse(selected, response) if item}
                evidence["count"] = len(items)
                if items:
                    return dict(query=query, focus=terms, items=list(items.values()), attempts=attempts, retrieved=stamp())
                evidence["error"] = "paper_no_matches"
            except (httpx.HTTPError, ElementTree.ParseError, KeyError, IndexError, AttributeError, TypeError, ValueError):
                evidence.update(error="paper_read_failed", received=stamp())
        return dict(query=query, items=[], attempts=attempts, error=attempts[-1]["error"])


# Keep the keyword grammar portable to provider JSON schema implementations.
KEYWORDS = r"[A-Za-z][A-Za-z0-9-]*( [A-Za-z0-9-]+)*"


def validate_keywords(query):
    from ..mcpp.privacy import safe_text
    if (not isinstance(query, str) or not re.fullmatch(KEYWORDS, query)
            or re.search(r"\d{7}|\b(?:token|secret|password|key|user|system)\b.*\b(?:is|equals)\b", query, re.I)
            or safe_text(query) != query):
        raise WorkError("invalid_public_keywords")

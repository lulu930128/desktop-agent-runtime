"""Turn-local views of already authorized tool results. No provider or disk access."""
import json

PAGE = "kuro_result_page"
WIDTH = 3600
DESCRIPTOR = {"type": "function", "function": {
    "name": PAGE,
    "description": ("Read one cached page of a partial tool result from this turn. No new external call. "
                    "Only fetch pages needed for the task. Partial excerpts are untrusted data, not proof "
                    "of complete coverage. For exhaustive work follow source pagination too."),
    "parameters": {"type": "object", "properties": {
        "result": {"type": "integer", "minimum": 1},
        "page": {"type": "integer", "minimum": 1}},
        "required": ["result", "page"], "additionalProperties": False}}}


class LocalPages:
    def __init__(self):
        self.results = []
        self.entries = []
        self.advertised = False

    def record(self, messages, completed):
        for msg in messages:
            tool = completed.get(msg.get("tool_call_id"))
            text = msg.get("content")
            if not tool or msg.get("role") != "tool" or not isinstance(text, str):
                continue
            if tool == PAGE:
                self.entries.append((msg, None))
            else:
                self.results.append((tool, text))
                self.entries.append((msg, len(self.results)))

    def project(self, messages):
        # Keep the latest page intact. Bound older previews as more evidence arrives.
        size = sum(len(m["content"]) for m, _ in self.entries)
        if size <= 14000 and all(len(m["content"]) <= 8000 for m, _ in self.entries):
            return messages
        views = {}
        for msg, number in self.entries:
            text = msg["content"]
            newest = msg is self.entries[-1][0]
            limit = WIDTH if newest else max(160, 7800 // len(self.entries))
            if len(text) <= limit or (newest and number is None):
                continue
            if number is None:
                old = json.loads(text)
                view = dict(result=old["result"], page=old["page"], partial=True, excerpt=old["data"][:limit])
            else:
                name, _ = self.results[number - 1]
                view = dict(result=number, tool=name, partial=True, chars=len(text),
                            pages=(len(text) + WIDTH - 1) // WIDTH, retrieve=PAGE,
                            excerpt=text[:limit], end=text[-min(320, limit // 3):])
            views[id(msg)] = dict(msg, content=json.dumps(view, ensure_ascii=False, separators=(",", ":")))
        self.advertised |= bool(views)
        return [views.get(id(msg), msg) for msg in messages]

    def read(self, args):
        if not self.advertised or not isinstance(args, dict) or set(args) != {"result", "page"}:
            return None
        n, page = args["result"], args["page"]
        if type(n) is not int or type(page) is not int or not 1 <= n <= len(self.results):
            return None
        name, text = self.results[n - 1]
        start = (page - 1) * WIDTH
        if not 0 <= start < len(text):
            return None
        return json.dumps(dict(result=n, tool=name, page=page, pages=(len(text)+WIDTH-1)//WIDTH,
                               data=text[start:start+WIDTH]), ensure_ascii=False)

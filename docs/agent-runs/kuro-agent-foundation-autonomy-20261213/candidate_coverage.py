"""Diagnostic first-stage ranking on public development dialogue only.

Compare exact vs indexed semantic search and individual turns vs paired
episodes. The disposable owner and models receive no gold labels.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from memory_bench import WORK, PREVIOUS, LLM


def inspect(sample, encoder):
    import numpy as np
    from contextlib import closing
    from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

    actor, convo = sample["sample_id"], sample["conversation"]
    directory = Path("chat_history") / actor
    directory.mkdir(parents=True)
    for session, turns in convo.items():
        if not re.fullmatch(r"session_\d+", session):
            continue
        rows = []
        for i, turn in enumerate(turns):
            user = turn["speaker"] == convo["speaker_a"]
            rows.append(dict(role="human" if user else "ai",
                             content=turn["speaker"] + ": " + turn["text"],
                             turn_id=f"{session}-{i if user else i - 1}",
                             completion="received" if user else "complete",
                             timestamp=convo.get(session + "_date_time", "")))
        (directory / (session + ".json")).write_text(json.dumps(rows), encoding="utf-8")
    index = ConversationHistoryIndex()
    index.sync(actor)
    with closing(index._connect()) as db:
        rows = list(db.execute(
            "SELECT m.history_uid,m.message_index,m.role,m.content,m.message_id,"
            "json_extract(m.message_json,'$.source_span') span,v.vector "
            "FROM conversation_messages m LEFT JOIN semantic_vectors v ON v.id=m.message_id AND v.owner=m.conf_uid "
            "WHERE m.conf_uid=? ORDER BY m.message_id", (actor,)))
    identities = {row["message_id"]: i for i, row in enumerate(rows)}
    pieces = []
    vectors = [None] * len(rows)
    for i, row in enumerate(rows):
        session = convo[row["history_uid"]]
        span = json.loads(row["span"]) if row["span"] else [row["message_index"]]
        pieces.append([session[n]["dia_id"] for n in range(span[0],span[-1]+1)])
        if row["vector"]:
            vectors[i] = np.frombuffer(row["vector"], dtype="<f4")
    standalone = sorted((i for i,v in enumerate(vectors) if v is None), key=lambda i:len(rows[i]["content"]))
    for offset in range(0,len(standalone),16):
        batch = standalone[offset:offset+16]
        output = encoder.encode([rows[i]["content"] for i in batch])
        for i, values in zip(batch,output):
            vectors[i] = values
    questions = [q["question"] for q in sample["qa"]]
    dense = np.concatenate([encoder.encode(questions[i:i+8]) for i in range(0,len(questions),8)]) @ np.stack(vectors).T
    scores = {}
    for mode in ("fts","vector"):
        index.retrieval_mode = mode
        scores[mode] = np.zeros_like(dense)
        for i,query in enumerate(questions):
            values = index._query_scores(actor,query,"","","",set(),rerank=4)
            for identity, value in values.items():
                scores[mode][i,identities[identity]] = value
    target = WORK / ("candidates-" + actor + ".npz")
    np.savez_compressed(target, **scores, dense=dense, pieces=np.array([",".join(row) for row in pieces]))
    print(actor,dense.shape,len(standalone),flush=True)


if __name__ == "__main__":
    corpus = (WORK / "locomo10.json").read_bytes()
    assert hashlib.sha256(corpus).hexdigest() == json.loads((PREVIOUS / "PublicFinal.json").read_bytes())["corpus_sha256"]
    os.environ.update(KURO_MEMORY_ENCODER_DIR=str(LLM / "cache/companion-e8f8c211"),
                      KURO_MEMORY_ENCODER_THREADS="1",KURO_MEMORY_RERANKER_DIR="")
    start = time.monotonic()
    initial = Path.cwd()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        try:
            os.chdir(tmp)
            os.environ["KURO_MEMORY_ROOT"] = str(Path(tmp)/"memory")
            from open_llm_vtuber.memory_semantics import local_encoder
            encoder = local_encoder()
            assert encoder
            from historical_projection import projection
            with projection():
                for sample in json.loads(corpus)[:3]:
                    inspect(sample,encoder)
        finally:
            os.chdir(initial)
    print(round(time.monotonic()-start,3))

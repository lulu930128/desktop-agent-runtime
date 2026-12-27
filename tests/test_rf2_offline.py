"""RF2 AC10 local-only fixtures. Run under ProjectTestTemp with root and VT/src on PYTHONPATH.

py -3.12 -B tests/test_rf2_offline.py --usage --docker --onnx
--usage explicitly samples retained counts and durations, never source text.
"""

import asyncio
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter
import unittest
from unittest.mock import patch

from kuro_launcher.agent_work_contract import SPACE_ACTORS
from open_llm_vtuber.agent_workspace import lab_runner, store
from open_llm_vtuber import memory_semantics as vectors


ROOT = Path(__file__).resolve().parents[1]
VT = ROOT / "Open-LLM-VTuber"
SEED = 20261227


def digest(data):
    return sha256(data).hexdigest()


def usage():
    """Stock is not throughput. Lab reservation and result share the same stamp."""

    def read(path):
        return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))

    with read(ROOT / "local_state/agent-work/workspace.sqlite3") as db:
        db.row_factory = sqlite3.Row

        def rows(sql):
            return [dict(row) for row in db.execute(sql)]

        db.execute("BEGIN")
        result = dict(
            completed=rows("""
                SELECT s.actor, count(distinct j.id) as jobs, min(j.created) as first_created,
                  max(j.updated) as last_updated, sum(s.finished-s.started) as step_ms
                FROM jobs j JOIN steps s ON j.id=s.job
                WHERE j.mode='explore' AND j.state='completed' AND s.state='done'
                GROUP BY s.actor"""),
            inference=rows("""
                SELECT json_extract(c.result,'$.phase') as phase, count(*) as calls,
                  sum(json_extract(c.result,'$.end')-json_extract(c.result,'$.start')) as elapsed_ms,
                  sum(json_extract(c.result,'$.tokens')) as tokens,
                  count(*)-count(json_extract(c.result,'$.tokens')) as unknown_tokens
                FROM commands c JOIN jobs j ON j.id=json_extract(c.result,'$.job')
                WHERE c.operation GLOB 'life:use:*' AND json_extract(c.result,'$.model') IS NOT NULL
                  AND j.mode='explore' AND j.state='completed' GROUP BY phase"""),
            experiments=rows("""
                SELECT json_extract(i.result,'$.actor') as actor,
                  count(*) as reserved, count(r.operation) as receipts,
                  sum(json_extract(r.result,'$.ok')=1) as successful,
                  sum(json_extract(r.result,'$.reason')='lab_unavailable_or_invalid_project') as unavailable,
                  count(json_extract(r.result,'$.exit')) as exits
                FROM commands i LEFT JOIN commands r ON r.operation='personal:'||i.digest
                WHERE i.operation GLOB 'lab-run:*' GROUP BY actor"""),
        )
    for index in ("character_memory", "conversation_history"):
        with read(VT / "memories" / (index + ".sqlite3")) as db:
            db.row_factory = sqlite3.Row
            result[index] = rows("""
                SELECT revision,length(vector) as bytes,count(*) as vectors,
                  count(distinct owner) as owners
                FROM semantic_vectors GROUP BY revision,length(vector)""")
    return result


@dataclass(frozen=True)
class Candidate:
    job: str
    operation: str
    actor: str
    scope: str
    revision: int
    source_hash: str
    model: str
    output_hash: str


def check_fixture(current, returned, data, *, withdrawn=False):
    # The expected digest comes from independent local recomputation. This
    # fixture only validates a comparison and never publishes remote results.
    return (
        current is not None and not withdrawn and current == returned and current.output_hash == digest(data)
    )


class Offline(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == "nt", "uses Windows pinned project directories")
    async def test_stale_after_dispatch_never_publishes(self):
        actor, role = next(iter(SPACE_ACTORS.items()))
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=root):
            project = Path(root) / role / "Projects" / "fixture"
            project.mkdir(parents=True)
            (project.parent.parent / ".actor-id").write_text(actor)
            path = project / "entry.txt"
            path.write_bytes(b"original")
            payload = b"synthetic"
            current = Candidate(
                "job", "op", actor, "fixture", 1, digest(path.read_bytes()), "v1", digest(payload)
            )
            returned = current

            async def late_reply(_):
                nonlocal current
                path.write_bytes(b"changed")
                current = replace(current, revision=2, source_hash=digest(path.read_bytes()))
                return dict(exit=0, log="", files={"value.txt": "c3ludGhldGlj"})

            def guard():
                if not check_fixture(current, returned, payload):
                    return "revision_conflict"

            with patch.object(lab_runner, "sandbox", late_reply):
                result = await lab_runner.execute(actor, "fixture", "true", guard)
            self.assertEqual(result["reason"], "revision_conflict")
            self.assertEqual(path.read_bytes(), b"changed")
            self.assertFalse((project / "Runs").exists())

    def test_changed_input_or_artifact(self):
        data = b"fixed"
        request = Candidate("job", "op", "Kuro", "project:A", 2, digest(b"x"), "v1", digest(data))
        self.assertTrue(check_fixture(request, request, data))
        self.assertFalse(check_fixture(None, request, data))
        self.assertFalse(check_fixture(request, request, data, withdrawn=True))
        self.assertFalse(check_fixture(request, request, data[:-1]))
        for name in vars(request):
            with self.subTest(name=name):
                changed = replace(request, **{name: 3 if name == "revision" else "other"})
                self.assertFalse(check_fixture(changed, request, data))

    def test_unknown_cannot_reserve_again(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "work.db"
            operation = "personal:" + digest(b"fixture")
            with closing(store.Journal(path)) as journal:
                journal.reserve_personal(operation)
            with closing(store.Journal(path)) as journal:
                receipt = journal.receipt(operation)["receipt"]
                self.assertEqual(receipt["reason"], "personal_result_unknown")
                with self.assertRaises(sqlite3.IntegrityError):
                    journal.reserve_personal(operation)
                self.assertEqual(receipt, journal.receipt(operation)["receipt"])


def elapsed(start):
    return round((perf_counter() - start) * 1000, 3)


def benchmark_vectors(root, count):
    import numpy as np
    import onnxruntime
    import tokenizers

    path = VT / "models/retrieval/companion-e8f8c211"
    started = perf_counter()
    model = vectors.LocalEncoder(path / "model_quint8_avx2.onnx", path / "tokenizer.json")
    result = dict(
        load_ms=elapsed(started),
        revision=model.revision,
        numpy=np.__version__,
        onnx=onnxruntime.__version__,
        tokenizer=tokenizers.__version__,
        threads=model.session.get_session_options().intra_op_num_threads,
        runs=[],
    )
    topics = [
        "dolphins swimming in warm tropical water",
        "yellow cargo train at the station",
        "quantum computers with superconducting circuits",
        "digital cameras in sports photography",
    ]
    randomizer = random.Random(SEED)
    docs = topics + [
        f"synthetic sample {i} {randomizer.randrange(10**6)}" for i in range(count - len(topics))
    ]
    result["rows"] = len(docs)
    reference = None
    expected = {}
    for run, batch in enumerate((1, 8, 8, 1, 1, 8, 8, 1)):
        start = perf_counter()
        payload = json.dumps(docs).encode()
        source = json.loads(payload)
        pack = elapsed(start)
        compute = perf_counter()
        values = np.vstack([model.encode(source[i : i + batch]) for i in range(0, len(source), batch)])
        encode = elapsed(compute)
        verify = perf_counter()
        if values.shape != (len(docs), 384) or not np.isfinite(values).all():
            raise ValueError("incomplete vectors")
        if reference is None:
            reference = values
        diff = np.abs(values - reference)
        actor = list(SPACE_ACTORS)[(run // 2) % 2]
        output = values.tobytes()
        receipt = Candidate(
            "fixture",
            f"{actor}-batch-{batch}",
            actor,
            "synthetic",
            1,
            digest(payload),
            model.revision,
            digest(output),
        )
        original = expected.setdefault(receipt.operation, receipt)
        if not check_fixture(original, receipt, output):
            raise ValueError("same batch recomputation mismatch")
        validation = elapsed(verify)
        write = perf_counter()
        with closing(sqlite3.connect(root / f"vectors-{run}.db")) as db:
            vectors.vector_schema(db)
            with db:
                for i, vector in enumerate(values):
                    vectors.put_vector(db, actor, str(i), model, vector)
        rebuild = elapsed(start)
        write_ms = elapsed(write)
        with closing(sqlite3.connect(root / f"vectors-{run}.db")) as db:
            ranks = []
            for query in topics:
                scores = vectors.vector_hits(db, actor, model, query, -1, len(docs))
                ranks.append(sorted(scores, key=scores.get, reverse=True)[:3])
            if any(row[0] != str(i) for i, row in enumerate(ranks)):
                raise ValueError("unexpected top hit")
            other = next(key for key in SPACE_ACTORS if key != actor)
            if vectors.vector_hits(db, other, model, topics[0], -1, len(docs)):
                raise ValueError("cross actor hit")
        result["runs"].append(
            dict(
                batch=batch,
                serialize_ms=pack,
                encode_ms=encode,
                validation_ms=validation,
                write_ms=write_ms,
                rebuild_ms=rebuild,
                with_recall_ms=elapsed(start),
                max_abs=float(diff.max()),
                min_cosine=float((values * reference).sum(axis=1).min()),
                ranks=ranks,
                comparison=vars(receipt),
                recomputed=original is not receipt,
            )
        )
    result["summary"] = {
        batch: {
            key: median(r[key] for r in result["runs"] if r["batch"] == batch)
            for key in ("encode_ms", "rebuild_ms", "with_recall_ms")
        }
        for batch in (1, 8)
    }
    result["top3_matches"] = sum(
        a == b for a, b in zip(result["runs"][0]["ranks"], result["runs"][1]["ranks"])
    )
    result["queries"] = len(topics)
    return result


async def benchmark_lab(root):
    image = subprocess.check_output(
        [*lab_runner.DOCKER, "image", "inspect", lab_runner.IMAGE, "--format", "{{.Id}}"],
        text=True,
        timeout=10,
    ).strip()
    path = root / "journal.db"

    async def exercise(actor, role, n, journal):
        folder = root / role
        project = folder / "Projects" / "test"
        project.mkdir(parents=True)
        (folder / ".actor-id").write_text(actor)
        source = f"""import random,time
start=time.perf_counter()
r=random.Random({SEED})
value=sum(r.getrandbits(16) for _ in range({n}))
open('out/result.txt','w').write(str(value))
print((time.perf_counter()-start)*1000)
""".encode()
        revision = digest(source)
        entry = "main_" + revision[:16] + ".py"
        (project / entry).write_bytes(source)
        operation = "personal:" + digest(actor.encode() + source)
        ref = dict(actor=actor, project="test", job="fixture-" + actor, seq=1)
        started = perf_counter()
        journal.reserve_personal(operation, experiment=ref)
        result = await lab_runner.execute(
            actor,
            "test",
            "python " + entry,
            lambda: None,
            expected_source=revision,
            job=ref["job"],
            operation=operation,
            checkpoint=journal.checkpoint_lab,
        )
        if not result["ok"]:
            raise ValueError(result["reason"])
        # Simulate a lost reply after publishing. Look up the original operation on restart.
        return dict(
            operation=operation,
            n=n,
            actor=actor,
            input_hash=revision,
            guest_ms=float(result["result"]),
            published_ms=elapsed(started),
        )

    started = perf_counter()
    with patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(root)):
        with closing(store.Journal(path)) as journal:
            runs = await asyncio.gather(
                *(
                    exercise(actor, role, 100000 * (i + 1), journal)
                    for i, (actor, role) in enumerate(SPACE_ACTORS.items())
                )
            )
        with closing(store.Journal(path)) as journal:
            for row in runs:
                op = row["operation"]
                saved = journal.receipt(op)["receipt"]
                journal.reconcile_lab(op)
                if not saved.get("recovered") or saved != journal.receipt(op)["receipt"]:
                    raise ValueError("failed reconciliation")
                output = root / SPACE_ACTORS[row["actor"]] / saved["outputs"]
                actual = (output / "result.txt").read_bytes()
                randomizer = random.Random(SEED)
                expected = str(sum(randomizer.getrandbits(16) for _ in range(row["n"]))).encode()
                if actual != expected or len(list(output.parent.glob(".manifest-*.json"))) != 1:
                    raise ValueError("invalid experiment")
                row.update(output_hash=digest(actual), manifest=saved["manifestHash"], recovered=True)
    return dict(image=image, through_readback_ms=elapsed(started), runs=runs)


if __name__ == "__main__":
    root = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
    if root.parent != ROOT / "temp" or not root.is_dir():
        raise RuntimeError("ProjectTestTemp required")
    report = dict(
        timestamp=datetime.now(timezone.utc).isoformat(),
        seed=SEED,
        python=platform.python_version(),
        platform=platform.platform(),
        cpu=platform.processor(),
    )
    if "--usage" in sys.argv:
        report["usage"] = usage()
    if "--onnx" in sys.argv:
        count = sum(
            item["vectors"]
            for table in ("conversation_history", "character_memory")
            for item in report.get("usage", {}).get(table, [])
        )
        report["vectors"] = benchmark_vectors(root, count or 50)
    if "--docker" in sys.argv:
        report["experiments"] = asyncio.run(benchmark_lab(root))
    target = root / "offline.json"
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(target)
    unittest.main(argv=sys.argv[:1], verbosity=2)

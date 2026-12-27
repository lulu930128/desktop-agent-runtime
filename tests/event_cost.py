"""Identical synthetic payloads. Run only via ProjectTestTemp."""
import ctypes, os, sys, time, json, hashlib, tracemalloc, subprocess
from pathlib import Path
from contextlib import contextmanager
from types import ModuleType
from unittest.mock import patch
from uuid import UUID
from open_llm_vtuber import chat_event_manager as new, chat_history_manager as histories

source = subprocess.check_output(["git","show","1463073:Open-LLM-VTuber/src/open_llm_vtuber/chat_event_manager.py"])
old = ModuleType("open_llm_vtuber.old")
old.__package__="open_llm_vtuber"
exec(source,old.__dict__)


def written():
    data=(ctypes.c_ulonglong*6)()
    assert ctypes.windll.kernel32.GetProcessIoCounters(ctypes.c_void_p(-1),ctypes.byref(data))
    return data[4]


def measure(module):
    uid=histories.create_new_history("actor")
    waits=[]
    original=module.store_lock
    @contextmanager
    def timed(*args,**kwargs):
        start=time.perf_counter()
        with original(*args,**kwargs):
            waits.append(time.perf_counter()-start)
            yield
    module.store_lock=timed
    times=[]
    module._now_iso=lambda:"2026-01-01T00:00:00+00:00"
    with patch.object(module.uuid,"uuid4",side_effect=[UUID(int=i+1) for i in range(1000)]):
        tracemalloc.start()
        before=written()
        for i in range(1000):
            start=time.perf_counter()
            assert module.store_history_event(conf_uid="actor",history_uid=uid,event_type="tool_call",
                                              detail=str(i)+"x"*1024)
            times.append(time.perf_counter()-start)
        total=written()-before
        start=time.perf_counter()
        assert len(module.read_history_events("actor",uid,limit=80,strict=True))==80
        query=time.perf_counter()-start
        peak=tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    rows=module.read_history_events("actor",uid,limit=None,strict=True)
    assert len(rows)==1000 and len({r["id"] for r in rows})==1000
    digest=hashlib.sha256(json.dumps(rows).encode()).hexdigest()
    print(module.__name__,total,peak,[round(v*1000,4) for v in
        [sorted(times)[i] for i in (499,949,989)]+[query, sorted(waits)[949]]],digest,flush=True)
    return digest

os.chdir(os.environ["PROJECT_TEST_TEMP"])
os.environ["KURO_MEMORY_ROOT"]=str(Path.cwd()/"memory")
assert measure(old)==measure(new)

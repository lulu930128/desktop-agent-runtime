"""Measure the turn filter on the same isolated provider stream, with no replay."""
import runpy
import sys
import time
from pathlib import Path

from probe import emit
from open_llm_vtuber.mcpp.execution_evidence import ExecutionEvidence

original = ExecutionEvidence.stream


async def measure(self, events, **kwargs):
    first_in = first_out = None
    inputs = outputs = 0

    async def observe():
        nonlocal first_in, inputs
        async for event in events:
            if type(event) is str and event:
                first_in = first_in or time.monotonic()
                inputs += 1
            yield event

    async for event in original(self, observe(), **kwargs):
        if type(event) is str and event:
            first_out = first_out or time.monotonic()
            outputs += 1
        yield event
    if first_in and first_out:
        emit(first_text_hold_ms=round((first_out-first_in)*1000, 2),
             input_chunks=inputs, output_chunks=outputs)


if __name__ == "__main__":
    ExecutionEvidence.stream = measure
    sys.argv[1:] = ["no_call"]
    runpy.run_path(str(Path(__file__).with_name("model_probe.py")), run_name="__main__")

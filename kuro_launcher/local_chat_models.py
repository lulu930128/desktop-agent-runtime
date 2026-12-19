"""Local Ollama profiles shared by Qt and the workspace."""
ORIGIN = "http://127.0.0.1:11434"
WORK_CONTEXT = {
    "qwen3.5:9b-q4_K_M": 32768,
    "qwen3.8:latest": 16384,
    "qwen2.5:7b": 16384,
    "qwen38-27b-iq3s:latest": 16384,
    "qwen38-27b-q3kxl:latest": 8192,
    "gemma4:12b": 16384,
}


# Interactive budgets are independent of autonomous work limits.
CHAT_WINDOWS = {
    "qwen3.5:9b-q4_K_M": (32768, 65536, 131072),
    "qwen3.8:latest": (24576, 32768),
    "qwen2.5:7b": (32768,),
    "qwen38-27b-iq3s:latest": (16384, 24576, 32768),
    "qwen38-27b-q3kxl:latest": (16384, 24576, 32768),
    "gemma4:12b": (32768, 65536, 131072),
}


CONTEXT = {name: steps[0] for name, steps in CHAT_WINDOWS.items()}


def chat_window(model, current, required):
    """Never reduce an explicitly configured or already active window."""
    steps = CHAT_WINDOWS.get(model, ())
    return next((n for n in steps if n >= max(current, required)),
                max(current, steps[-1]) if steps else current)


def gpu_layers(digest, window, other_vram=0):
    """4080 16 GiB with the desktop active. Never pin an unmeasured replacement tag."""
    if not window or window > 32768:
        return {}
    # With explicit num_gpu, Ollama may leave other models on this same 16 GiB GPU.
    # Leave room for the desktop and KV cache. The cap belongs only to this turn.
    if other_vram >= 4 * 1024**3:
        shared = {"85af69ec2fde013a": 32, "40f7bf97fac3ea9f": 29, "aaee06c39dcf2437": 23}
        if digest in shared:
            return {"num_gpu": shared[digest]}
    if digest == "40f7bf97fac3ea9f":
        return {"num_gpu": 58 if window <= 16384 else 52}
    if digest == "85af69ec2fde013a" and window > 16384:
        return {"num_gpu": 58}
    if digest == "aaee06c39dcf2437":
        return {"num_gpu": 44 if window <= 24576 else 40}
    return {}

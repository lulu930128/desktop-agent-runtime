"""Observe the existing pair during an authorized acceptance run, without chat text."""
import argparse
import json
from pathlib import Path
import time

import httpx


def observe(host_pid, pet_pid, seconds):
    root = Path(__file__).resolve().parents[3]
    work = root / ".tmp" / "kuro-autonomy"
    work.mkdir(parents=True, exist_ok=True)
    target = work / f"owner-{host_pid}-{time.time_ns()}"
    print(target.name, flush=True)
    start = time.monotonic()
    actors = {}
    with httpx.Client(trust_env=False, timeout=3) as client, target.with_suffix(".jsonl").open("x", encoding="utf8") as out:
        while time.monotonic() - start < seconds and not target.with_suffix(".stop").exists():
            try:
                status = client.get("http://127.0.0.1:23456/launcher/status").json()
                if status["backend_pid"] != host_pid:
                    break
                row = {"at": time.time(), "working": status["agent_work"]["working"], "actors": {}}
                for actor in status["agents"]:
                    uid = actor["agent_id"]
                    params = dict(agent_id=uid)
                    value = {"busy": actor["busy"], "paused": actor["paused"], "state": actor["status"]}
                    row["actors"][uid] = value
                    if not actor["presentations"]:
                        continue
                    base = "http://127.0.0.1:23567/"
                    pet = client.get(base + "status", params=params).json()
                    if (pet["pid"] != pet_pid or pet["agentId"] != uid or
                            actors.setdefault(uid, pet["presentationInstance"]) != pet["presentationInstance"]):
                        raise RuntimeError("presentation_changed")
                    renderer = pet["renderer"]
                    play = renderer.get("playback", {})
                    value.update(pet=renderer.get("aiState"), expression=renderer.get("currentExpressionId"),
                                 preview=play.get("preview"), playing=play.get("busy"), volume=play.get("audioVolume"),
                                 uid=play.get("confUid"), visible=pet["petWindowPolicy"]["visible"])
                    if value["busy"] or value["playing"] or row["working"] or value["pet"] != "idle":
                        snap = client.get(base + "live2d-inspector", params=params).json()["snapshot"]
                        model = snap["model"]
                        value["mouth"] = [r["value"] for r in model["parameters"]
                                          if r["id"] in model["lipSyncParameterIds"]]
                out.write(json.dumps(row, separators=(",", ":")) + "\n")
                out.flush()
                time.sleep(.11 if any(a.get("playing") for a in row["actors"].values()) else .32)
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
                print(type(error).__name__, flush=True)
                time.sleep(.5)
    print("finished", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host-pid", type=int, required=True)
    parser.add_argument("--pet-pid", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    args = parser.parse_args()
    observe(args.host_pid, args.pet_pid, args.seconds)

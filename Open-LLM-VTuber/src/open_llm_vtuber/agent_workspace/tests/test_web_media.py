"""Run with tests, repo root and Open-LLM-VTuber/src on PYTHONPATH."""
import asyncio
import base64
import io
import json
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_lululab_runtime as fixture
from open_llm_vtuber.agent_workspace import web_media as media
from open_llm_vtuber.agent_workspace.records import WorkError


class MediaTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.WorkspaceTest.asyncSetUp
    context = fixture.WorkspaceTest.context
    api = fixture.WorkspaceTest.api
    finish = fixture.WorkspaceTest.finish

    async def write(self, action, actor="kuro", **payload):
        return await self.api("mediaWrite", dict(actor=actor, action=action, payload=payload), write=True)

    async def upload(self, data, mime="text/plain", name="notes.txt", purpose="attachment"):
        item = await self.write("begin", name=name, mime=mime, purpose=purpose, size=len(data))
        for offset in range(0, len(data), media.CHUNK):
            piece = base64.b64encode(data[offset:offset + media.CHUNK]).decode()
            payload = dict(id=item["id"], offset=offset, data=piece)
            args = dict(actor="kuro", action="chunk", payload=payload)
            request = fixture.uid()
            self.assertLess(len(json.dumps(dict(op="ai.mediaWrite", id=request, args=args, confirm=True)).encode()), 300000)
            result = await self.api("mediaWrite", args, request=request)
            self.assertEqual(result, await self.api("mediaWrite", args, request=request))
            self.assertEqual(result["received"], min(len(data), offset + media.CHUNK))
        self.assertEqual(result["state"], "ready")
        return item["id"]

    async def read(self, key):
        return await self.api("mediaRead", dict(actor="kuro", action="status", payload={"id": key}))

    async def test_send_to_scripted_model_and_replay(self):
        binary = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
        image = await self.upload(binary, "image/png", "pixel.png")
        text = await self.upload(b"synthetic-attachment-content\n" + b"x" * media.CHUNK)
        request = fixture.uid()
        args = dict(actor="kuro", message="", media=[image, text])
        receipt = await self.api("send", args, request=request)
        done = await self.finish(receipt)
        self.assertEqual(done["source"], "web")
        self.assertEqual((await self.api("send", args, request=request))["state"], "finished")
        self.assertEqual(len(self.calls), 1)
        model = self.calls[0][2][-1]["content"]
        self.assertIn("synthetic-attachment-content", model[0]["text"])
        self.assertEqual(model[1]["image_url"]["url"], "data:image/png;base64," + base64.b64encode(binary).decode())
        self.assertFalse(self.g._web_uploads)
        view = await self.api("get", dict(actor="kuro", history=done["history"]))
        self.assertIn("notes.txt", view["timeline"][0]["content"])
        self.assertIn("圖片：1 張", view["timeline"][0]["content"])
        events = {e["type"] for e in self.qt.events}
        self.assertIn("workspace-changed", events)
        self.assertLessEqual(events, {"workspace-changed", "agent-work-status"})
        replay = "".join(self.g.store.db.iterdump())
        for marker in ("data:image/", "synthetic-attachment-content", "c3ludGhldGlj", "iVBORw0K"):
            self.assertNotIn(marker, replay + json.dumps(view))
        with self.assertRaisesRegex(WorkError, "STALE"):
            await media.resolve(self.g, "kuro", [image], fixture.uid())

    async def test_boundary_lifetime_and_atomicity(self):
        key = await self.upload(b"hello")
        for action, write in (("status", True), ("remove", False), ("open", True), ("transcribe", True)):
            with self.assertRaises(WorkError):
                await media.handle(self.g, "kuro", action, {"id": key}, fixture.uid() if write else None, write)
        for action in ("status", "remove", "transcribe"):
            with self.assertRaisesRegex(WorkError, "STALE"):
                await media.handle(self.g, "yuki", action, {"id": key},
                                   None if action == "status" else fixture.uid(), action != "status")
        for actor, keys in (("yuki", [key]), ("kuro", [key, key]), ("kuro", [key, "0" * 32])):
            with self.assertRaises(WorkError):
                await media.resolve(self.g, actor, keys, fixture.uid())
        self.assertEqual((await self.read(key))["state"], "ready")
        for raw in ({"audio": []}, {"review_verifier": "invalid"}, {"images": []}):
            with self.assertRaises(WorkError):
                await self.g.call(dict(op="ai.send", args=dict(actor="kuro", message="", **raw), id=fixture.uid()))
        await self.write("remove", id=key)
        with patch.object(media, "TTL", .05):
            await self.write("begin", name="expire.txt", mime="text/plain", purpose="attachment", size=12)
            await asyncio.sleep(.10)
            self.assertFalse(self.g._web_uploads)

    async def test_strict_payload_and_chunks(self):
        valid = dict(name="a.txt", size=4, purpose="attachment", mime="text/plain")
        for change in (dict(name="../a"), dict(size=True), dict(size=media.FILE+1), dict(purpose="dictation"),
                       dict(mime="image/svg+xml"), dict(path="x"), dict(name="a\nb")):
            with self.assertRaises(WorkError):
                await media.handle(self.g, "kuro", "begin", {**valid, **change}, fixture.uid(), True)
        key = (await self.write("begin", **valid))["id"]
        for offset, data in ((1, "YWJjZA=="), (False, "YWJjZA=="), (0, "YWJjZGU="), (0, "!!!"), (0, "A" * 262148)):
            with self.assertRaises(WorkError):
                await media.handle(self.g, "kuro", "chunk", dict(id=key, offset=offset, data=data), fixture.uid(), True)
        self.assertEqual((await self.read(key))["received"], 0)
        with self.assertRaises(WorkError):
            await media.resolve(self.g, "kuro", [key], fixture.uid())
        with self.assertRaises(WorkError):
            await media.handle(self.g, "kuro", "chunk", dict(id=key, offset=0, data="AAAAAA=="), fixture.uid(), True)
        self.assertFalse(self.g._web_uploads)

    async def test_small_chunks_and_actor_quota(self):
        key = (await self.write("begin", name="test.txt", size=4, purpose="attachment", mime="text/plain"))["id"]
        first = await self.write("chunk", id=key, offset=0, data="YWI=")
        self.assertEqual((first["received"], first["state"]), (2, "uploading"))
        second = await self.write("chunk", id=key, offset=2, data="Y2Q=")
        self.assertEqual(second["state"], "ready")
        resolved = await media.resolve(self.g, "kuro", [key], fixture.uid())
        self.assertEqual(resolved["files"][0]["data"], "data:text/plain;base64,YWJjZA==")
        payload = dict(name="sample.wav", mime="audio/wav", purpose="attachment", size=media.FILE)
        for _ in range(4):
            await self.write("begin", **payload)
        with self.assertRaisesRegex(WorkError, "BUSY"):
            await media.handle(self.g, "kuro", "begin", payload, fixture.uid(), True)
        await self.write("begin", actor="yuki", **payload)
        for key, item in list(self.g._web_uploads.items()):
            await self.write("remove", actor=item.actor, id=key)

    async def test_stt_draft_is_read_only_and_ephemeral(self):
        stream = io.BytesIO()
        with wave.open(stream, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(b"\x00\x40" * 16000)
        key = await self.upload(stream.getvalue(), "audio/wav", "test.wav", "dictation")
        with self.assertRaises(WorkError):
            await media.resolve(self.g, "kuro", [key], fixture.uid())
        self.kuro.asr_engine = SimpleNamespace(async_transcribe_np=AsyncMock(return_value="synthetic draft"))
        result = await self.write("transcribe", id=key)
        self.assertNotIn("text", result)
        await self.g._web_uploads[key].task
        self.assertEqual((await self.read(key))["text"], "synthetic draft")
        samples = self.kuro.asr_engine.async_transcribe_np.await_args.args[0]
        self.assertEqual((len(samples), samples[0]), (16000, .5))
        self.assertFalse(self.g._web_uploads[key].data)
        self.assertNotIn("synthetic draft", "".join(self.g.store.db.iterdump()))
        self.assertFalse(self.calls)
        await self.write("remove", id=key)
        self.assertFalse(self.g._web_uploads)

    async def test_unavailable_or_failed_stt_never_sends_a_message(self):
        stream = io.BytesIO()
        with wave.open(stream, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(bytes(3200))
        key = await self.upload(stream.getvalue(), "audio/wav", "synthetic.wav", "dictation")
        self.kuro.asr_engine = None
        with self.assertRaisesRegex(WorkError, "OFFLINE"):
            await media.handle(self.g, "kuro", "transcribe", {"id":key}, fixture.uid(), True)
        self.kuro.asr_engine = SimpleNamespace(async_transcribe_np=AsyncMock(side_effect=ValueError("private")))
        await self.write("transcribe", id=key)
        await self.g._web_uploads[key].task
        result = await self.read(key)
        self.assertEqual(result["error"], "STT_FAILED")
        self.assertNotIn("private", str(result))
        self.assertFalse(self.g._web_uploads[key].data)
        self.assertFalse(self.calls)
        await self.write("remove", id=key)

    async def test_typescript_client_gateway_and_isolated_runtime(self):
        import os
        from pathlib import Path
        import shutil
        import socket
        import subprocess
        import uvicorn

        web = Path(fixture.__file__).resolve().parents[2] / "lululab-site-public-export-current"
        adapter, client = web / "gateway/desktop.mjs", web / "app/workspace/agent/api.ts"
        node = shutil.which("node")
        if not node or not adapter.exists() or not client.exists():
            self.skipTest("Requires the private Web checkout and Node")
        # Only replace the two transport endpoints. No listener on the desktop ports.
        script = """
          const {desktop} = await import(process.argv[1]);
          const {mediaCall,agentCall} = await import(process.argv[2]);
          const http = global.fetch;
          global.fetch = async (path,options) => {
            if (path !== '/api/workspace/call' || Buffer.byteLength(options.body)>300000) throw Error('WIRE');
            const data = await desktop(JSON.parse(options.body), (_,init) =>
              http('http://127.0.0.1:'+process.argv[3]+'/launcher/workspace',init));
            return Response.json({ok:true,data});
          };
          const actor = 'yuki', raw = Buffer.from('cross-stack-fixture'.repeat(12000));
          const {id} = await mediaCall(actor,'begin',{name:'test.txt',purpose:'attachment',mime:'text/plain',size:raw.length});
          for(let offset=0;offset<raw.length;offset+=196608){
            const data = raw.subarray(offset,offset+196608).toString('base64');
            await mediaCall(actor,'chunk',{id,offset,data});
          }
          const ready = await mediaCall(actor,'status',{id});
          if(ready.state !== 'ready' || ready.received !== raw.length) throw Error('READBACK');
          const request = crypto.randomUUID();
          const receipt = await agentCall('ai.send',{actor,message:'',media:[id]},request);
          if(receipt.request!==request || receipt.source!=='web') throw Error('RECEIPT');
          console.log(request);
        """
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(self.app, lifespan="off", log_config=None, access_log=False))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                for _ in range(200):
                    if server.started:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(server.started)
                env = {k: os.environ[k] for k in ("SystemRoot", "PATH") if k in os.environ}
                env["LOCALAPPDATA"] = str(self.root)
                proc = await asyncio.to_thread(subprocess.run, [node, "--input-type=module", "-e", script,
                    adapter.as_uri(), client.as_uri(), str(listener.getsockname()[1])],
                    capture_output=True, timeout=15, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertEqual(proc.returncode, 0)
                await self.finish(dict(actor="yuki", id=proc.stdout.decode().strip()))
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.calls[0][0], "yuki")
                self.assertIn("cross-stack-fixture", self.calls[0][2][-1]["content"][0]["text"])
                self.assertFalse(self.g._web_uploads)
            finally:
                server.should_exit = True
                await task

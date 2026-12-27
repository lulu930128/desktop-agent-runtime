"""Run with tests/run_pet_3d.ps1 -Live2D. Real Cubism, synthetic input, no devices."""
import base64
import io
import json
import math
import os
import wave
from array import array
from pathlib import Path

from playwright.sync_api import sync_playwright
import playback_volume_media
from k09_performance import MODEL_BRIDGE, ROOT, serve


def vowel():
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(array("h", (int(9000 * math.sin(i * .09)) for i in range(48000))).tobytes())
    return base64.b64encode(data.getvalue()).decode()


def main():
    run = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
    assert run.parent == ROOT.parent / "temp"
    playback_volume_media.DIST = run / "renderer-dist"
    catalog = json.loads((ROOT / "model_dict.json").read_text(encoding="utf-8-sig"))
    samples, errors = {}, []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=[
            "--mute-audio", "--autoplay-policy=no-user-gesture-required", "--enable-unsafe-swiftshader",
            "--disable-background-networking", "--disable-gpu-shader-disk-cache"
        ])
        page = browser.new_page(service_workers="block", viewport={"width": 480, "height": 640})
        page.set_default_timeout(15000)
        page.route("**/*", serve)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(MODEL_BRIDGE + """
          window.state = () => __kuroPetRendererState.aiState;
          window.mic = action => __kuroPetControlMicrophone(action);
          Object.defineProperty(navigator, "mediaDevices", {value:{
            getUserMedia: async () => {
              window.fakeInput = new AudioContext();
              return fakeInput.createMediaStreamDestination().stream;
            }
          }});
          // Hold the real play() at the preparation boundary until the frame is inspected.
          window.Audio = class extends Audio {
            constructor(url) { super(); this.muted=true; this.src=url; }
            play() { return new Promise(resolve => { window.releaseAudio=resolve; }).then(()=>super.play()); }
          };
          window.control = text => receive({type:'control', text, request_id:window.role});
        """)
        page.goto("https://fixture.invalid/index.html")
        wait, js = page.wait_for_function, page.evaluate
        wait("window.__kuroPetRendererState?.wsConnected")
        for role in ("kuro", "yumi"):
            model = next(m for m in catalog if m["name"] == role)
            path = model["url"].removeprefix("/live2d-models/")
            js("""([name,path])=>{
              window.role=name;
              routePet({type:'local-model-set',presentation:{confUid:name,
                modelUrl:'kuro-model://local/'+encodeURI(path),scaleWidth:1}});
            }""", [role, path])
            wait("inspectModel()?.performance.status==='ready'")
            # Origin is at the feet. Reframe the real projected upper body for
            # visual review rather than relying on a window-centre default.
            wait("__kuroLive2DInspector.getSnapshot().modelScreenBounds")
            js("""() => {
              const s=__kuroLive2DInspector.getSnapshot(), box=s.modelScreenBounds;
              routePet({type:'pet-transform-set', transformRevision:s.transformRevision+1,
                petAnchor:{x:screenX+innerWidth/2, y:s.anchorScreenPoint.y+screenY+25-box.top},
                zoomScale:s.zoomScale});
            }""")
            wait("Math.abs(__kuroLive2DInspector.getSnapshot().modelScreenBounds.top-screenY-25)<45")
            def frame(label):
                result = js("""() => [state(), ...['ParamEyeBallX','ParamEyeBallY',
                  'ParamAngleZ','ParamMouthOpenY'].map(valueOfId)]""")
                print(role, label, result, flush=True)
                samples[role + "-" + label] = result
                page.screenshot(path=run / f"{role}-{label}.png")
                return result

            assert js("mic('start')")["ok"]
            wait("state()==='listening'")
            wait("inspectModel().performance.gesture !== null" if role == "kuro"
                 else "valueOfId('ParamAngleZ') > 2")
            frame("listen")
            assert js("mic('cancel')")["ok"]
            js("fakeInput.close()")
            js("control('conversation-chain-start')")
            wait("valueOfId('ParamEyeBallX') > .15" if role == "kuro" else "valueOfId('ParamEyeBallX') < -.15")
            assert frame("think")[0] == "thinking"
            js("receive({type:'speech-status',request_id:role,actor:role,status:'preparing'})")
            assert js("state()") == "preparing"
            js("""audio=>receive({type:'audio', request_id:role, actor:role, segment_id:1,
                  audio, emotion:'joy'})""", vowel())
            wait("state()==='preparing' && valueOfId('ParamEyeBallY') > .05 && Math.abs(valueOfId('ParamEyeBallX')) < .08")
            assert frame("prepare")[-1] == 0
            js("releaseAudio()")
            wait("state()==='speaking' && valueOfId('ParamMouthOpenY') > .3")
            frame("speak")
            js("control('interrupt')")
            wait("state()==='interrupted' && valueOfId('ParamMouthOpenY')===0 && inspectModel().idleBeat!=='paused'")
            frame("stop")
            assert js("sent.filter(x=>x.request_id===role && x.status).map(x=>x.status)") == ["interrupted"]
            assert js("sent.filter(x=>x.request_id===role && x.phase).map(x=>x.phase)") == ["playing"]
        assert not errors, errors
        (run / "live2d.json").write_text(json.dumps({"chromium": browser.version, "samples": samples}, indent=2))
        browser.close()


if __name__ == "__main__":
    main()

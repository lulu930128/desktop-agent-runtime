"""Opt-in offline Cubism smoke. Run after build:renderer with Playwright Chromium."""
import base64
import io
import json
from pathlib import Path
from urllib.parse import unquote, urlparse
import wave

from playwright.sync_api import sync_playwright

from playback_volume_media import BRIDGE, asset


ROOT = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
MODELS = ROOT / "live2d-models"


def serve(route):
    url = urlparse(route.request.url)
    if url.hostname != "fixture.invalid" or not url.path.startswith("/models/"):
        return asset(route)
    path = (MODELS / unquote(url.path[len("/models/"):])).resolve()
    if path.is_relative_to(MODELS) and path.is_file():
        return route.fulfill(path=path)
    route.fulfill(status=404)


MODEL_BRIDGE = BRIDGE + """
          const translate = url => String(url).replace("kuro-model://local/", "https://fixture.invalid/models/");
          const fetchLocal = window.fetch;
          window.fetch = (url, options) => fetchLocal(translate(url), options);
          const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
          Object.defineProperty(HTMLImageElement.prototype, 'src', {
            ...src, set(value) {src.set.call(this, translate(value))}
          });
          window.inspectModel = () => __kuroLive2DInspector.getSnapshot().model;
          window.valueOfId = id => inspectModel().parameters.find(p=>p.id===id).value;
        """


def main():
    body = io.BytesIO()
    with wave.open(body, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(64000))
    catalog = json.loads((ROOT / "model_dict.json").read_text(encoding="utf-8-sig"))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=[
            "--mute-audio", "--autoplay-policy=no-user-gesture-required", "--enable-unsafe-swiftshader"
        ])
        page = browser.new_page(service_workers="block")
        page.set_default_timeout(15000)
        page.on("pageerror", lambda error: print("page error", error))
        page.route("**/*", serve)
        page.add_init_script(MODEL_BRIDGE)
        page.goto("https://fixture.invalid/index.html")
        wait, js = page.wait_for_function, page.evaluate
        wait("window.__kuroPetRendererState?.wsConnected")
        js("s=>window.silence=s", base64.b64encode(body.getvalue()).decode())
        for name, marker in [("kuro", "Param6"), ("yumi", "Paramsmileshy")]:
            model = next(entry for entry in catalog if entry["name"] == name)
            path = model["url"].removeprefix("/live2d-models/")
            if not (MODELS / path).exists() and name == "yumi":
                print("Yuki optional model unavailable")
                continue
            js("""([name,path])=>routePet({type:'local-model-set',presentation:{
              confUid:name+'_01',modelUrl:'kuro-model://local/'+encodeURI(path),scaleWidth:1
            }})""", [name, path])
            wait("inspectModel()?.performance.status === 'ready'")
            assert len(js("inspectModel().performance.expressions")) == 7
            assert js("valueOfId", marker) == 0
            js("name=>receive({type:'control', text:'conversation-chain-start', request_id:name})", name)
            if name == "kuro":
                assert len(js("inspectModel().performance.gestures")) == 10
                wait("inspectModel().performance.gesture === 'ponder' && valueOfId('ParamEyeBallX') > 0.16")
                print("thinking", js("valueOfId('ParamEyeBallX')"))
            else:
                assert js("inspectModel().performance.gestures") == []
            js("""name=>{
              receive({type:'audio', request_id:name, segment_id:1, actor:name+'_01',
                audio:silence, emotion:'joy'});
              receive({type:'backend-synth-complete', request_id:name});
            }""", name)
            wait("id => valueOfId(id) > 0.25", arg=marker)
            print(name, js("inspectModel().performance"), marker, js("valueOfId", marker))
            assert js("inspectModel().performance.emotion") == "joy"
            if name == "kuro":
                assert js("inspectModel().performance.gesture") == "smiling-double-nod"
                wait("valueOfId('ParamEyeLOpen') < 0.6 && valueOfId('ParamEyeROpen') < 0.6")
                print("smile", js("""['ParamAngleY', 'ParamAngleZ', 'ParamEyeLOpen',
                                      'ParamBodyAngleZ'].map(valueOfId)"""))
            assert js("valueOfId('ParamMouthOpenY')") == 0
            wait("id => sent.some(x=>x.request_id===id && x.status==='completed')", arg=name)
            wait("inspectModel().performance.activeParameters === 0")
            assert js("inspectModel().performance.gesture") is None
            assert js("valueOfId", marker) == 0
            assert js("id=>sent.filter(x=>x.request_id===id && x.status).length", name) == 1
            js("name=>receive({type:'control', text:'conversation-chain-end', request_id:name})", name)
            if name == "kuro":
                check_kuro_previews(wait, js)
        browser.close()


def check_kuro_previews(wait, js):
    preview = """emotion=>__kuroPetPlayback({action:'preview-voice', confUid:'kuro_01',
                 revision:2, audio:silence, emotion})"""
    for emotion in ["neutral", "surprise", "anger", "fear", "sadness", "disgust", "smirk"]:
        result = js(preview, emotion)
        assert "error" not in result, result
        wait("""e=>inspectModel().performance.emotion === e &&
                 inspectModel().performance.activeParameters > 0""", arg=emotion)
        if emotion == "smirk":
            # Natural blinks may overlap the wink. The deterministic rig checks the other eye.
            wait("valueOfId('ParamEyeLOpen') < 0.2")
            js("routePet({type:'expression-set', expressionId:'manual', parameters:{Param6:0.4}})")
            wait("valueOfId('Param6') > 0.3 && inspectModel().performance.activeParameters === 0")
        js("__kuroPetPlayback({action:'stop-preview'})")
        wait("inspectModel().performance.activeParameters === 0")
    assert "error" not in js(preview, "joy")
    wait("__kuroPetPlayback({}).preview === 'playing'")
    assert js("inspectModel().performance.gesture") is None
    js("__kuroPetPlayback({action:'stop-preview'})")
    js("routePet({type:'expression-set', expressionId:'neutral'})")
    assert js("sent.filter(x=>x.type==='frontend-playback-complete').length") == 1
    print("Kuro remaining speech cues, manual priority and preview isolation passed")


if __name__ == "__main__":
    main()

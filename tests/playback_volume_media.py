"""Opt-in offline smoke of the built renderer. Only zero PCM, muted headless Chromium."""
import base64
import io
from pathlib import Path
from urllib.parse import urlparse
import wave

from playwright.sync_api import sync_playwright

DIST = Path(__file__).resolve().parents[1] / "pet-electron/renderer-dist"


def asset(route):
    url = urlparse(route.request.url)
    path = (DIST / url.path.lstrip("/")).resolve()
    if url.hostname == "fixture.invalid" and path.is_relative_to(DIST) and path.is_file():
        return route.fulfill(path=path)
    route.abort()


BRIDGE = """
window.sent=[];
window.WebSocket=class extends EventTarget {
  static OPEN=1;
  constructor(){super();window.ws=this;this.readyState=1;setTimeout(()=>this.dispatchEvent(new Event('open')),0)}
  send(s){sent.push(JSON.parse(s))}
  close(){}
};
window.receive=data=>ws.dispatchEvent(new MessageEvent('message',{data:JSON.stringify(data)}));
window.kuroPetElectron=new Proxy({
  getInitialConfig:()=>({wsUrl:'ws://fixture.invalid',zoomScale:1,
    playback:JSON.parse(sessionStorage.gain || '{"volume":37,"revision":2}')}),
  onCommand:f=>{window.routePet=f;return ()=>{}}
},{get:(o,k)=>o[k] || (()=>{})});
window.selectPet=confUid=>routePet({type:'local-model-set',presentation:{
  confUid,modelUrl:'kuro-model://local/'+confUid,scaleWidth:1}});
window.gain=(volume,revision)=>{
  sessionStorage.gain=JSON.stringify({volume,revision});
  return __kuroPetPlayback({action:'set-playback',volume,revision});
};
"""


def main():
    body = io.BytesIO()
    with wave.open(body, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(bytes(32000))
    silence = base64.b64encode(body.getvalue()).decode()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
        page = browser.new_page(service_workers="block")
        page.set_default_timeout(6000)
        page.route("**/*", asset)
        page.add_init_script(BRIDGE)
        page.goto("https://fixture.invalid/index.html")
        wait, js = page.wait_for_function, page.evaluate
        wait("window.__kuroPetRendererState?.wsConnected")
        js("s=>window.silence=s", silence)
        js("selectPet('kuro_01')")
        start = "uid=>__kuroPetPlayback({action:'preview-voice',confUid:uid,audio:silence,revision:__kuroPetPlayback().revision})"
        assert js(start,"kuro_01")["preview"] == "starting"
        wait("__kuroPetPlayback().preview==='playing'")
        assert js("gain(0,3)").get("audioVolume") == 0
        js("selectPet('yumi_01')")
        assert js("__kuroPetPlayback().preview") == "stopped"
        assert js(start,"kuro_01")["error"] == "preview-unavailable"
        assert js(start,"yumi_01")["confUid"] == "yumi_01"
        wait("__kuroPetPlayback().preview==='playing'")
        assert js("gain(73,4)")["audioVolume"] == .73
        assert js("__kuroPetPlayback({action:'stop-preview'}).preview") == "stopped"
        js(start,"yumi_01")
        wait("__kuroPetPlayback().preview==='ended'")
        assert js("sent.map(x=>x.type)") == ["request-init-config"]
        page.reload()
        wait("window.__kuroPetRendererState?.wsConnected")
        js("""audio=>{
          receive({type:'control',text:'conversation-chain-start',request_id:'silent'});
          for(const segment_id of [1,2])receive({type:'audio',request_id:'silent',segment_id,audio});
          receive({type:'backend-synth-complete',request_id:'silent'});
        }""",silence)
        wait("sent.some(x=>x.phase==='playing')")
        assert js("__kuroPetPlayback().audioVolume") == .73
        assert js("gain(0,5)")["audioVolume"] == 0
        wait("sent.some(x=>x.phase==='playing' && x.segment_id===2)")
        assert js("__kuroPetPlayback().audioVolume") == 0
        wait("sent.some(x=>x.status==='completed')")
        assert js("sent.map(x=>x.phase).filter(Boolean)") == ["playing","ended","playing","ended"]
        assert js("sent.at(-1).ended_segments") == [1,2]
        print(js("__kuroPetPlayback().asset"), "silent media passed", js("sent.map(x=>x.type)"))
        browser.close()


if __name__ == "__main__":
    main()

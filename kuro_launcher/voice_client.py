"""Shared voice consumer; model preload and synthesis never own shared processes."""
import json
import threading
import urllib.request

from . import voice_controls as controls


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _open(request, timeout):
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout)


def health(base_url, timeout=3):
    with _open(base_url + '/health', timeout) as response:
        data = json.loads(response.read(65536))
    if not isinstance(data, dict) or data.get('service') != 'voice-runtime' or data.get('protocol_version') != 1:
        raise RuntimeError('Unexpected voice runtime identity')
    if data.get('status') not in {'available', 'busy'}:
        raise RuntimeError('Voice runtime unavailable')
    return data


def require_voice(base_url, voice, timeout=3):
    data = health(base_url, timeout=timeout)
    voices = data.get('voices')
    if not isinstance(voices, list) or not any(
        isinstance(item, dict) and item.get('voice_id') == voice for item in voices
    ):
        raise RuntimeError(f'Voice runtime does not provide {voice}')
    return data


def preload(base_url, voice, timeout=3):
    """Request model-only loading once. Acceptance is not model/audio readiness."""
    data = require_voice(base_url, voice, timeout=timeout)
    if 'model_preload_v1' not in data.get('capabilities', []):
        raise RuntimeError('Central voice service update required for model preload')
    request = urllib.request.Request(base_url + '/preload',
        data=json.dumps({'voice': voice}).encode(),
        headers={'Content-Type': 'application/json'}, method='POST')
    with _open(request, timeout) as response:
        result = json.loads(response.read(65536))
    if not isinstance(result, dict) or result.get('voice') != voice or result.get('state') not in {'loading', 'ready'}:
        raise RuntimeError('Unexpected voice preload receipt')
    return result, data.get('service_version', 'unknown')


def preload_async(base_url, voice, log):
    """Lifecycle hook; log must be thread-safe (Qt uses log_signal.emit). No retries."""
    def request():
        try:
            result, version = preload(base_url, voice)
            log(f"中央語音 model_preload voice={voice} state={result['state']} version={version} "
                f"request_id={result.get('request_id', 'no-op')}；以 /health 與中央 log 確認載入，尚非發聲驗收")
        except Exception as exc:
            log(f"中央語音 model_preload 未完成 voice={voice} error_type={type(exc).__name__}；文字啟動不受影響")
    worker = threading.Thread(target=request, name='kuro-voice-preload', daemon=True)
    worker.start()
    return worker


def readiness(base_url, voice, timeout=3):
    """Observe readiness for the selected voice without loading or switching models."""
    data = require_voice(base_url, voice, timeout=timeout)
    selected = next(item for item in data['voices'] if isinstance(item, dict) and item.get('voice_id') == voice)
    result = dict(voiceId=voice, modelLoaded=data.get('model_loaded'),
                  lastInference=selected.get('last_inference', 'not_run'),
                  preload=data.get('preload'), serviceVersion=data.get('service_version'),
                  sourceSha256=data.get('source_sha256'))
    if data['status'] == 'busy':
        result.update(state='busy', reason='中央語音處理中，稍後可再發聲')
    elif result['lastInference'] == 'failed':
        result.update(state='unavailable', reason='上次語音合成失敗，下次發聲會重新嘗試')
    elif result['modelLoaded'] == voice and result['lastInference'] == 'passed':
        result.update(state='available', reason='目前角色語音已載入，最近一次合成成功')
    elif result['modelLoaded'] == voice:
        result.update(state='available', reason='目前角色模型預載已完成，首次合成尚未驗證')
    else:
        result.update(state='cold', reason='首次發聲需載入角色語音，最多等待 180 秒')
    return result


def capabilities(base_url, timeout=3):
    state = health(base_url, timeout)
    controls.check_support(state, {})
    with _open(base_url + '/capabilities', timeout) as response:
        result = json.loads(response.read(65536))
    if (result.get('contract') != controls.CONTRACT or not isinstance(result.get('fields'), dict)
            or not isinstance(result.get('voices'), dict)):
        raise ValueError('invalid_voice_capabilities')
    for voice, entry in result['voices'].items():
        entry['defaults'] = controls.receipt(state, dict(voice=voice, language=entry['defaults']['language']),
                                             entry['defaults'])
        for value in entry['presets'].values():
            controls.validate_controls(value)
    return result


def resolve(base_url, voice, settings, language='ja', speed=1.2, timeout=3):
    state = require_voice(base_url, voice, timeout)
    controls.check_support(state, {})
    payload = controls.payload(voice, language, speed, settings)
    request = urllib.request.Request(base_url + '/tts/resolve', data=json.dumps(payload).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
    with _open(request, timeout) as response:
        return controls.receipt(state, payload, json.loads(response.read(65536)))


def synthesize_with_receipt(base_url, voice, text, language='ja', speed=1.2, timeout=180, *, settings=None):
    state = require_voice(base_url, voice)
    controls.check_support(state, settings)
    payload = controls.payload(voice, language, speed, settings, text)
    request = urllib.request.Request(base_url + '/tts',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json'}, method='POST')
    with _open(request, timeout) as response:
        body = response.read(32 * 1024 * 1024 + 1)
        if response.headers.get_content_type() != 'audio/wav' or len(body) > 32 * 1024 * 1024:
            raise RuntimeError('Invalid voice audio response')
        actual = controls.receipt(state, payload, response.headers.get('X-Voice-Settings'))
    controls.validate_wav(body, actual)
    return body, actual


def synthesize(base_url, voice, text, language='ja', speed=1.2, timeout=120, *, settings=None):
    return synthesize_with_receipt(base_url, voice, text, language, speed, timeout, settings=settings)[0]

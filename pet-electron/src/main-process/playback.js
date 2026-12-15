// A drag changes the live target only. Other shell saves see the last commit.
function createPlayback(initial, persist, send, sample, voices = new Map(), hasSample = () => true) {
  let saved = { ...initial };
  let target = { ...saved, revision: 0 };
  let tail = Promise.resolve();

  function previewVoice(uid) {
    const voice = voices.get(uid);
    return typeof voice === "string" && /^[a-zA-Z0-9_-]+$/.test(voice) && hasSample(voice) ? voice : "";
  }

  function status(actual) {
    const applied = actual?.revision === target.revision && actual.volume === target.volume &&
      (actual.audioVolume == null || Math.abs(actual.audioVolume - target.volume / 100) < 1e-6);
    return {
      ...target, asset: actual?.asset ?? null, applied, persisted: applied && saved.volume === target.volume && saved.restore === target.restore,
      audioVolume: actual?.audioVolume ?? null, preview: actual?.preview ?? "unavailable",
      confUid: actual?.confUid ?? "", busy: !!actual?.busy,
      previewAvailable: !!previewVoice(actual?.confUid)
    };
  }

  async function apply(action, data) {
    if (data.revision !== target.revision) return { ok: false, error: "stale-playback" };
    if (action === "set-playback") {
      const { volume, restore, commit } = data;
      if (!Number.isInteger(volume) || volume < 0 || volume > 100 ||
          !Number.isInteger(restore) || restore < 1 || restore > 100 || typeof commit !== "boolean")
        return { ok: false, error: "invalid-volume" };
      // Publish before awaiting IPC so a concurrent renderer bootstrap gets the new target.
      target = { volume, restore: volume > 0 ? volume : restore, revision: target.revision + 1 };
      const actual = await send({ action, ...target, agentId: data.agentId });
      if (!status(actual).applied) return { ok: false, error: "playback-unconfirmed" };
      if (commit) {
        const next = { volume, restore: target.restore };
        try { persist(next); saved = next; }
        catch { return { ok: false, error: "playback-save-failed" }; }
      }
      return { ok: true, playback: status(actual) };
    }
    const payload = { action, revision: target.revision, agentId: data.agentId };
    if (action === "preview-controls") {
      // A legacy Pet must reject this command instead of playing its cached sample.
      if (!data.voice || voices.get(data.confUid) !== data.voice ||
          (data.agentId && data.confUid !== data.agentId) ||
          typeof data.audio !== "string" || data.audio.length > 1900000)
        return { ok: false, error: "preview-unavailable" };
      const wav = Buffer.from(data.audio, "base64");
      if (wav.length <= 44 || wav.toString("base64") !== data.audio ||
          wav.toString("ascii", 0, 4) !== "RIFF" || wav.readUInt32LE(4) !== wav.length - 8 ||
          wav.toString("ascii", 8, 16) !== "WAVEfmt " || wav.readUInt16LE(20) !== 1 ||
          wav.readUInt16LE(22) !== 1 || wav.readUInt16LE(34) !== 16)
        return { ok: false, error: "preview-unavailable" };
      payload.action = "preview-voice";
      payload.confUid = data.confUid;
      payload.audio = data.audio;
    } else if (action === "preview-voice") {
      const voice = data.voice;
      if (!voice || previewVoice(data.confUid) !== voice ||
          (data.agentId && data.confUid !== data.agentId)) return { ok: false, error: "preview-unavailable" };
      payload.confUid = data.confUid;
      if (typeof data.emotion === "string" && data.emotion.length <= 12) payload.emotion = data.emotion;
      try { payload.audio = sample(voice); }
      catch { return { ok: false, error: "preview-unavailable" }; }
    } else if (action !== "stop-preview") return { ok: false, error: "invalid-preview" };
    const actual = await send(payload);
    if (actual?.error || !status(actual).applied)
      return { ok: false, error: actual?.error || "playback-unconfirmed" };
    if (payload.action === "preview-voice" && !["starting","playing"].includes(actual.preview))
      return { ok: false, error: "preview-unavailable" };
    return { ok: true, playback: status(actual) };
  }

  return {
    bootstrap: () => ({ ...target }),
    status,
    async reconcile(actual, agentId) {
      // Lost IPC or reload during a drag. Only reapply the current gain, never
      // a save or a sample. The renderer rejects older revisions.
      if (Number.isSafeInteger(actual?.revision) && actual.revision < target.revision) {
        actual = await send({ action: "set-playback", ...target, agentId });
      }
      return status(actual);
    },
    command(action, data) {
      const result = tail.then(() => apply(action, data));
      tail = result.catch(() => {});
      return result;
    }
  };
}
module.exports = { createPlayback };

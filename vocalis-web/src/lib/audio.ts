/** Recording and converting audio in the browser. Phone menus play plain mono WAV, so anything recorded or chosen is turned into that here. */

export const MAX_SECONDS = 120
const RATE = 16000 // clear speech, small files

function wav(samples: Float32Array, rate: number): Blob {
  const out = new DataView(new ArrayBuffer(44 + samples.length * 2))
  const text = (at: number, s: string) => { for (let i = 0; i < s.length; i++) out.setUint8(at + i, s.charCodeAt(i)) }
  text(0, 'RIFF'); out.setUint32(4, 36 + samples.length * 2, true); text(8, 'WAVE'); text(12, 'fmt ')
  out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true); out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true)
  text(36, 'data'); out.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) out.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, samples[i])) * 32767), true)
  return new Blob([out], { type: 'audio/wav' })
}

/** Any audio the browser can play (a microphone take, mp3, m4a, wav...) to a mono 16 kHz WAV. Throws a plain message if it cannot be read or is too long. */
export async function toWav(file: Blob): Promise<{ blob: Blob; seconds: number }> {
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
  const ctx = new Ctx()
  try {
    let decoded: AudioBuffer
    try { decoded = await ctx.decodeAudioData(await file.arrayBuffer()) } catch { throw new Error("We couldn't read that audio. Try an mp3 or wav file, or record it again.") }
    if (decoded.duration > MAX_SECONDS) throw new Error('That recording is too long. Keep each one under two minutes.')
    if (decoded.duration < 0.3) throw new Error('That recording is empty. Try again.')
    const frames = Math.max(1, Math.round(decoded.duration * RATE))
    const off = new OfflineAudioContext(1, frames, RATE) // mixes every channel down to one and resamples
    const src = off.createBufferSource(); src.buffer = decoded; src.connect(off.destination); src.start()
    const rendered = await off.startRendering()
    return { blob: wav(rendered.getChannelData(0), RATE), seconds: Math.round(decoded.duration * 100) / 100 }
  } finally { void ctx.close() }
}

/** Record from the microphone. `stop()` resolves with what was said. */
export async function startRecording(): Promise<{ stop: () => Promise<Blob>; cancel: () => void }> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') throw new Error('Recording is not available in this browser. Upload a file instead.')
  let stream: MediaStream
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }) } catch { throw new Error('We need microphone access to record. Allow it in your browser, or upload a file instead.') }
  const rec = new MediaRecorder(stream), parts: Blob[] = []
  rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data) }
  rec.start()
  const release = () => stream.getTracks().forEach((t) => t.stop())
  return {
    stop: () => new Promise<Blob>((resolve) => { rec.onstop = () => { release(); resolve(new Blob(parts, { type: rec.mimeType })) }; if (rec.state !== 'inactive') rec.stop(); else { release(); resolve(new Blob(parts)) } }),
    cancel: () => { rec.onstop = null; if (rec.state !== 'inactive') rec.stop(); release() },
  }
}

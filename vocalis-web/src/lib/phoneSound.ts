/** Sounds for the IVR simulator: ringing, key tones and recordings through a phone-line filter.
 * Spoken sentences are made by the phone network on the real call, so they show as text here. */

let ctx: AudioContext | null = null
const ac = () => (ctx ??= new AudioContext())
const DTMF: Record<string, [number, number]> = {
  '1': [697, 1209], '2': [697, 1336], '3': [697, 1477], '4': [770, 1209], '5': [770, 1336], '6': [770, 1477],
  '7': [852, 1209], '8': [852, 1336], '9': [852, 1477], '*': [941, 1209], '0': [941, 1336], '#': [941, 1477],
}
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))

function tone(freqs: number[], seconds: number, gain = 0.08) {
  const a = ac(), g = a.createGain(); g.gain.value = gain; g.connect(a.destination)
  const t = a.currentTime
  for (const f of freqs) { const o = a.createOscillator(); o.frequency.value = f; o.connect(g); o.start(t); o.stop(t + seconds) }
}

/** The beep before a message is recorded. */
export function beep() { tone([1000], 0.35, 0.06) }

export function keyTone(d: string) { const f = DTMF[d]; if (f) tone(f, 0.18) }

/** Two Indian-style rings (400 Hz pairs). */
export async function ring(times = 2) {
  for (let i = 0; i < times; i++) { tone([400, 450], 0.4, 0.05); await wait(600); tone([400, 450], 0.4, 0.05); await wait(2000) }
}

let stopFlag = 0
export function stopAll() { stopFlag++; current?.pause() }
let current: HTMLAudioElement | null = null

/** A recording, filtered to sound like a phone line (300–3400 Hz). */
/** Plays a file; with `clean`, as recorded (no phone filter). Resolves false if stopped, or if the file couldn't play when `clean` is set. */
export async function playUrl(url: string, clean = false) {
  const my = stopFlag
  const el = new Audio(url); el.crossOrigin = 'anonymous'; current = el
  if (!clean) try {
    const a = ac(), src = a.createMediaElementSource(el)
    const hp = a.createBiquadFilter(); hp.type = 'highpass'; hp.frequency.value = 300
    const lp = a.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 3400
    src.connect(hp).connect(lp).connect(a.destination)
  } catch { /* plays unfiltered */ }
  let failed = false
  await new Promise<void>((res) => { el.onended = () => res(); el.onerror = () => { failed = true; res() }; el.play().catch(() => { failed = true; res() }) })
  return my === stopFlag && !(clean && failed)
}

/** Audio from our server (a Blob), played through the phone-line filter. */
export async function playBlob(b: Blob) { const u = URL.createObjectURL(b); try { return await playUrl(u) } finally { setTimeout(() => URL.revokeObjectURL(u), 5000) } }

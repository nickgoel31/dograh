/** Sounds for the IVR simulator: ringing, key tones, recordings through a phone-line filter, and prompts read aloud by the browser's voice.
 * The browser's voice is close to, not the same as, the voice on a real call (that one comes from the phone network). */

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

export function keyTone(d: string) { const f = DTMF[d]; if (f) tone(f, 0.18) }

/** Two Indian-style rings (400 Hz pairs). */
export async function ring(times = 2) {
  for (let i = 0; i < times; i++) { tone([400, 450], 0.4, 0.05); await wait(600); tone([400, 450], 0.4, 0.05); await wait(2000) }
}

let stopFlag = 0
export function stopAll() { stopFlag++; window.speechSynthesis?.cancel(); current?.pause() }
let current: HTMLAudioElement | null = null

/** A recording, filtered to sound like a phone line (300–3400 Hz). */
export async function playUrl(url: string) {
  const my = stopFlag
  const el = new Audio(url); el.crossOrigin = 'anonymous'; current = el
  try {
    const a = ac(), src = a.createMediaElementSource(el)
    const hp = a.createBiquadFilter(); hp.type = 'highpass'; hp.frequency.value = 300
    const lp = a.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 3400
    src.connect(hp).connect(lp).connect(a.destination)
  } catch { /* plays unfiltered */ }
  await new Promise<void>((res) => { el.onended = () => res(); el.onerror = () => res(); el.play().catch(() => res()) })
  return my === stopFlag
}

function pickVoice(lang: string, woman: boolean | null) {
  const all = window.speechSynthesis?.getVoices() ?? []
  const base = lang.split('-')[0]
  const same = all.filter((v) => v.lang.replace('_', '-') === lang)
  const near = same.length ? same : all.filter((v) => v.lang.startsWith(base))
  const pool = near.length ? near : all
  if (woman == null) return pool[0]
  const female = /female|woman|zira|aditi|kajal|raveena|heera|swara|neerja|samantha|joanna|amy|emma|salli|kendra|kimberly|ivy|olivia|nicole|google.*(us|uk) english female|veena/i
  const match = pool.filter((v) => (female.test(v.name) ? woman : !woman))
  return match[0] ?? pool[0]
}

/** Read text aloud. `label` is the IVR voice label, used to pick a woman's or man's voice. */
export async function speak(text: string, lang: string, label = '') {
  const synth = window.speechSynthesis
  if (!synth || !text.trim()) return true
  const my = stopFlag
  if (!synth.getVoices().length) await new Promise<void>((r) => { synth.onvoiceschanged = () => r(); setTimeout(r, 800) })
  const u = new SpeechSynthesisUtterance(text)
  u.lang = lang
  const woman = /woman/i.test(label) ? true : /\bman\b/i.test(label) ? false : null
  const v = pickVoice(lang, woman); if (v) u.voice = v
  u.rate = 0.97
  await new Promise<void>((res) => { u.onend = () => res(); u.onerror = () => res(); synth.speak(u) })
  return my === stopFlag
}

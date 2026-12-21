import { http } from './http'

export type IvrNode = {
  type: 'menu' | 'say' | 'hours' | 'collect' | 'transfer' | 'voicemail' | 'agent' | 'hangup'
  label?: string; say?: string; next?: string | null; open?: string | null; closed?: string | null
  options?: Record<string, string>; keywords?: Record<string, string>; retries?: number; invalid?: string; on_fail?: string | null; agent_id?: string | null
  digits?: number; var?: string; number?: string; fail_say?: string; seconds?: number
  audio?: string | null // a recording the person made or uploaded, played instead of the voice reading `say`
}
export type IvrFlow = { start: string; nodes: Record<string, IvrNode> }
export type IvrSettings = { voice: string; language: string; speed?: number; volume?: number; pulse: 30 | 60; max_seconds: number | null; hard_cut_seconds?: number | null; input_wait?: number; no_retry?: boolean; hours: { enabled: boolean; tz: string; windows: { days: number[]; start: string; end: string }[]; closed_message: string } | null; paused_message: string; outbound_number?: string | null; ab?: { with: string; percent: number; goal: string; since?: string } | null }
export type Ivr = { id: string; name: string; status: 'draft' | 'live' | 'paused'; flow: IvrFlow; settings: IvrSettings; problems: string[]; numbers: string[]; calls: number; pulse_locked?: boolean; updated: string | null }
export type IvrOptions = { voices: { id: string; label: string; languages: string[]; native?: string[] }[]; languages: Record<string, string>; types: string[]; pricing: { pulse: number; per_minute: number }[] }
export type IvrCall = { id: number; ivr: string; ivr_id: string; from: string; to: string; started: string | null; seconds: number; outcome: string; path: string[]; pressed: string[]; voicemail_url: string | null; cost: number | null; billed: boolean | null; test?: boolean; campaign?: string | null }
export type IvrDial = { id: string; number: string; from: string; name: string | null; status: 'calling' | 'ringing' | 'answered' | 'ended' | 'no_answer' | 'busy' | 'failed' | 'cancelled'; reason: string | null; done: boolean; started_at: string | null; answered_at: string | null; ended_at: string | null; seconds: number; ringing_for: number }
export type IvrCallStep = { at: string | null; node: string; label: string; type: string | null; event: string | null; digits: string; speech: string }
export type IvrAb = { goal: string; goal_label: string; since: string | null; leader: string | null; note: string | null; menus: { id: string; name: string; share: number; calls: number; hits: number; rate: number; avg_seconds: number }[] }
export type IvrEstimate = { people: number; pickup_rate: number; avg_seconds: number; basis: string; pulse: number; per_minute?: number; expected?: number; most?: number }
export type IvrCallDetail = IvrCall & { transcript?: string; steps: IvrCallStep[]; answers: Record<string, string>; minutes: number; agent_run: number | null }
export type IvrCallFilter = { ivr?: string; outcome?: string; search?: string; start?: string; end?: string; format?: string }
const qs = (f: IvrCallFilter) => { const p = new URLSearchParams(); Object.entries(f).forEach(([k, v]) => v && p.set(k, v)); const s = p.toString(); return s ? `?${s}` : '' }
export type IvrAudio = { id: string; name: string; seconds: number; url: string; used_in: string[] }
export type IvrStep = { say: (string | { audio: string; text: string })[]; then: { kind: string; node?: string; prompt?: string; audio?: string | null; digits?: boolean; speech?: boolean; num_digits?: number; collect?: string; number?: string; agent_id?: string; tries?: number }; trail: string[] }
export type IvrOverview = { menus: number; calls: number; outcomes: Record<string, number>; spent: number }

export type IvrLive = { id: number; ivr: string; ivr_id: string; from: string; to: string; started: string | null; seconds: number; outcome: string; where: string; step: string; pressed: string[] }
export type IvrCampaign = { start_at?: string | null; id: string; name: string; ivr_id: string; ivr_name: string; status: 'scheduled' | 'running' | 'paused' | 'done'; number: string | null; total: number; dialed: number; answered: number; no_answer: number; failed: number; waiting: number }
export type IvrCampaignNew = { name: string; ivr_id: string; number_id?: string | null; csv_text: string; start_at?: string | null; timezone: string; slots: { day_of_week: number; start_time: string; end_time: string }[]; max_retries: number; retry_delay_minutes: number; consent_confirmed: boolean; dnc_checked: boolean }
export const ivrCampaigns = {
  list: () => http<IvrCampaign[]>('/ivr-campaigns'),
  create: (b: IvrCampaignNew) => http<IvrCampaign>('/ivr-campaigns', { method: 'POST', json: b }),
  act: (id: string, a: 'start' | 'pause' | 'resume') => http<IvrCampaign>(`/ivr-campaigns/${id}/${a}`, { method: 'POST' }),
  remove: (id: string) => http<void>(`/ivr-campaigns/${id}`, { method: 'DELETE' }),
  estimate: (ivr_id: string, people: number) => http<IvrEstimate>('/ivr-campaigns/estimate', { method: 'POST', json: { ivr_id, people } }),
  results: (id: string) => http<Blob>(`/ivr-campaigns/${id}/results.csv`, { blob: true }),
}
export const ivrApi = {
  speech: (text: string, voice: string, language: string, speed = 100, volume = 0) => http<Blob>('/ivr/speech', { method: 'POST', json: { text, voice, language, speed, volume }, blob: true, timeoutMs: 30000 }),
  live: () => http<IvrLive[]>('/ivr/live'),
  options: () => http<IvrOptions>('/ivr/options'),
  overview: () => http<IvrOverview>('/ivr/overview'),
  list: () => http<Ivr[]>('/ivr'),
  get: (id: string) => http<Ivr>(`/ivr/${id}`),
  importJson: (b: Record<string, unknown>) => http<Ivr>('/ivr/import', { method: 'POST', json: b }),
  exportJson: (id: string) => http<Blob>(`/ivr/${id}/export`, { blob: true }),
  create: (name: string, starter: boolean, kind: 'inbound' | 'outbound') => http<Ivr>('/ivr', { method: 'POST', json: { name, starter, kind } }),
  change: (id: string, b: { name?: string; flow?: IvrFlow; settings?: Partial<IvrSettings> }) => http<Ivr>(`/ivr/${id}`, { method: 'PATCH', json: b }),
  ab: (id: string) => http<IvrAb>(`/ivr/${id}/ab`),
  status: (id: string, status: 'live' | 'paused' | 'draft') => http<Ivr>(`/ivr/${id}/status?status=${status}`, { method: 'POST' }),
  remove: (id: string) => http<void>(`/ivr/${id}`, { method: 'DELETE' }),
  simulate: (id: string, b: { node?: string; digits?: string; speech?: string; tries?: number; vars?: Record<string, string>; open?: boolean; recorded?: boolean }) => http<IvrStep>(`/ivr/${id}/simulate`, { method: 'POST', json: b }),
  testCall: (id: string, number: string, mine: boolean) => http<{ ok: boolean; from: string }>(`/ivr/${id}/test-call`, { method: 'POST', json: { number, mine } }),
  dial: (id: string, number: string, consent: boolean, name?: string) => http<IvrDial>(`/ivr/${id}/dial`, { method: 'POST', json: { number, consent, name: name || null } }),
  dialStatus: (dialId: string) => http<IvrDial>(`/ivr/dials/${dialId}`),
  recentDials: () => http<IvrDial[]>('/ivr/dials/recent'),
  calls: (id?: string) => http<IvrCall[]>(id ? `/ivr/${id}/calls` : '/ivr/calls'),
  callList: (f: IvrCallFilter, offset = 0) => http<IvrCall[]>(`/ivr/calls${qs(f)}${qs(f) ? '&' : '?'}limit=200&offset=${offset}`),
  call: (id: number) => http<IvrCallDetail>(`/ivr/calls/${id}`),
  exportCalls: (f: IvrCallFilter, format: 'xlsx' | 'csv' = 'xlsx') => http<Blob>(`/ivr/calls/export${qs({ ...f, format })}`, { blob: true }),
  audio: () => http<IvrAudio[]>('/ivr/audio'),
  addAudio: (name: string, wav: Blob) => http<IvrAudio>(`/ivr/audio?name=${encodeURIComponent(name)}`, { method: 'POST', body: wav, headers: { 'Content-Type': 'audio/wav' }, timeoutMs: 120000 }),
  removeAudio: (id: string) => http<void>(`/ivr/audio/${id}`, { method: 'DELETE' }),
  attach: (numberId: string, ivrId: string | null) => http(`/numbers/${numberId}/ivr`, { method: 'POST', json: { ivr_id: ivrId } }),
}

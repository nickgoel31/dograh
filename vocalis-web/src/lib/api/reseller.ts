import { http } from './http'

export type Slab = { from: number; rate: number; rate_30?: number | null }
export type Reseller = {
  status: 'pending' | 'active' | 'suspended'; slug: string; address: string; custom_domain: string | null; domain_ok: boolean; cname_target: string
  brand_name: string; logo_url: string | null; primary_color: string | null; accent_color: string | null; support_email: string | null; support_phone: string | null
  tagline: string | null; default_rate: number | null; powered_by: boolean; wholesale_rate: number; customers: number
  voice_slabs: Slab[]; ivr_slabs: Slab[]; ivr_wholesale_rate: number; wholesale_slabs?: Slab[]; wholesale_ivr_slabs?: Slab[]; voice_pulse?: number; ivr_pulse?: number | null
}
export type ResellerForm = {
  slug: string; brand_name: string; logo_url: string | null; primary_color: string | null; accent_color: string | null; support_email: string | null
  support_phone: string | null; tagline: string | null; default_rate: number | null; custom_domain: string | null
  voice_slabs?: Slab[]; ivr_slabs?: Slab[]; voice_pulse?: number; ivr_pulse?: number
}
export type ResellerCustomer = { id: string; name: string; calls: number; minutes: number; revenue: number; cost: number; margin: number; rate: number | null; balance: number; joined: string | null; contact_email?: string | null; contact_phone?: string | null; products?: string[]; paused?: boolean }
export type ResellerSheet = { period: string; wholesale_rate: number; customers: ResellerCustomer[]; totals: { calls: number; minutes: number; revenue: number; cost: number; margin: number } }
export type SiteBrand = {
  reseller: boolean; name: string; logo?: string | null; primary?: string | null; accent?: string | null; support_email?: string | null; support_phone?: string | null
  tagline?: string | null; powered_by: boolean; powered_by_name?: string
}

export type PayField = { key: string; label: string; secret: boolean; optional: boolean }
export type PayProvider = { provider: string; label: string; link: string; fields: PayField[] }
export type PayAccount = { provider: string; label: string; sandbox: boolean; active: boolean; keys: Record<string, string> }
export type PayState = { providers: PayProvider[]; saved: PayAccount[] }

export const resellerApi = {
  brand: () => http<SiteBrand>('/brand'),
  get: () => http<Reseller>('/reseller'),
  check: (slug: string) => http<{ ok: boolean; address?: string; reason: string | null }>(`/reseller/check?slug=${encodeURIComponent(slug)}`),
  apply: (b: ResellerForm) => http<Reseller>('/reseller', { method: 'POST', json: b }),
  change: (b: Partial<Omit<ResellerForm, 'slug'>>) => http<Reseller>('/reseller', { method: 'PUT', json: b }),
  customers: () => http<ResellerSheet>('/reseller/customers'),
  payments: () => http<PayState>('/reseller/payments'),
  savePayment: (provider: string, credentials: Record<string, string>, sandbox: boolean) => http<PayState>(`/reseller/payments/${provider}`, { method: 'PUT', json: { credentials, sandbox } }),
  usePayment: (provider: string) => http<PayState>(`/reseller/payments/${provider}/activate`, { method: 'POST' }),
  pausePayment: (provider: string) => http<PayState>(`/reseller/payments/${provider}/pause`, { method: 'POST' }),
  removePayment: (provider: string) => http<PayState>(`/reseller/payments/${provider}`, { method: 'DELETE' }),
  manage: (id: string, b: Partial<{ products: string[]; paused: boolean; name: string; contact_email: string; contact_phone: string }>) => http<{ id: string; products: string[]; paused: boolean }>(`/reseller/customers/${id}`, { method: 'PUT', json: b }),
  invoiceDetails: () => http<InvoiceDetails>('/reseller/invoice-details'),
  saveInvoiceDetails: (b: InvoiceDetails) => http<InvoiceDetails>('/reseller/invoice-details', { method: 'PUT', json: b }),
  adjustWallet: (id: string, b: { money?: number; minutes?: number; note: string }) => http<{ balance: number; minutes: number }>(`/reseller/customers/${id}/wallet`, { method: 'POST', json: b }),
  setRate: (id: string, rate: number) => http<{ id: string; rate: number }>(`/reseller/customers/${id}/rate`, { method: 'PUT', json: { rate } }),
}
export type InvoiceDetails = { name: string; address: string; gstin: string; state: string; sac: string }

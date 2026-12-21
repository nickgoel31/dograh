import { http } from './http'

export type Payee = { upi_id: string | null; payee_name: string | null; qr_image: string | null; note: string | null; enabled: boolean }
export type PayeeForCustomer = { available: boolean; to?: string } & Partial<Payee>
export type Claim = { id: string; amount: number; reference: string | null; status: 'pending' | 'credited' | 'rejected'; credited: number | null; note: string | null; created: string | null; decided: string | null; from: string | null; screenshot: string | null; has_screenshot: boolean }

export const manualPayApi = {
  mine: () => http<Payee>('/manual-pay/mine'),
  save: (b: Partial<Payee>) => http<Payee>('/manual-pay/mine', { method: 'PUT', json: b }),
  remove: () => http<{ ok: boolean }>('/manual-pay/mine', { method: 'DELETE' }),
  payee: () => http<PayeeForCustomer>('/manual-pay/payee'),
  claims: () => http<{ claims: Claim[] }>('/manual-pay/claims'),
  send: (b: { amount: number; reference?: string; screenshot?: string }) => http<Claim>('/manual-pay/claims', { method: 'POST', json: b }),
  inbox: () => http<{ claims: Claim[] }>('/manual-pay/inbox'),
  credit: (id: string, b: { amount?: number; note?: string }) => http<Claim>(`/manual-pay/inbox/${id}/credit`, { method: 'POST', json: b }),
  reject: (id: string, b: { note?: string }) => http<Claim>(`/manual-pay/inbox/${id}/reject`, { method: 'POST', json: b }),
}

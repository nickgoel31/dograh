import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface UI {
  mode: 'test' | 'live'
  view: 'simple' | 'advanced'
  theme: 'light' | 'dark'
  collapsed: boolean
  platform: 'voice' | 'chat' | 'api' | 'ivr'
  mobileNav: boolean
  palette: boolean
  guide: boolean // opens the setup guide
  chosen: Record<string, string[]> // per user: the products they switched on (none saved = all of them)
  playground: string | null // agent id when voice modal open
  workspace: number
  workspaceId: string | null
  dirty: boolean
  acting: { id: string; name: string } | null // a sub-account's agent opened from the main account: its requests go to that sub-account
  set: (p: Partial<UI>) => void
}
export const useUI = create<UI>()(
  persist(
    (set) => ({
      mode: 'live', view: 'simple', theme: 'light', collapsed: false, platform: 'voice', mobileNav: false,
      palette: false, guide: false, chosen: {}, playground: null, workspace: 0, workspaceId: null, dirty: false, acting: null,
      set: (p) => set(p),
    }),
    { name: 'vocalis-ui', partialize: (s) => ({ mode: s.mode, view: s.view, theme: s.theme, collapsed: s.collapsed, platform: s.platform, chosen: s.chosen, workspace: s.workspace, workspaceId: s.workspaceId }) },
  ),
)

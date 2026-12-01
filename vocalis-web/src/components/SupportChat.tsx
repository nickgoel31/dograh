import { Bubble } from '@typebot.io/react'
import { useQuery } from '@tanstack/react-query'
import { http } from '@/lib/api/http'
import { USE_MOCKS } from '@/lib/api'
import { useUI } from '@/store/ui'

/** The Typebot flow behind the chat bubble, and the server it runs on. Point these at another flow without a code change. */
const BOT: string = import.meta.env.VITE_SUPPORT_BOT || 'open-ai-assistant-chat-ufibgmc'
const HOST: string = import.meta.env.VITE_SUPPORT_BOT_HOST || 'https://bot.swarvoai.com'
const HOURS = 3600 * 1000

type Session = { token: string; name: string; email: string; workspace: string }

/**
 * The support assistant. It is given a short-lived signed token for the person and workspace they are in, so it can look at their own wallet,
 * numbers, calls and support requests, and nothing else. If the token cannot be fetched the chat still opens, and the assistant says it cannot see the account.
 */
export function SupportChat() {
  const workspaceId = useUI((s) => s.workspaceId)
  const q = useQuery({
    queryKey: ['support-session', workspaceId],
    queryFn: () => http<Session>('/support/token', { method: 'POST' }),
    enabled: !USE_MOCKS, staleTime: 2 * HOURS, refetchInterval: 2.5 * HOURS, retry: 1,
  })
  if (q.isPending && !USE_MOCKS) return null // open the chat once we know who is asking, so its first message can greet them
  const who = q.data
  return (
    <Bubble
      key={who?.workspace ?? 'anonymous'}
      typebot={BOT}
      apiHost={HOST}
      prefilledVariables={who ? { support_token: who.token, user_name: who.name, user_email: who.email, workspace_name: who.workspace } : {}}
      theme={{
        button: { backgroundColor: '#1D1D1D' },
        chatWindow: { width: '408px', height: '680px', maxHeight: 'calc(100vh - 110px)', borderRadius: '20px' },
      }}
    />
  )
}

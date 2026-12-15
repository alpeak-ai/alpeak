import type { ReactNode } from 'react'
import type { AdminMember } from '../types'

/** A screen only the hosted service has (see index.tsx). */
export interface HostedAdminScreen {
  /** Its address, /settings/admin/<id>. */
  id: string
  /** Older addresses that open it too. */
  aliases?: string[]
  /** The row in Admin's Server group and the screen's title, translated. */
  title: () => string
  render: (ctx: { members: AdminMember[]; openMember: (userId: string) => void }) => ReactNode
}

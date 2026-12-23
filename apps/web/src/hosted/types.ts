import type { ReactNode } from 'react'
import type { AdminMember } from '../types'

/** A screen only the hosted service has (see index.tsx). */
export interface HostedAdminScreen {
  /** Its address, /settings/admin/<id>. */
  id: string
  /** Other addresses that open it. With 'versions' it takes the place of Admin > Versions. */
  aliases?: string[]
  /** The row in Admin's Server group and the screen's title, translated. */
  title: () => string
  render: (ctx: { members: AdminMember[]; openMember: (userId: string) => void }) => ReactNode
}

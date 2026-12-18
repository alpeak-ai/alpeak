import type { HostedAdminScreen } from './types'

/** Screens only the hosted Alpeak service has, the web side of the API's `app.hosted`
 *  (services/api/app/extensions.py). The hosted web build replaces this file with its
 *  own; a self-hosted build has none, so nothing shows. */

export type { HostedAdminScreen }

export const adminScreens: HostedAdminScreen[] = []

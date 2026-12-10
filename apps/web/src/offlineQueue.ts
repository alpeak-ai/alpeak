/** Offline queue for manual session logs (DESIGN.md §13).
 *
 * Manual logs are queued locally (IndexedDB) and synced on reconnect.
 * Manual wins on reconcile - if there's a conflict, the manual entry takes precedence.
 *
 * Each log carries the account that queued it (`owner`, auth.accountId()): only that
 * account sees and sends it, so a shared device never sends one person's workout under
 * another's sign-in. Signing out clears the queue (localData.forgetLocalData); after a
 * forced sign-out the logs wait for that account, and go once another one signs in.
 */

import { accountId } from './auth'

const DB_NAME = 'ai-gym-coach-offline'
const DB_VERSION = 1
const STORE_NAME = 'pendingLogs'

interface QueuedLog {
  id: string
  planId: string
  sessionId: string
  entries: Array<{
    prescription_id: string
    sets?: number | null
    reps?: number | null
    weight_kg?: number | null
    rpe?: number | null
  }>
  markDone: boolean
  /** The live workout's warm-up, done or skipped. */
  warmUp?: 'done' | 'skipped'
  /** The live workout's start, with the device's UTC offset. */
  startedAt?: string
  timestamp: number
  retryCount: number
  /** The account that queued it; logs queued before this field existed have none. */
  owner?: string
}

/** The server refused the log for good (bad data, the plan or session is gone): sending it
 *  again can't work, so it leaves the queue instead of being retried every minute. Sign-in,
 *  consent (403), conflicts and rate limits are retried. */
const PERMANENT_REFUSAL = new Set([400, 404, 410, 422])

let db: IDBDatabase | null = null

/** Open the IndexedDB database. */
async function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION)
    
    request.onerror = () => {
      console.error('Failed to open offline DB:', request.error)
      reject(request.error)
    }
    
    request.onsuccess = () => {
      db = request.result
      resolve(request.result)
    }
    
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'id' })
      }
    }
  })
}

/** Ensure the database is open. */
async function ensureDB(): Promise<IDBDatabase> {
  if (db) return db
  return openDB()
}

/** Queue a log entry for offline sync. */
export async function queueLog(
  planId: string,
  sessionId: string,
  entries: Array<{
    prescription_id: string
    sets?: number | null
    reps?: number | null
    weight_kg?: number | null
    rpe?: number | null
  }>,
  markDone = true,
  warmUp?: 'done' | 'skipped',
  startedAt?: string,
): Promise<string> {
  try {
    const database = await ensureDB()
    const store = database.transaction(STORE_NAME, 'readwrite').objectStore(STORE_NAME)
    
    const log: QueuedLog = {
      id: crypto.randomUUID(),
      planId,
      sessionId,
      entries,
      markDone,
      ...(warmUp ? { warmUp } : {}),
      ...(startedAt ? { startedAt } : {}),
      timestamp: Date.now(),
      retryCount: 0,
      owner: accountId(),
    }
    
    return new Promise((resolve, reject) => {
      const request = store.add(log)
      request.onsuccess = () => resolve(log.id)
      request.onerror = () => reject(request.error)
    })
  } catch (error) {
    console.error('Failed to queue log:', error)
    throw error
  }
}

/** The signed-in account's pending logs (another account's stay queued, unseen). */
export async function getPendingLogs(): Promise<QueuedLog[]> {
  const me = accountId()
  return (await allLogs()).filter((log) => (log.owner ?? '') === me)
}

async function allLogs(): Promise<QueuedLog[]> {
  try {
    const database = await ensureDB()
    const store = database.transaction(STORE_NAME, 'readonly').objectStore(STORE_NAME)
    
    return new Promise((resolve, reject) => {
      const request = store.getAll()
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
    })
  } catch (error) {
    console.error('Failed to get pending logs:', error)
    return []
  }
}

/** Remove a log from the queue after successful sync. */
export async function removeLog(id: string): Promise<void> {
  try {
    const database = await ensureDB()
    const store = database.transaction(STORE_NAME, 'readwrite').objectStore(STORE_NAME)
    
    return new Promise((resolve, reject) => {
      const request = store.delete(id)
      request.onsuccess = () => resolve()
      request.onerror = () => reject(request.error)
    })
  } catch (error) {
    console.error('Failed to remove log:', error)
    throw error
  }
}

/** Remove all logs for a specific session. */
export async function removeLogsForSession(sessionId: string): Promise<void> {
  try {
    const database = await ensureDB()
    database.transaction(STORE_NAME, 'readwrite').objectStore(STORE_NAME)
    
    const logs = await getPendingLogs()
    
    for (const log of logs) {
      if (log.sessionId === sessionId) {
        await removeLog(log.id)
      }
    }
  } catch (error) {
    console.error('Failed to remove logs for session:', error)
    throw error
  }
}

/** Clear all pending logs. */
export async function clearQueue(): Promise<void> {
  try {
    const database = await ensureDB()
    const store = database.transaction(STORE_NAME, 'readwrite').objectStore(STORE_NAME)
    
    return new Promise((resolve, reject) => {
      const request = store.clear()
      request.onsuccess = () => resolve()
      request.onerror = () => reject(request.error)
    })
  } catch (error) {
    console.error('Failed to clear queue:', error)
    throw error
  }
}

/** Remove every queued log that belongs to another account than the signed-in one. */
export async function dropOtherAccountsLogs(): Promise<void> {
  const me = accountId()
  for (const log of await allLogs()) {
    if ((log.owner ?? '') !== me) await removeLog(log.id)
  }
}

/** Check if there are pending logs in the queue. */
export async function hasPendingLogs(): Promise<boolean> {
  const logs = await getPendingLogs()
  return logs.length > 0
}

/** Get the count of pending logs. */
export async function getPendingCount(): Promise<number> {
  const logs = await getPendingLogs()
  return logs.length
}

/** Increment retry count for a log. */
export async function incrementRetry(logId: string): Promise<void> {
  try {
    const database = await ensureDB()
    const store = database.transaction(STORE_NAME, 'readwrite').objectStore(STORE_NAME)
    
    return new Promise((resolve, reject) => {
      const getRequest = store.get(logId)
      getRequest.onsuccess = () => {
        const log = getRequest.result
        if (log) {
          log.retryCount += 1
          const putRequest = store.put(log)
          putRequest.onsuccess = () => resolve()
          putRequest.onerror = () => reject(putRequest.error)
        } else {
          resolve() // Log doesn't exist, that's fine
        }
      }
      getRequest.onerror = () => reject(getRequest.error)
    })
  } catch (error) {
    console.error('Failed to increment retry:', error)
    throw error
  }
}

/** Sync all pending logs to the server. */
export async function syncQueue(): Promise<{
  synced: number
  failed: number
  errors: string[]
}> {
  const logs = await getPendingLogs()
  const results = { synced: 0, failed: 0, errors: [] as string[] }
  
  for (const log of logs) {
    try {
      // Import here to avoid circular dependency
      const { logSession } = await import('./api')
      
      await logSession(log.planId, log.sessionId, log.entries, log.markDone, log.warmUp, log.startedAt)
      await removeLog(log.id)
      results.synced++
    } catch (error) {
      results.failed++
      results.errors.push(`Failed to sync log ${log.id}: ${error}`)
      const { HttpError } = await import('./api')
      if (error instanceof HttpError && PERMANENT_REFUSAL.has(error.status)) await removeLog(log.id)
      else await incrementRetry(log.id)
    }
  }
  
  return results
}

/** Initialize the offline queue and set up online/offline handlers. */
export function initOfflineQueue(): void {
  // Listen for online/offline events
  window.addEventListener('online', async () => {
    console.log('Back online, syncing pending logs...')
    const result = await syncQueue()
    if (result.synced > 0) {
      console.log(`Synced ${result.synced} pending logs`)
    }
    if (result.failed > 0) {
      console.warn(`Failed to sync ${result.failed} logs`)
    }
  })
  
  // Optionally: periodically check for pending logs even when online
  // This ensures logs are synced even if the user never went offline
  setInterval(async () => {
    if (navigator.onLine) {
      const count = await getPendingCount()
      if (count > 0) {
        console.log(`Found ${count} pending logs, syncing...`)
        await syncQueue()
      }
    }
  }, 60000) // Check every minute
}

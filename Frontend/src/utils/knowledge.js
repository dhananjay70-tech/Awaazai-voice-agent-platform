// Pure helpers for the knowledge base screens (no React), so the rules can be unit tested.

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024 // the Backend default (KNOWLEDGE_MAX_UPLOAD_BYTES); the server has the final say
export const ACCEPTED_EXTENSIONS = ['.pdf', '.txt', '.csv']
export const ACCEPT_ATTRIBUTE = ACCEPTED_EXTENSIONS.join(',')
export const POLL_INTERVAL_MS = 2000
export const STUCK_AFTER_MS = 10 * 60 * 1000 // the Backend treats a source processing for longer than this as lost

const STATUS = {
  queued: { label: 'Queued', tone: 'badge-info', working: true },
  processing: { label: 'Processing', tone: 'badge-info', working: true },
  ready: { label: 'Ready', tone: 'badge-success', working: false },
  failed: { label: 'Failed', tone: 'badge-error', working: false },
}

export function statusInfo(status) {
  return STATUS[status] ?? { label: String(status), tone: '', working: false }
}

/** True when a source has been "working" far longer than indexing takes (e.g. the server restarted mid-way). */
export function isStuck(source, now = Date.now()) {
  const since = Date.parse(source?.updated_at ?? '')
  return statusInfo(source?.status).working && Number.isFinite(since) && now - since > STUCK_AFTER_MS
}

/** True while any source is still being indexed, i.e. the list should keep refreshing. */
export function hasWork(sources) {
  return (sources ?? []).some((item) => statusInfo(item.status).working)
}

export function formatBytes(bytes) {
  if (bytes == null) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/** Returns an error message for a file the server would refuse, or null. The server re-checks everything. */
export function validateUpload(file, maxBytes = MAX_UPLOAD_BYTES) {
  if (!file) return 'Choose a file to upload.'
  const name = String(file.name ?? '')
  const dot = name.lastIndexOf('.')
  const extension = dot > 0 ? name.slice(dot).toLowerCase() : ''
  if (!ACCEPTED_EXTENSIONS.includes(extension)) return 'Only PDF, TXT and CSV files can be uploaded.'
  if (file.size === 0) return 'This file is empty.'
  if (file.size > maxBytes) return `This file is ${formatBytes(file.size)}. The limit is ${formatBytes(maxBytes)}.`
  return null
}

/** Returns an error message for an address that can not be a public web page, or null. The server does the real check. */
export function validateWebsiteUrl(value) {
  const text = String(value ?? '').trim()
  if (!text) return 'Enter a web address.'
  let url
  try {
    url = new URL(text)
  } catch {
    return 'Enter a full web address, for example https://example.com/faq.'
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return 'Only http:// and https:// addresses are supported.'
  if (url.username || url.password) return 'Addresses containing a user name or password are not allowed.'
  return null
}

export function isAttached(source, agentId) {
  return Boolean(agentId) && (source.agent_ids ?? []).includes(agentId)
}

/** How many ready sources an agent can use, and how many are attached in total. */
export function agentKnowledgeCounts(sources, agentId) {
  const attached = (sources ?? []).filter((item) => isAttached(item, agentId))
  return { total: attached.length, ready: attached.filter((item) => item.status === 'ready').length }
}

/** Insert or replace a source (matched by id), keeping newest-first order for new ones. */
export function upsertSource(sources, source) {
  const list = sources ?? []
  return list.some((item) => item.id === source.id) ? list.map((item) => (item.id === source.id ? source : item)) : [source, ...list]
}

export function scorePercent(score) {
  return `${Math.round(Math.max(0, Math.min(1, score)) * 100)}%`
}

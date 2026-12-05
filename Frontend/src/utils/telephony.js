import { ApiError } from '../api/client.js'

// Telephony display helpers and credential/own-number validation (mirrors the Backend; the Backend checks everything again).

export const CONNECTION_LABELS = { verified: 'Verified', failed: 'Verification failed', unverified: 'Not verified' }
export const CONNECTION_TONES = { verified: 'badge-success', failed: 'badge-error', unverified: 'badge-warning' }
export const CALL_LABELS = { ringing: 'Ringing', in_progress: 'In progress', completed: 'Completed', rejected: 'Rejected', failed: 'Failed' }
export const CALL_TONES = { ringing: 'badge-accent', in_progress: 'badge-accent', completed: 'badge-success', rejected: 'badge-warning', failed: 'badge-error' }
export const INBOUND_LABELS = { active: 'Active', pending: 'Waiting for provider', off: 'Off' }
export const INBOUND_TONES = { active: 'badge-success', pending: 'badge-warning', off: '' }
export const VERIFICATION_LABELS = { verified: 'Verified', pending: 'Verification pending', failed: 'Verification failed' }
export const VERIFICATION_TONES = { verified: 'badge-success', pending: 'badge-warning', failed: 'badge-error' }

export const PROVIDER_META = {
  plivo: { id: 'plivo', name: 'Plivo', tagline: 'Connect account', accountIdLabel: 'Auth ID', secretLabel: 'Auth Token' },
  twilio: { id: 'twilio', name: 'Twilio', tagline: 'Connect account', accountIdLabel: 'Account SID', secretLabel: 'Auth Token' },
  exotel: { id: 'exotel', name: 'Exotel', tagline: 'Connect account', accountIdLabel: 'Account SID', secretLabel: 'API Token' },
  sip: { id: 'sip', name: 'Other SIP Provider', tagline: 'Configure SIP connection', accountIdLabel: 'SIP Host', secretLabel: 'SIP Password' },
}

export const COUNTRY_CODES = [
  { code: '+91', label: 'India (+91)', placeholder: '9876543210' },
  { code: '+1', label: 'United States / Canada (+1)', placeholder: '4155552671' },
  { code: '+44', label: 'United Kingdom (+44)', placeholder: '7911123456' },
  { code: '+65', label: 'Singapore (+65)', placeholder: '81234567' },
  { code: '+971', label: 'UAE (+971)', placeholder: '501234567' },
  { code: '+61', label: 'Australia (+61)', placeholder: '412345678' },
]

const REJECT_REASONS = {
  inbound_disabled: 'Inbound calls were switched off for this number.',
  number_not_verified: 'Number ownership has not been verified yet.',
  no_agent: 'No agent was assigned to the number.',
  unsupported_language: 'The agent’s language has no voice mode for phone calls.',
  not_configured: 'Telephony was not fully configured on the server.',
  busy: 'Too many calls were already in progress.',
}
const ERROR_REASONS = {
  stream_not_started: 'The call ended before the audio connection started.',
  stream_failed: 'The audio connection to the agent failed.',
  interrupted: 'The call never reported its end (the server stopped or restarted).',
  capacity: 'The voice service was at capacity.',
  max_duration: 'The call reached the maximum duration.',
  unsupported_format: 'The provider sent audio in an unexpected format.',
  internal_error: 'An unexpected error occurred.',
  stt_not_configured: 'Speech recognition (Deepgram) is not configured on the voice service.',
  stt_provider_error: 'Speech recognition stopped unexpectedly during the call.',
}

export function providerLabel(providerId) {
  if (providerId === 'forwarding') return 'Call forwarding'
  return PROVIDER_META[providerId]?.name ?? providerId
}

/** Why a call was rejected or failed, in words; null for a call that went normally. */
export function callProblem(call) {
  if (call.status === 'rejected') return REJECT_REASONS[call.reject_reason] ?? 'The call was rejected.'
  if (call.status === 'failed') return ERROR_REASONS[call.error_code] ?? (call.error_code ? `Error: ${call.error_code}` : 'The call failed.')
  return null
}

export function formatCallDuration(seconds) {
  if (seconds == null) return '—'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return m ? `${m}m ${s}s` : `${s}s`
}

function countryCodeLength(digits) {
  if (digits[0] === '1' || digits[0] === '7') return 1
  const two = digits.slice(0, 2)
  if (['20', '27', '30', '31', '32', '33', '34', '36', '39', '40', '41', '43', '44', '45', '46', '47', '48', '49', '51', '52', '53', '54', '55', '56', '57', '58', '60', '61', '62', '63', '64', '65', '66', '81', '82', '84', '86', '90', '91', '92', '93', '94', '95', '98'].includes(two)) return 2
  return 3
}

/** "+918041234567" -> "+91 8041234567" (display only; the number itself is never rewritten). */
export function displayNumber(e164) {
  if (typeof e164 !== 'string' || !/^\+\d{8,15}$/.test(e164)) return typeof e164 === 'string' ? e164 : '—'
  const digits = e164.slice(1)
  const n = countryCodeLength(digits)
  return `+${digits.slice(0, n)} ${digits.slice(n)}`
}

export function validateCredentials({ provider = 'plivo', authId, authToken }) {
  const errors = {}
  const id = (authId ?? '').trim()
  if (provider === 'twilio') {
    if (!id) errors.authId = 'Enter your Twilio Account SID.'
    else if (!/^AC[A-Za-z0-9]{32}$/.test(id)) errors.authId = 'A Twilio Account SID starts with AC followed by 32 characters.'
    const token = (authToken ?? '').trim()
    if (!token) errors.authToken = 'Enter your Twilio Auth Token.'
    else if (token.length < 8 || /\s/.test(token)) errors.authToken = 'That does not look like an Auth Token (at least 8 characters, no spaces).'
    return errors
  }
  if (!id) errors.authId = 'Enter your Plivo Auth ID.'
  else if (!/^[A-Za-z0-9]{10,64}$/.test(id)) errors.authId = 'An Auth ID is 10–64 letters and digits (it looks like MAXXXXXXXXXXXXXXXXXX).'
  const token = (authToken ?? '').trim()
  if (!token) errors.authToken = 'Enter your Plivo Auth Token.'
  else if (token.length < 8 || /\s/.test(token)) errors.authToken = 'That does not look like an Auth Token (at least 8 characters, no spaces).'
  return errors
}

export function validateOwnNumber({ countryCode, phoneNumber, connectionMethod, provider, forwardingTargetNumberId }) {
  const errors = {}
  const raw = (phoneNumber ?? '').trim()
  const digits = raw.replace(/\D/g, '')
  if (!digits) {
    errors.phoneNumber = 'Enter your phone number.'
  } else if (countryCode === '+91') {
    const local = digits.startsWith('91') && digits.length === 12 ? digits.slice(2) : (digits.startsWith('0') && digits.length === 11 ? digits.slice(1) : digits)
    if (!/^\d{10}$/.test(local)) errors.phoneNumber = 'Enter a 10-digit Indian (+91) mobile or business number.'
  } else {
    const full = raw.startsWith('+') ? digits : countryCode.slice(1) + digits
    if (full.length < 8 || full.length > 15) errors.phoneNumber = 'Enter a valid phone number (8–15 digits total).'
  }
  if (connectionMethod === 'existing_provider' && !provider) {
    errors.provider = 'Select a connected provider account.'
  }
  if (connectionMethod === 'call_forwarding' && !forwardingTargetNumberId) {
    errors.forwardingTargetNumberId = 'Select a connected provider number to forward calls to.'
  }
  return errors
}

export function validateBuy({ confirmed, providerName = 'the provider' }) {
  return confirmed ? {} : { confirmed: `Confirm that you understand ${providerName} will bill you for this number.` }
}

/** The server's own message for a failed request, or a generic one. */
export const messageOf = (failure) => (failure instanceof ApiError ? failure.message : 'Something went wrong. Please try again.')

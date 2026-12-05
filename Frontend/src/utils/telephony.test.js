import assert from 'node:assert/strict'
import test from 'node:test'
import { callProblem, displayNumber, formatCallDuration, validateBuy, validateCredentials, validateOwnNumber } from './telephony.js'

test('credential validation mirrors the backend for Plivo and Twilio', () => {
  assert.deepEqual(validateCredentials({ provider: 'plivo', authId: 'MAABCDEFGHIJKLMNOPQR', authToken: 'a-valid-looking-token' }), {})
  assert.ok(validateCredentials({ provider: 'plivo', authId: '', authToken: '' }).authId)
  assert.ok(validateCredentials({ provider: 'plivo', authId: 'short', authToken: 'long-enough-token' }).authId)
  assert.ok(validateCredentials({ provider: 'plivo', authId: 'has spaces in it!!', authToken: 'long-enough-token' }).authId)
  assert.ok(validateCredentials({ provider: 'plivo', authId: 'MAABCDEFGHIJKLMNOPQR', authToken: 'short' }).authToken)
  assert.ok(validateCredentials({ provider: 'plivo', authId: 'MAABCDEFGHIJKLMNOPQR', authToken: 'has a space inside' }).authToken)

  assert.deepEqual(validateCredentials({ provider: 'twilio', authId: 'ACXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX', authToken: 'a-valid-looking-token' }), {})
  assert.ok(validateCredentials({ provider: 'twilio', authId: 'MA123', authToken: 'a-valid-looking-token' }).authId)
  assert.ok(validateCredentials({ provider: 'twilio', authId: '', authToken: '' }).authToken)
})

test('own-number validation checks Indian +91 and connection method requirements', () => {
  assert.deepEqual(
    validateOwnNumber({ countryCode: '+91', phoneNumber: '9876543210', connectionMethod: 'call_forwarding', forwardingTargetNumberId: 'n1' }),
    {},
  )
  assert.ok(validateOwnNumber({ countryCode: '+91', phoneNumber: '12345', connectionMethod: 'call_forwarding', forwardingTargetNumberId: 'n1' }).phoneNumber)
  assert.ok(validateOwnNumber({ countryCode: '+91', phoneNumber: '9876543210', connectionMethod: 'call_forwarding', forwardingTargetNumberId: '' }).forwardingTargetNumberId)
  assert.ok(validateOwnNumber({ countryCode: '+1', phoneNumber: '4155550100', connectionMethod: 'existing_provider', provider: '' }).provider)
})

test('renting needs the bill to be acknowledged', () => {
  assert.ok(validateBuy({ confirmed: false, providerName: 'Plivo' }).confirmed)
  assert.deepEqual(validateBuy({ confirmed: true, providerName: 'Plivo' }), {})
})

test('call problems are explained in words and a normal call has none', () => {
  assert.equal(callProblem({ status: 'completed' }), null)
  assert.match(callProblem({ status: 'rejected', reject_reason: 'busy' }), /Too many calls/)
  assert.match(callProblem({ status: 'failed', error_code: 'stream_failed' }), /audio connection/)
  assert.equal(callProblem({ status: 'failed', error_code: 'weird' }), 'Error: weird')
  assert.equal(callProblem({ status: 'failed' }), 'The call failed.')
  assert.equal(callProblem({ status: 'rejected', reject_reason: 'new_reason' }), 'The call was rejected.')
})

test('numbers and durations are displayed without inventing values', () => {
  assert.equal(displayNumber('+918041234567'), '+91 8041234567')
  assert.equal(displayNumber(null), '—')
  assert.equal(formatCallDuration(null), '—')
  assert.equal(formatCallDuration(62), '1m 2s')
  assert.equal(formatCallDuration(9), '9s')
})

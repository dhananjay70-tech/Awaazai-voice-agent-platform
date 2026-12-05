import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)

const READY = {
  provider: 'plivo',
  ready: true,
  inbound_ready: false,
  checks: [
    { id: 'encryption', label: 'Credential encryption', ok: true, detail: 'Provider secrets are encrypted at rest.' },
    { id: 'public_url', label: 'Public HTTPS URL for webhooks', ok: true, detail: 'https://backend.example.com' },
    { id: 'voice_ws', label: 'Secure WebSocket URL for call audio', ok: true, detail: 'wss://voice.example.com/telephony/plivo/stream' },
    { id: 'internal_secret', label: 'Backend ⇄ VoiceAgent shared secret', ok: true, detail: 'Configured.' },
  ],
  setup_checks: [
    { id: 'provider_connected', label: 'Provider connected', ok: true, detail: 'Plivo' },
    { id: 'number_verified', label: 'Number verified', ok: true, detail: '1 verified number.' },
    { id: 'public_url', label: 'Public HTTPS URL for webhooks', ok: true, detail: 'https://backend.example.com' },
    { id: 'voice_ws', label: 'Secure WebSocket URL for call audio', ok: true, detail: 'wss://voice.example.com/telephony/plivo/stream' },
    { id: 'internal_secret', label: 'Backend ⇄ VoiceAgent shared secret', ok: true, detail: 'Configured.' },
    { id: 'agent_assigned', label: 'Agent assigned', ok: false, detail: 'Assign a voice-capable AwaazAI agent to a verified number.' },
    { id: 'inbound_ready', label: 'Inbound calling ready', ok: false, detail: 'Complete the missing checks above before enabling inbound calling.' },
  ],
  providers: [
    {
      id: 'plivo',
      name: 'Plivo',
      tagline: 'Connect account',
      description: 'Connect your Plivo account.',
      supported: true,
      coming_soon: false,
      account_id_label: 'Auth ID',
      account_id_hint: 'MAXXXXXXXXXXXXXXXXXX',
      secret_label: 'Auth Token',
      credentials_help: 'Find both in the Plivo console under Overview -> API Keys & Credentials.',
      answer_url: 'https://backend.example.com/api/v1/telephony/plivo/answer',
      hangup_url: 'https://backend.example.com/api/v1/telephony/plivo/hangup',
      stream_status_url: 'https://backend.example.com/api/v1/telephony/plivo/stream-status',
      stream_ws_url: 'wss://voice.example.com/telephony/plivo/stream',
    },
    {
      id: 'twilio',
      name: 'Twilio',
      tagline: 'Connect account',
      description: 'Connect your Twilio account.',
      supported: true,
      coming_soon: false,
      account_id_label: 'Account SID',
      account_id_hint: 'ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
      secret_label: 'Auth Token',
      credentials_help: 'Find both in the Twilio Console under Account Info.',
      answer_url: 'https://backend.example.com/api/v1/telephony/twilio/answer',
      hangup_url: 'https://backend.example.com/api/v1/telephony/twilio/hangup',
      stream_status_url: 'https://backend.example.com/api/v1/telephony/twilio/stream-status',
      stream_ws_url: 'wss://voice.example.com/telephony/twilio/stream',
    },
    {
      id: 'exotel',
      name: 'Exotel',
      tagline: 'Connect account',
      description: 'Indian cloud telephony via Exotel.',
      supported: false,
      coming_soon: true,
      coming_soon_reason: 'Exotel integration is coming soon.',
      account_id_label: 'Account SID',
      account_id_hint: '',
      secret_label: 'API Token',
      credentials_help: '',
    },
    {
      id: 'sip',
      name: 'Other SIP Provider',
      tagline: 'Configure SIP connection',
      description: 'Custom SIP trunk.',
      supported: false,
      coming_soon: true,
      coming_soon_reason: 'Direct SIP trunk termination is coming soon.',
      account_id_label: 'SIP Domain / Host',
      account_id_hint: '',
      secret_label: 'SIP Password',
      credentials_help: '',
    },
  ],
  answer_url: 'https://backend.example.com/api/v1/telephony/plivo/answer',
  hangup_url: 'https://backend.example.com/api/v1/telephony/plivo/hangup',
  stream_status_url: 'https://backend.example.com/api/v1/telephony/plivo/stream-status',
  stream_ws_url: 'wss://voice.example.com/telephony/plivo/stream',
}

const connection = (o = {}) => ({
  id: 'c1',
  provider: 'plivo',
  account_id: 'MAABCDEFGHIJKLMNOPQR',
  account_name: 'Acme Telecom',
  status: 'verified',
  last_verified_at: '2026-02-01T10:00:00Z',
  last_error_code: null,
  last_error_message: null,
  created_at: '2026-02-01T09:00:00Z',
  ...o,
})

const number = (o = {}) => ({
  id: 'n1',
  e164: '+918041234567',
  provider: 'plivo',
  routing_provider: 'plivo',
  country: 'IN',
  number_type: 'fixed',
  ownership_type: 'provider',
  connection_method: null,
  forwarding_target_number_id: null,
  forwarding_target_e164: null,
  verified: true,
  verification_status: 'verified',
  verification_expires_at: null,
  verified_at: '2026-02-01T09:00:00Z',
  agent_id: null,
  agent_name: null,
  inbound_enabled: false,
  routing_applied: false,
  inbound_status: 'off',
  created_at: '2026-02-01T09:00:00Z',
  ...o,
})

const call = (o = {}) => ({
  id: 'k1',
  number_id: 'n1',
  number: '+918041234567',
  provider: 'plivo',
  agent_id: 'a1',
  agent_name: 'Alpha',
  direction: 'inbound',
  from_number: '+919876543210',
  status: 'completed',
  reject_reason: null,
  error_code: null,
  hangup_cause: 'Normal Hangup',
  started_at: '2026-02-02T10:00:00Z',
  ended_at: '2026-02-02T10:01:00Z',
  duration_seconds: 62,
  conversation_id: 'cv1',
  ...o,
})

const dlg = () => within(document.querySelector('dialog[open]'))

function connected({ numbers = [number()], conn = connection(), conns, config = READY } = {}) {
  const list = conns ?? (conn ? [conn] : [])
  vi.mocked(api.telephony.config).mockResolvedValue(config)
  vi.mocked(api.telephony.connections).mockResolvedValue(list)
  vi.mocked(api.telephony.connection).mockResolvedValue(list[0] ?? null)
  vi.mocked(api.telephony.numbers).mockResolvedValue(numbers)
}

describe('Phone numbers page', () => {
  it('shows all five telephony provider options and no fake numbers when nothing is connected', async () => {
    renderApp('/phone-numbers')
    expect(await screen.findByText('Plivo is not connected')).toBeTruthy()
    const tablist = screen.getByRole('tablist', { name: 'Telephony connection options' })
    for (const label of ['Plivo', 'Twilio', 'Exotel', 'Other SIP Provider', 'Use My Own Number']) {
      expect(within(tablist).getByText(label)).toBeTruthy()
    }
    expect(within(tablist).getAllByText('Coming soon')).toHaveLength(2)
    const main = within(screen.getByRole('main'))
    expect(main.queryByRole('table')).toBeNull()
    expect(main.queryByText(/\+91\d/)).toBeNull()
    expect(main.getByRole('button', { name: 'Connect Plivo' }).hasAttribute('disabled')).toBe(false)
  })

  it('shows all seven setup status items and what the server is missing', async () => {
    renderApp('/phone-numbers')
    expect(await screen.findByText('Setup status')).toBeTruthy()
    expect(screen.getByText(/Set TOOLS_ENCRYPTION_KEY/)).toBeTruthy()
    expect(screen.getByText('Inbound calling cannot be turned on yet')).toBeTruthy()
    for (const label of [
      'Provider connected',
      'Number verified',
      'Public HTTPS URL for webhooks',
      'Secure WebSocket URL for call audio',
      'Backend ⇄ VoiceAgent shared secret',
      'Agent assigned',
      'Inbound calling ready',
    ]) {
      expect(screen.getByText(label, { exact: false })).toBeTruthy()
    }
  })

  it('shows Coming soon honestly for Exotel and Other SIP Provider without fake forms', async () => {
    const user = userEvent.setup()
    connected({ numbers: [], conn: null, conns: [] })
    renderApp('/phone-numbers')
    await user.click(await screen.findByRole('tab', { name: /Exotel/ }))
    expect(screen.getByText('Exotel integration is coming soon')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Connect Exotel/i })).toBeNull()

    await user.click(screen.getByRole('tab', { name: /Other SIP Provider/ }))
    expect(screen.getByText('Other SIP Provider integration is coming soon')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Connect Other SIP/i })).toBeNull()
  })

  it('shows an error with a working retry', async () => {
    vi.mocked(api.telephony.config).mockRejectedValueOnce(new ApiError({ status: 0, code: 'network', message: 'Could not reach the server.' }))
    renderApp('/phone-numbers')
    expect(await screen.findByText('We couldn’t load your phone numbers')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(await screen.findByText('Plivo is not connected')).toBeTruthy()
  })

  describe('connecting providers', () => {
    it('validates Plivo credentials, sends them once, and never exposes the token', async () => {
      const user = userEvent.setup()
      vi.mocked(api.telephony.connect).mockResolvedValue(connection())
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Connect Plivo' }))
      await user.click(dlg().getByRole('button', { name: 'Connect and verify' }))
      expect(api.telephony.connect).not.toHaveBeenCalled()
      expect(dlg().getByText('Enter your Plivo Auth ID.')).toBeTruthy()
      expect(dlg().getByText('Enter your Plivo Auth Token.')).toBeTruthy()
      const tokenField = dlg().getByLabelText('Auth Token')
      expect(tokenField.getAttribute('type')).toBe('password')
      await user.type(dlg().getByLabelText('Auth ID'), 'MAABCDEFGHIJKLMNOPQR')
      await user.type(tokenField, 'super-secret-auth-token')
      vi.mocked(api.telephony.connections).mockResolvedValue([connection()])
      await user.click(dlg().getByRole('button', { name: 'Connect and verify' }))
      await waitFor(() => expect(api.telephony.connect).toHaveBeenCalledWith({ provider: 'plivo', authId: 'MAABCDEFGHIJKLMNOPQR', authToken: 'super-secret-auth-token' }))
      expect(await screen.findByText('Plivo accepted the credentials.')).toBeTruthy()
      expect((await screen.findAllByText('Verified')).length).toBeGreaterThan(0)
      expect(document.body.textContent).not.toContain('super-secret-auth-token')
    })

    it('connects Twilio with Account SID and Auth Token', async () => {
      const user = userEvent.setup()
      const twilioConn = connection({ id: 'c2', provider: 'twilio', account_id: 'ACXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX', account_name: 'Acme Twilio' })
      vi.mocked(api.telephony.connect).mockResolvedValue(twilioConn)
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('tab', { name: /Twilio/ }))
      await user.click(screen.getByRole('button', { name: 'Connect Twilio' }))
      await user.type(dlg().getByLabelText('Account SID'), 'ACXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX')
      await user.type(dlg().getByLabelText('Auth Token'), 'twilio-secret-token-value')
      vi.mocked(api.telephony.connections).mockResolvedValue([twilioConn])
      await user.click(dlg().getByRole('button', { name: 'Connect and verify' }))
      await waitFor(() => expect(api.telephony.connect).toHaveBeenCalledWith({
        provider: 'twilio',
        authId: 'ACXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX',
        authToken: 'twilio-secret-token-value',
      }))
      expect(await screen.findByText('Twilio accepted the credentials.')).toBeTruthy()
    })

    it('shows a rejected connection as failed, clears the secret from the form and offers a retry', async () => {
      const user = userEvent.setup()
      vi.mocked(api.telephony.connect).mockRejectedValue(new ApiError({ status: 409, code: 'account_in_use', message: 'That Plivo account is already connected to another AwaazAI user.' }))
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Connect Plivo' }))
      await user.type(dlg().getByLabelText('Auth ID'), 'MAABCDEFGHIJKLMNOPQR')
      await user.type(dlg().getByLabelText('Auth Token'), 'super-secret-auth-token')
      await user.click(dlg().getByRole('button', { name: 'Connect and verify' }))
      expect(await dlg().findByText('That Plivo account is already connected to another AwaazAI user.')).toBeTruthy()
      expect(dlg().getByLabelText('Auth Token').value).toBe('')
      expect(dlg().getByLabelText('Auth ID').value).toBe('MAABCDEFGHIJKLMNOPQR')
    })

    it('a connection Plivo rejected is shown as failed with the reason, and can be re-verified', async () => {
      const user = userEvent.setup()
      connected({ conn: connection({ status: 'failed', last_error_code: 'invalid_credentials', last_error_message: 'Plivo rejected the Auth ID or Auth Token.', last_verified_at: null }) })
      vi.mocked(api.telephony.verify).mockResolvedValue(connection())
      renderApp('/phone-numbers')
      expect((await screen.findAllByText('Verification failed')).length).toBeGreaterThan(0)
      expect(screen.getByText('Plivo did not accept these credentials')).toBeTruthy()
      expect(screen.getByText('Plivo rejected the Auth ID or Auth Token.')).toBeTruthy()
      expect(screen.getByRole('button', { name: 'Get a number' }).hasAttribute('disabled')).toBe(true)
      await user.click(screen.getByRole('button', { name: 'Retry verification' }))
      await waitFor(() => expect(api.telephony.verify).toHaveBeenCalledWith('plivo'))
      expect(await screen.findByText('Plivo accepted the credentials.')).toBeTruthy()
    })

    it('an unreachable provider is "not verified", not "connected"', async () => {
      connected({ conn: connection({ status: 'unverified', last_error_code: 'provider_unavailable', last_error_message: 'Plivo could not be reached.', last_verified_at: null }) })
      renderApp('/phone-numbers')
      expect((await screen.findAllByText('Not verified')).length).toBeGreaterThan(0)
      expect(screen.getByText('The credentials could not be checked')).toBeTruthy()
    })

    it('disconnecting needs confirmation and explains nothing changes at Plivo', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.disconnect).mockResolvedValue(undefined)
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Disconnect' }))
      expect(api.telephony.disconnect).not.toHaveBeenCalled()
      expect(await screen.findByText(/Nothing is changed in your Plivo account/)).toBeTruthy()
      vi.mocked(api.telephony.connections).mockResolvedValue([])
      await user.click(dlg().getByRole('button', { name: 'Disconnect' }))
      await waitFor(() => expect(api.telephony.disconnect).toHaveBeenCalledWith('plivo'))
      expect(await screen.findByText('Plivo is not connected')).toBeTruthy()
    })
  })

  describe('use my own number', () => {
    it('explains direct SIM limitations, supports +91 numbers, and blocks SIP trunk as Coming soon', async () => {
      const user = userEvent.setup()
      connected()
      const ownPending = number({
        id: 'n-own',
        e164: '+919876543210',
        provider: 'forwarding',
        routing_provider: 'plivo',
        ownership_type: 'own_number',
        connection_method: 'call_forwarding',
        forwarding_target_number_id: 'n1',
        forwarding_target_e164: '+918041234567',
        verified: false,
        verification_status: 'pending',
      })
      vi.mocked(api.telephony.addOwnNumber).mockResolvedValue(ownPending)
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('tab', { name: /Use My Own Number/ }))
      expect(screen.getByText(/Entering a number alone cannot receive calls through AwaazAI/)).toBeTruthy()
      await user.click(screen.getByRole('button', { name: 'Connect my own number' }))

      expect(dlg().getByLabelText('Country code').value).toBe('+91')
      // SIP trunk disables submit and explains Coming soon
      await user.click(dlg().getByLabelText(/SIP trunk/i))
      expect(dlg().getByText('SIP trunk is coming soon')).toBeTruthy()
      expect(dlg().getByRole('button', { name: /Verify and connect/i }).hasAttribute('disabled')).toBe(true)

      // Call forwarding with +91 mobile number
      await user.click(dlg().getByLabelText(/Call forwarding/i))
      await user.type(dlg().getByLabelText('Phone number'), '9876543210')
      vi.mocked(api.telephony.numbers).mockResolvedValue([number(), ownPending])
      await user.click(dlg().getByRole('button', { name: 'Add and verify ownership' }))
      await waitFor(() => expect(api.telephony.addOwnNumber).toHaveBeenCalledWith({
        countryCode: '+91',
        phoneNumber: '9876543210',
        connectionMethod: 'call_forwarding',
        provider: undefined,
        forwardingTargetNumberId: 'n1',
      }))
      // Opens ownership verification instructions automatically for pending numbers
      expect(await screen.findByText(/Verify ownership of \+91 9876543210/)).toBeTruthy()
    })

    it('disables Turn on for unverified numbers', async () => {
      connected({
        numbers: [number({
          id: 'n-own',
          e164: '+919876543210',
          provider: 'forwarding',
          routing_provider: 'plivo',
          ownership_type: 'own_number',
          connection_method: 'call_forwarding',
          agent_id: 'a1',
          agent_name: 'Alpha',
          verified: false,
          verification_status: 'pending',
        })],
      })
      renderApp('/phone-numbers')
      const turnOn = await screen.findByRole('button', { name: 'Turn on inbound calls for +919876543210' })
      expect(turnOn.hasAttribute('disabled')).toBe(true)
      expect(turnOn.getAttribute('title')).toBe('Verify number ownership first')
    })
  })

  describe('numbers and routing test', () => {
    it('lists real numbers with provider, verification, agent, and inbound status', async () => {
      connected({
        numbers: [
          number({ agent_id: 'a1', agent_name: 'Alpha', inbound_enabled: true, routing_applied: true, inbound_status: 'active' }),
          number({ id: 'n2', e164: '+919000000001', inbound_status: 'off' }),
        ],
      })
      renderApp('/phone-numbers')
      const rows = within(await screen.findByLabelText('Agent for +918041234567').then((el) => el.closest('table'))).getAllByRole('row').slice(1)
      expect(rows).toHaveLength(2)
      expect(within(rows[0]).getByText('+91 8041234567')).toBeTruthy()
      expect(within(rows[0]).getByText(/Plivo · fixed · IN/)).toBeTruthy()
      expect(within(rows[0]).getByText('Active')).toBeTruthy()
      expect(within(rows[0]).getByLabelText('Agent for +918041234567').value).toBe('a1')
      expect(within(rows[1]).getByText('Off')).toBeTruthy()
    })

    it('runs Test routing and shows live diagnostic checks', async () => {
      const user = userEvent.setup()
      connected({ numbers: [number({ agent_id: 'a1', agent_name: 'Alpha', inbound_enabled: true, routing_applied: true, inbound_status: 'active' })] })
      vi.mocked(api.telephony.testRouting).mockResolvedValue({
        number_id: 'n1',
        ok: true,
        checks: [
          { id: 'provider_routing', label: 'Provider webhook routing active', ok: true, detail: 'Plivo confirms +918041234567 routes inbound calls to AwaazAI.' },
          { id: 'voice_agent', label: 'VoiceAgent service reachable', ok: true, detail: 'VoiceAgent service responded healthy.' },
        ],
        webhook_url: 'https://backend.example.com/api/v1/telephony/plivo/answer',
        stream_ws_url: 'wss://voice.example.com/telephony/plivo/stream',
        note: 'All routing checks passed. Place a real test call to confirm live PSTN audio end-to-end.',
      })
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Test routing for +918041234567' }))
      await waitFor(() => expect(api.telephony.testRouting).toHaveBeenCalledWith('n1'))
      expect(await dlg().findByText('Inbound routing checks passed')).toBeTruthy()
      expect(dlg().getByText(/Plivo confirms \+918041234567 routes inbound calls/)).toBeTruthy()
    })

    it('imports the numbers from Plivo', async () => {
      const user = userEvent.setup()
      connected({ numbers: [] })
      vi.mocked(api.telephony.sync).mockResolvedValue([number(), number({ id: 'n2', e164: '+919000000001' })])
      renderApp('/phone-numbers')
      expect(await screen.findByText('No phone numbers yet')).toBeTruthy()
      await user.click(screen.getByRole('button', { name: 'Import from Plivo' }))
      expect(await screen.findByText('2 numbers on your Plivo account.')).toBeTruthy()
      expect(screen.getByLabelText('Agent for +919000000001')).toBeTruthy()
    })

    it('assigns and removes an agent from the user’s own agent list', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.update).mockImplementation(async (id, changes) => number({ agent_id: changes.agent_id, agent_name: changes.agent_id ? 'Alpha' : null }))
      renderApp('/phone-numbers')
      const select = await screen.findByLabelText('Agent for +918041234567')
      expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['No agent', 'Alpha', 'Beta', 'Gamma'])
      await user.selectOptions(select, 'a1')
      await waitFor(() => expect(api.telephony.update).toHaveBeenCalledWith('n1', { agent_id: 'a1' }))
      await user.selectOptions(screen.getByLabelText('Agent for +918041234567'), '')
      await waitFor(() => expect(api.telephony.update).toHaveBeenLastCalledWith('n1', { agent_id: null }))
    })

    it('shows the server’s reason when an agent cannot take calls', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.update).mockRejectedValue(new ApiError({ status: 422, code: 'unsupported_language', message: 'That agent’s language has no voice mode, so it cannot take phone calls.' }))
      renderApp('/phone-numbers')
      await user.selectOptions(await screen.findByLabelText('Agent for +918041234567'), 'a2')
      expect(await screen.findByText(/has no voice mode/)).toBeTruthy()
      expect(screen.getByLabelText('Agent for +918041234567').value).toBe('')
    })

    it('cannot turn inbound calls on without an agent or without a configured server', async () => {
      connected()
      renderApp('/phone-numbers')
      const turnOn = await screen.findByRole('button', { name: 'Turn on inbound calls for +918041234567' })
      expect(turnOn.hasAttribute('disabled')).toBe(true)
      expect(turnOn.getAttribute('title')).toBe('Assign an agent first')
    })

    it('turns inbound calls on only after confirmation, and reports a confirmed routing as active', async () => {
      const user = userEvent.setup()
      connected({ numbers: [number({ agent_id: 'a1', agent_name: 'Alpha' })] })
      vi.mocked(api.telephony.update).mockResolvedValue(number({ agent_id: 'a1', agent_name: 'Alpha', inbound_enabled: true, routing_applied: true, inbound_status: 'active' }))
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Turn on inbound calls for +918041234567' }))
      expect(api.telephony.update).not.toHaveBeenCalled()
      expect(await screen.findByText(/replacing existing inbound call webhooks/)).toBeTruthy()
      await user.click(dlg().getByRole('button', { name: 'Turn on' }))
      await waitFor(() => expect(api.telephony.update).toHaveBeenCalledWith('n1', { inbound_enabled: true }))
      expect(await screen.findByText('Plivo now sends this number’s calls to AwaazAI.')).toBeTruthy()
      expect(screen.getByText('Active')).toBeTruthy()
      expect(screen.getByRole('button', { name: 'Turn off inbound calls for +918041234567' })).toBeTruthy()
    })

    it('never calls it active when Plivo has not confirmed the routing', async () => {
      const user = userEvent.setup()
      connected({ numbers: [number({ agent_id: 'a1', agent_name: 'Alpha' })] })
      vi.mocked(api.telephony.update).mockResolvedValue(number({ agent_id: 'a1', inbound_enabled: true, routing_applied: false, inbound_status: 'pending' }))
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Turn on inbound calls for +918041234567' }))
      await user.click(dlg().getByRole('button', { name: 'Turn on' }))
      expect(await screen.findByText(/Plivo has not confirmed the routing yet/)).toBeTruthy()
      expect(screen.getByText('Waiting for Plivo')).toBeTruthy()
      expect(screen.queryByText('Active')).toBeNull()
    })

    it('turns inbound calls off', async () => {
      const user = userEvent.setup()
      connected({ numbers: [number({ agent_id: 'a1', inbound_enabled: true, routing_applied: true, inbound_status: 'active' })] })
      vi.mocked(api.telephony.update).mockResolvedValue(number({ agent_id: 'a1', inbound_status: 'off' }))
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Turn off inbound calls for +918041234567' }))
      await waitFor(() => expect(api.telephony.update).toHaveBeenCalledWith('n1', { inbound_enabled: false }))
      expect(await screen.findByText('Off')).toBeTruthy()
    })

    it('removing a number asks first', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.forget).mockResolvedValue(undefined)
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Remove +918041234567' }))
      expect(api.telephony.forget).not.toHaveBeenCalled()
      await user.click(dlg().getByRole('button', { name: 'Remove number' }))
      await waitFor(() => expect(api.telephony.forget).toHaveBeenCalledWith('n1'))
    })
  })

  describe('getting a number', () => {
    it('searches, requires confirmation of the bill, and rents with the compliance id', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.search).mockResolvedValue([{ number: '+919100000001', number_type: 'fixed', region: 'Bangalore', monthly_rental_rate: '1.00' }])
      vi.mocked(api.telephony.buy).mockResolvedValue(number({ id: 'n9', e164: '+919100000001' }))
      renderApp('/phone-numbers')
      await user.click(await screen.findByRole('button', { name: 'Get a number' }))
      expect(dlg().getByText(/Renting is billed by Plivo/)).toBeTruthy()
      expect(dlg().getByRole('button', { name: 'Rent this number' }).hasAttribute('disabled')).toBe(true)
      await user.selectOptions(dlg().getByLabelText('Type'), 'fixed')
      await user.click(dlg().getByRole('button', { name: 'Search' }))
      await waitFor(() => expect(api.telephony.search).toHaveBeenCalledWith({ provider: 'plivo', countryIso: 'IN', type: 'fixed', pattern: '' }))
      await user.click(await dlg().findByRole('radio'))
      await user.type(dlg().getByLabelText(/Compliance \/ Bundle ID/), 'KYC123')
      await user.click(dlg().getByRole('button', { name: 'Rent this number' }))
      expect(await dlg().findByText('Confirm that you understand Plivo will bill you for this number.')).toBeTruthy()
      expect(api.telephony.buy).not.toHaveBeenCalled()
      await user.click(dlg().getByRole('checkbox'))
      await user.click(dlg().getByRole('button', { name: 'Rent this number' }))
      await waitFor(() => expect(api.telephony.buy).toHaveBeenCalledWith({ provider: 'plivo', number: '+919100000001', complianceApplicationId: 'KYC123' }))
      expect(await screen.findByText('+91 9100000001 is now on your Plivo account.')).toBeTruthy()
    })
  })

  describe('call history', () => {
    it('shows an honest empty state', async () => {
      connected()
      renderApp('/phone-numbers')
      expect(await screen.findByText('No calls yet')).toBeTruthy()
    })

    it('lists calls with their real status and why a call was turned away or failed', async () => {
      connected()
      vi.mocked(api.telephony.calls).mockResolvedValue({
        total: 3,
        limit: 10,
        offset: 0,
        items: [
          call(),
          call({ id: 'k2', status: 'rejected', reject_reason: 'inbound_disabled', duration_seconds: null, agent_name: null, conversation_id: null }),
          call({ id: 'k3', status: 'failed', error_code: 'stream_not_started', conversation_id: null, duration_seconds: 3 }),
        ],
      })
      renderApp('/phone-numbers')
      const rows = within((await screen.findByText('1m 2s')).closest('table')).getAllByRole('row').slice(1)
      expect(within(rows[0]).getByText('Completed')).toBeTruthy()
      expect(within(rows[0]).getByText('1m 2s')).toBeTruthy()
      expect(within(rows[0]).getByText('Transcript saved in Conversations')).toBeTruthy()
      expect(within(rows[1]).getByText('Inbound calls were switched off for this number.')).toBeTruthy()
      expect(within(rows[2]).getByText('The call ended before the audio connection started.')).toBeTruthy()
    })

    it('filters and pages through the server', async () => {
      const user = userEvent.setup()
      connected()
      vi.mocked(api.telephony.calls).mockResolvedValue({ items: Array.from({ length: 10 }, (_, i) => call({ id: `k${i}` })), total: 25, limit: 10, offset: 0 })
      renderApp('/phone-numbers')
      expect(await screen.findByText('Showing 1–10 of 25')).toBeTruthy()
      await user.click(screen.getByRole('button', { name: /next/i }))
      await waitFor(() => expect(vi.mocked(api.telephony.calls).mock.calls.at(-1)[0]).toMatchObject({ offset: 10 }))
      await user.selectOptions(screen.getByLabelText('Call status'), 'failed')
      await waitFor(() => expect(vi.mocked(api.telephony.calls).mock.calls.at(-1)[0]).toMatchObject({ status: 'failed', offset: 0 }))
    })
  })
})

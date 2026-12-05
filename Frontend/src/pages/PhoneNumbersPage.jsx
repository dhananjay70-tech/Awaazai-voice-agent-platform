import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Phone,
  PhoneCall,
  PhoneForwarded,
  PlugZap,
  Plus,
  RotateCw,
  Server,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import { CALLS_PAGE_SIZE } from '../api/telephony.js'
import {
  BuyNumberDialog,
  ConnectDialog,
  OwnNumberDialog,
  RoutingTestDialog,
  VerifyOwnershipDialog,
} from '../components/telephony/TelephonyDialogs.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import ConfirmDialog from '../components/ui/ConfirmDialog.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { formatDateTime } from '../utils/format.js'
import {
  CALL_LABELS,
  CALL_TONES,
  CONNECTION_LABELS,
  CONNECTION_TONES,
  INBOUND_TONES,
  PROVIDER_META,
  VERIFICATION_LABELS,
  VERIFICATION_TONES,
  callProblem,
  displayNumber,
  formatCallDuration,
  messageOf,
  providerLabel,
} from '../utils/telephony.js'

const PROVIDER_OPTIONS = [
  { id: 'plivo', name: 'Plivo', tagline: 'Connect account', icon: PlugZap },
  { id: 'twilio', name: 'Twilio', tagline: 'Connect account', icon: PlugZap },
  { id: 'exotel', name: 'Exotel', tagline: 'Connect account', icon: PlugZap, comingSoon: true },
  { id: 'sip', name: 'Other SIP Provider', tagline: 'Configure SIP connection', icon: Server, comingSoon: true },
  { id: 'own_number', name: 'Use My Own Number', tagline: 'Connect an existing number', icon: PhoneForwarded },
]

function inboundLabel(number) {
  if (number.inbound_status === 'active') return 'Active'
  if (number.inbound_status === 'off') return 'Off'
  const provName = providerLabel(number.routing_provider || number.provider)
  return `Waiting for ${provName}`
}

export default function PhoneNumbersPage() {
  const toast = useToast()
  const [state, setState] = useState({ config: null, connections: [], numbers: null, agents: [], error: null, loading: true })
  const [selectedOption, setSelectedOption] = useState('plivo')
  const [attempt, setAttempt] = useState(0)
  const [dialog, setDialog] = useState(null)
  const [busy, setBusy] = useState({})
  const [rowError, setRowError] = useState({})
  const [dialogError, setDialogError] = useState(null)
  const [routingTest, setRoutingTest] = useState({ number: null, result: null, error: null, busy: false })

  const [calls, setCalls] = useState({ page: null, error: null, loading: true })
  const [callFilter, setCallFilter] = useState({ numberId: '', status: '' })
  const [callOffset, setCallOffset] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    const loadConnections = api.telephony.connections
      ? api.telephony.connections(options)
      : api.telephony.connection(options).then((c) => (c ? [c] : []))
    Promise.all([
      api.telephony.config(options),
      loadConnections,
      api.telephony.numbers(options),
      api.agents.list({ limit: 100, offset: 0 }, options),
    ]).then(
      ([config, connections, numbers, agents]) => {
        const connList = Array.isArray(connections) ? connections : (connections ? [connections] : [])
        setState({ config, connections: connList, numbers, agents, error: null, loading: false })
        setSelectedOption((current) => {
          if (current !== 'plivo') return current
          if (connList.some((c) => c.provider === 'plivo')) return 'plivo'
          return connList[0]?.provider ?? 'plivo'
        })
      },
      (error) => {
        if (!isAbortError(error)) setState({ config: null, connections: [], numbers: null, agents: [], error, loading: false })
      },
    )
    return () => controller.abort()
  }, [attempt])

  useEffect(() => {
    const controller = new AbortController()
    api.telephony.calls({ ...callFilter, offset: callOffset }, { signal: controller.signal }).then(
      (page) => setCalls({ page, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setCalls({ page: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [callFilter, callOffset, attempt])

  const refresh = useCallback(() => setAttempt((n) => n + 1), [])
  const { config, connections, numbers, agents } = state
  const setBusyKey = (key, value) => setBusy((current) => ({ ...current, [key]: value }))
  const replaceNumber = (updated) => setState((s) => ({ ...s, numbers: s.numbers.map((n) => (n.id === updated.id ? updated : n)) }))

  const connectionByProvider = useMemo(() => {
    const map = {}
    for (const c of connections) map[c.provider] = c
    return map
  }, [connections])

  const providerInfoMap = useMemo(() => {
    const map = {}
    for (const p of config?.providers ?? []) map[p.id] = p
    return map
  }, [config])

  const verifiedConnections = useMemo(
    () => connections.filter((c) => c.status === 'verified'),
    [connections],
  )

  const selectedConn = connectionByProvider[selectedOption] ?? null
  const selectedProviderInfo = providerInfoMap[selectedOption] ?? null

  const setupChecks = useMemo(() => {
    if (!config) return []
    if (Array.isArray(config.setup_checks) && config.setup_checks.length > 0) {
      const encryptionCheck = config.checks?.find((c) => c.id === 'encryption')
      if (encryptionCheck && !encryptionCheck.ok && !config.setup_checks.some((c) => c.id === 'encryption')) {
        return [encryptionCheck, ...config.setup_checks]
      }
      return config.setup_checks
    }
    return config.checks ?? []
  }, [config])

  const encryptionMissing = Boolean(config?.checks?.some((c) => c.id === 'encryption' && !c.ok))
  const callNumberOptions = useMemo(() => numbers ?? [], [numbers])

  async function run(key, action, { onError } = {}) {
    setBusyKey(key, true)
    try {
      return await action()
    } catch (error) {
      onError ? onError(messageOf(error)) : toast.error(messageOf(error))
      return undefined
    } finally {
      setBusyKey(key, false)
    }
  }

  async function verifyAgain(providerId) {
    const name = providerLabel(providerId)
    const updated = await run(`verify-${providerId}`, () => api.telephony.verify(providerId))
    if (updated) {
      setState((s) => ({
        ...s,
        connections: s.connections.map((c) => (c.provider === providerId ? updated : c)),
      }))
      updated.status === 'verified'
        ? toast.success(`${name} accepted the credentials.`)
        : toast.error(updated.last_error_message ?? `${name} did not accept the credentials.`)
    }
  }

  async function sync(providerId) {
    const name = providerLabel(providerId)
    const list = await run(`sync-${providerId}`, () => api.telephony.sync(providerId))
    if (list) {
      setState((s) => ({ ...s, numbers: list }))
      const count = list.filter((n) => n.provider === providerId).length
      toast.success(`${count} number${count === 1 ? '' : 's'} on your ${name} account.`)
    }
  }

  async function assign(number, agentId) {
    setRowError((e) => ({ ...e, [number.id]: null }))
    const updated = await run(
      `agent-${number.id}`,
      () => api.telephony.update(number.id, { agent_id: agentId || null }),
      { onError: (m) => setRowError((e) => ({ ...e, [number.id]: m })) },
    )
    if (updated) {
      replaceNumber(updated)
      refresh()
    }
  }

  async function switchOff(number) {
    setRowError((e) => ({ ...e, [number.id]: null }))
    const updated = await run(
      `inbound-${number.id}`,
      () => api.telephony.update(number.id, { inbound_enabled: false }),
      { onError: (m) => setRowError((e) => ({ ...e, [number.id]: m })) },
    )
    if (updated) {
      replaceNumber(updated)
      toast.success('Inbound calls are off for this number.')
    }
  }

  async function confirmEnable() {
    const number = dialog.number
    const provName = providerLabel(number.routing_provider || number.provider)
    setDialogError(null)
    const updated = await run(
      `inbound-${number.id}`,
      () => api.telephony.update(number.id, { inbound_enabled: true }),
      { onError: setDialogError },
    )
    if (updated) {
      replaceNumber(updated)
      setDialog(null)
      updated.inbound_status === 'active'
        ? toast.success(`${provName} now sends this number’s calls to AwaazAI.`)
        : toast.error(`Inbound calling is on, but ${provName} has not confirmed the routing yet. Check the number in the ${provName} console.`)
    }
  }

  async function confirmDisconnect() {
    const providerId = dialog.provider
    const name = providerLabel(providerId)
    setDialogError(null)
    const done = await run('disconnect', async () => (await api.telephony.disconnect(providerId), true), { onError: setDialogError })
    if (done) {
      setDialog(null)
      toast.success(`${name} disconnected. Nothing was changed in your ${name} account.`)
      refresh()
    }
  }

  async function confirmForget() {
    setDialogError(null)
    const done = await run('forget', async () => (await api.telephony.forget(dialog.number.id), true), { onError: setDialogError })
    if (done) {
      setDialog(null)
      toast.success('Number removed from AwaazAI.')
      refresh()
    }
  }

  async function runRoutingTest(number) {
    setRoutingTest({ number, result: null, error: null, busy: true })
    try {
      const result = await api.telephony.testRouting(number.id)
      setRoutingTest({ number, result, error: null, busy: false })
      refresh()
    } catch (error) {
      setRoutingTest({ number, result: null, error, busy: false })
    }
  }

  async function checkOwnershipStatus() {
    const target = dialog?.number
    if (!target) return
    setDialogError(null)
    setBusyKey('verify-check', true)
    try {
      const updatedList = await api.telephony.numbers()
      setState((s) => ({ ...s, numbers: updatedList }))
      const latest = updatedList.find((n) => n.id === target.id)
      if (latest?.verified) {
        toast.success(`${displayNumber(latest.e164)} ownership verified.`)
        setDialog(null)
        refresh()
      } else {
        toast.info('Verification call not received yet. Place a call from your number to the forwarding target and try again.')
      }
    } catch (error) {
      setDialogError(error)
    } finally {
      setBusyKey('verify-check', false)
    }
  }

  async function restartOwnershipWindow() {
    const target = dialog?.number
    if (!target) return
    setDialogError(null)
    setBusyKey('verify-restart', true)
    try {
      const updated = await api.telephony.verifyNumber(target.id)
      replaceNumber(updated)
      setDialog({ type: 'verify_own', number: updated })
      toast.success('15-minute verification window refreshed.')
    } catch (error) {
      setDialogError(error)
    } finally {
      setBusyKey('verify-restart', false)
    }
  }

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Phone numbers</h2>
          <p>Connect a telephony provider or bring your own existing number so customers can call your AwaazAI voice agents.</p>
        </div>
        <Button icon={RotateCw} onClick={refresh}>Refresh</Button>
      </div>

      {state.loading && !config && <Skeleton height={200} />}
      {state.error && <ErrorState error={state.error} title="We couldn’t load your phone numbers" onRetry={refresh} />}

      {config && (
        <>
          <section className="card page-stack" aria-labelledby="pn-ready" style={{ gap: 'var(--space-3)' }}>
            <div className="conv-head">
              <h3 className="section-title" id="pn-ready">Setup status</h3>
              <span className={`badge ${config.inbound_ready ? 'badge-success' : 'badge-warning'}`}>
                {config.inbound_ready ? 'Inbound calling ready' : 'Setup incomplete'}
              </span>
            </div>
            <ul className="check-list">
              {setupChecks.map((check) => (
                <li key={check.id} className={check.ok ? 'check-pass' : 'check-fail'}>
                  <span>
                    {check.ok ? <CheckCircle2 size={14} aria-hidden="true" /> : <XCircle size={14} aria-hidden="true" />}{' '}
                    <strong>{check.ok ? 'Ready' : 'Missing'}</strong> · {check.label}
                  </span>
                  <small className="muted">{check.detail}</small>
                </li>
              ))}
            </ul>
            {(!config.ready || encryptionMissing) && (
              <Alert tone="warning" title="Inbound calling cannot be turned on yet">
                Fix the server configuration items marked Missing in the backend settings. Connecting providers and verifying numbers still works meanwhile.
              </Alert>
            )}
            {config.ready && (
              <details>
                <summary>Provider callback URLs</summary>
                <p className="field-hint">AwaazAI configures these URLs automatically when you turn inbound calling on for a number.</p>
                <div className="page-stack" style={{ gap: 'var(--space-3)', marginTop: 'var(--space-2)' }}>
                  {(config.providers?.filter((p) => p.supported && p.answer_url) ?? [{ id: 'plivo', name: 'Plivo', answer_url: config.answer_url, hangup_url: config.hangup_url, stream_ws_url: config.stream_ws_url }]).map((p) => (
                    <div key={p.id}>
                      <strong>{p.name}</strong>
                      <dl className="meta-list">
                        <div><dt>Answer URL</dt><dd><code>{p.answer_url}</code></dd></div>
                        <div><dt>Hangup URL</dt><dd><code>{p.hangup_url}</code></dd></div>
                        <div><dt>Audio WebSocket</dt><dd><code>{p.stream_ws_url}</code></dd></div>
                      </dl>
                    </div>
                  ))}
                </div>
              </details>
            )}
          </section>

          <section className="card page-stack" aria-labelledby="pn-provider" style={{ gap: 'var(--space-4)' }}>
            <div className="conv-head">
              <div>
                <h3 className="section-title" id="pn-provider">Telephony provider</h3>
                <p className="field-hint">Choose how inbound calls reach your AwaazAI voice agents.</p>
              </div>
              {verifiedConnections.length > 0 && (
                <span className="badge badge-success">{verifiedConnections.length} provider{verifiedConnections.length === 1 ? '' : 's'} connected</span>
              )}
            </div>

            <div className="provider-grid" role="tablist" aria-label="Telephony connection options">
              {PROVIDER_OPTIONS.map((opt) => {
                const Icon = opt.icon
                const info = providerInfoMap[opt.id]
                const conn = connectionByProvider[opt.id]
                const isComingSoon = Boolean(opt.comingSoon || info?.coming_soon)
                const isSelected = selectedOption === opt.id
                return (
                  <button
                    key={opt.id}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    className={`card choice-card provider-card${isSelected ? ' is-selected' : ''}`}
                    onClick={() => setSelectedOption(opt.id)}
                  >
                    <div className="provider-card-head">
                      <span className="provider-icon" aria-hidden="true"><Icon size={18} /></span>
                      {conn && <span className={`badge ${CONNECTION_TONES[conn.status]}`}>{CONNECTION_LABELS[conn.status]}</span>}
                      {!conn && isComingSoon && <span className="badge">Coming soon</span>}
                    </div>
                    <strong>{opt.name}</strong>
                    <small className="muted">{opt.tagline}</small>
                  </button>
                )
              })}
            </div>

            {selectedOption === 'own_number' && (
              <div className="provider-detail page-stack" style={{ gap: 'var(--space-3)' }}>
                <Alert tone="info" title="Use your own mobile or business number">
                  Entering a number alone cannot receive calls through AwaazAI. AwaazAI does not connect directly to SIM cards or mobile networks — your number must be routed through a supported telephony provider (Plivo or Twilio), a supported call-forwarding route, or a SIP trunk (coming soon).
                </Alert>
                <div className="conv-actions">
                  <Button
                    variant="primary"
                    icon={PhoneForwarded}
                    onClick={() => { setDialogError(null); setDialog({ type: 'own_number' }) }}
                  >
                    Connect my own number
                  </Button>
                </div>
              </div>
            )}

            {(selectedOption === 'exotel' || selectedOption === 'sip') && (
              <div className="provider-detail page-stack" style={{ gap: 'var(--space-3)' }}>
                <div className="agent-meta">
                  <span className="badge">Coming soon</span>
                  <strong>{PROVIDER_META[selectedOption]?.name ?? selectedOption}</strong>
                </div>
                <Alert tone="info" title={`${PROVIDER_META[selectedOption]?.name ?? selectedOption} integration is coming soon`}>
                  {selectedProviderInfo?.coming_soon_reason
                    ?? 'This provider integration is not implemented yet. Connect Plivo or Twilio, or use Call forwarding from your existing number.'}
                </Alert>
              </div>
            )}

            {(selectedOption === 'plivo' || selectedOption === 'twilio') && (
              <div className="provider-detail page-stack" style={{ gap: 'var(--space-3)' }}>
                {!selectedConn ? (
                  <EmptyState
                    icon={PlugZap}
                    title={`${providerLabel(selectedOption)} is not connected`}
                    actions={
                      <Button
                        variant="primary"
                        icon={Phone}
                        onClick={() => { setDialogError(null); setDialog({ type: 'connect', provider: selectedOption }) }}
                      >
                        Connect {providerLabel(selectedOption)}
                      </Button>
                    }
                  >
                    {selectedProviderInfo?.description || `Connect your own ${providerLabel(selectedOption)} account to use its numbers. Nothing is shown as connected until ${providerLabel(selectedOption)} validates your credentials server-side.`}
                  </EmptyState>
                ) : (
                  <>
                    <div className="agent-meta">
                      <span className={`badge ${CONNECTION_TONES[selectedConn.status]}`}>{CONNECTION_LABELS[selectedConn.status]}</span>
                      <strong>{providerLabel(selectedConn.provider)}</strong>
                      <small className="muted">
                        {PROVIDER_META[selectedConn.provider]?.accountIdLabel ?? 'Account ID'} {selectedConn.account_id}
                        {selectedConn.account_name ? ` · ${selectedConn.account_name}` : ''}
                      </small>
                      {selectedConn.last_verified_at && <small className="muted">Last verified {formatDateTime(selectedConn.last_verified_at)}</small>}
                    </div>
                    {selectedConn.status !== 'verified' && (
                      <Alert
                        tone={selectedConn.status === 'failed' ? 'error' : 'warning'}
                        title={selectedConn.status === 'failed' ? `${providerLabel(selectedConn.provider)} did not accept these credentials` : 'The credentials could not be checked'}
                      >
                        {selectedConn.last_error_message ?? 'Try verifying again.'}
                      </Alert>
                    )}
                    <div className="conv-actions">
                      <Button icon={RotateCw} loading={busy[`verify-${selectedConn.provider}`]} onClick={() => verifyAgain(selectedConn.provider)}>
                        {selectedConn.status === 'verified' ? 'Verify again' : 'Retry verification'}
                      </Button>
                      <Button onClick={() => { setDialogError(null); setDialog({ type: 'replace', provider: selectedConn.provider }) }}>
                        Replace credentials
                      </Button>
                      <Button
                        icon={RotateCw}
                        loading={busy[`sync-${selectedConn.provider}`]}
                        disabled={selectedConn.status !== 'verified'}
                        onClick={() => sync(selectedConn.provider)}
                      >
                        Import from {providerLabel(selectedConn.provider)}
                      </Button>
                      <Button
                        icon={Plus}
                        disabled={selectedConn.status !== 'verified'}
                        onClick={() => { setDialogError(null); setDialog({ type: 'buy', provider: selectedConn.provider }) }}
                      >
                        Get a number
                      </Button>
                      <Button variant="danger" onClick={() => { setDialogError(null); setDialog({ type: 'disconnect', provider: selectedConn.provider }) }}>
                        Disconnect
                      </Button>
                    </div>
                  </>
                )}
              </div>
            )}
          </section>

          {(connections.length > 0 || (numbers?.length ?? 0) > 0) && (
            <section className="card page-stack" aria-labelledby="pn-numbers" style={{ gap: 'var(--space-3)' }}>
              <div className="conv-head">
                <h3 className="section-title" id="pn-numbers">Your numbers</h3>
                <div className="conv-actions">
                  {verifiedConnections.map((c) => (
                    <Button key={c.id} size="sm" icon={RotateCw} loading={busy[`sync-${c.provider}`]} onClick={() => sync(c.provider)}>
                      Import {providerLabel(c.provider)}
                    </Button>
                  ))}
                  <Button size="sm" icon={PhoneForwarded} onClick={() => { setDialogError(null); setDialog({ type: 'own_number' }) }}>
                    Use my own number
                  </Button>
                </div>
              </div>
              {numbers?.length === 0 ? (
                <EmptyState icon={Phone} title="No phone numbers yet">
                  Import the numbers already on your connected provider account, rent a new number, or connect your own number via call forwarding.
                </EmptyState>
              ) : (
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Number &amp; verification</th>
                        <th scope="col">Agent</th>
                        <th scope="col">Inbound calls</th>
                        <th scope="col"><span className="sr-only">Actions</span></th>
                      </tr>
                    </thead>
                    <tbody>
                      {numbers?.map((n) => {
                        const connForNum = connectionByProvider[n.routing_provider || n.provider]
                        const provVerified = connForNum ? connForNum.status === 'verified' : false
                        const canEnable = Boolean(n.agent_id && n.verified && config.ready && provVerified)
                        const disableReason = !n.verified
                          ? 'Verify number ownership first'
                          : !n.agent_id
                            ? 'Assign an agent first'
                            : !provVerified
                              ? 'Verify your provider credentials first'
                              : !config.ready
                                ? 'Finish the server setup first'
                                : undefined
                        const verStatus = n.verification_status ?? (n.verified ? 'verified' : 'pending')
                        const sourceParts = [
                          n.ownership_type === 'own_number'
                            ? (n.connection_method === 'call_forwarding'
                              ? `Own number · Call forwarding${n.forwarding_target_e164 ? ` → ${displayNumber(n.forwarding_target_e164)}` : ''}`
                              : `Own number · ${providerLabel(n.provider)}`)
                            : providerLabel(n.provider),
                          n.number_type,
                          n.country,
                        ].filter(Boolean)

                        return (
                          <tr key={n.id}>
                            <td>
                              <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--space-2)' }}>
                                <strong>{displayNumber(n.e164)}</strong>
                                <span className={`badge ${VERIFICATION_TONES[verStatus]}`}>{VERIFICATION_LABELS[verStatus]}</span>
                              </div>
                              <small className="muted" style={{ display: 'block' }}>{sourceParts.join(' · ')}</small>
                              {!n.verified && (
                                <Button
                                  size="sm"
                                  style={{ marginTop: 'var(--space-1)' }}
                                  icon={ShieldCheck}
                                  onClick={() => { setDialogError(null); setDialog({ type: 'verify_own', number: n }) }}
                                >
                                  Verify ownership
                                </Button>
                              )}
                            </td>
                            <td>
                              <select className="select" aria-label={`Agent for ${n.e164}`} value={n.agent_id ?? ''} disabled={busy[`agent-${n.id}`]} onChange={(e) => assign(n, e.target.value)}>
                                <option value="">No agent</option>
                                {agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                              </select>
                              {rowError[n.id] && <p className="field-error" role="alert">{rowError[n.id]}</p>}
                            </td>
                            <td>
                              <span className={`badge ${INBOUND_TONES[n.inbound_status]}`}>{inboundLabel(n)}</span>
                              {n.inbound_status === 'pending' && (
                                <small className="muted" style={{ display: 'block' }}>
                                  {providerLabel(n.routing_provider || n.provider)} has not confirmed it sends this number’s calls here.
                                </small>
                              )}
                            </td>
                            <td>
                              <div className="conv-actions">
                                {n.inbound_enabled ? (
                                  <Button size="sm" loading={busy[`inbound-${n.id}`]} onClick={() => switchOff(n)} aria-label={`Turn off inbound calls for ${n.e164}`}>Turn off</Button>
                                ) : (
                                  <Button
                                    size="sm"
                                    variant="primary"
                                    disabled={!canEnable}
                                    title={disableReason}
                                    onClick={() => { setDialogError(null); setDialog({ type: 'enable', number: n }) }}
                                    aria-label={`Turn on inbound calls for ${n.e164}`}
                                  >
                                    Turn on
                                  </Button>
                                )}
                                <Button
                                  size="sm"
                                  icon={PhoneCall}
                                  onClick={() => runRoutingTest(n)}
                                  aria-label={`Test routing for ${n.e164}`}
                                >
                                  Test routing
                                </Button>
                                <Button size="sm" variant="danger" onClick={() => { setDialogError(null); setDialog({ type: 'forget', number: n }) }} aria-label={`Remove ${n.e164}`}>Remove</Button>
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          <section className="card page-stack" aria-labelledby="pn-calls" style={{ gap: 'var(--space-3)' }}>
            <div className="conv-head">
              <h3 className="section-title" id="pn-calls">Call history</h3>
              <div className="conv-actions">
                <select className="select" aria-label="Number" value={callFilter.numberId} onChange={(e) => { setCallFilter({ ...callFilter, numberId: e.target.value }); setCallOffset(0) }}>
                  <option value="">All numbers</option>
                  {callNumberOptions.map((n) => <option key={n.id} value={n.id}>{n.e164}</option>)}
                </select>
                <select className="select" aria-label="Call status" value={callFilter.status} onChange={(e) => { setCallFilter({ ...callFilter, status: e.target.value }); setCallOffset(0) }}>
                  <option value="">Any status</option>
                  {Object.entries(CALL_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </div>
            </div>
            {calls.loading && !calls.page && <Skeleton height={80} />}
            {calls.error && <ErrorState error={calls.error} title="We couldn’t load the call history" onRetry={refresh} />}
            {calls.page?.items.length === 0 && (
              <EmptyState icon={Phone} title="No calls yet">
                Calls to your connected numbers appear here, including ones that were turned away and why. Answered calls are also saved on the Conversations page.
              </EmptyState>
            )}
            {calls.page?.items.length > 0 && (
              <>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr><th scope="col">When</th><th scope="col">From</th><th scope="col">To</th><th scope="col">Agent</th><th scope="col">Status</th><th scope="col">Duration</th></tr>
                    </thead>
                    <tbody>
                      {calls.page.items.map((c) => {
                        const problem = callProblem(c)
                        return (
                          <tr key={c.id}>
                            <td>{formatDateTime(c.started_at)}</td>
                            <td>{c.from_number ? displayNumber(c.from_number) : '—'}</td>
                            <td>{c.number ? displayNumber(c.number) : 'Removed number'}</td>
                            <td>{c.agent_name ?? '—'}</td>
                            <td>
                              <span className={`badge ${CALL_TONES[c.status]}`}>{CALL_LABELS[c.status]}</span>
                              {problem && <small className="muted" style={{ display: 'block' }}>{problem}</small>}
                              {c.conversation_id && <small className="muted" style={{ display: 'block' }}>Transcript saved in Conversations</small>}
                            </td>
                            <td>{formatCallDuration(c.duration_seconds)}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                <nav className="conv-pager" aria-label="Call history pages">
                  <small role="status">Showing {callOffset + 1}–{callOffset + calls.page.items.length} of {calls.page.total}</small>
                  <div className="conv-actions">
                    <Button size="sm" icon={ChevronLeft} disabled={callOffset === 0} onClick={() => setCallOffset(Math.max(0, callOffset - CALLS_PAGE_SIZE))}>Previous</Button>
                    <Button size="sm" disabled={callOffset + CALLS_PAGE_SIZE >= calls.page.total} onClick={() => setCallOffset(callOffset + CALLS_PAGE_SIZE)}>Next <ChevronRight size={16} aria-hidden="true" /></Button>
                  </div>
                </nav>
              </>
            )}
          </section>

          <Alert tone="info" title="What is supported and what to verify">
            Inbound calls are supported through Plivo and Twilio (including call forwarding from your existing number to a connected Plivo or Twilio number). Exotel and direct SIP trunk termination are coming soon. Always place a real test call after turning a number on to verify live audio quality end-to-end.
          </Alert>
        </>
      )}

      {(dialog?.type === 'connect' || dialog?.type === 'replace') && (
        <ConnectDialog
          provider={dialog.provider}
          providerInfo={providerInfoMap[dialog.provider]}
          replacing={dialog.type === 'replace'}
          onClose={() => setDialog(null)}
          onConnected={(c) => {
            const name = providerLabel(c.provider)
            setDialog(null)
            c.status === 'verified'
              ? toast.success(`${name} accepted the credentials.`)
              : toast.error(c.last_error_message ?? `${name} did not accept the credentials.`)
            refresh()
          }}
        />
      )}

      {dialog?.type === 'buy' && (
        <BuyNumberDialog
          provider={dialog.provider}
          providerName={providerLabel(dialog.provider)}
          onClose={() => setDialog(null)}
          onBought={(n) => {
            setDialog(null)
            toast.success(`${displayNumber(n.e164)} is now on your ${providerLabel(n.provider)} account.`)
            refresh()
          }}
        />
      )}

      {dialog?.type === 'own_number' && (
        <OwnNumberDialog
          connections={connections}
          providerNumbers={numbers ?? []}
          onClose={() => setDialog(null)}
          onAdded={(n) => {
            setDialog(null)
            if (n.verified) {
              toast.success(`${displayNumber(n.e164)} verified and connected.`)
            } else {
              toast.info(`${displayNumber(n.e164)} added. Complete ownership verification before turning inbound calls on.`)
              setDialog({ type: 'verify_own', number: n })
            }
            refresh()
          }}
        />
      )}

      {dialog?.type === 'verify_own' && (
        <VerifyOwnershipDialog
          number={dialog.number}
          busy={busy['verify-check'] ? 'check' : (busy['verify-restart'] ? 'restart' : false)}
          error={dialogError}
          onRefresh={checkOwnershipStatus}
          onRestart={restartOwnershipWindow}
          onClose={() => setDialog(null)}
        />
      )}

      {routingTest.number && (
        <RoutingTestDialog
          number={routingTest.number}
          result={routingTest.result}
          error={routingTest.error}
          busy={routingTest.busy}
          onRetry={() => runRoutingTest(routingTest.number)}
          onClose={() => setRoutingTest({ number: null, result: null, error: null, busy: false })}
        />
      )}

      <ConfirmDialog
        open={dialog?.type === 'enable'}
        title={`Turn on inbound calls for ${dialog?.number ? displayNumber(dialog.number.e164) : ''}?`}
        confirmLabel="Turn on"
        tone="primary"
        busy={dialog?.number ? Boolean(busy[`inbound-${dialog.number.id}`]) : false}
        error={dialogError}
        onConfirm={confirmEnable}
        onCancel={() => setDialog(null)}
      >
        This configures {providerLabel(dialog?.number?.routing_provider || dialog?.number?.provider)} to route incoming calls to AwaazAI, replacing existing inbound call webhooks on that provider number. Callers will reach {dialog?.number?.agent_name ?? 'the assigned agent'}.
      </ConfirmDialog>

      <ConfirmDialog
        open={dialog?.type === 'disconnect'}
        title={`Disconnect ${providerLabel(dialog?.provider)}?`}
        confirmLabel="Disconnect"
        busy={Boolean(busy.disconnect)}
        error={dialogError}
        onConfirm={confirmDisconnect}
        onCancel={() => setDialog(null)}
      >
        AwaazAI forgets your {providerLabel(dialog?.provider)} credentials and stops managing its numbers. Nothing is changed in your {providerLabel(dialog?.provider)} account, and call history here is kept.
      </ConfirmDialog>

      <ConfirmDialog
        open={dialog?.type === 'forget'}
        title={`Remove ${dialog?.number ? displayNumber(dialog.number.e164) : ''}?`}
        confirmLabel="Remove number"
        busy={Boolean(busy.forget)}
        error={dialogError}
        onConfirm={confirmForget}
        onCancel={() => setDialog(null)}
      >
        AwaazAI stops managing this number. If it is hosted on a telephony provider, it stays on that provider account and call history here is kept.
      </ConfirmDialog>
    </div>
  )
}

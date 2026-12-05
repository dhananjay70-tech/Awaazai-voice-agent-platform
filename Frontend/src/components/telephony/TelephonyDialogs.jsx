import { CheckCircle2, PhoneCall, RotateCw, Search, ShieldCheck, XCircle } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '../../api/index.js'
import {
  COUNTRY_CODES,
  PROVIDER_META,
  displayNumber,
  providerLabel,
  validateBuy,
  validateCredentials,
  validateOwnNumber,
} from '../../utils/telephony.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'

/** Enter provider credentials. The secret token is sent once, encrypted by the server, and never shown again. */
export function ConnectDialog({ provider = 'plivo', providerInfo, replacing, onClose, onConnected }) {
  const meta = PROVIDER_META[provider] ?? PROVIDER_META.plivo
  const idLabel = providerInfo?.account_id_label ?? meta.accountIdLabel
  const secretLabel = providerInfo?.secret_label ?? meta.secretLabel
  const helpText = providerInfo?.credentials_help || (
    provider === 'twilio'
      ? 'Find both in the Twilio Console under Account Info (Account SID and Auth Token).'
      : 'Find both in the Plivo console under Overview → API Keys & Credentials.'
  )

  const [values, setValues] = useState({ authId: '', authToken: '' })
  const [errors, setErrors] = useState({})
  const [failure, setFailure] = useState(null)
  const [busy, setBusy] = useState(false)
  const inFlight = useRef(false)

  async function submit(event) {
    event.preventDefault()
    if (inFlight.current) return
    const found = validateCredentials({ provider, ...values })
    setErrors(found)
    if (Object.keys(found).length) return
    inFlight.current = true
    setBusy(true)
    setFailure(null)
    try {
      const connection = await api.telephony.connect({
        provider,
        authId: values.authId.trim(),
        authToken: values.authToken.trim(),
      })
      onConnected(connection)
    } catch (error) {
      setFailure(error)
      setValues((current) => ({ ...current, authToken: '' })) // never keep a rejected secret in the form
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  return (
    <Modal title={replacing ? `Replace ${meta.name} credentials` : `Connect ${meta.name}`} onClose={onClose} busy={busy}>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={submit} noValidate autoComplete="off">
        <ErrorAlert error={failure} title="Could not connect" />
        <p className="field-hint">
          {helpText} Your {secretLabel} is encrypted on the server, used only to talk to {meta.name} for you, and never shown again.
        </p>
        <Field
          label={idLabel}
          value={values.authId}
          placeholder={providerInfo?.account_id_hint || undefined}
          onChange={(e) => setValues({ ...values, authId: e.target.value })}
          error={errors.authId}
          disabled={busy}
          autoComplete="off"
          autoFocus
        />
        <Field
          label={secretLabel}
          type="password"
          value={values.authToken}
          onChange={(e) => setValues({ ...values, authToken: e.target.value })}
          error={errors.authToken}
          disabled={busy}
          autoComplete="new-password"
        />
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy}>Connect and verify</Button>
        </div>
      </form>
    </Modal>
  )
}

/** Search the numbers a provider has available and rent one (a billed, confirmed step). */
export function BuyNumberDialog({ provider = 'plivo', providerName, onClose, onBought }) {
  const name = providerName ?? providerLabel(provider)
  const [query, setQuery] = useState({ countryIso: provider === 'twilio' ? 'US' : 'IN', type: '', pattern: '' })
  const [results, setResults] = useState(null)
  const [chosen, setChosen] = useState(null)
  const [confirmed, setConfirmed] = useState(false)
  const [compliance, setCompliance] = useState('')
  const [errors, setErrors] = useState({})
  const [failure, setFailure] = useState(null)
  const [busy, setBusy] = useState(null) // 'search' | 'buy'

  async function search(event) {
    event.preventDefault()
    if (!/^[A-Za-z]{2}$/.test(query.countryIso)) {
      setErrors({ countryIso: 'Use a two-letter country code, e.g. IN or US.' })
      return
    }
    setErrors({})
    setBusy('search')
    setFailure(null)
    setChosen(null)
    try {
      setResults(await api.telephony.search({ provider, ...query }))
    } catch (error) {
      setResults(null)
      setFailure(error)
    } finally {
      setBusy(null)
    }
  }

  async function buy() {
    const found = validateBuy({ confirmed, providerName: name })
    setErrors(found)
    if (Object.keys(found).length || !chosen) return
    setBusy('buy')
    setFailure(null)
    try {
      onBought(await api.telephony.buy({ provider, number: chosen.number, complianceApplicationId: compliance.trim() }))
    } catch (error) {
      setFailure(error)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Modal title={`Get a number from ${name}`} onClose={onClose} busy={Boolean(busy)} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        <Alert tone="info" title="Before you rent">
          Renting is billed by {name}. Regulated countries (such as India) require an approved KYC / compliance bundle set up in the {name} console first; enter that ID below if required. Searching is free.
        </Alert>
        <ErrorAlert error={failure} title={chosen ? 'Could not rent the number' : 'Search failed'} />
        <form className="form-grid" onSubmit={search} noValidate>
          <Field label="Country (ISO code)" value={query.countryIso} onChange={(e) => setQuery({ ...query, countryIso: e.target.value })} error={errors.countryIso} maxLength={2} disabled={Boolean(busy)} />
          <Field label="Type" as="select" value={query.type} onChange={(e) => setQuery({ ...query, type: e.target.value })} disabled={Boolean(busy)}>
            <option value="">Any</option>
            {['local', 'mobile', 'fixed', 'national', 'tollfree'].map((t) => <option key={t} value={t}>{t}</option>)}
          </Field>
          <Field label="Starts with (digits, optional)" value={query.pattern} onChange={(e) => setQuery({ ...query, pattern: e.target.value.replace(/\D/g, '') })} maxLength={10} disabled={Boolean(busy)} />
          <div style={{ alignSelf: 'end' }}><Button type="submit" icon={Search} loading={busy === 'search'} disabled={Boolean(busy)}>Search</Button></div>
        </form>

        {results && results.length === 0 && <p className="field-hint" role="status">{name} has no numbers matching that search. Try another country, type, or prefix.</p>}
        {results && results.length > 0 && (
          <fieldset className="param-table">
            <legend className="field-label">Available numbers</legend>
            {results.map((n) => (
              <label key={n.number} className="choice-card" style={{ display: 'flex', gap: 'var(--space-3)', alignItems: 'center' }}>
                <input type="radio" name="available-number" checked={chosen?.number === n.number} onChange={() => setChosen(n)} disabled={Boolean(busy)} />
                <span><strong>{displayNumber(n.number)}</strong> <small className="muted">{[n.number_type, n.region, n.monthly_rental_rate ? `${n.monthly_rental_rate}/month` : null].filter(Boolean).join(' · ')}</small></span>
              </label>
            ))}
          </fieldset>
        )}
        {chosen && (
          <>
            <Field label="Compliance / Bundle ID (if required by country)" value={compliance} onChange={(e) => setCompliance(e.target.value)} maxLength={64} disabled={Boolean(busy)} />
            <label className="switch">
              <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} disabled={Boolean(busy)} />
              <span>I understand {name} will bill my account for {displayNumber(chosen.number)}.</span>
            </label>
            {errors.confirmed && <p className="field-error" role="alert">{errors.confirmed}</p>}
          </>
        )}
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={Boolean(busy)}>Close</Button>
          <Button variant="primary" onClick={buy} loading={busy === 'buy'} disabled={!chosen || Boolean(busy)}>Rent this number</Button>
        </div>
      </div>
    </Modal>
  )
}

/** Connect an existing mobile or business number (including Indian +91) via provider verification or call forwarding. */
export function OwnNumberDialog({ connections = [], providerNumbers = [], onClose, onAdded }) {
  const verifiedConnections = connections.filter((c) => c.status === 'verified' && (c.provider === 'plivo' || c.provider === 'twilio'))
  const forwardingTargets = providerNumbers.filter((n) => n.ownership_type !== 'own_number' && (n.provider === 'plivo' || n.provider === 'twilio'))

  const [countryCode, setCountryCode] = useState('+91')
  const [phoneNumber, setPhoneNumber] = useState('')
  const [connectionMethod, setConnectionMethod] = useState(forwardingTargets.length > 0 ? 'call_forwarding' : 'existing_provider')
  const [provider, setProvider] = useState(verifiedConnections[0]?.provider ?? '')
  const [forwardingTargetNumberId, setForwardingTargetNumberId] = useState(forwardingTargets[0]?.id ?? '')
  const [errors, setErrors] = useState({})
  const [failure, setFailure] = useState(null)
  const [busy, setBusy] = useState(false)

  const selectedCountry = COUNTRY_CODES.find((c) => c.code === countryCode) ?? COUNTRY_CODES[0]
  const selectedTarget = forwardingTargets.find((n) => n.id === forwardingTargetNumberId)

  async function submit(event) {
    event.preventDefault()
    if (connectionMethod === 'sip_trunk') return
    const found = validateOwnNumber({ countryCode, phoneNumber, connectionMethod, provider, forwardingTargetNumberId })
    setErrors(found)
    if (Object.keys(found).length) return
    setBusy(true)
    setFailure(null)
    try {
      const created = await api.telephony.addOwnNumber({
        countryCode,
        phoneNumber: phoneNumber.trim(),
        connectionMethod,
        provider: connectionMethod === 'existing_provider' ? provider : undefined,
        forwardingTargetNumberId: connectionMethod === 'call_forwarding' ? forwardingTargetNumberId : undefined,
      })
      onAdded(created)
    } catch (error) {
      setFailure(error)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title="Use my own number" onClose={onClose} busy={busy} wide>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={submit} noValidate>
        <Alert tone="info" title="How existing numbers connect to AwaazAI">
          Entering a phone number alone cannot receive calls through AwaazAI. AwaazAI does not connect directly to SIM cards or mobile carrier networks — your number must be routed through a supported telephony provider, a supported call-forwarding route, or a SIP trunk (coming soon).
        </Alert>
        <ErrorAlert error={failure} title="Could not add number" />

        <div className="own-number-row">
          <Field label="Country code" as="select" value={countryCode} onChange={(e) => setCountryCode(e.target.value)} disabled={busy}>
            {COUNTRY_CODES.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}
          </Field>
          <Field
            label="Phone number"
            value={phoneNumber}
            placeholder={selectedCountry.placeholder}
            hint={countryCode === '+91' ? 'Enter your 10-digit Indian mobile or business number.' : 'Enter digits without country code.'}
            onChange={(e) => setPhoneNumber(e.target.value)}
            error={errors.phoneNumber}
            disabled={busy}
            autoFocus
          />
        </div>

        <fieldset className="param-table">
          <legend className="field-label">Connection method</legend>
          <label className="choice-card method-option">
            <input
              type="radio"
              name="connection-method"
              checked={connectionMethod === 'existing_provider'}
              onChange={() => setConnectionMethod('existing_provider')}
              disabled={busy}
            />
            <div>
              <strong>Existing provider account</strong>
              <small className="muted" style={{ display: 'block' }}>
                Verify and link a number already hosted on your connected Plivo or Twilio account.
              </small>
            </div>
          </label>

          <label className="choice-card method-option">
            <input
              type="radio"
              name="connection-method"
              checked={connectionMethod === 'call_forwarding'}
              onChange={() => setConnectionMethod('call_forwarding')}
              disabled={busy}
            />
            <div>
              <strong>Call forwarding</strong>
              <small className="muted" style={{ display: 'block' }}>
                Forward calls from your +91 mobile or business number to a connected Plivo or Twilio number, then verify ownership with an inbound test call.
              </small>
            </div>
          </label>

          <label className="choice-card method-option">
            <input
              type="radio"
              name="connection-method"
              checked={connectionMethod === 'sip_trunk'}
              onChange={() => setConnectionMethod('sip_trunk')}
              disabled={busy}
            />
            <div style={{ flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                <strong>SIP trunk</strong>
                <span className="badge">Coming soon</span>
              </div>
              <small className="muted" style={{ display: 'block' }}>
                Direct SIP/RTP trunk routing to VoiceAgent is not implemented yet.
              </small>
            </div>
          </label>
        </fieldset>

        {connectionMethod === 'existing_provider' && (
          verifiedConnections.length === 0 ? (
            <Alert tone="warning" title="No verified provider connected">
              Connect and verify your Plivo or Twilio account first so AwaazAI can confirm this number belongs to your account.
            </Alert>
          ) : (
            <Field label="Connected provider account" as="select" value={provider} onChange={(e) => setProvider(e.target.value)} error={errors.provider} disabled={busy}>
              <option value="">Select provider</option>
              {verifiedConnections.map((c) => (
                <option key={c.id} value={c.provider}>{providerLabel(c.provider)} ({c.account_name || c.account_id})</option>
              ))}
            </Field>
          )
        )}

        {connectionMethod === 'call_forwarding' && (
          forwardingTargets.length === 0 ? (
            <Alert tone="warning" title="No provider receiving number available">
              Connect Plivo or Twilio and import or rent at least one provider number first. Your mobile or business number will forward calls to that provider number.
            </Alert>
          ) : (
            <div className="page-stack" style={{ gap: 'var(--space-3)' }}>
              <Field
                label="Forward calls to (connected provider number)"
                as="select"
                value={forwardingTargetNumberId}
                onChange={(e) => setForwardingTargetNumberId(e.target.value)}
                error={errors.forwardingTargetNumberId}
                disabled={busy}
              >
                <option value="">Select receiving number</option>
                {forwardingTargets.map((n) => (
                  <option key={n.id} value={n.id}>{displayNumber(n.e164)} ({providerLabel(n.provider)})</option>
                ))}
              </Field>
              <Alert tone="info" title="Number ownership verification">
                After adding this number, place a brief verification call from {countryCode} {phoneNumber || selectedCountry.placeholder} to {selectedTarget ? displayNumber(selectedTarget.e164) : 'your provider number'}. AwaazAI verifies ownership from the provider’s signed webhook before inbound calling can be turned on.
              </Alert>
            </div>
          )
        )}

        {connectionMethod === 'sip_trunk' && (
          <Alert tone="warning" title="SIP trunk is coming soon">
            Direct SIP trunk termination is not implemented yet. Choose Existing provider account or Call forwarding instead, or route your SIP trunk through Plivo Zentrunk or Twilio Elastic SIP.
          </Alert>
        )}

        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button
            type="submit"
            variant="primary"
            loading={busy}
            disabled={
              busy
              || connectionMethod === 'sip_trunk'
              || (connectionMethod === 'existing_provider' && verifiedConnections.length === 0)
              || (connectionMethod === 'call_forwarding' && forwardingTargets.length === 0)
            }
          >
            {connectionMethod === 'call_forwarding' ? 'Add and verify ownership' : 'Verify and connect number'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

/** Instructions and live status check for verifying ownership of a call-forwarded own number. */
export function VerifyOwnershipDialog({ number, busy, error, onRefresh, onRestart, onClose }) {
  const targetDigits = number.forwarding_target_e164 ? number.forwarding_target_e164.replace(/\D/g, '') : ''
  return (
    <Modal title={`Verify ownership of ${displayNumber(number.e164)}`} onClose={onClose} busy={busy} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        <ErrorAlert error={error} title="Verification check failed" />
        <Alert tone="info" title="Two-step verification and forwarding setup">
          Inbound calling stays disabled until AwaazAI receives a real signed webhook confirming ownership of {displayNumber(number.e164)}.
        </Alert>
        <ol className="steps">
          <li>
            <strong>1. Verify caller ID ownership</strong>
            Call {number.forwarding_target_e164 ? <code>{displayNumber(number.forwarding_target_e164)}</code> : 'your target provider number'} directly from {displayNumber(number.e164)} (you can hang up after 1 ring). Make sure the target number’s inbound webhook points to AwaazAI (or turn the target number on briefly).
          </li>
          <li>
            <strong>2. Configure carrier call forwarding</strong>
            Once verified, enable unconditional or unanswered forwarding on your phone/PBX to {number.forwarding_target_e164 ? <code>{displayNumber(number.forwarding_target_e164)}</code> : 'your provider number'}
            {targetDigits ? <> (on most Indian mobile carriers, dial <code>*21*{targetDigits}#</code> to forward all calls, and <code>##21#</code> to disable).</> : '.'}
          </li>
        </ol>
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Close</Button>
          <Button icon={RotateCw} onClick={onRestart} loading={busy === 'restart'} disabled={Boolean(busy)}>Restart verification window</Button>
          <Button variant="primary" icon={ShieldCheck} onClick={onRefresh} loading={busy === 'check'} disabled={Boolean(busy)}>Check verification status</Button>
        </div>
      </div>
    </Modal>
  )
}

/** Live pre-flight routing check results for an assigned phone number. */
export function RoutingTestDialog({ number, result, error, busy, onRetry, onClose }) {
  return (
    <Modal title={`Inbound routing test · ${displayNumber(number.e164)}`} onClose={onClose} busy={busy} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        <ErrorAlert error={error} title="Could not run routing test" />
        {busy && !result && <p className="field-hint">Checking server settings, live provider routing, and VoiceAgent health…</p>}
        {result && (
          <>
            <Alert tone={result.ok ? 'success' : 'warning'} title={result.ok ? 'Inbound routing checks passed' : 'Inbound routing needs attention'}>
              {result.note}
            </Alert>
            <ul className="check-list">
              {result.checks.map((c) => (
                <li key={c.id} className={c.ok ? 'check-pass' : 'check-fail'}>
                  <span>
                    {c.ok ? <CheckCircle2 size={14} aria-hidden="true" /> : <XCircle size={14} aria-hidden="true" />}{' '}
                    <strong>{c.ok ? 'Pass' : 'Fail'}</strong> · {c.label}
                  </span>
                  <small className="muted">{c.detail}</small>
                </li>
              ))}
            </ul>
            {(result.webhook_url || result.stream_ws_url) && (
              <dl className="meta-list">
                {result.webhook_url && <div><dt>Answer webhook URL</dt><dd><code>{result.webhook_url}</code></dd></div>}
                {result.stream_ws_url && <div><dt>Audio WebSocket URL</dt><dd><code>{result.stream_ws_url}</code></dd></div>}
              </dl>
            )}
          </>
        )}
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Close</Button>
          <Button variant="primary" icon={PhoneCall} onClick={onRetry} loading={busy}>Run check again</Button>
        </div>
      </div>
    </Modal>
  )
}

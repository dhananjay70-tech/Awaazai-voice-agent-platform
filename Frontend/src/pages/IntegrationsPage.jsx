import { KeyRound, MessageSquare, Plug, RefreshCw, Search, Unplug, Users, Webhook } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { api } from '../api/index.js'
import { ApiError } from '../api/client.js'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import Field from '../components/ui/Field.jsx'
import Modal from '../components/ui/Modal.jsx'
import { EmptyState } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useResource } from '../hooks/useResource.js'
import { ComingSoonButton, ComingSoonNotice } from '../components/ui/ComingSoon.jsx'
import { providerLabel } from '../utils/telephony.js'

const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

// ------------------------------------------------------------------ shared bits

function StatusBadge({ connection, connectedText = 'Connected' }) {
  if (connection?.status === 'connected') {
    return <span className="badge badge-success">{connectedText}{connection.account_label ? ` · ${connection.account_label}` : ''}</span>
  }
  if (connection) return <span className="badge badge-danger" title={connection.error_message ?? ''}>Credentials not working</span>
  return <span className="badge">Not connected</span>
}

/** Connect / re-connect dialog. `fields` = [{name,label,help,secret,settings?}] and `settings` = provider setting defs. */
function ConnectDialog({ title, description, setupHelp, credentials = [], settings = [], secretsConfigured, initial, busy, error, onSubmit, onClose }) {
  const [values, setValues] = useState(() => {
    const start = {}
    for (const field of [...credentials, ...settings]) start[field.name] = field.default ?? ''
    return { ...start, ...(initial ?? {}) }
  })
  const ready = credentials.every((f) => (values[f.name] ?? '').trim())

  const submit = (event) => {
    event.preventDefault()
    const creds = Object.fromEntries(credentials.map((f) => [f.name, (values[f.name] ?? '').trim()]))
    const opts = Object.fromEntries(settings.filter((f) => (values[f.name] ?? '').trim()).map((f) => [f.name, values[f.name].trim()]))
    onSubmit(creds, opts)
  }

  return (
    <Modal title={title} onClose={onClose} busy={busy} wide>
      <form className="page-stack" style={{ gap: 'var(--space-3)' }} onSubmit={submit}>
        <p>{description}</p>
        {setupHelp && <p className="field-hint">{setupHelp}</p>}
        {!secretsConfigured && (
          <Alert tone="warning" title="Cannot store credentials yet">
            The backend has no encryption key configured (TOOLS_ENCRYPTION_KEY), so credentials would be refused. Set it in Backend/.env and restart the backend.
          </Alert>
        )}
        {credentials.map((field) => (
          <Field key={field.name} label={field.label} type="password" autoComplete="off" value={values[field.name] ?? ''}
            onChange={(event) => setValues({ ...values, [field.name]: event.target.value })} hint={field.help} />
        ))}
        {settings.map((field) => (
          <Field key={field.name} label={field.label} type="text" value={values[field.name] ?? ''}
            onChange={(event) => setValues({ ...values, [field.name]: event.target.value })} hint={field.help}
            {...(field.pattern === 'account_id' ? { inputMode: 'text', placeholder: '32-character account id' } : {})} />
        ))}
        {error && <p className="field-error" role="alert">{error}</p>}
        <div className="agent-meta">
          <Button type="submit" variant="primary" loading={busy} disabled={!ready || !secretsConfigured}>Connect and verify</Button>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
        </div>
      </form>
    </Modal>
  )
}

/** One account integration card (LLM / STT / TTS) wired to /integrations. */
function AccountCard({ provider, secretsConfigured, runtimeConfigured, onChanged }) {
  const toast = useToast()
  const [dialog, setDialog] = useState(false)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const connection = provider.connection
  const connected = connection?.status === 'connected'

  async function run(kind, action, success) {
    setBusy(kind)
    setError(null)
    try {
      const result = await action()
      onChanged(provider.key, result)
      if (success) toast.success(success(result))
    } catch (failure) {
      setError(message(failure))
      toast.error(message(failure))
    } finally {
      setBusy(null)
    }
  }

  return (
    <article className="card source-card" aria-label={provider.title}>
      <span className="state-icon"><KeyRound size={22} aria-hidden="true" /></span>
      <h3>{provider.title}</h3>
      <p>{provider.description}</p>
      <div className="agent-meta">
        <StatusBadge connection={connection} />
        <span className="badge">{provider.kind === 'llm' ? 'Language model' : provider.kind === 'stt' ? 'Speech-to-text' : 'Text-to-speech'}</span>
      </div>
      {connection?.error_message && <p className="field-error">{connection.error_message}</p>}
      {!runtimeConfigured && (
        <p className="field-hint">Voice sessions will use this once INTEGRATIONS_INTERNAL_SECRET is set in both Backend and VoiceAgent .env files.</p>
      )}
      <div className="agent-meta">
        <Button variant={connected ? 'secondary' : 'primary'} onClick={() => { setError(null); setDialog(true) }}>
          {connected ? 'Replace credentials' : 'Connect'}
        </Button>
        {connection && (
          <>
            <Button icon={RefreshCw} loading={busy === 'check'} onClick={() => run('check', () => api.integrations.revalidate(provider.key), (r) => (r.status === 'connected' ? `${provider.title} is still connected.` : `${provider.title} credentials are no longer valid.`))}>
              Test connection
            </Button>
            <Button variant="ghost" icon={Unplug} loading={busy === 'disconnect'} onClick={() => run('disconnect', async () => { await api.integrations.disconnect(provider.key); return null }, () => `${provider.title} disconnected.`)}>
              Disconnect
            </Button>
          </>
        )}
      </div>
      {dialog && (
        <ConnectDialog
          title={`Connect ${provider.title}`}
          description={provider.description}
          setupHelp={provider.setup_help}
          credentials={provider.credentials}
          settings={provider.settings}
          secretsConfigured={secretsConfigured}
          busy={busy === 'connect'}
          error={error}
          onClose={() => setDialog(false)}
          onSubmit={(creds, opts) => run('connect', async () => {
            const result = await api.integrations.connect(provider.key, { credentials: creds, settings: opts })
            setDialog(false)
            return result
          }, (result) => `${provider.title} connected as ${result.account_label}.`)}
        />
      )}
    </article>
  )
}

/** One agent-tool integration card (GitHub, Zendesk, HubSpot) wired to /tools/integrations. */
function ToolCard({ provider, secretsConfigured, onChanged }) {
  const toast = useToast()
  const [dialog, setDialog] = useState(false)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const connection = provider.connection
  const connected = connection?.status === 'connected'

  async function run(kind, action, success) {
    setBusy(kind)
    setError(null)
    try {
      const result = await action()
      onChanged(provider.provider, result)
      if (success) toast.success(success(result))
    } catch (failure) {
      setError(message(failure))
      toast.error(message(failure))
    } finally {
      setBusy(null)
    }
  }

  return (
    <article className="card source-card" aria-label={provider.title}>
      <span className="state-icon"><Plug size={22} aria-hidden="true" /></span>
      <h3>{provider.title}</h3>
      <p>{provider.description}</p>
      <p className="field-hint">Actions: {provider.actions.map((a) => a.title + (a.consequential ? ' (always asks first)' : '')).join(', ')}.</p>
      <div className="agent-meta">
        <StatusBadge connection={connection} />
      </div>
      {connection?.error_message && <p className="field-error">{connection.error_message}</p>}
      <div className="agent-meta">
        <Button variant={connected ? 'secondary' : 'primary'} onClick={() => { setError(null); setDialog(true) }}>
          {connected ? 'Replace credentials' : 'Connect'}
        </Button>
        {connection && (
          <>
            <Button icon={RefreshCw} loading={busy === 'check'} onClick={() => run('check', () => api.tools.revalidate(provider.provider), (r) => (r.status === 'connected' ? `${provider.title} is still connected.` : `${provider.title} credentials are no longer valid.`))}>
              Test connection
            </Button>
            <Button variant="ghost" icon={Unplug} loading={busy === 'disconnect'} onClick={() => run('disconnect', async () => { await api.tools.disconnect(provider.provider); return null }, () => `${provider.title} disconnected.`)}>
              Disconnect
            </Button>
          </>
        )}
        <Button variant="ghost" to="/tools">Manage tools</Button>
      </div>
      {dialog && (
        <ConnectDialog
          title={`Connect ${provider.title}`}
          description={provider.description}
          setupHelp={provider.setup_help}
          credentials={provider.credentials}
          secretsConfigured={secretsConfigured}
          busy={busy === 'connect'}
          error={error}
          onClose={() => setDialog(false)}
          onSubmit={(creds) => run('connect', async () => {
            const result = await api.tools.connect(provider.provider, creds)
            setDialog(false)
            return result
          }, (result) => `${provider.title} connected as ${result.account_label}.`)}
        />
      )}
    </article>
  )
}

// ------------------------------------------------------------------ page

const CATEGORIES = ['All', 'AI and model providers', 'Speech providers', 'Communication', 'Business applications', 'Custom APIs']

// Providers the platform does not implement yet. Shown honestly so users know they are planned, never as connectable.
const PLANNED = [
  { title: 'Google Calendar', text: 'Check availability and book appointments during a call. Needs a Google OAuth app — not built yet.' },
  { title: 'Salesforce', text: 'Look up accounts and opportunities in Salesforce. Needs a Salesforce connected app — not built yet.' },
  { title: 'SMS and messaging', text: 'Text-message channels alongside voice calls. Depends on your telephony provider — not built yet.' },
]

export default function IntegrationsPage() {
  const fetchAll = useCallback(async (signal) => {
    const [integrations, toolsCatalog, connections, tools] = await Promise.all([
      api.integrations.catalog({ signal }),
      api.tools.catalog({ signal }),
      api.telephony.connections({ signal }).catch(() => []),
      api.tools.list({ limit: 200 }, { signal }).catch(() => []),
    ])
    return { integrations, toolsCatalog, connections, tools }
  }, [])
  const { data, error, loading, reload } = useResource(fetchAll)
  const [category, setCategory] = useState('All')
  const [query, setQuery] = useState('')

  const integrations = data?.integrations
  const toolsCatalog = data?.toolsCatalog
  const connections = useMemo(() => data?.connections ?? [], [data])
  const httpToolCount = useMemo(() => (data?.tools ?? []).filter((t) => t.type === 'http').length, [data])

  const cards = useMemo(() => {
    if (!data) return []
    const needle = query.trim().toLowerCase()
    const keep = (title, text) => !needle || `${title} ${text}`.toLowerCase().includes(needle)
    const inCategory = (cat) => category === 'All' || category === cat
    const out = []

    for (const provider of integrations?.providers ?? []) {
      const cat = provider.kind === 'llm' ? 'AI and model providers' : 'Speech providers'
      if (inCategory(cat) && keep(provider.title, provider.description)) {
        out.push({ id: `acct-${provider.key}`, category: cat, node: <AccountCard key={provider.key} provider={provider} secretsConfigured={integrations.secrets_configured} runtimeConfigured={integrations.runtime_configured} onChanged={() => reload()} /> })
      }
    }

    for (const provider of toolsCatalog?.integrations ?? []) {
      if (inCategory('Business applications') && keep(provider.title, provider.description)) {
        out.push({ id: `tool-${provider.provider}`, category: 'Business applications', node: <ToolCard key={provider.provider} provider={provider} secretsConfigured={toolsCatalog.secrets_configured} onChanged={() => reload()} /> })
      }
    }

    if (inCategory('Communication') && keep('Telephony and messaging', 'Phone numbers and calls')) {
      const verified = connections.filter((c) => c.status === 'verified')
      const names = verified.map((c) => providerLabel(c.provider)).join(', ') || (connections.length ? 'Connection needs verification' : 'No provider connected')
      out.push({
        id: 'telephony', category: 'Communication',
        node: (
          <article className="card source-card" aria-label="Telephony and messaging">
            <span className="state-icon"><MessageSquare size={22} aria-hidden="true" /></span>
            <h3>Telephony and messaging</h3>
            <p>Phone numbers that connect callers to your agents. Numbers are bought, verified and routed on the Phone Numbers page.</p>
            <div className="agent-meta">
              <span className={`badge ${verified.length ? 'badge-success' : ''}`}>{names}</span>
            </div>
            <div className="agent-meta">
              <Button to="/phone-numbers" variant={verified.length ? 'secondary' : 'primary'}>{verified.length ? 'Manage numbers' : 'Set up telephony'}</Button>
            </div>
          </article>
        ),
      })
    }

    if (inCategory('Custom APIs') && keep('Webhooks and custom APIs', 'Call your own endpoints')) {
      out.push({
        id: 'custom-apis', category: 'Custom APIs',
        node: (
          <article className="card source-card" aria-label="Webhooks and custom APIs">
            <span className="state-icon"><Webhook size={22} aria-hidden="true" /></span>
            <h3>Webhooks and custom APIs</h3>
            <p>Custom API tools let the agent call your own HTTPS endpoints with the arguments you define. Secrets are encrypted, requests are SSRF-protected and consequential calls ask first.</p>
            <div className="agent-meta">
              <span className="badge">{httpToolCount} API tool{httpToolCount === 1 ? '' : 's'} configured</span>
            </div>
            <div className="agent-meta">
              <Button to="/tools" variant={httpToolCount ? 'secondary' : 'primary'}>{httpToolCount ? 'Manage API tools' : 'Create an API tool'}</Button>
            </div>
          </article>
        ),
      })
    }

    if (inCategory('Business applications')) {
      for (const item of PLANNED) {
        if (keep(item.title, item.text)) {
          out.push({
            id: `planned-${item.title}`, category: 'Business applications',
            node: (
              <article className="card source-card" aria-label={item.title}>
                <span className="state-icon"><Users size={22} aria-hidden="true" /></span>
                <h3>{item.title}</h3>
                <p>{item.text}</p>
                <div className="agent-meta"><span className="badge badge-warning">Not available</span></div>
                <ComingSoonButton>Connect</ComingSoonButton>
              </article>
            ),
          })
        }
      }
    }

    return out
  }, [data, integrations, toolsCatalog, connections, httpToolCount, category, query, reload])

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Integrations</h2>
          <p>Connect your agents to the tools your team already uses. Every connection is verified with the real provider before it counts.</p>
        </div>
      </div>

      {loading && <p className="field-hint">Loading integrations…</p>}
      {error && (
        <Alert tone="danger" title="Could not load integrations">
          {message(error)} <Button variant="ghost" onClick={reload}>Retry</Button>
        </Alert>
      )}

      <ComingSoonNotice title="Some integrations are planned, not available">
        Cards marked “Not available” cannot be connected in this version. Everything else on this page connects to the real provider: credentials are checked before they are stored, encrypted at rest, and never shown again.
      </ComingSoonNotice>

      <div className="toolbar" role="search" aria-label="Filter integrations">
        <div className="search">
          <Search size={17} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search integrations" aria-label="Search integrations" value={query} onChange={(event) => setQuery(event.target.value)} />
        </div>
        <select className="select" aria-label="Filter by category" value={category} onChange={(event) => setCategory(event.target.value)}>
          {CATEGORIES.map((name) => (
            <option key={name} value={name}>{name === 'All' ? 'All categories' : name}</option>
          ))}
        </select>
      </div>

      {!loading && !error && cards.length === 0 ? (
        <EmptyState icon={Search} title="No integrations match">Try a different search or category.</EmptyState>
      ) : (
        <div className="source-grid">{cards.map((card) => card.node)}</div>
      )}
    </div>
  )
}

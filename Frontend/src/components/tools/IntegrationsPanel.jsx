import { Plug, RefreshCw, Unplug } from 'lucide-react'
import { useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError } from '../../api/client.js'
import Alert from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import { useToast } from '../ui/ToastContext.js'

const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

function Provider({ provider, secretsConfigured, onChange }) {
  const toast = useToast()
  const [values, setValues] = useState({})
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const connection = provider.connection
  const connected = connection?.status === 'connected'

  async function run(kind, action, success) {
    setBusy(kind)
    setError(null)
    try {
      const result = await action()
      onChange(provider.provider, result)
      if (success) toast.success(success(result))
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(null)
    }
  }

  const connect = (event) => {
    event.preventDefault()
    return run('connect', async () => {
      const result = await api.tools.connect(provider.provider, values)
      setValues({})
      return result
    }, (result) => `${provider.title} connected as ${result.account_label}.`)
  }

  return (
    <article className="card page-stack" style={{ gap: 'var(--space-3)' }} aria-label={provider.title}>
      <div className="section-head" style={{ marginBottom: 0 }}>
        <h3 className="section-title">
          <Plug size={16} aria-hidden="true" /> {provider.title}
        </h3>
        {connected ? (
          <span className="badge badge-success">Connected{connection.account_label ? ` · ${connection.account_label}` : ''}</span>
        ) : connection ? (
          <span className="badge badge-danger">Credentials not working</span>
        ) : (
          <span className="badge">Not connected</span>
        )}
      </div>
      <p>{provider.description}</p>
      <p className="field-hint">Actions: {provider.actions.map((a) => a.title + (a.consequential ? ' (always asks first)' : '')).join(', ')}.</p>
      {connection?.error_message && <p className="field-error">{connection.error_message}</p>}
      {!connected && !secretsConfigured && (
        <Alert tone="warning" title="Cannot store credentials yet">
          The backend has no TOOLS_ENCRYPTION_KEY, so credentials would be refused. Set it in Backend/.env and restart the backend.
        </Alert>
      )}
      <form className="page-stack" style={{ gap: 'var(--space-3)' }} onSubmit={connect}>
        {provider.credentials.map((credential) => (
          <Field key={credential.name} label={credential.label} type="password" autoComplete="off" value={values[credential.name] ?? ''} onChange={(event) => setValues({ ...values, [credential.name]: event.target.value })} hint={credential.help} />
        ))}
        <p className="field-hint">{provider.setup_help} The credential is checked with {provider.title} before it counts as connected, and is stored encrypted on the server. It is never shown again.</p>
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <div className="agent-meta">
          <Button type="submit" variant="primary" loading={busy === 'connect'} disabled={!provider.credentials.every((c) => (values[c.name] ?? '').trim())}>
            {connected ? 'Replace credentials' : 'Connect'}
          </Button>
          {connection && (
            <>
              <Button icon={RefreshCw} loading={busy === 'check'} onClick={() => run('check', () => api.tools.revalidate(provider.provider), (result) => (result.status === 'connected' ? `${provider.title} is still connected.` : `${provider.title} credentials are no longer valid.`))}>
                Check connection
              </Button>
              <Button variant="ghost" icon={Unplug} loading={busy === 'disconnect'} onClick={() => run('disconnect', async () => { await api.tools.disconnect(provider.provider); return null }, () => `${provider.title} disconnected.`)}>
                Disconnect
              </Button>
            </>
          )}
        </div>
      </form>
    </article>
  )
}

/** Integration providers and their REAL connection status. Nothing is "connected" until the service accepted the credentials. */
export default function IntegrationsPanel({ catalog, onCatalogChange }) {
  const change = (provider, connection) =>
    onCatalogChange((current) => ({ ...current, integrations: current.integrations.map((item) => (item.provider === provider ? { ...item, connection } : item)) }))
  return (
    <section className="page-stack" style={{ gap: 'var(--space-3)' }} aria-labelledby="integrations-title">
      <h3 className="section-title" id="integrations-title">
        Integrations
      </h3>
      {catalog.integrations.map((provider) => (
        <Provider key={provider.provider} provider={provider} secretsConfigured={catalog.secrets_configured} onChange={change} />
      ))}
    </section>
  )
}

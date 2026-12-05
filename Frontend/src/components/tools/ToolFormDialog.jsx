import { Code2, Globe, Plug, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError, fieldErrorsFrom } from '../../api/client.js'
import { blankForm, formToPayload, METHODS, newParam, newRow, PARAM_TYPES, toolToForm, typeLabel, validateForm } from '../../utils/tools.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field, { Switch } from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'
import { useToast } from '../ui/ToastContext.js'

const TYPE_CARDS = [
  { type: 'http', icon: Globe, text: 'Call an API from the conversation, for example to look up an order or create a ticket.' },
  { type: 'function', icon: Code2, text: 'Run one of the approved, built-in functions (calculator, date and time, text, JSON). Your own code cannot be run.' },
  { type: 'integration', icon: Plug, text: 'Use a connected application. Credentials are checked with the service before it counts as connected.' },
]

function Rows({ label, rows, onChange, keyLabel, valueLabel, secret = false, addLabel, error }) {
  const update = (id, key) => (event) => onChange(rows.map((row) => (row.id === id ? { ...row, [key]: event.target.value } : row)))
  return (
    <fieldset className="param-table">
      <legend className="field-label">{label}</legend>
      {rows.map((row, index) => (
        <div className="kv-row" key={row.id}>
          <Field label={`${keyLabel} ${index + 1}`} value={row.k} onChange={update(row.id, 'k')} autoComplete="off" />
          <Field label={`${valueLabel} ${index + 1}`} type={secret ? 'password' : 'text'} value={row.v} onChange={update(row.id, 'v')} autoComplete="off" />
          <Button variant="ghost" icon={Trash2} aria-label={`Remove ${keyLabel.toLowerCase()} ${index + 1}`} onClick={() => onChange(rows.filter((item) => item.id !== row.id))} />
        </div>
      ))}
      {error && <p className="field-error">{error}</p>}
      <div>
        <Button size="sm" icon={Plus} onClick={() => onChange([...rows, newRow()])}>
          {addLabel}
        </Button>
      </div>
    </fieldset>
  )
}

function HttpFields({ form, setForm, errors, secretsConfigured }) {
  const h = form.http
  const set = (patch) => setForm((current) => ({ ...current, http: { ...current.http, ...patch } }))
  const setMethod = (method) =>
    setForm((current) => ({
      ...current,
      http: { ...current.http, method },
      requiresConfirmation: current.confirmTouched ? current.requiresConfirmation : method !== 'GET', // changing data asks first, unless you chose otherwise
    }))
  const updateParam = (id, key, value) => set({ params: h.params.map((p) => (p.id === id ? { ...p, [key]: value } : p)) })
  return (
    <>
      <div className="form-grid">
        <Field as="select" label="Method" value={h.method} onChange={(event) => setMethod(event.target.value)} error={errors['config.method']}>
          {METHODS.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </Field>
        <Field label="URL" value={h.url} onChange={(event) => set({ url: event.target.value })} placeholder="https://api.example.com/orders/{{order_id}}" autoComplete="off" error={errors['config.url']}
          hint="Use {{name}} for values the agent supplies (path, query or body only, never the host). Only public https/http addresses on the standard ports are allowed." />
      </div>

      <fieldset className="param-table">
        <legend className="field-label">Input parameters</legend>
        <p className="field-hint">What the AI may fill in. It can only supply values for these, validated before every call.</p>
        {h.params.map((p, index) => (
          <div className="param-row param-row-wide" key={p.id}>
            <Field label={`Parameter ${index + 1} name`} value={p.name} onChange={(event) => updateParam(p.id, 'name', event.target.value)} autoComplete="off" error={errors[`input_schema[${index}].name`]} />
            <Field as="select" label={`Parameter ${index + 1} type`} value={p.type} onChange={(event) => updateParam(p.id, 'type', event.target.value)}>
              {PARAM_TYPES.map((type) => (
                <option key={type}>{type}</option>
              ))}
            </Field>
            <Field label={`Parameter ${index + 1} description`} value={p.description} onChange={(event) => updateParam(p.id, 'description', event.target.value)} autoComplete="off" />
            <Switch label="Required" checked={p.required} onChange={(value) => updateParam(p.id, 'required', value)} />
            <Button variant="ghost" icon={Trash2} aria-label={`Remove parameter ${index + 1}`} onClick={() => set({ params: h.params.filter((item) => item.id !== p.id) })} />
          </div>
        ))}
        {errors.input_schema && <p className="field-error">{errors.input_schema}</p>}
        <div>
          <Button size="sm" icon={Plus} onClick={() => set({ params: [...h.params, newParam()] })}>
            Add parameter
          </Button>
        </div>
      </fieldset>

      <Rows label="Query parameters" rows={h.query} onChange={(query) => set({ query })} keyLabel="Query name" valueLabel="Query value" addLabel="Add query parameter" error={errors['config.query']} />
      <Rows label="Headers" rows={h.headers} onChange={(headers) => set({ headers })} keyLabel="Header name" valueLabel="Header value" addLabel="Add header" error={errors['config.headers']} />

      <div className="page-stack" style={{ gap: 'var(--space-2)' }}>
        <Rows label="Secret headers (API keys, tokens)" rows={h.secrets} onChange={(secrets) => set({ secrets })} keyLabel="Secret header name" valueLabel="Secret header value" secret addLabel="Add secret header" error={errors.secret_headers} />
        {!secretsConfigured && <Alert tone="warning" title="Secrets cannot be stored yet">The backend has no TOOLS_ENCRYPTION_KEY, so secret headers will be refused. See Backend/.env.example.</Alert>}
        {form.existingSecrets.length > 0 && (
          <p className="field-hint">
            Stored secret headers: {form.existingSecrets.join(', ')} (values are never shown).{' '}
            {form.replaceSecrets ? 'They will be replaced by the ones above.' : 'Leave the rows above empty to keep them.'}{' '}
            <button type="button" className="link-button" onClick={() => setForm((current) => ({ ...current, replaceSecrets: !current.replaceSecrets }))}>
              {form.replaceSecrets ? 'Keep stored secrets' : 'Replace or remove them'}
            </button>
          </p>
        )}
      </div>

      {h.method !== 'GET' && (
        <Field as="textarea" label="JSON request body" rows={5} value={h.body} onChange={(event) => set({ body: event.target.value })} placeholder={'{"subject": "{{subject}}"}'} error={errors['config.body']} hint="Placeholders such as {{subject}} are replaced with the AI’s values." />
      )}
      <div className="form-grid">
        <Field label="Timeout (seconds)" inputMode="decimal" value={h.timeout} onChange={(event) => set({ timeout: event.target.value })} error={errors['config.timeout_seconds']} hint="1 to 15." />
        <Field label="Response size limit (bytes)" inputMode="numeric" value={h.maxBytes} onChange={(event) => set({ maxBytes: event.target.value })} error={errors['config.max_response_bytes']} hint="Longer responses are cut off. Max 204800." />
      </div>
    </>
  )
}

function FunctionFields({ form, setForm, catalog, errors }) {
  const selected = catalog.functions.find((f) => f.name === form.fn.function)
  return (
    <>
      <Alert tone="info" title="Only approved functions can run">
        {catalog.unsupported.find((line) => line.includes('own code')) ?? 'Running your own code is not supported.'}
      </Alert>
      <Field as="select" label="Function" value={form.fn.function} error={errors['config.function']}
        onChange={(event) => {
          const spec = catalog.functions.find((f) => f.name === event.target.value)
          setForm((current) => ({ ...current, fn: { function: event.target.value }, name: current.name || (spec ? spec.name : ''), description: current.description || (spec ? spec.description : '') }))
        }}>
        <option value="">Choose a function…</option>
        {catalog.functions.map((f) => (
          <option key={f.name} value={f.name}>
            {f.title}
          </option>
        ))}
      </Field>
      {selected && (
        <dl className="kb-facts">
          <div><dt>What it does</dt><dd>{selected.description}</dd></div>
          <div><dt>Inputs</dt><dd>{selected.input_schema.map((p) => `${p.name}${p.required ? '*' : ''} (${p.type})`).join(', ')}</dd></div>
          <div><dt>Returns</dt><dd>{selected.output}</dd></div>
          <div><dt>Limits</dt><dd>{selected.timeout_seconds}s timeout · read-only · no network or files</dd></div>
        </dl>
      )}
    </>
  )
}

function IntegrationFields({ form, setForm, catalog, errors }) {
  const provider = catalog.integrations.find((p) => p.provider === form.integ.provider)
  const connected = provider?.connection?.status === 'connected'
  const set = (patch) => setForm((current) => ({ ...current, integ: { ...current.integ, ...patch } }))
  const action = provider?.actions.find((a) => a.name === form.integ.action)
  return (
    <>
      <Field as="select" label="Integration" value={form.integ.provider} error={errors['config.provider']} onChange={(event) => set({ provider: event.target.value, action: '' })}>
        <option value="">Choose an integration…</option>
        {catalog.integrations.map((p) => (
          <option key={p.provider} value={p.provider}>
            {p.title}
          </option>
        ))}
      </Field>
      {provider && !connected && (
        <Alert tone="warning" title={`${provider.title} is not connected`}>
          {provider.connection?.status === 'invalid' ? 'Its credentials stopped working. ' : ''}You can save this tool, but it will report “not connected” until you connect {provider.title} in the Integrations section of the Tools page.
        </Alert>
      )}
      {provider && (
        <>
          <Field as="select" label="Action" value={form.integ.action} error={errors['config.action']} onChange={(event) => set({ action: event.target.value })}>
            <option value="">Choose an action…</option>
            {provider.actions.map((a) => (
              <option key={a.name} value={a.name}>
                {a.title}
                {a.consequential ? ' (changes data, always asks first)' : ''}
              </option>
            ))}
          </Field>
          {action && <p className="field-hint">{action.description}</p>}
          {provider.needs_repo && <Field label="Repository" placeholder="owner/name" value={form.integ.repo} onChange={(event) => set({ repo: event.target.value })} autoComplete="off" error={errors['config.repo']} hint="The tool can only touch this one repository." />}
        </>
      )}
    </>
  )
}

/** Create or edit a tool. `tool` set = edit (the type cannot change). Saves through the real API and reports each problem. */
export default function ToolFormDialog({ tool, initialType, catalog, onClose, onSaved }) {
  const toast = useToast()
  const editing = Boolean(tool)
  const [form, setForm] = useState(() => (tool ? toolToForm(tool) : blankForm(initialType ?? 'http')))
  const [chosen, setChosen] = useState(editing || Boolean(initialType))
  const [errors, setErrors] = useState({})
  const [saving, setSaving] = useState(false)
  const [failure, setFailure] = useState(null)

  const choose = (type) => {
    setForm(blankForm(type))
    setChosen(true)
  }

  async function submit(event) {
    event.preventDefault()
    setFailure(null)
    const problems = validateForm(form, catalog)
    setErrors(problems)
    if (Object.keys(problems).length > 0) return
    setSaving(true)
    try {
      const payload = formToPayload(form, { editing })
      const saved = editing ? await api.tools.update(tool.id, payload) : await api.tools.create(payload)
      toast.success(editing ? `“${saved.name}” saved.` : `“${saved.name}” created.`)
      onSaved(saved)
    } catch (error) {
      const fields = fieldErrorsFrom(error)
      setErrors(fields)
      if (!(error instanceof ApiError) || Object.keys(fields).length === 0 || error.status !== 422) setFailure(error)
    } finally {
      setSaving(false)
    }
  }

  const title = editing ? `Edit ${tool.name}` : chosen ? `New ${typeLabel(form.type).toLowerCase()}` : 'Add a tool'
  return (
    <Modal title={title} onClose={onClose} busy={saving} wide>
      {!chosen ? (
        <>
          <p className="muted">What should the agent be able to do?</p>
          <div className="source-grid">
            {TYPE_CARDS.map(({ type, icon: Icon, text }) => (
              <button type="button" className="card source-card choice-card" key={type} onClick={() => choose(type)} aria-label={typeLabel(type)}>
                <span className="state-icon">
                  <Icon size={22} aria-hidden="true" />
                </span>
                <h3>{typeLabel(type)}</h3>
                <p>{text}</p>
              </button>
            ))}
          </div>
          <div className="dialog-actions">
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={submit} noValidate>
          <Field label="Name" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="lookup_order" autoComplete="off" error={errors.name} hint="The name the AI sees: lowercase letters, digits and underscores." />
          <Field as="textarea" rows={3} label="Description" value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} placeholder="Look up the status of a customer's order. Use when the caller asks where their order is." error={errors.description} hint="The AI decides when to use the tool from this text." />
          {form.type === 'http' && <HttpFields form={form} setForm={setForm} errors={errors} secretsConfigured={catalog.secrets_configured} />}
          {form.type === 'function' && <FunctionFields form={form} setForm={setForm} catalog={catalog} errors={errors} />}
          {form.type === 'integration' && <IntegrationFields form={form} setForm={setForm} catalog={catalog} errors={errors} />}
          <Switch label="Ask the user to confirm before running" checked={form.requiresConfirmation} onChange={(value) => setForm({ ...form, requiresConfirmation: value, confirmTouched: true })} />
          <Switch label="Enabled" checked={form.enabled} onChange={(value) => setForm({ ...form, enabled: value })} />
          {Object.keys(errors).length > 0 && <Alert tone="error" title="Fix the highlighted fields and try again." />}
          {failure && <ErrorAlert error={failure} title={editing ? 'We couldn’t save this tool' : 'We couldn’t create this tool'} />}
          <div className="dialog-actions">
            <Button variant="ghost" onClick={onClose} disabled={saving}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={saving}>
              {editing ? 'Save changes' : 'Create tool'}
            </Button>
          </div>
        </form>
      )}
    </Modal>
  )
}

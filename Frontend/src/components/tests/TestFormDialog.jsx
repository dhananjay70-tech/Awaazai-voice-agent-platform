import { Plus, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError, fieldErrorsFrom } from '../../api/client.js'
import { emptyTestForm, formToPayload, MAX_TURNS, testToForm, validateTestForm } from '../../utils/agentTests.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field, { Switch } from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'

// The Backend's field names, shown against the form field they belong to.
const SERVER_FIELDS = {
  name: 'name', description: 'description', agent_id: 'agentId', turns: 'turns', expected_behavior: 'expectedBehavior', required_phrases: 'requiredPhrases',
  forbidden_phrases: 'forbiddenPhrases', expected_sources: 'expectedSources', 'expected_tools.must_use': 'mustUseTools', 'expected_tools.must_not_use': 'mustNotUseTools',
}

/** Create, edit or duplicate a test. `test` edits that test; `copyOf` starts a new test from an existing one. */
export default function TestFormDialog({ agents, test, copyOf, defaultAgentId, onClose, onSaved }) {
  const editing = Boolean(test)
  const [form, setForm] = useState(() => (test ? testToForm(test) : copyOf ? testToForm(copyOf, { copy: true }) : emptyTestForm(defaultAgentId ?? agents[0]?.id ?? '')))
  const [errors, setErrors] = useState({})
  const [serverError, setServerError] = useState(null)
  const [busy, setBusy] = useState(false)
  const inFlight = useRef(false)

  const set = (patch) => setForm((current) => ({ ...current, ...patch }))
  const field = (key) => ({ value: form[key], onChange: (event) => set({ [key]: event.target.value }), error: errors[key], disabled: busy })
  const setTurn = (index, value) => set({ turns: form.turns.map((turn, i) => (i === index ? value : turn)) })

  async function submit(event) {
    event.preventDefault()
    if (inFlight.current) return
    const found = validateTestForm(form)
    setErrors(found)
    if (Object.keys(found).length) return
    inFlight.current = true
    setBusy(true)
    setServerError(null)
    try {
      const payload = formToPayload(form)
      const saved = editing ? await api.agentTests.update(test.id, payload) : await api.agentTests.create(payload)
      onSaved(saved, { created: !editing })
    } catch (failure) {
      setServerError(failure)
      if (failure instanceof ApiError && failure.status === 422) {
        const mapped = {}
        for (const [name, message] of Object.entries(fieldErrorsFrom(failure))) mapped[SERVER_FIELDS[name] ?? SERVER_FIELDS[name.split('.')[0]] ?? 'expectedChecks'] = message
        setErrors(mapped)
      }
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  return (
    <Modal title={editing ? `Edit “${test.name}”` : copyOf ? 'Duplicate test' : 'Create test'} onClose={onClose} busy={busy} wide>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={submit} noValidate>
        <ErrorAlert error={serverError instanceof ApiError && serverError.status === 422 ? null : serverError} />
        {editing && test.status !== 'draft' && (
          <Alert tone="info" title="Changing the scenario or expectations resets this test to Draft">
            Its earlier runs stay in the history, but the next result will be for the new definition.
          </Alert>
        )}
        <div className="form-grid">
          <Field label="Test name" maxLength={100} autoFocus {...field('name')} />
          <Field label="Agent" as="select" {...field('agentId')} hint="The test runs against this agent’s current saved configuration.">
            {agents.length === 0 && <option value="">No agents yet</option>}
            {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
          </Field>
        </div>
        <Field label="Description (optional)" maxLength={500} {...field('description')} />

        <fieldset className="param-table">
          <legend className="field-label">Conversation (user messages, in order)</legend>
          {form.turns.map((turn, index) => (
            <div className="kv-row" key={index} style={{ gridTemplateColumns: '1fr auto' }}>
              <Field label={form.turns.length === 1 ? 'User message' : `User message ${index + 1}`} as="textarea" rows={2} maxLength={2000} value={turn} onChange={(e) => setTurn(index, e.target.value)} disabled={busy} />
              {form.turns.length > 1 && <Button variant="ghost" icon={Trash2} aria-label={`Remove message ${index + 1}`} onClick={() => set({ turns: form.turns.filter((_, i) => i !== index) })} />}
            </div>
          ))}
          {errors.turns && <p className="field-error" role="alert">{errors.turns}</p>}
          <div>
            <Button size="sm" icon={Plus} disabled={form.turns.length >= MAX_TURNS || busy} onClick={() => set({ turns: [...form.turns, ''] })}>Add a follow-up message</Button>
          </div>
        </fieldset>

        <Field label="Expected behaviour" as="textarea" rows={3} maxLength={2000} {...field('expectedBehavior')}
          hint="Written for you and for the optional AI judge. The checks below are what decide pass or fail." />
        <div className="form-grid">
          <Field label="Required phrases or facts (one per line)" as="textarea" rows={3} {...field('requiredPhrases')} hint="Each must appear in the reply." />
          <Field label="Forbidden phrases or behaviours (one per line)" as="textarea" rows={3} {...field('forbiddenPhrases')} hint="None may appear in any reply." />
        </div>
        <Field label="Knowledge sources that must be used (one name per line, optional)" as="textarea" rows={2} {...field('expectedSources')} hint="Exact source names from the agent’s attached knowledge." />
        <div className="form-grid">
          <Field label="Tools that must be used (optional)" as="textarea" rows={2} {...field('mustUseTools')} hint="Tool names, one per line. Real tools run, with the agent’s normal confirmation rules." />
          <Field label="Tools that must NOT be used (optional)" as="textarea" rows={2} {...field('mustNotUseTools')} />
        </div>
        {errors.expectedChecks && <p className="field-error" role="alert">{errors.expectedChecks}</p>}

        <fieldset className="param-table">
          <legend className="field-label">Evaluation criteria</legend>
          <Field label="Look for required phrases, sources and tools in" as="select" value={form.scope} onChange={(e) => set({ scope: e.target.value })} disabled={busy}>
            <option value="final">The final reply</option>
            <option value="any">Any reply</option>
          </Field>
          <Switch label="Match case exactly" checked={form.caseSensitive} onChange={(v) => set({ caseSensitive: v })} disabled={busy} />
          <Switch label="Also ask an AI judge about the expected behaviour (extra opinion, clearly labelled)" checked={form.useJudge} onChange={(v) => set({ useJudge: v })} disabled={busy} />
          <Switch label="Enabled (included when you run all tests)" checked={form.enabled} onChange={(v) => set({ enabled: v })} disabled={busy} />
        </fieldset>

        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={agents.length === 0}>{editing ? 'Save changes' : 'Create test'}</Button>
        </div>
      </form>
    </Modal>
  )
}

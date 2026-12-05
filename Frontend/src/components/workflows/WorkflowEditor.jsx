import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError, fieldErrorsFrom } from '../../api/client.js'
import { METHODS, newParam, PARAM_TYPES } from '../../utils/tools.js'
import { ACTION_LABELS, blankForm, blankStep, formToPayload, newPair, OPERATOR_LABELS, TRIGGER_LABELS, validateForm, workflowToForm } from '../../utils/workflows.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field, { Switch } from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'
import { useToast } from '../ui/ToastContext.js'

function Pairs({ label, rows, onChange, keyLabel, valueLabel, addLabel, hint }) {
  const update = (id, key) => (event) => onChange(rows.map((row) => (row.id === id ? { ...row, [key]: event.target.value } : row)))
  return (
    <fieldset className="param-table">
      <legend className="field-label">{label}</legend>
      {hint && <p className="field-hint">{hint}</p>}
      {rows.map((row, index) => (
        <div className="kv-row" key={row.id}>
          <Field label={`${keyLabel} ${index + 1}`} value={row.k} onChange={update(row.id, 'k')} autoComplete="off" />
          <Field label={`${valueLabel} ${index + 1}`} value={row.v} onChange={update(row.id, 'v')} autoComplete="off" />
          <Button variant="ghost" icon={Trash2} aria-label={`Remove ${keyLabel.toLowerCase()} ${index + 1}`} onClick={() => onChange(rows.filter((item) => item.id !== row.id))} />
        </div>
      ))}
      <div>
        <Button size="sm" icon={Plus} onClick={() => onChange([...rows, newPair()])}>
          {addLabel}
        </Button>
      </div>
    </fieldset>
  )
}

function ParamRows({ label, rows, onChange, prefix, errors, addLabel }) {
  const update = (id, key, value) => onChange(rows.map((p) => (p.id === id ? { ...p, [key]: value } : p)))
  return (
    <fieldset className="param-table">
      <legend className="field-label">{label}</legend>
      {rows.map((p, index) => (
        <div className="param-row param-row-wide" key={p.id}>
          <Field label={`${prefix} ${index + 1} name`} value={p.name} onChange={(event) => update(p.id, 'name', event.target.value)} autoComplete="off" error={errors?.[index]} />
          <Field as="select" label={`${prefix} ${index + 1} type`} value={p.type} onChange={(event) => update(p.id, 'type', event.target.value)}>
            {PARAM_TYPES.map((type) => (
              <option key={type}>{type}</option>
            ))}
          </Field>
          <Field label={`${prefix} ${index + 1} description`} value={p.description} onChange={(event) => update(p.id, 'description', event.target.value)} autoComplete="off" />
          <Switch label="Required" checked={p.required} onChange={(value) => update(p.id, 'required', value)} />
          <Button variant="ghost" icon={Trash2} aria-label={`Remove ${prefix.toLowerCase()} ${index + 1}`} onClick={() => onChange(rows.filter((item) => item.id !== p.id))} />
        </div>
      ))}
      <div>
        <Button size="sm" icon={Plus} onClick={() => onChange([...rows, newParam()])}>
          {addLabel}
        </Button>
      </div>
    </fieldset>
  )
}

function StepBody({ step, set, form, tools, functions, errors, base }) {
  const eachErr = (key) => errors[`${base}.config.${key}`]
  if (step.action === 'tool') {
    const chosen = tools.find((t) => t.name === step.tool)
    return (
      <>
        <Field as="select" label="Tool" value={step.tool} error={eachErr('tool')}
          onChange={(event) => {
            const tool = tools.find((t) => t.name === event.target.value)
            set({ tool: event.target.value, args: step.args.length ? step.args : (tool?.input_schema ?? []).filter((p) => p.required).map((p) => newPair(p.name, '')) })
          }}>
          <option value="">Choose a tool…</option>
          {tools.map((tool) => (
            <option key={tool.id} value={tool.name}>
              {tool.name}
              {!tool.agent_ids.includes(form.agentId) ? ' (not attached to this agent)' : ''}
              {!tool.enabled ? ' (disabled)' : ''}
            </option>
          ))}
        </Field>
        {chosen && !chosen.agent_ids.includes(form.agentId) && <p className="field-error">This tool is not attached to the chosen agent. Attach it in the agent’s Tools tab, or the workflow cannot be saved.</p>}
        {chosen && <p className="field-hint">Inputs of this tool: {chosen.input_schema.map((p) => `${p.name}${p.required ? '*' : ''} (${p.type})`).join(', ') || 'none'}.</p>}
        <Pairs label="Arguments" rows={step.args} onChange={(args) => set({ args })} keyLabel="Argument name" valueLabel="Argument value" addLabel="Add argument" error={eachErr('arguments')}
          hint="A value can be text or a reference such as {{input.date}} or {{steps.step_1.output.data.id}}." />
        {eachErr('arguments') && <p className="field-error">{eachErr('arguments')}</p>}
      </>
    )
  }
  if (step.action === 'function') {
    return (
      <>
        <Field as="select" label="Function" value={step.function} error={eachErr('function')} onChange={(event) => set({ function: event.target.value })}>
          <option value="">Choose a function…</option>
          {functions.map((f) => (
            <option key={f.name} value={f.name}>
              {f.title}
            </option>
          ))}
        </Field>
        <Pairs label="Arguments" rows={step.args} onChange={(args) => set({ args })} keyLabel="Argument name" valueLabel="Argument value" addLabel="Add argument" hint="Only the approved functions can run; your own code cannot." />
        {eachErr('arguments') && <p className="field-error">{eachErr('arguments')}</p>}
      </>
    )
  }
  if (step.action === 'http_request') {
    return (
      <>
        <div className="form-grid">
          <Field as="select" label="Method" value={step.method} onChange={(event) => set({ method: event.target.value })}>
            {METHODS.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </Field>
          <Field label="URL" value={step.url} onChange={(event) => set({ url: event.target.value })} placeholder="https://api.example.com/orders/{{input.order_id}}" autoComplete="off" error={eachErr('url')}
            hint="Public addresses only. References are allowed in the path, query and body, never the host." />
        </div>
        <Pairs label="Query parameters" rows={step.query} onChange={(query) => set({ query })} keyLabel="Query name" valueLabel="Query value" addLabel="Add query parameter" />
        <Pairs label="Headers" rows={step.headers} onChange={(headers) => set({ headers })} keyLabel="Header name" valueLabel="Header value" addLabel="Add header" hint="No secrets here: put API keys in an HTTP API tool and use a “Run a tool” step." />
        {eachErr('headers') && <p className="field-error">{eachErr('headers')}</p>}
        {step.method !== 'GET' && <Field as="textarea" rows={4} label="JSON request body" value={step.body} onChange={(event) => set({ body: event.target.value })} error={eachErr('body')} />}
        <Field label="Timeout (seconds)" inputMode="decimal" value={step.timeout} onChange={(event) => set({ timeout: event.target.value })} hint="1 to 15." />
      </>
    )
  }
  if (step.action === 'summarize') {
    return (
      <>
        <Field label="Text to summarize" value={step.text} onChange={(event) => set({ text: event.target.value })} hint="Usually {{trigger.transcript}} (the conversation, for call-ended workflows)." />
        <div className="form-grid">
          <Field label="Maximum words" inputMode="numeric" value={step.maxWords} onChange={(event) => set({ maxWords: event.target.value })} error={eachErr('max_words')} hint="20 to 300." />
          <Field label="Focus (optional)" value={step.focus} onChange={(event) => set({ focus: event.target.value })} placeholder="appointments and follow-ups" />
        </div>
      </>
    )
  }
  if (step.action === 'extract') {
    return (
      <>
        <Field label="Text to read" value={step.text} onChange={(event) => set({ text: event.target.value })} hint="Usually {{trigger.transcript}}." />
        <ParamRows label="Fields to extract" rows={step.fields} onChange={(fields) => set({ fields })} prefix="Field" addLabel="Add field" />
        {eachErr('fields') && <p className="field-error">{eachErr('fields')}</p>}
        <p className="field-hint">Values the conversation does not clearly state stay empty. A missing required field fails the step instead of being guessed.</p>
      </>
    )
  }
  const noRight = ['exists', 'not_exists'].includes(step.operator)
  return (
    <>
      <Field label="Value to check" value={step.left} onChange={(event) => set({ left: event.target.value })} placeholder="{{steps.check_availability.output.data.available}}" error={eachErr('left')} autoComplete="off" />
      <div className="form-grid">
        <Field as="select" label="Operator" value={step.operator} onChange={(event) => set({ operator: event.target.value })}>
          {Object.entries(OPERATOR_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Field>
        {!noRight && <Field label="Compare with" value={step.right} onChange={(event) => set({ right: event.target.value })} error={eachErr('right')} autoComplete="off" />}
      </div>
      <div className="form-grid">
        <Field as="select" label="If the check fails" value={step.ifFalse} onChange={(event) => set({ ifFalse: event.target.value })}>
          <option value="end">End the workflow (successfully, nothing else runs)</option>
          <option value="skip">Skip the next steps and continue after them</option>
        </Field>
        {step.ifFalse === 'skip' && <Field label="Steps to skip" inputMode="numeric" value={step.skipCount} onChange={(event) => set({ skipCount: event.target.value })} error={eachErr('skip_count')} />}
      </div>
    </>
  )
}

/** Create or edit a workflow. `workflow` = edit; `initial` = a prefilled form (a template). Saves through the real API. */
export default function WorkflowEditor({ workflow, initial, agents, tools, toolsCatalog, catalog, onClose, onSaved }) {
  const toast = useToast()
  const editing = Boolean(workflow)
  const [form, setForm] = useState(() => (workflow ? workflowToForm(workflow) : (initial ?? blankForm(agents[0]?.id ?? ''))))
  const [errors, setErrors] = useState({})
  const [saving, setSaving] = useState(false)
  const [failure, setFailure] = useState(null)
  const set = (patch) => setForm((current) => ({ ...current, ...patch }))
  const setStep = (index, patch) => setForm((current) => ({ ...current, steps: current.steps.map((s, i) => (i === index ? { ...s, ...patch } : s)) }))
  const move = (index, delta) =>
    setForm((current) => {
      const steps = [...current.steps]
      const target = index + delta
      if (target < 0 || target >= steps.length) return current
      ;[steps[index], steps[target]] = [steps[target], steps[index]]
      return { ...current, steps }
    })
  const addStep = (action) => setForm((current) => ({ ...current, steps: [...current.steps, blankStep(action, nextNumber(current.steps))] }))
  const manualInputs = ['manual', 'agent_action'].includes(form.trigger)
  const earlier = (index) => form.steps.slice(0, index).map((s) => s.id).filter(Boolean)

  async function submit(event) {
    event.preventDefault()
    setFailure(null)
    const found = validateForm(form)
    setErrors(found)
    if (Object.keys(found).length > 0) return
    setSaving(true)
    try {
      const payload = formToPayload(form)
      const saved = editing ? await api.workflows.update(workflow.id, payload) : await api.workflows.create(payload)
      toast.success(editing ? `“${saved.name}” saved.` : `“${saved.name}” created${saved.enabled ? '' : ' (disabled until you enable it)'}.`)
      onSaved(saved)
    } catch (error) {
      const fields = fieldErrorsFrom(error)
      setErrors(fields)
      if (!(error instanceof ApiError) || error.status !== 422 || Object.keys(fields).length === 0) setFailure(error)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal title={editing ? `Edit ${workflow.name}` : 'New workflow'} onClose={onClose} busy={saving} wide>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={submit} noValidate>
        <div className="form-grid">
          <Field label="Name" value={form.name} onChange={(event) => set({ name: event.target.value })} placeholder="book_appointment" autoComplete="off" error={errors.name} hint="Lowercase letters, digits and underscores. For an agent action this is the name the AI sees." />
          <Field as="select" label="Agent" value={form.agentId} onChange={(event) => set({ agentId: event.target.value })} error={errors.agent_id}>
            <option value="">Choose an agent…</option>
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </Field>
        </div>
        <Field as="textarea" rows={2} label="Description" value={form.description} onChange={(event) => set({ description: event.target.value })} error={errors.description} hint={form.trigger === 'agent_action' ? 'The AI decides when to run this from this text.' : 'What this workflow is for.'} />
        <div className="form-grid">
          <Field as="select" label="Trigger" value={form.trigger} onChange={(event) => set({ trigger: event.target.value })} error={errors.trigger_type}>
            {catalog.triggers.map((t) => (
              <option key={t.type} value={t.type}>
                {TRIGGER_LABELS[t.type] ?? t.type}
              </option>
            ))}
          </Field>
          <Field as="select" label="If a step fails" value={form.onFailure} onChange={(event) => set({ onFailure: event.target.value })}>
            <option value="stop">Stop the workflow</option>
            <option value="continue">Continue with the next step</option>
          </Field>
        </div>
        <p className="field-hint">{catalog.triggers.find((t) => t.type === form.trigger)?.description}</p>
        {['call_started', 'call_ended'].includes(form.trigger) && <p className="field-hint">Automatic triggers run with nobody to ask, so steps that change data (and tools that need confirmation) cannot be used with them.</p>}

        {manualInputs && <ParamRows label="Inputs (values the person or the agent provides)" rows={form.inputs} onChange={(inputs) => set({ inputs })} prefix="Input" addLabel="Add input" errors={{}} />}
        {errors.inputs && <p className="field-error">{errors.inputs}</p>}

        <section className="page-stack" style={{ gap: 'var(--space-3)' }} aria-label="Steps">
          <h3 className="section-title">Steps</h3>
          {errors.steps && <p className="field-error">{errors.steps}</p>}
          <ol className="workflow-chain wf-steps">
            {form.steps.map((step, index) => {
              const base = `steps[${index}]`
              return (
                <li key={step.uid ?? step.id} className="card wf-step" aria-label={`Step ${index + 1}`}>
                  <div className="section-head" style={{ marginBottom: 0 }}>
                    <strong>
                      {index + 1}. {ACTION_LABELS[step.action]}
                    </strong>
                    <span className="agent-meta">
                      <Button size="sm" variant="ghost" icon={ArrowUp} disabled={index === 0} onClick={() => move(index, -1)} aria-label={`Move step ${index + 1} up`} />
                      <Button size="sm" variant="ghost" icon={ArrowDown} disabled={index === form.steps.length - 1} onClick={() => move(index, 1)} aria-label={`Move step ${index + 1} down`} />
                      <Button size="sm" variant="ghost" icon={Trash2} onClick={() => setForm((c) => ({ ...c, steps: c.steps.filter((_, i) => i !== index) }))} aria-label={`Remove step ${index + 1}`} />
                    </span>
                  </div>
                  <div className="form-grid">
                    <Field label={`Step ${index + 1} id`} value={step.id} onChange={(event) => setStep(index, { id: event.target.value })} autoComplete="off" error={errors[`${base}.id`]} hint="Later steps refer to this step’s result by this id." />
                    <Field label={`Step ${index + 1} name`} value={step.name} onChange={(event) => setStep(index, { name: event.target.value })} autoComplete="off" />
                  </div>
                  <StepBody step={step} set={(patch) => setStep(index, patch)} form={form} tools={tools} functions={toolsCatalog?.functions ?? []} errors={errors} base={base} />
                  {earlier(index).length > 0 && <p className="field-hint">Earlier results you can use: {earlier(index).map((id) => `{{steps.${id}.output…}}`).join(', ')}</p>}
                  {step.action !== 'condition' && (
                    <div className="form-grid">
                      <Field as="select" label={`Step ${index + 1} on failure`} value={step.onFailure} onChange={(event) => setStep(index, { onFailure: event.target.value })}>
                        <option value="">Follow the workflow setting</option>
                        <option value="stop">Stop the workflow</option>
                        <option value="continue">Continue with the next step</option>
                      </Field>
                      <Field as="select" label={`Step ${index + 1} retries`} value={step.retries} onChange={(event) => setStep(index, { retries: event.target.value })} error={errors[`${base}.retries`]} hint="Only steps that are safe to repeat (read-only) can retry, and only after network failures.">
                        {[0, 1, 2].map((n) => (
                          <option key={n} value={n}>
                            {n}
                          </option>
                        ))}
                      </Field>
                    </div>
                  )}
                  {errors[`${base}`] && <p className="field-error">{errors[base]}</p>}
                </li>
              )
            })}
          </ol>
          <div className="agent-meta" role="group" aria-label="Add a step">
            <Field as="select" label="Step type" value="" onChange={(event) => event.target.value && addStep(event.target.value)}>
              <option value="">Add step…</option>
              {catalog.actions.map((a) => (
                <option key={a.name} value={a.name}>
                  {ACTION_LABELS[a.name] ?? a.title}
                </option>
              ))}
            </Field>
          </div>
          <p className="field-hint">{catalog.unsupported[0]}</p>
        </section>

        <Switch label="Enabled (reacts to its trigger)" checked={form.enabled} onChange={(value) => set({ enabled: value })} />
        {Object.keys(errors).length > 0 && <Alert tone="error" title="Fix the highlighted fields and try again." />}
        {failure && <ErrorAlert error={failure} title={editing ? 'We couldn’t save this workflow' : 'We couldn’t create this workflow'} />}
        <div className="dialog-actions">
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={saving}>
            {editing ? 'Save changes' : 'Create workflow'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function nextNumber(steps) {
  const used = new Set(steps.map((s) => s.id))
  let n = steps.length + 1
  while (used.has(`step_${n}`)) n += 1
  return n
}

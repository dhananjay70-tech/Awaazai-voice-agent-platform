// Workflow form <-> API payload, templates, and the checks the browser makes before the server's own (which always has the last word).

import { newParam, PARAM_NAME_RE } from './tools.js'

export const NAME_RE = /^[a-z][a-z0-9_]{1,47}$/
export const STEP_ID_RE = /^[a-z][a-z0-9_]{0,31}$/
export const TRIGGER_LABELS = { manual: 'Manual (test)', call_started: 'Call started', call_ended: 'Call ended', agent_action: 'Agent action' }
export const ACTION_LABELS = { tool: 'Run a tool', function: 'Run an approved function', http_request: 'HTTP request', summarize: 'Summarize the conversation', extract: 'Extract structured data', condition: 'Condition' }
export const STATUS_LABELS = { running: 'Running', success: 'Success', partial: 'Partly failed', failed: 'Failed', timed_out: 'Timed out', cancelled: 'Cancelled', skipped: 'Skipped' }
export const STATUS_TONES = { success: 'badge-success', failed: 'badge-danger', timed_out: 'badge-danger', partial: 'badge-warning', cancelled: 'badge-warning', running: '', skipped: '' }
export const OPERATOR_LABELS = {
  equals: 'equals', not_equals: 'does not equal', contains: 'contains', greater_than: 'is greater than', less_than: 'is less than', exists: 'has a value', not_exists: 'has no value',
}

let rowId = 1
export const newPair = (k = '', v = '') => ({ id: rowId++, k, v })

/** A new step with sensible defaults. `n` makes its id unique (step_1, step_2 ...). */
export function blankStep(action, n) {
  const base = { uid: rowId++, id: `step_${n}`, name: '', action, onFailure: '', retries: '0' }
  if (action === 'tool') return { ...base, tool: '', args: [] }
  if (action === 'function') return { ...base, function: '', args: [] }
  if (action === 'http_request') return { ...base, method: 'GET', url: '', query: [], headers: [], body: '', timeout: '8' }
  if (action === 'summarize') return { ...base, text: '{{trigger.transcript}}', maxWords: '120', focus: '' }
  if (action === 'extract') return { ...base, text: '{{trigger.transcript}}', fields: [newParam()] }
  return { ...base, left: '', operator: 'equals', right: '', ifFalse: 'end', skipCount: '1' }
}

export function blankForm(agentId = '') {
  return { name: '', description: '', agentId, trigger: 'manual', onFailure: 'stop', enabled: false, inputs: [], steps: [blankStep('function', 1)] }
}

const argsToObject = (pairs) => Object.fromEntries(pairs.filter((p) => p.k.trim()).map((p) => [p.k.trim(), parseValue(p.v)]))
/** "5" stays text for a template-friendly UI; the server validates types against the tool's declared inputs. */
const parseValue = (text) => {
  const trimmed = text.trim()
  if (trimmed === 'true') return true
  if (trimmed === 'false') return false
  if (/^-?\d+(\.\d+)?$/.test(trimmed) && !/^0\d/.test(trimmed)) return Number(trimmed)
  return text
}
const toPairs = (object) => Object.entries(object ?? {}).map(([k, v]) => newPair(k, typeof v === 'string' ? v : JSON.stringify(v)))

function stepToPayload(step) {
  const base = { id: step.id.trim(), name: step.name.trim(), action: step.action, on_failure: step.onFailure || null, retries: Number(step.retries) || 0 }
  if (step.action === 'tool') return { ...base, config: { tool: step.tool, arguments: argsToObject(step.args) } }
  if (step.action === 'function') return { ...base, config: { function: step.function, arguments: argsToObject(step.args) } }
  if (step.action === 'http_request') {
    const config = { method: step.method, url: step.url.trim(), query: Object.fromEntries(step.query.filter((p) => p.k.trim()).map((p) => [p.k.trim(), p.v])), headers: Object.fromEntries(step.headers.filter((p) => p.k.trim()).map((p) => [p.k.trim(), p.v])), timeout_seconds: Number(step.timeout) }
    config.body = step.method !== 'GET' && step.body.trim() ? JSON.parse(step.body) : null
    return { ...base, config }
  }
  if (step.action === 'summarize') return { ...base, config: { text: step.text, max_words: Number(step.maxWords), ...(step.focus.trim() ? { focus: step.focus.trim() } : {}) } }
  if (step.action === 'extract') {
    return { ...base, config: { text: step.text, fields: step.fields.filter((f) => f.name.trim()).map((f) => ({ name: f.name.trim(), type: f.type, description: f.description.trim(), required: f.required })) } }
  }
  const config = { left: step.left, operator: step.operator, if_false: step.ifFalse }
  if (!['exists', 'not_exists'].includes(step.operator)) config.right = step.right
  if (step.ifFalse === 'skip') config.skip_count = Number(step.skipCount)
  return { ...base, config }
}

/** The API body. Throws SyntaxError when an HTTP step's body is not JSON (validateForm reports it first). */
export function formToPayload(form) {
  const manual = ['manual', 'agent_action'].includes(form.trigger)
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    agent_id: form.agentId,
    trigger_type: form.trigger,
    on_failure: form.onFailure,
    enabled: form.enabled,
    inputs: manual ? form.inputs.filter((p) => p.name.trim()).map((p) => ({ name: p.name.trim(), type: p.type, description: p.description.trim(), required: p.required })) : [],
    steps: form.steps.map(stepToPayload),
  }
}

export function workflowToForm(workflow) {
  return {
    name: workflow.name,
    description: workflow.description,
    agentId: workflow.agent_id,
    trigger: workflow.trigger_type,
    onFailure: workflow.on_failure,
    enabled: workflow.enabled,
    inputs: workflow.inputs.map((p) => newParam({ ...p, description: p.description ?? '' })),
    steps: workflow.steps.map((s, index) => {
      const c = s.config
      const base = { ...blankStep(s.action, index + 1), id: s.id, name: s.name ?? '', onFailure: s.on_failure ?? '', retries: String(s.retries ?? 0) }
      if (s.action === 'tool') return { ...base, tool: c.tool, args: toPairs(c.arguments) }
      if (s.action === 'function') return { ...base, function: c.function, args: toPairs(c.arguments) }
      if (s.action === 'http_request') return { ...base, method: c.method ?? 'GET', url: c.url ?? '', query: toPairs(c.query), headers: toPairs(c.headers), body: c.body == null ? '' : JSON.stringify(c.body, null, 2), timeout: String(c.timeout_seconds ?? 8) }
      if (s.action === 'summarize') return { ...base, text: c.text ?? '{{trigger.transcript}}', maxWords: String(c.max_words ?? 120), focus: c.focus ?? '' }
      if (s.action === 'extract') return { ...base, text: c.text ?? '{{trigger.transcript}}', fields: (c.fields ?? []).map((f) => newParam({ ...f, description: f.description ?? '' })) }
      return { ...base, left: c.left ?? '', operator: c.operator ?? 'equals', right: c.right == null ? '' : String(c.right), ifFalse: c.if_false ?? 'end', skipCount: String(c.skip_count ?? 1) }
    }),
  }
}

/** Field -> message. Keys match the server's `details[].field`, so browser and server messages show in the same place. */
export function validateForm(form) {
  const errors = {}
  if (!NAME_RE.test(form.name.trim())) errors.name = 'Use lowercase letters, digits and underscores, starting with a letter (2-48 characters), e.g. book_appointment.'
  if (!form.agentId) errors.agent_id = 'Choose the agent this workflow belongs to.'
  if (form.trigger === 'agent_action' && !form.description.trim()) errors.description = 'Describe when the agent should run this workflow: the AI decides from this text.'
  if (form.steps.length === 0) errors.steps = 'Add at least one step.'
  const ids = new Set()
  form.steps.forEach((step, index) => {
    const base = `steps[${index}]`
    if (!STEP_ID_RE.test(step.id.trim())) errors[`${base}.id`] = 'Lowercase letters, digits and underscores, starting with a letter.'
    else if (ids.has(step.id.trim())) errors[`${base}.id`] = `“${step.id.trim()}” is used twice.`
    ids.add(step.id.trim())
    if (step.action === 'tool' && !step.tool) errors[`${base}.config.tool`] = 'Choose a tool.'
    if (step.action === 'function' && !step.function) errors[`${base}.config.function`] = 'Choose a function.'
    if (step.action === 'http_request') {
      if (!/^https?:\/\/\S+$/i.test(step.url.trim())) errors[`${base}.config.url`] = 'Enter the full API address, starting with https://'
      if (step.method !== 'GET' && step.body.trim()) {
        try {
          const parsed = JSON.parse(step.body)
          if (parsed === null || typeof parsed !== 'object') errors[`${base}.config.body`] = 'The body must be a JSON object or array.'
        } catch {
          errors[`${base}.config.body`] = 'The body is not valid JSON.'
        }
      }
    }
    if (step.action === 'condition') {
      if (!step.left.trim()) errors[`${base}.config.left`] = 'Enter the value to check, e.g. {{steps.step_1.output.data.available}}.'
      if (!['exists', 'not_exists'].includes(step.operator) && !step.right.trim()) errors[`${base}.config.right`] = 'Enter the value to compare with.'
    }
    if (step.action === 'extract' && !step.fields.some((f) => f.name.trim())) errors[`${base}.config.fields`] = 'Define at least one field to extract.'
    if (step.action === 'extract') for (const f of step.fields) if (f.name.trim() && !PARAM_NAME_RE.test(f.name.trim())) errors[`${base}.config.fields`] = 'Field names: letters, digits and underscores, starting with a letter.'
  })
  return errors
}

/** One line for the list: what starts it and what it does. */
export function describeTrigger(workflow) {
  return TRIGGER_LABELS[workflow.trigger_type] ?? workflow.trigger_type
}

/**
 * The appointment template. It builds the SAME kind of workflow a user could build by hand: check availability with the
 * scheduling tool, continue only if the service says the slot is free, then book. It invents nothing: the inputs are exactly
 * the inputs the two chosen tools declare, so the agent collects what the real service needs.
 */
export function appointmentTemplate({ agentId, availabilityTool, bookingTool, availableField = 'available' }) {
  const inputs = []
  const seen = new Set()
  for (const tool of [availabilityTool, bookingTool]) {
    for (const param of tool.input_schema) {
      if (seen.has(param.name)) continue
      seen.add(param.name)
      inputs.push(newParam({ ...param, description: param.description ?? '' }))
    }
  }
  const argsFor = (tool) => tool.input_schema.map((p) => newPair(p.name, `{{input.${p.name}}}`))
  const check = { ...blankStep('tool', 1), id: 'check_availability', name: 'Check availability', tool: availabilityTool.name, args: argsFor(availabilityTool) }
  const gate = { ...blankStep('condition', 2), id: 'slot_is_free', name: 'Only continue if the slot is free', left: `{{steps.check_availability.output.data.${availableField}}}`, operator: 'equals', right: 'true', ifFalse: 'end' }
  const book = { ...blankStep('tool', 3), id: 'book_appointment', name: 'Create the appointment', tool: bookingTool.name, args: argsFor(bookingTool) }
  return {
    ...blankForm(agentId),
    name: 'book_appointment',
    description: 'Book an appointment when the caller asks for one. Needs the details the scheduling service asks for.',
    trigger: 'agent_action',
    inputs,
    steps: [check, gate, book],
  }
}

export function formatDuration(ms) {
  if (ms == null) return '—'
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

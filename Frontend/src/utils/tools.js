// Tool form <-> API payload, and the checks the browser makes before the server's own (which always has the last word).

export const NAME_RE = /^[a-z][a-z0-9_]{1,47}$/
export const PARAM_NAME_RE = /^[A-Za-z][A-Za-z0-9_]{0,39}$/
export const REPO_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/
export const PARAM_TYPES = ['string', 'number', 'integer', 'boolean']
export const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
export const TYPE_LABELS = { http: 'HTTP API request', function: 'Custom function', integration: 'Application integration' }
export const DEFAULT_TIMEOUT = 8
export const DEFAULT_MAX_BYTES = 32768

let rowId = 1
export const newRow = (extra = {}) => ({ id: rowId++, k: '', v: '', ...extra })
export const newParam = (extra = {}) => ({ id: rowId++, name: '', type: 'string', description: '', required: false, ...extra })

export function blankForm(type = 'http') {
  return {
    type,
    name: '',
    description: '',
    enabled: true,
    requiresConfirmation: false,
    confirmTouched: false,
    http: { method: 'GET', url: '', query: [], headers: [], secrets: [], body: '', timeout: String(DEFAULT_TIMEOUT), maxBytes: String(DEFAULT_MAX_BYTES), params: [] },
    fn: { function: '' },
    integ: { provider: '', action: '', repo: '' },
    existingSecrets: [], // names of secret headers already stored (values never come back)
    replaceSecrets: false,
  }
}

const pairs = (object) => Object.entries(object ?? {}).map(([k, v]) => newRow({ k, v }))

export function toolToForm(tool) {
  const form = { ...blankForm(tool.type), name: tool.name, description: tool.description, enabled: tool.enabled, requiresConfirmation: tool.requires_confirmation, confirmTouched: true }
  if (tool.type === 'http') {
    const c = tool.config
    form.http = {
      method: c.method,
      url: c.url,
      query: pairs(c.query),
      headers: pairs(c.headers),
      secrets: [],
      body: c.body == null ? '' : JSON.stringify(c.body, null, 2),
      timeout: String(c.timeout_seconds ?? DEFAULT_TIMEOUT),
      maxBytes: String(c.max_response_bytes ?? DEFAULT_MAX_BYTES),
      params: tool.input_schema.map((p) => newParam({ ...p, description: p.description ?? '' })),
    }
    form.existingSecrets = tool.secret_header_names ?? []
  } else if (tool.type === 'function') {
    form.fn = { function: tool.config.function }
  } else {
    form.integ = { provider: tool.config.provider, action: tool.config.action, repo: tool.config.repo ?? '' }
  }
  return form
}

const toObject = (rows) => Object.fromEntries(rows.filter((row) => row.k.trim()).map((row) => [row.k.trim(), row.v]))

/** The API body for create (editing=false) or update (editing=true). Throws SyntaxError if the body is not JSON. */
export function formToPayload(form, { editing = false } = {}) {
  const base = { name: form.name.trim(), description: form.description.trim(), enabled: form.enabled, requires_confirmation: form.requiresConfirmation }
  if (!editing) base.type = form.type
  if (form.type === 'http') {
    const h = form.http
    const body = h.method !== 'GET' && h.body.trim() ? JSON.parse(h.body) : null
    const payload = {
      ...base,
      config: { method: h.method, url: h.url.trim(), query: toObject(h.query), headers: toObject(h.headers), body, timeout_seconds: Number(h.timeout), max_response_bytes: Number(h.maxBytes) },
      input_schema: h.params
        .filter((p) => p.name.trim())
        .map((p) => ({ name: p.name.trim(), type: p.type, description: p.description.trim(), required: p.required })),
    }
    const secrets = toObject(h.secrets)
    if (Object.keys(secrets).length > 0 || (editing && form.replaceSecrets)) payload.secret_headers = secrets
    return payload
  }
  if (form.type === 'function') return { ...base, config: { function: form.fn.function } }
  const config = { provider: form.integ.provider, action: form.integ.action }
  if (form.integ.repo.trim()) config.repo = form.integ.repo.trim()
  return { ...base, config }
}

/** Field -> message for what is wrong in the browser. Keys match the server's `details[].field` so both show in place. */
export function validateForm(form, catalog) {
  const errors = {}
  if (!NAME_RE.test(form.name.trim())) errors.name = 'Use lowercase letters, digits and underscores, starting with a letter (2-48 characters), e.g. get_order_status.'
  if (!form.description.trim()) errors.description = 'Describe when the agent should use this tool: the AI decides from this text.'
  if (form.type === 'http') {
    const h = form.http
    if (!/^https?:\/\/\S+$/i.test(h.url.trim())) errors['config.url'] = 'Enter the full API address, starting with https://'
    const timeout = Number(h.timeout)
    if (!(timeout >= 1 && timeout <= 15)) errors['config.timeout_seconds'] = 'Timeout must be between 1 and 15 seconds.'
    const bytes = Number(h.maxBytes)
    if (!(Number.isInteger(bytes) && bytes >= 1024 && bytes <= 204800)) errors['config.max_response_bytes'] = 'Response limit must be between 1024 and 204800 bytes.'
    if (h.method !== 'GET' && h.body.trim()) {
      try {
        const parsed = JSON.parse(h.body)
        if (parsed === null || typeof parsed !== 'object') errors['config.body'] = 'The body must be a JSON object or array.'
      } catch {
        errors['config.body'] = 'The body is not valid JSON.'
      }
    }
    const names = new Set()
    h.params.forEach((p, index) => {
      const name = p.name.trim()
      if (!name) return
      if (!PARAM_NAME_RE.test(name)) errors[`input_schema[${index}].name`] = 'Letters, digits and underscores, starting with a letter.'
      else if (names.has(name)) errors[`input_schema[${index}].name`] = `“${name}” is listed twice.`
      names.add(name)
    })
    const used = new Set([...`${h.url}${JSON.stringify(h.query)}${JSON.stringify(h.headers)}${h.body}`.matchAll(/\{\{\s*([A-Za-z][A-Za-z0-9_]*)\s*\}\}/g)].map((m) => m[1]))
    for (const name of used) if (!names.has(name)) errors.input_schema = `{{${name}}} is used but no input parameter called “${name}” is defined.`
  }
  if (form.type === 'function' && !catalog?.functions?.some((f) => f.name === form.fn.function)) errors['config.function'] = 'Choose a function.'
  if (form.type === 'integration') {
    const provider = catalog?.integrations?.find((p) => p.provider === form.integ.provider)
    if (!provider) errors['config.provider'] = 'Choose an integration.'
    else {
      if (!provider.actions.some((a) => a.name === form.integ.action)) errors['config.action'] = 'Choose what the tool should do.'
      if (provider.needs_repo && !REPO_RE.test(form.integ.repo.trim())) errors['config.repo'] = 'Enter the repository as owner/name.'
    }
  }
  return errors
}

export function typeLabel(type) {
  return TYPE_LABELS[type] ?? type
}

/** One line describing what a tool does, for lists. */
export function summary(tool) {
  if (tool.type === 'http') {
    try {
      const url = new URL(tool.config.url.replace(/\{\{[^}]*\}\}/g, 'x'))
      return `${tool.config.method} ${url.host}${url.pathname === '/' ? '' : url.pathname.replace(/x/g, '…')}`
    } catch {
      return `${tool.config.method} ${tool.config.url}`
    }
  }
  if (tool.type === 'function') return `Function: ${tool.config.function}`
  return `${tool.config.provider}: ${tool.config.action}${tool.config.repo ? ` (${tool.config.repo})` : ''}`
}

/** Argument values typed in the test form -> typed JSON values, per the tool's declared parameters. */
export function parseTestArguments(params, text) {
  const args = {}
  const problems = []
  for (const param of params) {
    const raw = (text[param.name] ?? '').trim()
    if (raw === '') {
      if (param.required) problems.push(`“${param.name}” is required.`)
      continue
    }
    if (param.type === 'number' || param.type === 'integer') {
      const value = Number(raw)
      if (!Number.isFinite(value) || (param.type === 'integer' && !Number.isInteger(value))) problems.push(`“${param.name}” must be a ${param.type}.`)
      else args[param.name] = value
    } else if (param.type === 'boolean') {
      if (!['true', 'false'].includes(raw.toLowerCase())) problems.push(`“${param.name}” must be true or false.`)
      else args[param.name] = raw.toLowerCase() === 'true'
    } else args[param.name] = raw
  }
  return { args, problems }
}

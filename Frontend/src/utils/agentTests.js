// Agent-test helpers: labels, the form <-> API conversion and client-side validation that mirrors the Backend's rules.
// The Backend validates everything again; this only gives faster feedback.

export const STATUS_LABELS = { draft: 'Draft', passed: 'Passed', failed: 'Failed', error: 'Error', running: 'Running' }
export const STATUS_TONES = { draft: '', passed: 'badge-success', failed: 'badge-error', error: 'badge-warning', running: 'badge-accent' }
export const STATUS_HELP = {
  draft: 'Never run, or changed since it last ran',
  passed: 'Every evaluated check passed',
  failed: 'At least one check failed',
  error: 'The test could not be run or evaluated',
}

export const MAX_TURNS = 10
export const MAX_RUN_ALL = 25

/** 0.75 -> "75%", null -> "—". A score only exists for a run that evaluated checks. */
export function formatScore(score) {
  return score == null ? '—' : `${Math.round(score * 100)}%`
}

export function formatMs(ms) {
  if (ms == null) return '—'
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

/** One entry per non-empty line. */
export function linesToList(text) {
  return String(text ?? '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

export const listToLines = (list) => (list ?? []).join('\n')

export function emptyTestForm(agentId = '') {
  return {
    name: '', description: '', agentId, turns: [''], expectedBehavior: '', requiredPhrases: '', forbiddenPhrases: '', expectedSources: '',
    mustUseTools: '', mustNotUseTools: '', caseSensitive: false, scope: 'final', useJudge: false, enabled: true,
  }
}

export function testToForm(test, { copy = false } = {}) {
  return {
    name: copy ? `${test.name} (copy)`.slice(0, 100) : test.name,
    description: test.description ?? '',
    agentId: test.agent_id,
    turns: test.turns.length ? [...test.turns] : [''],
    expectedBehavior: test.expected_behavior ?? '',
    requiredPhrases: listToLines(test.required_phrases),
    forbiddenPhrases: listToLines(test.forbidden_phrases),
    expectedSources: listToLines(test.expected_sources),
    mustUseTools: listToLines(test.expected_tools?.must_use),
    mustNotUseTools: listToLines(test.expected_tools?.must_not_use),
    caseSensitive: Boolean(test.criteria?.case_sensitive),
    scope: test.criteria?.scope ?? 'final',
    useJudge: Boolean(test.criteria?.use_judge),
    enabled: test.enabled,
  }
}

export function formToPayload(form) {
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    agent_id: form.agentId,
    turns: form.turns.map((turn) => turn.trim()).filter(Boolean),
    expected_behavior: form.expectedBehavior.trim(),
    required_phrases: linesToList(form.requiredPhrases),
    forbidden_phrases: linesToList(form.forbiddenPhrases),
    expected_sources: linesToList(form.expectedSources),
    expected_tools: { must_use: linesToList(form.mustUseTools), must_not_use: linesToList(form.mustNotUseTools) },
    criteria: { case_sensitive: form.caseSensitive, scope: form.scope, use_judge: form.useJudge },
    enabled: form.enabled,
  }
}

/** Field -> message, empty when valid. Mirrors the Backend schema. */
export function validateTestForm(form) {
  const errors = {}
  const payload = formToPayload(form)
  if (!payload.name) errors.name = 'Give the test a name.'
  else if (payload.name.length > 100) errors.name = 'Use at most 100 characters.'
  if (payload.description.length > 500) errors.description = 'Use at most 500 characters.'
  if (!form.agentId) errors.agentId = 'Choose the agent to test.'
  if (payload.turns.length === 0) errors.turns = 'Write at least one user message.'
  else if (payload.turns.length > MAX_TURNS) errors.turns = `Use at most ${MAX_TURNS} messages.`
  else if (payload.turns.some((turn) => turn.length > 2000)) errors.turns = 'Each message can be at most 2000 characters.'
  if (payload.expected_behavior.length > 2000) errors.expectedBehavior = 'Use at most 2000 characters.'
  for (const [key, list] of [['requiredPhrases', payload.required_phrases], ['forbiddenPhrases', payload.forbidden_phrases]]) {
    if (list.length > 20) errors[key] = 'Use at most 20 phrases.'
    else if (list.some((p) => p.length > 200)) errors[key] = 'Each phrase can be at most 200 characters.'
  }
  if (payload.expected_sources.length > 10) errors.expectedSources = 'Use at most 10 sources.'
  for (const [key, list] of [['mustUseTools', payload.expected_tools.must_use], ['mustNotUseTools', payload.expected_tools.must_not_use]]) {
    if (list.some((name) => !/^[A-Za-z0-9_.-]{1,64}$/.test(name))) errors[key] = 'Tool names may use letters, digits, _ - and . only.'
  }
  const tools = payload.expected_tools
  const decidable = payload.required_phrases.length || payload.forbidden_phrases.length || payload.expected_sources.length || tools.must_use.length || tools.must_not_use.length
  if (!decidable && !errors.expectedChecks) errors.expectedChecks = 'Add at least one required phrase, forbidden phrase, knowledge source or tool expectation. The AI judge can add an opinion but cannot be the only check.'
  if (form.useJudge && !payload.expected_behavior) errors.expectedBehavior = 'The AI judge needs the expected behaviour written out.'
  return errors
}

/** Counts for the summary line after "Run all". */
export function summarizeRuns(results) {
  const count = (status) => results.filter((r) => r.status === status).length
  return { total: results.length, passed: count('passed'), failed: count('failed'), error: count('error'), skipped: count('skipped') }
}

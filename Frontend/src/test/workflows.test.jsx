import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { makeTool, makeWorkflow, renderApp, resetApi, tools, workflows } from './helpers.jsx'
import { appointmentTemplate, blankForm, formToPayload, validateForm, workflowToForm } from '../utils/workflows.js'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)
afterEach(() => vi.restoreAllMocks())

const seed = (...items) => items.forEach((workflow) => workflows.items.set(workflow.id, workflow))
const seedTools = (...items) => items.forEach((tool) => tools.items.set(tool.id, tool))
const rowOf = async (name) => (await screen.findByText(name, { selector: 'strong' })).closest('li')
const dialog = () => screen.findByRole('dialog')
const stepCard = (form, number) => within(form).getByRole('listitem', { name: `Step ${number}` })

async function openEditor(user) {
  await user.click(await screen.findByRole('button', { name: /Create workflow/ }))
  const form = await dialog()
  await within(form).findByLabelText('Name')
  return form
}

describe('workflows page', () => {
  it('has a working Create workflow button, no Soon badge, no "not available" banner and no fake demonstration', async () => {
    renderApp('/workflows')
    const create = await screen.findByRole('button', { name: /Create workflow/ })
    await waitFor(() => expect(create.hasAttribute('disabled')).toBe(false))
    expect(screen.queryByText('Workflows are not available yet')).toBeNull()
    expect(screen.queryByText(/Demonstration/)).toBeNull()
    expect(screen.queryAllByRole('button').filter((button) => /Soon/.test(button.textContent))).toHaveLength(0)
    expect(await screen.findByText('No workflows yet')).toBeTruthy()
  })

  it('states what is NOT supported instead of pretending', async () => {
    renderApp('/workflows')
    expect(await screen.findByText(/Email, SMS, calendar and CRM actions are not built in/)).toBeTruthy()
    expect(screen.getByText(/A workflow cannot start another workflow/)).toBeTruthy()
  })

  it('lists saved workflows with agent, trigger, status and last execution, and filters nothing out', async () => {
    seed(makeWorkflow({ enabled: true }), makeWorkflow({ id: 'w2', name: 'book_flow', trigger_type: 'agent_action', agent_id: 'a3' }))
    workflows.executions.set('ex-9', { id: 'ex-9', workflow_id: 'w1', trigger: 'call_ended', status: 'failed', started_at: '2026-02-01T10:00:00Z', duration_ms: 2500, steps: [] })
    renderApp('/workflows')
    const row = await rowOf('summarize_call')
    await waitFor(async () => expect((await rowOf('summarize_call')).textContent).toContain('Alpha'))
    expect(row.textContent).toContain('Trigger: Call ended')
    expect(row.textContent).toContain('1 step')
    expect(row.textContent).toContain('Failed')
    expect(row.textContent).toContain('2.5 s')
    expect(within(row).getByLabelText('Status: Enabled')).toBeTruthy()
    const other = await rowOf('book_flow')
    expect(other.textContent).toContain('Gamma')
    expect(other.textContent).toContain('Never run')
    expect(within(other).getByLabelText('Status: Disabled')).toBeTruthy()
  })

  it('shows the error and a working retry when workflows cannot be loaded', async () => {
    vi.mocked(api.workflows.list).mockRejectedValueOnce(new ApiError({ status: 500, code: 'internal_error', message: 'Internal server error', requestId: 'r1' }))
    const user = userEvent.setup()
    renderApp('/workflows')
    expect(await screen.findByText('We couldn’t load your workflows')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No workflows yet')).toBeTruthy()
  })
})

describe('creating workflows', () => {
  it('builds a workflow with steps, saves it through the API, and shows it (disabled until enabled)', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.type(within(form).getByLabelText('Name'), 'call_summary')
    await user.type(within(form).getByLabelText('Description'), 'Summarize every call.')
    await user.selectOptions(within(form).getByLabelText('Agent'), 'a1')
    await user.selectOptions(within(form).getByLabelText('Trigger'), 'call_ended')
    await user.selectOptions(within(form).getByLabelText('Step type'), 'summarize') // Add step
    const second = stepCard(form, 2)
    await user.clear(within(second).getByLabelText('Maximum words'))
    await user.type(within(second).getByLabelText('Maximum words'), '60')
    await user.click(within(stepCard(form, 1)).getByRole('button', { name: 'Remove step 1' }))
    await user.click(within(form).getByRole('button', { name: 'Create workflow' }))

    await waitFor(() => expect(api.workflows.create).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.workflows.create).mock.calls[0][0]).toMatchObject({
      name: 'call_summary', agent_id: 'a1', trigger_type: 'call_ended', on_failure: 'stop', enabled: false, inputs: [],
      steps: [{ id: 'step_2', action: 'summarize', config: { text: '{{trigger.transcript}}', max_words: 60 }, on_failure: null, retries: 0 }],
    })
    const row = await rowOf('call_summary')
    expect(within(row).getByLabelText('Status: Disabled')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByText(/disabled until you enable it/)).toBeTruthy()
  })

  it('validates in the browser, in place, before calling the server', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.type(within(form).getByLabelText('Name'), 'Bad Name')
    await user.click(within(form).getByRole('button', { name: 'Create workflow' }))
    expect(await within(form).findByText(/Use lowercase letters, digits and underscores/)).toBeTruthy()
    expect(within(form).getByLabelText('Agent').value).toBe('a1') // the first agent is preselected
    expect(within(form).getByText('Choose a function.')).toBeTruthy()
    expect(api.workflows.create).not.toHaveBeenCalled()
  })

  it('shows the server’s field errors in place and keeps what was typed (an internal address is refused)', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.type(within(form).getByLabelText('Name'), 'sneaky')
    await user.selectOptions(within(form).getByLabelText('Agent'), 'a1')
    await user.click(within(form).getByRole('button', { name: 'Remove step 1' }))
    await user.selectOptions(within(form).getByLabelText('Step type'), 'http_request')
    await user.type(within(form).getByLabelText('URL'), 'http://localhost/admin')
    await user.click(within(form).getByRole('button', { name: 'Create workflow' }))
    expect(await within(form).findByText('Internal or local addresses are not allowed.')).toBeTruthy()
    expect(workflows.items.size).toBe(0)
    expect(within(form).getByLabelText('Name').value).toBe('sneaky')
  })

  it('reports a name conflict without closing the editor', async () => {
    seed(makeWorkflow({ name: 'taken' }))
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.type(within(form).getByLabelText('Name'), 'taken')
    await user.selectOptions(within(form).getByLabelText('Function'), 'calculator')
    await user.click(within(form).getByRole('button', { name: 'Create workflow' }))
    expect(await within(form).findByText('You already have a workflow with this name.')).toBeTruthy()
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('offers every supported step type with its own fields, and nothing unsupported', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    const options = within(within(form).getByLabelText('Step type')).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['Add step…', 'Run a tool', 'Run an approved function', 'HTTP request', 'Summarize the conversation', 'Extract structured data', 'Condition'])
    for (const [type, label] of [['tool', 'Tool'], ['http_request', 'URL'], ['extract', 'Text to read'], ['condition', 'Value to check']]) {
      await user.selectOptions(within(form).getByLabelText('Step type'), type)
      expect(within(form).getAllByLabelText(label).length).toBeGreaterThan(0)
    }
    expect(within(form).queryByText(/email|calendar|crm/i, { selector: 'option' })).toBeNull()
  })

  it('steps can be reordered and removed', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.selectOptions(within(form).getByLabelText('Step type'), 'summarize')
    expect(within(stepCard(form, 1)).getByLabelText('Step 1 id').value).toBe('step_1')
    await user.click(within(form).getByRole('button', { name: 'Move step 2 up' }))
    expect(within(stepCard(form, 1)).getByLabelText('Step 1 id').value).toBe('step_2')
    await user.click(within(form).getByRole('button', { name: 'Remove step 1' }))
    expect(within(form).getAllByRole('listitem', { name: /Step \d/ })).toHaveLength(1)
    expect(within(form).getByRole('button', { name: 'Move step 1 up' }).hasAttribute('disabled')).toBe(true)
  })

  it('inputs exist only for manual and agent-action triggers, and automatic triggers explain their limits', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    expect(within(form).getByRole('button', { name: 'Add input' })).toBeTruthy()
    await user.selectOptions(within(form).getByLabelText('Trigger'), 'call_started')
    expect(within(form).queryByRole('button', { name: 'Add input' })).toBeNull()
    expect(within(form).getByText(/nobody to ask/)).toBeTruthy()
  })

  it('warns when a tool step uses a tool that is not attached to the chosen agent', async () => {
    seedTools(makeTool({ agent_ids: [] }))
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.selectOptions(within(form).getByLabelText('Agent'), 'a1')
    await user.selectOptions(within(form).getByLabelText('Step type'), 'tool')
    await user.selectOptions(within(stepCard(form, 2)).getByLabelText('Tool'), 'get_weather')
    expect(within(form).getByText(/not attached to the chosen agent/)).toBeTruthy()
  })

  it('a condition with an existence operator hides the comparison value', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    const form = await openEditor(user)
    await user.selectOptions(within(form).getByLabelText('Step type'), 'condition')
    const card = stepCard(form, 2)
    expect(within(card).getByLabelText('Compare with')).toBeTruthy()
    await user.selectOptions(within(card).getByLabelText('Operator'), 'exists')
    expect(within(card).queryByLabelText('Compare with')).toBeNull()
  })
})

describe('editing, duplicating, enabling and deleting', () => {
  it('edits a workflow: values are loaded and the update is sent', async () => {
    seed(makeWorkflow())
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Edit summarize_call' }))
    const form = await dialog()
    expect(within(form).getByLabelText('Name').value).toBe('summarize_call')
    expect(within(form).getByLabelText('Trigger').value).toBe('call_ended')
    expect(within(form).getByLabelText('Maximum words').value).toBe('120')
    await user.clear(within(form).getByLabelText('Description'))
    await user.type(within(form).getByLabelText('Description'), 'New text.')
    await user.click(within(form).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.workflows.update).toHaveBeenCalled())
    expect(vi.mocked(api.workflows.update).mock.calls[0][0]).toBe('w1')
    expect(vi.mocked(api.workflows.update).mock.calls[0][1]).toMatchObject({ description: 'New text.', trigger_type: 'call_ended' })
    expect((await rowOf('summarize_call')).textContent).toContain('New text.')
  })

  it('duplicates a workflow as a disabled copy', async () => {
    seed(makeWorkflow({ enabled: true }))
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Duplicate summarize_call' }))
    const copy = await rowOf('summarize_call_copy')
    expect(within(copy).getByLabelText('Status: Disabled')).toBeTruthy()
    expect(api.workflows.duplicate).toHaveBeenCalledWith('w1')
  })

  it('enables and disables, and a failed change leaves the status as it was', async () => {
    seed(makeWorkflow())
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Enable summarize_call' }))
    await waitFor(async () => expect(within(await rowOf('summarize_call')).getByLabelText('Status: Enabled')).toBeTruthy())
    workflows.failNext = new ApiError({ status: 422, code: 'workflow_invalid', message: 'The tool “x” is disabled.' })
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Disable summarize_call' }))
    expect(await screen.findByText('The tool “x” is disabled.')).toBeTruthy()
    expect(within(await rowOf('summarize_call')).getByLabelText('Status: Enabled')).toBeTruthy()
  })

  it('deletes only after confirmation and says the history is kept', async () => {
    seed(makeWorkflow(), makeWorkflow({ id: 'w2', name: 'keep_me' }))
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Delete summarize_call' }))
    expect(within(await dialog()).getByText(/run history is kept/)).toBeTruthy()
    await user.click(within(await dialog()).getByRole('button', { name: 'Cancel' }))
    expect(api.workflows.remove).not.toHaveBeenCalled()
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Delete summarize_call' }))
    await user.click(within(await dialog()).getByRole('button', { name: 'Delete workflow' }))
    await waitFor(() => expect(api.workflows.remove).toHaveBeenCalledWith('w1'))
    await waitFor(() => expect(screen.queryByText('summarize_call', { selector: 'strong' })).toBeNull())
    expect(screen.getByText('keep_me', { selector: 'strong' })).toBeTruthy()
  })

  it('shows a workflow read-only with its steps', async () => {
    seed(makeWorkflow())
    workflows.needsConfirmation = true
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'View summarize_call' }))
    const view = await dialog()
    expect(within(view).getByText('Yes: it changes data')).toBeTruthy()
    expect(within(view).getByText(/Summarize the conversation/)).toBeTruthy()
    expect(within(view).getByText(/max_words/)).toBeTruthy()
  })
})

describe('testing a workflow and its history', () => {
  it('runs a test with inputs and shows every step’s real result', async () => {
    seed(makeWorkflow({ trigger_type: 'manual', inputs: [{ name: 'city', type: 'string', required: true, description: 'City' }] }))
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Test summarize_call' }))
    const run = await dialog()
    await user.click(within(run).getByRole('button', { name: 'Run test' }))
    expect(within(run).getByText('“city” is required.')).toBeTruthy()
    expect(api.workflows.run).not.toHaveBeenCalled()
    await user.type(within(run).getByLabelText('city *'), 'Pune')
    await user.click(within(run).getByRole('button', { name: 'Run test' }))
    const details = await within(run).findByLabelText('Execution details')
    expect(within(details).getAllByText('Success').length).toBeGreaterThan(0)
    expect(within(details).getByText(/A short summary/)).toBeTruthy()
    expect(api.workflows.run).toHaveBeenCalledWith('w1', expect.objectContaining({ input: { city: 'Pune' }, confirmed: false, idempotencyKey: expect.any(String) }))
  })

  it('shows a failed run honestly: failed status, the failing step, the skipped rest and no success', async () => {
    seed(makeWorkflow({ steps: [makeWorkflow().steps[0], { id: 'second', name: 'Second', action: 'function', config: {}, on_failure: null, retries: 0 }] }))
    workflows.runStatus = 'failed'
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Test summarize_call' }))
    const run = await dialog()
    await user.type(within(run).getByLabelText('Test conversation'), 'user: hi')
    await user.click(within(run).getByRole('button', { name: 'Run test' }))
    const details = await within(run).findByLabelText('Execution details')
    expect(within(details).getAllByText('Failed').length).toBeGreaterThan(0)
    expect(within(details).getAllByText(/The API answered HTTP 500/).length).toBeGreaterThan(0)
    expect(within(details).getByText('Skipped')).toBeTruthy()
    expect(within(details).queryByText('Success')).toBeNull()
  })

  it('a workflow that changes data is not run until the person confirms', async () => {
    seed(makeWorkflow({ trigger_type: 'manual' }))
    workflows.needsConfirmation = true
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Test summarize_call' }))
    const run = await dialog()
    await user.click(within(run).getByRole('button', { name: 'Run test' }))
    expect(await within(run).findByText('This workflow changes something outside AwaazAI')).toBeTruthy()
    expect(workflows.executions.size).toBe(0)
    await user.click(within(run).getByRole('button', { name: 'Confirm and run' }))
    await within(run).findByLabelText('Execution details')
    expect(vi.mocked(api.workflows.run).mock.calls.map((call) => call[1].confirmed)).toEqual([false, true])
    expect(workflows.executions.size).toBe(1)
  })

  it('a repeated start with the same key does not create a second run', async () => {
    seed(makeWorkflow({ trigger_type: 'manual' }))
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'Test summarize_call' }))
    const run = await dialog()
    await user.click(within(run).getByRole('button', { name: 'Run test' }))
    await within(run).findByLabelText('Execution details')
    const key = vi.mocked(api.workflows.run).mock.calls[0][1].idempotencyKey
    const again = await api.workflows.run('w1', { idempotencyKey: key })
    expect(again.duplicate).toBe(true)
    expect(workflows.executions.size).toBe(1)
  })

  it('lists the runs of a workflow and shows the steps of one', async () => {
    seed(makeWorkflow())
    workflows.executions.set('ex-1', { id: 'ex-1', workflow_id: 'w1', workflow_name: 'summarize_call', trigger: 'call_ended', status: 'success', started_at: '2026-02-01T10:00:00Z', duration_ms: 800, error_message: null, cancel_requested: false,
      steps: [{ position: 0, step_id: 'sum', name: 'Summarize', action: 'summarize', status: 'success', attempts: 1, input: {}, output: { summary: 'The caller booked.' }, error_message: null, duration_ms: 700 }] })
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'History of summarize_call' }))
    const history = await dialog()
    const runs = await within(history).findByRole('list', { name: 'Runs' })
    expect(within(runs).getByText(/Call ended/)).toBeTruthy()
    await user.click(within(runs).getByRole('button', { name: /Show run from/ }))
    expect(await within(history).findByText(/The caller booked/)).toBeTruthy()
    expect(within(history).getByText(/secrets and the conversation text are never stored/i)).toBeTruthy()
  })

  it('says so when a workflow has never run', async () => {
    seed(makeWorkflow())
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(within(await rowOf('summarize_call')).getByRole('button', { name: 'History of summarize_call' }))
    expect(await within(await dialog()).findByText('This workflow has not run yet.')).toBeTruthy()
  })
})

describe('appointment template', () => {
  it('explains the configuration it needs when there is no scheduling tool, and creates nothing', async () => {
    const user = userEvent.setup()
    renderApp('/workflows')
    expect(await screen.findByText('Needs a scheduling tool')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Create from template' }))
    const dlg = await dialog()
    expect(within(dlg).getByText('A scheduling service is required')).toBeTruthy()
    expect(within(dlg).getByText(/Create at least one HTTP API tool for your scheduling service/)).toBeTruthy()
    expect(within(dlg).getByRole('button', { name: /Continue/ }).hasAttribute('disabled')).toBe(true)
    expect(api.workflows.create).not.toHaveBeenCalled()
  })

  it('builds the real workflow from the user’s own tools, lets them review it, and saves it', async () => {
    const dateTime = [{ name: 'date', type: 'string', required: true, description: 'Date' }, { name: 'time', type: 'string', required: true, description: 'Time' }]
    seedTools(
      makeTool({ id: 't1', name: 'check_slots', input_schema: dateTime, agent_ids: ['a1'] }),
      makeTool({ id: 't2', name: 'book_slot', input_schema: [...dateTime, { name: 'customer_name', type: 'string', required: true, description: 'Name' }], requires_confirmation: true, agent_ids: ['a1'] }),
    )
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(await screen.findByRole('button', { name: 'Create from template' }))
    const dlg = await dialog()
    await user.selectOptions(within(dlg).getByLabelText('Agent'), 'a1')
    await user.selectOptions(within(dlg).getByLabelText('Tool that checks availability (read-only)'), 'check_slots')
    await user.selectOptions(within(dlg).getByLabelText('Tool that creates the booking'), 'book_slot')
    await user.click(within(dlg).getByRole('button', { name: /Continue/ }))

    const form = await screen.findByRole('dialog', { name: 'New workflow' })
    expect(within(form).getByLabelText('Trigger').value).toBe('agent_action')
    expect(within(stepCard(form, 1)).getByLabelText('Tool').value).toBe('check_slots')
    expect(within(stepCard(form, 2)).getByLabelText('Value to check').value).toBe('{{steps.check_availability.output.data.available}}')
    expect(within(stepCard(form, 3)).getByLabelText('Tool').value).toBe('book_slot')
    await user.click(within(form).getByRole('switch', { name: 'Enabled (reacts to its trigger)' }))
    await user.click(within(form).getByRole('button', { name: 'Create workflow' }))
    await waitFor(() => expect(api.workflows.create).toHaveBeenCalled())
    const payload = vi.mocked(api.workflows.create).mock.calls[0][0]
    expect(payload).toMatchObject({ name: 'book_appointment', agent_id: 'a1', trigger_type: 'agent_action', enabled: true })
    expect(payload.inputs.map((p) => p.name)).toEqual(['date', 'time', 'customer_name']) // exactly what the two tools declare, de-duplicated
    expect(payload.steps.map((s) => [s.id, s.action])).toEqual([['check_availability', 'tool'], ['slot_is_free', 'condition'], ['book_appointment', 'tool']])
    expect(payload.steps[0].config.arguments).toEqual({ date: '{{input.date}}', time: '{{input.time}}' })
    expect(payload.steps[1].config).toEqual({ left: '{{steps.check_availability.output.data.available}}', operator: 'equals', if_false: 'end', right: 'true' })
    expect(payload.steps[2].config.arguments).toEqual({ date: '{{input.date}}', time: '{{input.time}}', customer_name: '{{input.customer_name}}' })
    expect(await rowOf('book_appointment')).toBeTruthy()
  })

  it('refuses the same tool for both roles', async () => {
    seedTools(makeTool({ id: 't1', name: 'only_tool' }))
    const user = userEvent.setup()
    renderApp('/workflows')
    await user.click(await screen.findByRole('button', { name: 'Create from template' }))
    const dlg = await dialog()
    await user.selectOptions(within(dlg).getByLabelText('Tool that checks availability (read-only)'), 'only_tool')
    await user.selectOptions(within(dlg).getByLabelText('Tool that creates the booking'), 'only_tool')
    await user.click(within(dlg).getByRole('button', { name: /Continue/ }))
    expect(await within(dlg).findByText(/two different tools/)).toBeTruthy()
  })
})

describe('agent Workflow tab', () => {
  it('lists only this agent’s workflows with their real state', async () => {
    seed(makeWorkflow({ enabled: true }), makeWorkflow({ id: 'w2', name: 'other_agents', agent_id: 'a3' }))
    renderApp('/agents/a1?tab=workflow')
    const list = await screen.findByRole('list', { name: 'Workflows for Alpha' })
    expect(within(list).getByText('summarize_call')).toBeTruthy()
    expect(within(list).queryByText('other_agents')).toBeNull()
    expect(within(list).getByText('Enabled')).toBeTruthy()
    expect(screen.getByRole('link', { name: /Manage workflows/ }).getAttribute('href')).toBe('/workflows')
  })

  it('says so when the agent has none', async () => {
    renderApp('/agents/a1?tab=workflow')
    expect(await screen.findByText('No workflows for this agent')).toBeTruthy()
  })
})

describe('workflow form helpers', () => {
  it('round-trips a workflow through the form without changing it', () => {
    const workflow = makeWorkflow({
      trigger_type: 'agent_action', inputs: [{ name: 'city', type: 'string', description: 'City', required: true }],
      steps: [
        { id: 'a', name: 'Weather', action: 'tool', config: { tool: 'get_weather', arguments: { city: '{{input.city}}' } }, on_failure: 'continue', retries: 1 },
        { id: 'b', name: '', action: 'condition', config: { left: '{{steps.a.output.data.ok}}', operator: 'equals', right: 'true', if_false: 'skip', skip_count: 2 }, on_failure: null, retries: 0 },
        { id: 'c', name: '', action: 'http_request', config: { method: 'POST', url: 'https://api.example.com/x', query: { q: '1' }, headers: {}, body: { a: 1 }, timeout_seconds: 5 }, on_failure: null, retries: 0 },
        { id: 'd', name: '', action: 'extract', config: { text: '{{trigger.transcript}}', fields: [{ name: 'who', type: 'string', description: '', required: true }] }, on_failure: null, retries: 0 },
      ],
    })
    const payload = formToPayload(workflowToForm(workflow))
    expect(payload.steps).toEqual(workflow.steps)
    expect(payload.inputs).toEqual(workflow.inputs)
    expect(payload).toMatchObject({ name: workflow.name, agent_id: 'a1', trigger_type: 'agent_action' })
  })

  it('does not send inputs for call triggers and never sends a body with GET', () => {
    const form = blankForm('a1')
    form.name = 'x_flow'
    form.trigger = 'call_ended'
    form.inputs = [{ id: 1, name: 'x', type: 'string', description: '', required: false }]
    form.steps = [{ ...form.steps[0], action: 'http_request', method: 'GET', url: 'https://api.example.com/x', query: [], headers: [], body: '{"a":1}', timeout: '8' }]
    const payload = formToPayload(form)
    expect(payload.inputs).toEqual([])
    expect(payload.steps[0].config.body).toBeNull()
  })

  it('validates names, ids, urls, conditions and extract fields', () => {
    const form = blankForm('')
    form.name = 'Bad'
    expect(Object.keys(validateForm(form))).toEqual(expect.arrayContaining(['name', 'agent_id', 'steps[0].config.function']))
    form.steps = []
    expect(validateForm(form).steps).toBeTruthy()
    const twice = { ...blankForm('a1'), name: 'ok_name' }
    twice.steps = [{ ...twice.steps[0], function: 'calculator' }, { ...twice.steps[0], function: 'calculator' }]
    expect(validateForm(twice)['steps[1].id']).toContain('twice')
  })

  it('the template uses exactly the inputs of the chosen tools', () => {
    const a = makeTool({ name: 'a', input_schema: [{ name: 'when', type: 'string', required: true }] })
    const b = makeTool({ name: 'b', input_schema: [{ name: 'when', type: 'string', required: true }, { name: 'who', type: 'string', required: true }] })
    const form = appointmentTemplate({ agentId: 'a1', availabilityTool: a, bookingTool: b, availableField: 'free' })
    expect(form.inputs.map((p) => p.name)).toEqual(['when', 'who'])
    expect(form.steps[1].left).toBe('{{steps.check_availability.output.data.free}}')
    expect(form.trigger).toBe('agent_action')
  })
})

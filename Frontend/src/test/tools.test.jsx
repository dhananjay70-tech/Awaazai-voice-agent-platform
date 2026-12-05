import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { makeTool, renderApp, resetApi, tools } from './helpers.jsx'
import { formToPayload, blankForm, parseTestArguments, validateForm } from '../utils/tools.js'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)
afterEach(() => vi.restoreAllMocks())

const seed = (...items) => items.forEach((tool) => tools.items.set(tool.id, tool))
const rowOf = async (name) => (await screen.findByText(name, { selector: 'strong' })).closest('li')
const dialog = () => screen.findByRole('dialog')

async function openCreate(user, type = 'HTTP API request') {
  await user.click(await screen.findByRole('button', { name: /Add tool/ }))
  const chooser = await dialog()
  await user.click(within(chooser).getByRole('button', { name: type }))
  return dialog()
}

describe('tools page', () => {
  it('has a working Add tool button and no Soon / Setup required placeholders', async () => {
    renderApp('/tools')
    const add = await screen.findByRole('button', { name: /Add tool/ })
    expect(add.hasAttribute('disabled')).toBe(false)
    expect(screen.queryByText('Setup required')).toBeNull()
    expect(screen.queryAllByRole('button').filter((button) => /Soon/.test(button.textContent))).toHaveLength(0)
    expect(await screen.findByText('No tools yet')).toBeTruthy()
  })

  it('states what is NOT supported instead of pretending', async () => {
    renderApp('/tools')
    expect(await screen.findByText(/Running your own code is not supported/)).toBeTruthy()
    const functions = screen.getByRole('region', { name: 'Custom function' })
    expect(functions.textContent).toContain('1 functions available')
    expect(functions.textContent).toContain('Your own code cannot be run')
  })

  it('lists tools with name, type, description, status and the agents using them', async () => {
    seed(makeTool({ agent_ids: ['a1', 'a3'] }), makeTool({ id: 't2', name: 'old_tool', enabled: false, type: 'function', config: { function: 'calculator' }, input_schema: [] }))
    renderApp('/tools')
    const row = await rowOf('get_weather')
    expect(row.textContent).toContain('HTTP API request')
    expect(row.textContent).toContain('Get the weather for a city')
    expect(row.textContent).toContain('GET api.example.com')
    await waitFor(async () => expect((await rowOf('get_weather')).textContent).toContain('Used by Alpha, Gamma'))
    expect(within(row).getByLabelText('Status: Enabled')).toBeTruthy()
    const other = await rowOf('old_tool')
    expect(within(other).getByLabelText('Status: Disabled')).toBeTruthy()
    expect(other.textContent).toContain('Not assigned to any agent')
  })

  it('shows the error and a working retry when tools cannot be loaded', async () => {
    vi.mocked(api.tools.list).mockRejectedValueOnce(new ApiError({ status: 500, code: 'internal_error', message: 'Internal server error', requestId: 'r1' }))
    const user = userEvent.setup()
    renderApp('/tools')
    expect(await screen.findByText('We couldn’t load your tools')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No tools yet')).toBeTruthy()
  })
})

describe('create, edit, enable, disable, delete', () => {
  it('creates an HTTP tool with parameters, query, headers and a secret, and shows it in the list', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user)
    await user.type(within(form).getByLabelText('Name'), 'get_weather')
    await user.type(within(form).getByLabelText('Description'), 'Get the weather for a city.')
    await user.type(within(form).getByLabelText('URL'), 'https://api.example.com/weather/{{{{city}}')
    await user.click(within(form).getByRole('button', { name: 'Add parameter' }))
    await user.type(within(form).getByLabelText('Parameter 1 name'), 'city')
    await user.click(within(form).getByRole('switch', { name: 'Required' }))
    await user.click(within(form).getByRole('button', { name: 'Add query parameter' }))
    await user.type(within(form).getByLabelText('Query name 1'), 'units')
    await user.type(within(form).getByLabelText('Query value 1'), 'metric')
    await user.click(within(form).getByRole('button', { name: 'Add secret header' }))
    await user.type(within(form).getByLabelText('Secret header name 1'), 'Authorization')
    await user.type(within(form).getByLabelText('Secret header value 1'), 'Bearer sk-secret')
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))

    await waitFor(() => expect(api.tools.create).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.tools.create).mock.calls[0][0]).toMatchObject({
      type: 'http', name: 'get_weather', requires_confirmation: false,
      config: { method: 'GET', url: 'https://api.example.com/weather/{{city}}', query: { units: 'metric' }, timeout_seconds: 8 },
      input_schema: [{ name: 'city', type: 'string', required: true }],
      secret_headers: { Authorization: 'Bearer sk-secret' },
    })
    const row = await rowOf('get_weather')
    expect(row).toBeTruthy()
    expect(document.body.textContent).not.toContain('sk-secret') // the secret is never shown again
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('validates in the browser, in place, before calling the server', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user)
    await user.type(within(form).getByLabelText('Name'), 'Bad Name')
    await user.type(within(form).getByLabelText('URL'), 'not a url')
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))
    expect(await within(form).findByText(/Use lowercase letters, digits and underscores/)).toBeTruthy()
    expect(within(form).getByText(/Describe when the agent should use this tool/)).toBeTruthy()
    expect(within(form).getByText(/Enter the full API address/)).toBeTruthy()
    expect(api.tools.create).not.toHaveBeenCalled()
  })

  it('shows the server’s field errors in place (an internal address is refused)', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user)
    await user.type(within(form).getByLabelText('Name'), 'sneaky')
    await user.type(within(form).getByLabelText('Description'), 'Reads internal things.')
    await user.type(within(form).getByLabelText('URL'), 'http://localhost/admin')
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))
    expect(await within(form).findByText('Internal or local addresses are not allowed.')).toBeTruthy()
    expect(tools.items.size).toBe(0)
    expect(screen.getByRole('dialog')).toBeTruthy() // the dialog stays open so nothing typed is lost
  })

  it('reports a name conflict and other failures without closing the dialog', async () => {
    seed(makeTool())
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user)
    await user.type(within(form).getByLabelText('Name'), 'get_weather')
    await user.type(within(form).getByLabelText('Description'), 'Duplicate.')
    await user.type(within(form).getByLabelText('URL'), 'https://api.example.com/x')
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))
    expect(await within(form).findByText('You already have a tool with this name.')).toBeTruthy()
  })

  it('asks for confirmation by default once the method changes data (and respects a manual choice)', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user)
    const confirm = () => within(form).getByRole('switch', { name: 'Ask the user to confirm before running' })
    expect(confirm().checked).toBe(false)
    await user.selectOptions(within(form).getByLabelText('Method'), 'POST')
    expect(confirm().checked).toBe(true)
    expect(within(form).getByLabelText('JSON request body')).toBeTruthy()
    await user.click(confirm())
    await user.selectOptions(within(form).getByLabelText('Method'), 'DELETE')
    expect(confirm().checked).toBe(false) // the user chose; the form no longer overrides it
  })

  it('creates a custom function tool from the approved list and says own code is not supported', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user, 'Custom function')
    expect(within(form).getByText('Only approved functions can run')).toBeTruthy()
    await user.selectOptions(within(form).getByLabelText('Function'), 'calculator')
    expect(within(form).getByLabelText('Name').value).toBe('calculator') // filled from the function
    expect(within(form).getByText(/2s timeout · read-only · no network or files/)).toBeTruthy()
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))
    await waitFor(() => expect(api.tools.create).toHaveBeenCalled())
    expect(vi.mocked(api.tools.create).mock.calls[0][0]).toMatchObject({ type: 'function', config: { function: 'calculator' } })
    expect(await rowOf('calculator')).toBeTruthy()
  })

  it('creates an integration tool and warns when the application is not connected', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const form = await openCreate(user, 'Application integration')
    await user.selectOptions(within(form).getByLabelText('Integration'), 'github')
    expect(within(form).getByText('GitHub is not connected')).toBeTruthy()
    await user.selectOptions(within(form).getByLabelText('Action'), 'create_issue')
    await user.type(within(form).getByLabelText('Name'), 'file_bug')
    await user.type(within(form).getByLabelText('Description'), 'Open a bug report.')
    await user.type(within(form).getByLabelText('Repository'), 'octo/hello')
    await user.click(within(form).getByRole('button', { name: 'Create tool' }))
    await waitFor(() => expect(api.tools.create).toHaveBeenCalled())
    expect(vi.mocked(api.tools.create).mock.calls[0][0].config).toEqual({ provider: 'github', action: 'create_issue', repo: 'octo/hello' })
  })

  it('edits a tool: values are loaded, secret VALUES are not, and untouched secrets are kept', async () => {
    seed(makeTool({ secret_header_names: ['Authorization'], agent_ids: ['a1'] }))
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Edit get_weather' }))
    const form = await dialog()
    expect(within(form).getByLabelText('Name').value).toBe('get_weather')
    expect(within(form).getByLabelText('URL').value).toBe('https://api.example.com/weather/{{city}}')
    expect(within(form).getByText(/Stored secret headers: Authorization \(values are never shown\)/)).toBeTruthy()
    await user.clear(within(form).getByLabelText('Description'))
    await user.type(within(form).getByLabelText('Description'), 'Weather lookup.')
    await user.click(within(form).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.tools.update).toHaveBeenCalled())
    const [id, payload] = vi.mocked(api.tools.update).mock.calls[0]
    expect(id).toBe('t1')
    expect(payload.description).toBe('Weather lookup.')
    expect('secret_headers' in payload).toBe(false) // omitted = keep what is stored
    expect(payload.type).toBeUndefined() // the type cannot change
    expect((await rowOf('get_weather')).textContent).toContain('Weather lookup.')
  })

  it('enables and disables a tool', async () => {
    seed(makeTool())
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Disable get_weather' }))
    await waitFor(async () => expect(within(await rowOf('get_weather')).getByLabelText('Status: Disabled')).toBeTruthy())
    expect(api.tools.disable).toHaveBeenCalledWith('t1')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Enable get_weather' }))
    await waitFor(async () => expect(within(await rowOf('get_weather')).getByLabelText('Status: Enabled')).toBeTruthy())
    expect(tools.items.get('t1').enabled).toBe(true)
  })

  it('a failed enable/disable leaves the status unchanged and says why', async () => {
    seed(makeTool())
    const user = userEvent.setup()
    renderApp('/tools')
    tools.failNext = new ApiError({ status: 500, code: 'internal_error', message: 'Internal server error' })
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Disable get_weather' }))
    expect(await screen.findByText('Internal server error')).toBeTruthy()
    expect(within(await rowOf('get_weather')).getByLabelText('Status: Enabled')).toBeTruthy()
  })

  it('deletes a tool only after confirmation', async () => {
    seed(makeTool(), makeTool({ id: 't2', name: 'keep_me' }))
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Delete get_weather' }))
    await user.click(within(await dialog()).getByRole('button', { name: 'Cancel' }))
    expect(api.tools.remove).not.toHaveBeenCalled()
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'Delete get_weather' }))
    await user.click(within(await dialog()).getByRole('button', { name: 'Delete tool' }))
    await waitFor(() => expect(api.tools.remove).toHaveBeenCalledWith('t1'))
    await waitFor(() => expect(screen.queryByText('get_weather', { selector: 'strong' })).toBeNull())
    expect(screen.getByText('keep_me', { selector: 'strong' })).toBeTruthy()
  })
})

describe('viewing and testing a tool', () => {
  it('shows the configuration without secret values, runs a test and shows the result', async () => {
    seed(makeTool({ secret_header_names: ['Authorization'], agent_ids: ['a1'] }))
    tools.history = [{ id: 'e1', tool_name: 'get_weather', agent_id: 'a1', source: 'agent', status: 'success', error_code: null, duration_ms: 40, arguments: { city: 'Pune' }, result_preview: '{"temp_c":31}', created_at: '2026-02-01T10:00:00Z' }]
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'View get_weather' }))
    const view = await dialog()
    expect(within(view).getByText('Authorization (values hidden)')).toBeTruthy()
    expect(within(view).getByText('GET api.example.com/weather/…')).toBeTruthy()
    expect(await within(view).findByText(/Agent call · 40 ms/)).toBeTruthy()
    expect(within(view).getByText(/temp_c/)).toBeTruthy()

    await user.click(within(view).getByRole('button', { name: 'Run test' }))
    expect(within(view).getByText('“city” is required.')).toBeTruthy()
    expect(api.tools.test).not.toHaveBeenCalled()
    await user.type(within(view).getByLabelText('city *'), 'Pune')
    await user.click(within(view).getByRole('button', { name: 'Run test' }))
    const result = await within(view).findByLabelText('Test result')
    expect(within(result).getByText('Success')).toBeTruthy()
    expect(api.tools.test).toHaveBeenCalledWith('t1', { arguments: { city: 'Pune' }, confirmed: false })
  })

  it('a consequential tool is not run until the user presses Confirm', async () => {
    seed(makeTool({ requires_confirmation: true, config: { ...makeTool().config, method: 'POST', body: { a: 1 } } }))
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'View get_weather' }))
    const view = await dialog()
    await user.type(within(view).getByLabelText('city *'), 'Pune')
    await user.click(within(view).getByRole('button', { name: 'Run test' }))
    expect(await within(view).findByText('This action changes something outside AwaazAI')).toBeTruthy()
    expect(vi.mocked(api.tools.test).mock.calls.map((call) => call[1].confirmed)).toEqual([false])
    await user.click(within(view).getByRole('button', { name: 'Confirm and run' }))
    await waitFor(() => expect(vi.mocked(api.tools.test).mock.calls.map((call) => call[1].confirmed)).toEqual([false, true]))
    expect(await within(view).findByText('Success')).toBeTruthy()
  })

  it('shows failures honestly, never as success', async () => {
    seed(makeTool())
    tools.testResult = { status: 'error', content: '', message: 'The request took too long.', error_code: 'timeout', duration_ms: 8000 }
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'View get_weather' }))
    const view = await dialog()
    await user.type(within(view).getByLabelText('city *'), 'Pune')
    await user.click(within(view).getByRole('button', { name: 'Run test' }))
    const result = await within(view).findByLabelText('Test result')
    expect(within(result).getByText('Failed')).toBeTruthy()
    expect(within(result).getByText('The request took too long.')).toBeTruthy()
    expect(within(result).queryByText('Success')).toBeNull()
  })

  it('shows the request id when a test cannot be run at all', async () => {
    seed(makeTool())
    const user = userEvent.setup()
    renderApp('/tools')
    await user.click(within(await rowOf('get_weather')).getByRole('button', { name: 'View get_weather' }))
    const view = await dialog()
    await user.type(within(view).getByLabelText('city *'), 'Pune')
    tools.failNext = new ApiError({ status: 429, code: 'rate_limited', message: 'Too many requests. Please try again later.', requestId: 'abc123' })
    await user.click(within(view).getByRole('button', { name: 'Run test' }))
    expect(await within(view).findByText('The test could not be run')).toBeTruthy()
    expect(within(view).getByText('Too many requests. Please try again later.')).toBeTruthy()
  })
})

describe('integrations', () => {
  it('is NOT connected until the service accepts the credentials, and a rejected token is reported', async () => {
    const user = userEvent.setup()
    renderApp('/tools')
    const github = await screen.findByRole('article', { name: 'GitHub' })
    expect(within(github).getByText('Not connected')).toBeTruthy()
    expect(within(github).getByRole('button', { name: 'Connect' }).hasAttribute('disabled')).toBe(true)
    await user.type(within(github).getByLabelText('Personal access token'), 'bad-token')
    await user.click(within(github).getByRole('button', { name: 'Connect' }))
    expect(await within(github).findByText('GitHub rejected this token.')).toBeTruthy()
    expect(within(github).getByText('Not connected')).toBeTruthy() // still not connected
    expect(screen.queryByText(/^Connected/)).toBeNull()

    await user.clear(within(github).getByLabelText('Personal access token'))
    await user.type(within(github).getByLabelText('Personal access token'), 'good-token')
    await user.click(within(github).getByRole('button', { name: 'Connect' }))
    expect(await within(github).findByText('Connected · octocat')).toBeTruthy()
    expect(within(github).queryByDisplayValue('good-token')).toBeNull() // the credential is cleared and never shown again
    expect(document.body.textContent).not.toContain('good-token')
  })

  it('can re-check and disconnect', async () => {
    tools.connection = { provider: 'github', status: 'connected', account_label: 'octocat', validated_at: '2026-02-01T00:00:00Z', error_message: null }
    const user = userEvent.setup()
    renderApp('/tools')
    const github = await screen.findByRole('article', { name: 'GitHub' })
    expect(within(github).getByText('Connected · octocat')).toBeTruthy()
    await user.click(within(github).getByRole('button', { name: 'Disconnect' }))
    expect(await within(github).findByText('Not connected')).toBeTruthy()
    expect(api.tools.disconnect).toHaveBeenCalledWith('github')
  })

  it('shows a connection whose credentials stopped working as such, not as connected', async () => {
    tools.connection = { provider: 'github', status: 'invalid', account_label: 'octocat', validated_at: null, error_message: 'GitHub rejected this token.' }
    renderApp('/tools')
    const github = await screen.findByRole('article', { name: 'GitHub' })
    expect(within(github).getByText('Credentials not working')).toBeTruthy()
    expect(within(github).queryByText(/^Connected/)).toBeNull()
  })

  it('explains when secrets cannot be stored yet', async () => {
    tools.secretsConfigured = false
    renderApp('/tools')
    expect((await screen.findAllByText(/TOOLS_ENCRYPTION_KEY/)).length).toBeGreaterThan(0)
  })
})

describe('agent tools tab', () => {
  it('attaches and detaches tools for this agent and flags attached-but-disabled tools', async () => {
    seed(makeTool({ agent_ids: ['a1'] }), makeTool({ id: 't2', name: 'other_tool', enabled: false, agent_ids: ['a1'] }), makeTool({ id: 't3', name: 'free_tool' }))
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=tools')
    const lst = await screen.findByRole('list', { name: 'Tools for Alpha' })
    expect(within(lst).getByText(/Attached, but disabled/)).toBeTruthy()
    const row = (name) => within(lst).getByText(name, { selector: 'strong' }).closest('li')
    expect(within(row('get_weather')).getByText('In use')).toBeTruthy()
    expect(within(row('free_tool')).getByText('Not attached')).toBeTruthy()

    await user.click(within(row('free_tool')).getByRole('button', { name: 'Attach free_tool' }))
    await waitFor(() => expect(within(row('free_tool')).getByText('In use')).toBeTruthy())
    expect(api.tools.attach).toHaveBeenCalledWith('a1', 't3')
    await user.click(within(row('get_weather')).getByRole('button', { name: 'Detach get_weather' }))
    await waitFor(() => expect(within(row('get_weather')).getByText('Not attached')).toBeTruthy())
    expect(tools.items.get('t1').agent_ids).toEqual([])
  })

  it('says so when there are no tools yet', async () => {
    renderApp('/agents/a1?tab=tools')
    expect(await screen.findByText('No tools yet')).toBeTruthy()
    expect(screen.getByRole('link', { name: /Manage tools/ }).getAttribute('href')).toBe('/tools')
  })
})

describe('tool form helpers', () => {
  it('builds the payload: GET never sends a body, secrets are only sent when given or being replaced', () => {
    const form = blankForm('http')
    form.name = 'a_tool'
    form.description = 'd'
    form.http.url = 'https://api.example.com/x'
    form.http.body = '{"a": 1}'
    expect(formToPayload(form).config.body).toBeNull()
    expect('secret_headers' in formToPayload(form)).toBe(false)
    form.http.method = 'POST'
    expect(formToPayload(form).config.body).toEqual({ a: 1 })
    expect(() => formToPayload({ ...form, http: { ...form.http, body: '{nope' } })).toThrow(SyntaxError)
    expect(formToPayload({ ...form, replaceSecrets: true }, { editing: true }).secret_headers).toEqual({})
  })

  it('validates names, urls, parameters and placeholders', () => {
    const form = blankForm('http')
    form.name = 'ok_name'
    form.description = 'x'
    form.http.url = 'https://api.example.com/{{id}}'
    expect(validateForm(form, { functions: [], integrations: [] }).input_schema).toContain('{{id}}')
    form.http.params = [{ id: 1, name: 'id', type: 'string', description: '', required: true }, { id: 2, name: 'id', type: 'string', description: '', required: false }]
    expect(validateForm(form, {})['input_schema[1].name']).toContain('twice')
    form.http.params = [{ id: 1, name: '1bad', type: 'string', description: '', required: false }]
    expect(validateForm(form, {})['input_schema[0].name']).toBeTruthy()
    form.http.timeout = '99'
    expect(validateForm(form, {})['config.timeout_seconds']).toBeTruthy()
  })

  it('parses typed test arguments', () => {
    const params = [{ name: 'n', type: 'integer', required: true }, { name: 'f', type: 'boolean' }, { name: 's', type: 'string' }]
    expect(parseTestArguments(params, { n: '3', f: 'TRUE', s: ' hi ' })).toEqual({ args: { n: 3, f: true, s: 'hi' }, problems: [] })
    expect(parseTestArguments(params, { n: '3.5', f: 'maybe' }).problems).toHaveLength(2)
    expect(parseTestArguments(params, {}).problems).toEqual(['“n” is required.'])
  })
})

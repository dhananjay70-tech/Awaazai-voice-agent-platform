import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)

const connected = { status: 'connected', account_label: 'acct-1', validated_at: '2026-02-01T00:00:00Z', error_message: null }

describe('integrations page', () => {
  it('connects an LLM provider: credentials are sent once and the card reflects the verified connection', async () => {
    const user = userEvent.setup()
    vi.mocked(api.integrations.connect).mockResolvedValue(connected)
    // after connecting, the catalog reports the provider as connected
    const catalog = await vi.mocked(api.integrations.catalog).getMockImplementation()()
    vi.mocked(api.integrations.catalog)
      .mockResolvedValueOnce(catalog) // first load: not connected yet
      .mockResolvedValue({
        ...catalog,
        providers: catalog.providers.map((p) => (p.key === 'openai_llm' ? { ...p, connection: connected } : p)),
      }) // after Connect the reload reports it connected
    renderApp('/integrations')

    const openai = await screen.findByRole('article', { name: 'OpenAI' })
    await user.click(within(openai).getByRole('button', { name: 'Connect' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText(/API key/), 'sk-test-key')
    await user.click(within(dialog).getByRole('button', { name: 'Connect and verify' }))

    await waitFor(() => expect(api.integrations.connect).toHaveBeenCalledWith('openai_llm', { credentials: { api_key: 'sk-test-key' }, settings: {} }))
    expect(await screen.findByText(/OpenAI connected as acct-1/)).toBeTruthy()
    expect(await within(screen.getByRole('article', { name: 'OpenAI' })).findByText(/Connected · acct-1/)).toBeTruthy()
    // the key is never rendered back
    expect(screen.queryByDisplayValue('sk-test-key')).toBeNull()
  })

  it('shows the provider error when validation fails and keeps the dialog open', async () => {
    const user = userEvent.setup()
    vi.mocked(api.integrations.connect).mockRejectedValue(
      new ApiError({ status: 422, code: 'integration_credentials_invalid', message: 'OpenAI rejected this API key.' }),
    )
    renderApp('/integrations')
    const openai = await screen.findByRole('article', { name: 'OpenAI' })
    await user.click(within(openai).getByRole('button', { name: 'Connect' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText(/API key/), 'bad-key')
    await user.click(within(dialog).getByRole('button', { name: 'Connect and verify' }))
    expect((await screen.findAllByText('OpenAI rejected this API key.')).length).toBeGreaterThan(0)
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('tests and disconnects a connected provider', async () => {
    const user = userEvent.setup()
    vi.mocked(api.integrations.revalidate).mockResolvedValue(connected)
    vi.mocked(api.integrations.disconnect).mockResolvedValue(undefined)
    renderApp('/integrations')
    const deepgram = await screen.findByRole('article', { name: 'Deepgram' })
    await user.click(within(deepgram).getByRole('button', { name: /Test connection/ }))
    await waitFor(() => expect(api.integrations.revalidate).toHaveBeenCalledWith('deepgram_stt'))
    expect(await screen.findByText('Deepgram is still connected.')).toBeTruthy()
    await user.click(within(deepgram).getByRole('button', { name: /Disconnect/ }))
    await waitFor(() => expect(api.integrations.disconnect).toHaveBeenCalledWith('deepgram_stt'))
    expect(await screen.findByText('Deepgram disconnected.')).toBeTruthy()
  })

  it('refuses to connect when the backend cannot encrypt credentials', async () => {
    const catalog = await vi.mocked(api.integrations.catalog).getMockImplementation()()
    vi.mocked(api.integrations.catalog).mockResolvedValue({ ...catalog, secrets_configured: false })
    const user = userEvent.setup()
    renderApp('/integrations')
    const openai = await screen.findByRole('article', { name: 'OpenAI' })
    await user.click(within(openai).getByRole('button', { name: 'Connect' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Cannot store credentials yet/)).toBeTruthy()
    expect(within(dialog).getByRole('button', { name: 'Connect and verify' }).hasAttribute('disabled')).toBe(true)
  })
})

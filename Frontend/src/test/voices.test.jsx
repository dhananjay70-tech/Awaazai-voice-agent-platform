import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(() => {
  resetApi()
  URL.createObjectURL = vi.fn(() => 'blob:preview')
  URL.revokeObjectURL = vi.fn()
})

const catalogue = (overrides = {}) => ({
  status: 'ok',
  configured: true,
  provider: 'sarvam',
  model: 'bulbul:v4-flash',
  note: null,
  voices: [
    { id: 'default', name: 'Provider default', provider: 'sarvam', languages: ['english', 'hindi', 'hinglish'], is_default: true },
    { id: 'aayan_hi_conversational', name: 'Aayan', provider: 'sarvam', languages: ['hindi'], style: 'conversational' },
    { id: 'ishita_en_customer', name: 'Ishita', provider: 'sarvam', languages: ['english'], style: 'customer' },
    { id: 'simran_enhi_customer', name: 'Simran', provider: 'sarvam', languages: ['hinglish'], style: 'customer' },
  ],
  ...overrides,
})

describe('VoicesPage', () => {
  it('lists the catalogue voices with provider and languages', async () => {
    renderApp('/voices')
    expect(await screen.findByText('Ishita')).toBeTruthy()
    expect(screen.getByText('Aayan')).toBeTruthy()
    expect(screen.getByText('Simran')).toBeTruthy()
    expect(screen.getAllByText('sarvam').length).toBeGreaterThan(0)
    expect(screen.getByText(/4 voices/)).toBeTruthy()
  })

  it('filters voices by search text and language', async () => {
    const user = userEvent.setup()
    renderApp('/voices')
    await screen.findByText('Ishita')

    await user.type(screen.getByLabelText('Search voices'), 'simran')
    expect(screen.queryByText('Ishita')).toBeNull()
    expect(screen.getByText('Simran')).toBeTruthy()

    await user.clear(screen.getByLabelText('Search voices'))
    await user.selectOptions(screen.getByLabelText('Filter by language'), 'english')
    expect(screen.getByText('Ishita')).toBeTruthy()
    expect(screen.queryByText('Aayan')).toBeNull()
    expect(screen.queryByText('Simran')).toBeNull()
  })

  it('previews a voice through the backend and plays the returned audio', async () => {
    const user = userEvent.setup()
    renderApp('/voices')
    await screen.findByText('Ishita')

    const row = screen.getByText('Ishita').closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Preview' }))

    await waitFor(() => expect(api.voiceAgent.previewVoice).toHaveBeenCalledWith({ voiceId: 'ishita_en_customer', language: 'english' }))
    const audio = await screen.findByLabelText('Preview of Ishita')
    expect(audio.getAttribute('src')).toBe('blob:preview')
  })

  it('shows a preview error when the voice service fails', async () => {
    api.voiceAgent.previewVoice.mockRejectedValue(new ApiError({ status: 502, code: 'voice_agent_error', message: 'The voice service could not generate the audio.' }))
    const user = userEvent.setup()
    renderApp('/voices')
    await screen.findByText('Ishita')

    const row = screen.getByText('Ishita').closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('The voice service could not generate the audio.')).toBeTruthy()
  })

  it('assigns a voice to an agent, keeping its speed', async () => {
    const user = userEvent.setup()
    renderApp('/voices')
    await screen.findByText('Ishita')

    const row = screen.getByText('Ishita').closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Use for agent' }))

    const dialog = await screen.findByRole('dialog')
    // The first agent in the list is Alpha (a1).
    await user.click(within(dialog).getAllByRole('button', { name: 'Select' })[0])

    await waitFor(() =>
      expect(api.agents.update).toHaveBeenCalledWith('a1', {
        voice_config: { provider: 'sarvam', voice_id: 'ishita_en_customer', speed: 1 },
      }),
    )
    expect(await screen.findByText(/is now the voice of Alpha/)).toBeTruthy()
  })

  it('stores no voice id when the provider default is chosen', async () => {
    const user = userEvent.setup()
    renderApp('/voices')
    await screen.findByText('Provider default')

    const row = screen.getByText('Provider default').closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Use for agent' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getAllByRole('button', { name: 'Select' })[0])

    await waitFor(() =>
      expect(api.agents.update).toHaveBeenCalledWith('a1', {
        voice_config: { provider: 'sarvam', voice_id: null, speed: 1 },
      }),
    )
  })

  it('explains when the catalogue is unavailable instead of inventing voices', async () => {
    api.voiceAgent.voices.mockResolvedValue({ status: 'unavailable', voices: [] })
    renderApp('/voices')
    expect(await screen.findByText('The voice service is not answering')).toBeTruthy()
    expect(screen.queryByText('Voice library')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull()
  })

  it('warns when the provider has no API key', async () => {
    api.voiceAgent.voices.mockResolvedValue(catalogue({ configured: false }))
    renderApp('/voices')
    expect(await screen.findByText('The voice provider has no API key')).toBeTruthy()
    expect(screen.getByText('Ishita')).toBeTruthy()
  })

  it('still lists the voices agents use', async () => {
    renderApp('/voices')
    await screen.findByText('Ishita')
    expect(await screen.findByText('Voices in use by your agents')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Alpha' }).getAttribute('href')).toBe('/agents/a1')
  })
})

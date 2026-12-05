import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { emptyActivity, emptyOverview, metric, missing, sampleActivity, sampleOverview, sampleTests, sampleTools } from './analyticsFixtures.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)

function withData() {
  vi.mocked(api.analytics.overview).mockResolvedValue(sampleOverview())
  vi.mocked(api.analytics.activity).mockResolvedValue(sampleActivity())
  vi.mocked(api.analytics.tests).mockResolvedValue(sampleTests())
  vi.mocked(api.analytics.tools).mockResolvedValue(sampleTools())
}
const kpi = (label) => screen.getByText(label, { selector: '.stat-label' }).closest('.stat')
const lastFilters = () => vi.mocked(api.analytics.overview).mock.calls.at(-1)[0]

describe('Analytics page', () => {
  it('has no placeholder or demo content', async () => {
    renderApp('/analytics')
    expect(await screen.findByText('No activity in this period')).toBeTruthy()
    const main = within(screen.getByRole('main'))
    expect(main.queryByText(/Soon|not available yet|placeholder/i)).toBeNull()
    const nav = screen.getByRole('link', { name: /^Analytics/ })
    expect(nav.getAttribute('aria-label') ?? nav.textContent).not.toMatch(/soon/i)
  })

  it('shows the real counts and says "Not available" with the reason when there is no data behind a metric', async () => {
    renderApp('/analytics')
    await screen.findByText('No activity in this period')
    expect(within(kpi('Conversations')).getByText('0')).toBeTruthy() // a real zero
    for (const label of ['Average duration', 'Test pass rate']) {
      expect(within(kpi(label)).getByText('Not available')).toBeTruthy()
    }
    expect(within(kpi('Average duration')).getByText('No finished conversation with a measured duration in this period.')).toBeTruthy()
    expect(within(kpi('Test pass rate')).getByText('No tests have been run in this period.')).toBeTruthy()
    expect(screen.getAllByText('No conversations were recorded in this period.').length).toBeGreaterThan(0)
  })

  it('renders every KPI from the API response', async () => {
    withData()
    renderApp('/analytics')
    await screen.findByText('Conversation volume')
    expect(within(kpi('Agents')).getByText('3')).toBeTruthy()
    expect(within(kpi('Agents')).getByText('2 active')).toBeTruthy()
    expect(within(kpi('Conversations')).getByText('12')).toBeTruthy()
    expect(within(kpi('Conversations')).getByText('84 messages')).toBeTruthy()
    expect(within(kpi('Average duration')).getByText('1m 15s')).toBeTruthy()
    expect(within(kpi('Tests executed')).getByText('8')).toBeTruthy()
    expect(within(kpi('Test pass rate')).getByText('75%')).toBeTruthy()
    expect(within(kpi('Tool executions')).getByText('5')).toBeTruthy()
    expect(within(kpi('Tool executions')).getByText('80% succeeded')).toBeTruthy()
  })

  it('maps the API data onto the charts (labels, values, distributions, rankings)', async () => {
    withData()
    renderApp('/analytics')
    const volume = (await screen.findByRole('img', { name: 'Conversations over time' })).closest('figure')
    const table = within(volume).getByRole('table', { hidden: true })
    const rows = within(table).getAllByRole('row', { hidden: true }).slice(1).map((r) => [...r.children].map((c) => c.textContent))
    expect(rows).toEqual([['Feb 1', '0'], ['Feb 2', '5'], ['Feb 3', '0'], ['Feb 4', '7']])
    const donut = screen.getByRole('img', { name: /Test results: Passed 6, Failed 1, Error 1/ })
    expect(donut).toBeTruthy()
    expect(screen.getByRole('img', { name: /Tool executions: Succeeded 4, Failed 1, Waiting for confirmation 1/ })).toBeTruthy()
    const used = within(screen.getByRole('list', { name: 'Agents by conversations' })).getAllByRole('listitem').map((li) => li.textContent)
    expect(used).toEqual(['Guru Ji9', 'Sales3'])
    const compare = screen.getByRole('group', { name: 'Agent activity comparison' })
    expect(within(compare).getByText('Guru Ji')).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'Recent test failures' })).getByText('LeetCode only')).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'Recent tool errors' })).getByText('send_sms')).toBeTruthy()
  })

  it('shows empty charts with a sentence, not blank frames', async () => {
    renderApp('/analytics')
    await screen.findByText('No activity in this period')
    expect(screen.getAllByText('No tests were run in this period.')).toHaveLength(2) // the timeline and the distribution each say so
    expect(screen.getByText('No tool executions were recorded in this period.')).toBeTruthy()
    expect(screen.getByText('No agent had any activity in this period.')).toBeTruthy()
    expect(screen.queryByRole('img', { name: /Test results/ })).toBeNull()
  })

  it('applies the date range on the server: presets and a custom range', async () => {
    const user = userEvent.setup()
    renderApp('/analytics')
    await screen.findByText('No activity in this period')
    expect(lastFilters()).toEqual({ range: '7d' })
    await user.selectOptions(screen.getByLabelText('Date range'), '90d')
    await waitFor(() => expect(lastFilters()).toEqual({ range: '90d' }))
    expect(vi.mocked(api.analytics.activity).mock.calls.at(-1)[0]).toEqual({ range: '90d' })
    await user.selectOptions(screen.getByLabelText('Date range'), 'custom')
    expect(await screen.findByText('Choose a valid date range')).toBeTruthy() // no request until both dates are valid
    const callsBefore = vi.mocked(api.analytics.overview).mock.calls.length
    await user.type(screen.getByLabelText('From date'), '2026-02-01')
    await user.type(screen.getByLabelText('To date'), '2026-02-10')
    await waitFor(() => expect(lastFilters()).toMatchObject({ range: 'custom' }))
    expect(vi.mocked(api.analytics.overview).mock.calls.length).toBeGreaterThan(callsBefore)
    expect(lastFilters().dateFrom < lastFilters().dateTo).toBe(true)
    expect(screen.queryByText('Choose a valid date range')).toBeNull()
  })

  it('refuses an impossible custom range before calling the API', async () => {
    const user = userEvent.setup()
    renderApp('/analytics')
    await screen.findByText('No activity in this period')
    await user.selectOptions(screen.getByLabelText('Date range'), 'custom')
    await user.type(screen.getByLabelText('From date'), '2020-01-01')
    await user.type(screen.getByLabelText('To date'), '2026-02-10')
    expect(await screen.findByText(/at most 366 days/)).toBeTruthy()
    expect(vi.mocked(api.analytics.overview).mock.calls.every(([f]) => f.range !== 'custom')).toBe(true)
  })

  it('shows the API error with a retry', async () => {
    vi.mocked(api.analytics.overview).mockRejectedValueOnce(new ApiError({ status: 500, code: 'internal_error', message: 'Internal server error', requestId: 'req1' }))
    renderApp('/analytics')
    expect(await screen.findByText('We couldn’t load the analytics')).toBeTruthy()
    expect(screen.getByText('Internal server error')).toBeTruthy()
    withData()
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(await screen.findByText('Conversation volume')).toBeTruthy()
  })

  describe('one agent', () => {
    const report = () => ({
      range: sampleOverview().range, agent: { id: 'a1', name: 'Alpha', is_active: true },
      conversations: { count: metric(4), messages: metric(20), by_status: { in_progress: 0, completed: 3, failed: 1, cancelled: 0 }, avg_duration_seconds: metric(90), with_duration: 3 },
      tests: { executed: metric(3), distribution: { passed: 2, failed: 1, error: 0 }, defined: 2, pass_rate: metric(0.6667) },
      tools: { executions: metric(0), distribution: { success: 0, error: 0, confirmation_required: 0 }, by_source: {}, success_rate: missing('No completed tool executions in this period.') },
      activity: sampleActivity().series,
      recent_failures: {
        conversations: [{ id: 'c1', status: 'failed', error_code: 'llm_timeout', at: '2026-02-04T10:00:00+00:00' }],
        test_runs: [{ run_id: 'r1', status: 'failed', error_code: null, at: '2026-02-04T11:00:00+00:00', test: 'LeetCode only', agent: 'Alpha' }],
        tool_errors: [],
      },
    })

    it('loads the per-agent report and shows only its figures and failures', async () => {
      const user = userEvent.setup()
      vi.mocked(api.analytics.agent).mockResolvedValue(report())
      renderApp('/analytics')
      await screen.findByText('No activity in this period')
      await user.selectOptions(screen.getByLabelText('Agent'), 'a1')
      expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeTruthy()
      expect(api.analytics.agent).toHaveBeenCalledWith('a1', { range: '7d' }, expect.any(Object))
      expect(within(kpi('Conversations')).getByText('4')).toBeTruthy()
      expect(within(kpi('Test pass rate')).getByText('66.7%')).toBeTruthy()
      expect(within(kpi('Tool calls')).getByText('0')).toBeTruthy()
      expect(within(kpi('Tool calls')).getByText('No completed executions to rate')).toBeTruthy()
      const failures = within(screen.getByRole('region', { name: 'Recent failures' }))
      expect(failures.getByText('Conversation failed')).toBeTruthy()
      expect(failures.getByText('llm_timeout', { exact: false })).toBeTruthy()
      expect(failures.getByText('Test “LeetCode only” failed')).toBeTruthy()
      expect(screen.getByText('No tool executions for this agent in this period.')).toBeTruthy()
      await user.selectOptions(screen.getByLabelText('Agent'), '')
      expect(await screen.findByText('No activity in this period')).toBeTruthy()
    })

    it('shows an error when the agent report cannot be loaded', async () => {
      const user = userEvent.setup()
      vi.mocked(api.analytics.agent).mockRejectedValue(new ApiError({ status: 404, code: 'not_found', message: 'Agent not found' }))
      renderApp('/analytics')
      await screen.findByText('No activity in this period')
      await user.selectOptions(screen.getByLabelText('Agent'), 'a1')
      expect(await screen.findByText('Agent not found')).toBeTruthy()
    })
  })

  it('never shows numbers it was not given', async () => {
    const overview = emptyOverview()
    overview.kpis.tool_executions = metric(0)
    vi.mocked(api.analytics.overview).mockResolvedValue(overview)
    vi.mocked(api.analytics.activity).mockResolvedValue(emptyActivity())
    renderApp('/analytics')
    await screen.findByText('No activity in this period')
    expect(within(kpi('Tool executions')).getByText('No completed executions to rate')).toBeTruthy()
    expect(screen.queryByText(/\d+(\.\d)?%/)).toBeNull()
  })
})

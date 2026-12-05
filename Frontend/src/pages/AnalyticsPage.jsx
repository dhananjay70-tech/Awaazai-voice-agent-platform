import { RotateCw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import { BarList, ChartCard, ChartEmpty, Donut, GroupedBars, LineChart } from '../components/charts/Charts.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import { ErrorState, Skeleton } from '../components/ui/States.jsx'
import { buildFilters, formatCount, formatDurationMetric, formatPercent, isAvailable, mostUsed, NOT_AVAILABLE, RANGES, toLineData, toSegments } from '../utils/analytics.js'
import { formatDateTime } from '../utils/format.js'

const COLORS = { accent: '#14b8a6', info: '#60a5fa', success: '#34d399', error: '#f87171', warning: '#fbbf24', muted: '#8f8f8f' }
const TEST_SEGMENTS = [
  { key: 'passed', label: 'Passed', color: COLORS.success },
  { key: 'failed', label: 'Failed', color: COLORS.error },
  { key: 'error', label: 'Error', color: COLORS.warning },
]
const TOOL_SEGMENTS = [
  { key: 'success', label: 'Succeeded', color: COLORS.success },
  { key: 'error', label: 'Failed', color: COLORS.error },
  { key: 'confirmation_required', label: 'Waiting for confirmation', color: COLORS.muted },
]

const succeeded = (rate) => (isAvailable(rate) ? `${formatPercent(rate)} succeeded` : 'No completed executions to rate')

function Kpi({ label, metric, text, note }) {
  const available = isAvailable(metric)
  return (
    <div className="card stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value" style={available ? undefined : { fontSize: 'var(--text-lg)', color: 'var(--color-text-muted)' }}>{text}</span>
      <span className="stat-note">{available ? note : metric?.reason ?? 'No data source.'}</span>
    </div>
  )
}

export default function AnalyticsPage() {
  const [range, setRange] = useState('7d')
  const [custom, setCustom] = useState({ from: '', to: '' })
  const [agentId, setAgentId] = useState('')
  const [agents, setAgents] = useState([])
  const [data, setData] = useState({ value: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    api.agents.list({ limit: 100, offset: 0 }).then(setAgents, () => setAgents([]))
  }, [])

  const { filters, error: rangeError } = useMemo(() => buildFilters({ range, from: custom.from, to: custom.to }), [range, custom.from, custom.to])

  useEffect(() => {
    if (!filters) return undefined
    const controller = new AbortController()
    const options = { signal: controller.signal }
    const load = agentId
      ? api.analytics.agent(agentId, filters, options).then((agent) => ({ agent }))
      : Promise.all([api.analytics.overview(filters, options), api.analytics.activity(filters, options), api.analytics.tests(filters, options), api.analytics.tools(filters, options)]).then(
          ([overview, activity, tests, tools]) => ({ overview, activity, tests, tools }),
        )
    load.then(
      (value) => setData({ value, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setData({ value: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [filters, agentId, attempt])

  const reload = () => {
    setData((current) => ({ ...current, error: null, loading: true }))
    setAttempt((n) => n + 1)
  }

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Analytics</h2>
          <p>How your agents are used and how they perform, from the conversations, test runs and tool executions that were actually recorded. Times are UTC.</p>
        </div>
        <Button icon={RotateCw} onClick={reload}>Refresh</Button>
      </div>

      <form className="toolbar" aria-label="Analytics filters" onSubmit={(e) => e.preventDefault()}>
        <label className="conv-date">Period
          <select className="select" aria-label="Date range" value={range} onChange={(e) => setRange(e.target.value)}>
            {RANGES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
        </label>
        {range === 'custom' && (
          <>
            <label className="conv-date">From <input className="input" type="date" aria-label="From date" value={custom.from} max={custom.to || undefined} onChange={(e) => setCustom({ ...custom, from: e.target.value })} /></label>
            <label className="conv-date">To <input className="input" type="date" aria-label="To date" value={custom.to} min={custom.from || undefined} onChange={(e) => setCustom({ ...custom, to: e.target.value })} /></label>
          </>
        )}
        <label className="conv-date">Agent
          <select className="select" aria-label="Agent" value={agentId} onChange={(e) => setAgentId(e.target.value)}>
            <option value="">All agents</option>
            {agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
      </form>

      {rangeError && <Alert tone="warning" title="Choose a valid date range">{rangeError}</Alert>}
      {data.loading && !data.value && filters && <Skeleton height={220} />}
      {data.error && <ErrorState error={data.error} title="We couldn’t load the analytics" onRetry={reload} />}
      {data.value?.overview && <Overview {...data.value} />}
      {data.value?.agent && <AgentView report={data.value.agent} />}
    </div>
  )
}

function Overview({ overview, activity, tests, tools }) {
  const k = overview.kpis
  const volume = toLineData(activity, [{ key: 'conversations', label: 'Conversations', color: COLORS.accent }])
  const testLine = toLineData(activity, [
    { key: 'test_passed', label: 'Passed', color: COLORS.success },
    { key: 'test_failed', label: 'Failed', color: COLORS.error },
    { key: 'test_error', label: 'Error', color: COLORS.warning },
  ])
  const nothingYet = k.conversations.value === 0 && k.tests_executed.value === 0 && k.tool_executions.value === 0
  return (
    <>
      {nothingYet && (
        <Alert tone="info" title="No activity in this period">
          Nothing was recorded between these dates: no conversations, test runs or tool executions. Try a longer period. Conversations appear here once you talk to a saved agent while signed in.
        </Alert>
      )}
      <div className="stat-grid" aria-label="Key figures">
        <Kpi label="Agents" metric={k.agents_total} text={formatCount(k.agents_total)} note={`${formatCount(k.agents_active)} active`} />
        <Kpi label="Conversations" metric={k.conversations} text={formatCount(k.conversations)} note={`${formatCount(k.messages)} messages`} />
        <Kpi label="Average duration" metric={k.avg_duration_seconds} text={formatDurationMetric(k.avg_duration_seconds)} note={`${overview.conversations.with_duration} conversations with a measured duration`} />
        <Kpi label="Tests executed" metric={k.tests_executed} text={formatCount(k.tests_executed)} note={`${overview.tests.defined} test cases defined`} />
        <Kpi label="Test pass rate" metric={k.test_pass_rate} text={formatPercent(k.test_pass_rate)} note="Errors count as not passed" />
        <Kpi label="Tool executions" metric={k.tool_executions} text={formatCount(k.tool_executions)} note={succeeded(k.tool_success_rate)} />
      </div>

      <div className="chart-grid-2">
        <ChartCard title="Conversation volume" note={`Conversations started per ${activity.range.bucket} (UTC).`}>
          <LineChart {...volume} ariaLabel="Conversations over time" emptyText="No conversations were recorded in this period." />
        </ChartCard>
        <ChartCard title="Test executions over time" note="Completed test runs by result.">
          <LineChart {...testLine} ariaLabel="Test runs over time" emptyText="No tests were run in this period." />
        </ChartCard>
        <ChartCard title="Test results">
          <Donut segments={toSegments(tests.distribution, TEST_SEGMENTS)} ariaLabel="Test results" centerLabel="runs" emptyText="No tests were run in this period." />
        </ChartCard>
        <ChartCard title="Tool executions" note="Real tool calls by outcome (calls waiting for a confirmation are shown separately).">
          {isAvailable(tools.executions) && tools.executions.value > 0
            ? <Donut segments={toSegments(tools.distribution, TOOL_SEGMENTS)} ariaLabel="Tool executions" centerLabel="calls" />
            : <ChartEmpty>No tool executions were recorded in this period.</ChartEmpty>}
        </ChartCard>
        <ChartCard title="Agent activity" note="Conversations, test runs and tool calls per agent (busiest first).">
          <GroupedBars
            ariaLabel="Agent activity comparison"
            keys={[{ key: 'conversations', label: 'Conversations', color: COLORS.accent }, { key: 'test_runs', label: 'Test runs', color: COLORS.info }, { key: 'tool_calls', label: 'Tool calls', color: COLORS.warning }]}
            groups={overview.agents.map((a) => ({ label: a.name, values: a }))}
            emptyText="No agent had any activity in this period."
          />
        </ChartCard>
        <ChartCard title="Most used agents" note="By number of conversations.">
          <BarList items={mostUsed(overview.agents)} ariaLabel="Agents by conversations" emptyText="No conversations were recorded in this period." />
        </ChartCard>
      </div>

      <div className="chart-grid-2">
        <ChartCard title="Recent test failures">
          <Failures items={tests.recent_failures.map((f) => ({ key: f.run_id, title: f.test, sub: `${f.agent ?? 'Deleted agent'} · ${f.status === 'error' ? `Error${f.error_code ? ` (${f.error_code})` : ''}` : 'Failed'}`, at: f.at }))} empty="No failed or errored test runs in this period." />
        </ChartCard>
        <ChartCard title="Recent tool errors">
          <Failures items={tools.recent_errors.map((e) => ({ key: e.id, title: e.tool, sub: `${e.agent ?? (e.source === 'test' ? 'Tested manually' : 'No agent')}${e.error_code ? ` · ${e.error_code}` : ''}`, at: e.at }))} empty="No tool errors in this period." />
        </ChartCard>
      </div>
    </>
  )
}

function Failures({ items, empty }) {
  if (!items.length) return <ChartEmpty>{empty}</ChartEmpty>
  return (
    <ul className="check-list">
      {items.map((item) => (
        <li key={item.key} className="check-fail">
          <strong>{item.title}</strong>
          <small className="muted">{item.sub} · {formatDateTime(item.at)}</small>
        </li>
      ))}
    </ul>
  )
}

function AgentView({ report }) {
  const c = report.conversations
  const activity = { range: report.range, series: report.activity }
  const line = toLineData(activity, [
    { key: 'conversations', label: 'Conversations', color: COLORS.accent },
    { key: 'test_runs', label: 'Test runs', color: COLORS.info },
    { key: 'tool_calls', label: 'Tool calls', color: COLORS.warning },
  ])
  const failures = report.recent_failures
  return (
    <>
      <h3 className="section-title">{report.agent.name}{report.agent.is_active ? '' : ' (inactive)'}</h3>
      <div className="stat-grid" aria-label="Agent key figures">
        <Kpi label="Conversations" metric={c.count} text={formatCount(c.count)} note={`${formatCount(c.messages)} messages`} />
        <Kpi label="Average duration" metric={c.avg_duration_seconds} text={formatDurationMetric(c.avg_duration_seconds)} note={`${c.with_duration} conversations with a measured duration`} />
        <Kpi label="Tests executed" metric={report.tests.executed} text={formatCount(report.tests.executed)} note="In this period" />
        <Kpi label="Test pass rate" metric={report.tests.pass_rate} text={formatPercent(report.tests.pass_rate)} note="Errors count as not passed" />
        <Kpi label="Tool calls" metric={report.tools.executions} text={formatCount(report.tools.executions)} note={succeeded(report.tools.success_rate)} />
      </div>
      <div className="chart-grid-2">
        <ChartCard title="Activity over time" note={`Per ${report.range.bucket} (UTC).`}>
          <LineChart {...line} ariaLabel={`Activity of ${report.agent.name}`} emptyText="This agent had no recorded activity in this period." />
        </ChartCard>
        <ChartCard title="Test results"><Donut segments={toSegments(report.tests.distribution, TEST_SEGMENTS)} ariaLabel="Test results" centerLabel="runs" emptyText="This agent’s tests were not run in this period." /></ChartCard>
        <ChartCard title="Conversation outcomes">
          <Donut
            segments={toSegments(c.by_status, [
              { key: 'completed', label: 'Completed', color: COLORS.success }, { key: 'failed', label: 'Failed', color: COLORS.error },
              { key: 'cancelled', label: 'Cancelled', color: COLORS.warning }, { key: 'in_progress', label: 'In progress', color: COLORS.info },
            ])}
            ariaLabel="Conversation outcomes" centerLabel="conversations" emptyText="No conversations for this agent in this period."
          />
        </ChartCard>
        <ChartCard title="Tool outcomes">
          {isAvailable(report.tools.executions) && report.tools.executions.value > 0
            ? <Donut segments={toSegments(report.tools.distribution, TOOL_SEGMENTS)} ariaLabel="Tool outcomes" centerLabel="calls" />
            : <ChartEmpty>No tool executions for this agent in this period.</ChartEmpty>}
        </ChartCard>
      </div>
      <div className="chart-grid-2">
        <ChartCard title="Recent failures">
          <Failures
            empty="No failures in this period."
            items={[
              ...failures.conversations.map((f) => ({ key: `c${f.id}`, title: `Conversation ${f.status}`, sub: f.error_code ?? 'No error code recorded', at: f.at })),
              ...failures.test_runs.map((f) => ({ key: `t${f.run_id}`, title: `Test “${f.test}” ${f.status}`, sub: f.error_code ?? 'A check failed', at: f.at })),
              ...failures.tool_errors.map((f) => ({ key: `e${f.id}`, title: `Tool ${f.tool} failed`, sub: f.error_code ?? 'No error code recorded', at: f.at })),
            ].sort((a, b) => b.at.localeCompare(a.at)).slice(0, 10)}
          />
        </ChartCard>
        <ChartCard title="Not available">
          <p className="field-hint">{NOT_AVAILABLE} appears wherever there is nothing recorded to calculate from. No figure on this page is estimated.</p>
        </ChartCard>
      </div>
    </>
  )
}

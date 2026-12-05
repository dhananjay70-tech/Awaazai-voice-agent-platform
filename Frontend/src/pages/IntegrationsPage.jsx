import { AudioLines, MessageSquare, Search, Sparkles, Users, Webhook } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { api } from '../api/index.js'
import Button from '../components/ui/Button.jsx'
import { useResource } from '../hooks/useResource.js'
import { ComingSoonButton, ComingSoonNotice } from '../components/ui/ComingSoon.jsx'
import { EmptyState } from '../components/ui/States.jsx'

// Categories of integration the product is aimed at. None is connectable; every card says so.
const CATALOG = [
  { id: 'ai', category: 'AI and model providers', icon: Sparkles, title: 'Language models', text: 'Choose which model writes an agent’s replies. Today the voice service picks it for every agent.' },
  { id: 'speech', category: 'AI and model providers', icon: AudioLines, title: 'Speech providers', text: 'Speech-to-text and text-to-speech providers. They are configured on the voice service, not per account.' },
  { id: 'communication', category: 'Communication', icon: MessageSquare, title: 'Telephony and messaging', text: 'Phone, SMS and chat channels that connect customers to an agent.' },
  { id: 'business', category: 'Business applications', icon: Users, title: 'Calendars, CRMs and helpdesks', text: 'Check availability, look up callers and create tickets during a call.' },
  { id: 'custom', category: 'Custom APIs', icon: Webhook, title: 'Webhooks and custom APIs', text: 'Send conversation events to your own systems or call your own endpoints.' },
]
const CATEGORIES = ['All', ...new Set(CATALOG.map((item) => item.category))]

export default function IntegrationsPage() {
  const fetchCatalog = useCallback((signal) => api.tools.catalog({ signal }), [])
  const { data: catalog } = useResource(fetchCatalog)
  const [category, setCategory] = useState('All')
  const [query, setQuery] = useState('')

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return CATALOG.filter((item) => (category === 'All' || item.category === category) && (!needle || `${item.title} ${item.text}`.toLowerCase().includes(needle)))
  }, [category, query])

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Integrations</h2>
          <p>Connect your agents to the tools your team already uses.</p>
        </div>
      </div>

      {catalog && catalog.integrations.length > 0 && (
        <section className="page-stack" style={{ gap: 'var(--space-3)' }} aria-labelledby="available-now">
          <h3 className="section-title" id="available-now">
            Available now
          </h3>
          <div className="source-grid">
            {catalog.integrations.map((provider) => {
              const connection = provider.connection
              return (
                <article className="card source-card" key={provider.provider} aria-label={provider.title}>
                  <span className="state-icon">
                    <Webhook size={22} aria-hidden="true" />
                  </span>
                  <h3>{provider.title}</h3>
                  <p>{provider.description}</p>
                  <span className={`badge ${connection?.status === 'connected' ? 'badge-success' : connection ? 'badge-danger' : ''}`}>
                    {connection?.status === 'connected' ? `Connected${connection.account_label ? ` · ${connection.account_label}` : ''}` : connection ? 'Credentials not working' : 'Not connected'}
                  </span>
                  <Button to="/tools" variant={connection ? 'secondary' : 'primary'}>
                    {connection ? 'Manage in Tools' : 'Set up in Tools'}
                  </Button>
                </article>
              )
            })}
          </div>
        </section>
      )}

      <ComingSoonNotice title="Most integrations are not available yet">
        Only the integrations listed under “Available now” can be connected. The cards below show the kinds of integrations planned: none of them can be connected in this version, and none is connected.
      </ComingSoonNotice>

      <div className="toolbar" role="search" aria-label="Filter integrations">
        <div className="search">
          <Search size={17} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search integrations" aria-label="Search integrations" value={query} onChange={(event) => setQuery(event.target.value)} />
        </div>
        <select className="select" aria-label="Filter by category" value={category} onChange={(event) => setCategory(event.target.value)}>
          {CATEGORIES.map((name) => (
            <option key={name} value={name}>
              {name === 'All' ? 'All categories' : name}
            </option>
          ))}
        </select>
      </div>

      {visible.length === 0 ? (
        <EmptyState icon={Search} title="No integrations match">
          Try a different search or category.
        </EmptyState>
      ) : (
        <div className="source-grid">
          {visible.map(({ id, category: group, icon: Icon, title, text }) => (
            <article className="card source-card" key={id} aria-label={title}>
              <span className="state-icon">
                <Icon size={22} aria-hidden="true" />
              </span>
              <h3>{title}</h3>
              <p>{text}</p>
              <div className="agent-meta">
                <span className="badge">{group}</span>
                <span className="badge badge-warning">Not available</span>
              </div>
              <ComingSoonButton>Connect</ComingSoonButton>
            </article>
          ))}
        </div>
      )}
    </div>
  )
}

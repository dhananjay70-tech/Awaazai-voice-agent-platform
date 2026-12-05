import { Play, Search, Volume2 } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/index.js'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import Modal from '../components/ui/Modal.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useResource } from '../hooks/useResource.js'
import { AGENT_LANGUAGES, languageLabel } from '../utils/languages.js'

// Voice modes the voice service speaks, labelled for humans (mirrors AGENT_LANGUAGES' voiceLanguage values).
const MODE_LABELS = Object.fromEntries(AGENT_LANGUAGES.map((item) => [item.voiceLanguage, item.label]))
const ALL_MODES = ['english', 'hindi', 'hinglish']

function modeLabel(mode) {
  return MODE_LABELS[mode] ?? mode
}

function voiceMeta(voice) {
  // Secondary descriptors: Sarvam publishes a style, Deepgram publishes gender/age/accent/characteristics.
  return [voice.style, voice.gender, voice.age, voice.accent, voice.characteristics].filter(Boolean).join(' · ')
}

/** Pick the language a preview should be spoken in: the active filter when the voice supports it, else its first mode. */
function previewLanguage(voice, filter) {
  const modes = voice.languages?.length ? voice.languages : ALL_MODES
  return modes.includes(filter) ? filter : modes[0]
}

/**
 * The voice catalogue of the configured TTS provider (via the Backend -> VoiceAgent), with search and filters,
 * playable previews and "use for agent" assignment. When the catalogue cannot be loaded the page says why instead
 * of inventing voices.
 */
export default function VoicesPage() {
  const fetchCatalogue = useCallback((signal) => api.voiceAgent.voices({ signal }), [])
  const catalogue = useResource(fetchCatalogue)
  const fetchAgents = useCallback((signal) => api.agents.list({ limit: 100, offset: 0 }, { signal }), [])
  const agents = useResource(fetchAgents)
  const toast = useToast()

  const [query, setQuery] = useState('')
  const [agentQuery, setAgentQuery] = useState('')
  const [language, setLanguage] = useState('') // a voice mode: english | hindi | hinglish
  const [provider, setProvider] = useState('')
  const [preview, setPreview] = useState(null) // { voiceId, name, url, loading, error }
  const [picker, setPicker] = useState(null) // the voice waiting for an agent choice
  const [assigning, setAssigning] = useState(false)
  const objectUrls = useRef(new Set())

  const data = catalogue.data
  const status = data?.status ?? null
  const voices = useMemo(() => (status === 'ok' ? data.voices ?? [] : []), [data, status])
  const providers = useMemo(() => [...new Set(voices.map((voice) => voice.provider).filter(Boolean))], [voices])

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return voices.filter((voice) => {
      if (provider && voice.provider !== provider) return false
      if (language && !(voice.languages ?? []).includes(language)) return false
      if (!needle) return true
      const haystack = [voice.name, voice.id, voice.style, voice.gender, voice.age, voice.accent, voice.characteristics]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      return haystack.includes(needle)
    })
  }, [voices, query, language, provider])

  // Object URLs for preview clips are revoked when replaced and when the page unmounts.
  useEffect(() => {
    const urls = objectUrls.current
    return () => urls.forEach((url) => URL.revokeObjectURL(url))
  }, [])

  async function playPreview(voice) {
    if (preview?.url) {
      URL.revokeObjectURL(preview.url)
      objectUrls.current.delete(preview.url)
    }
    setPreview({ voiceId: voice.id, name: voice.name ?? voice.id, url: null, loading: true, error: null })
    try {
      const blob = await api.voiceAgent.previewVoice({ voiceId: voice.id, language: previewLanguage(voice, language) })
      const url = URL.createObjectURL(blob)
      objectUrls.current.add(url)
      setPreview({ voiceId: voice.id, name: voice.name ?? voice.id, url, loading: false, error: null })
    } catch (error) {
      setPreview({ voiceId: voice.id, name: voice.name ?? voice.id, url: null, loading: false, error })
    }
  }

  async function assignVoice(agent) {
    if (!picker) return
    setAssigning(true)
    try {
      await api.agents.update(agent.id, {
        voice_config: {
          provider: data.provider ?? null,
          voice_id: picker.id === 'default' ? null : picker.id,
          speed: agent.voice_config?.speed ?? 1,
        },
      })
      toast.success(`${picker.name ?? picker.id} is now the voice of ${agent.name}.`)
      setPicker(null)
      agents.reload()
    } catch (error) {
      toast.error(error.message)
    } finally {
      setAssigning(false)
    }
  }

  const agentRows = useMemo(() => {
    const needle = agentQuery.trim().toLowerCase()
    return (agents.data ?? []).filter((agent) =>
      `${agent.name} ${agent.voice_config?.provider ?? ''} ${agent.voice_config?.voice_id ?? ''}`.toLowerCase().includes(needle),
    )
  }, [agents.data, agentQuery])

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Voices</h2>
          <p>Browse the voices your voice service can speak with, hear a preview, and pick one for an agent.</p>
        </div>
      </div>

      {catalogue.loading && <Skeleton height={120} />}
      {catalogue.error && <ErrorState error={catalogue.error} title="We couldn’t load the voice catalogue" onRetry={catalogue.reload} />}
      {status === 'not_configured' && (
        <Alert tone="info" title="Voice service not configured">
          The voice service URL is not set on the backend, so there is no catalogue to browse. Set VOICE_AGENT_BASE_URL and restart the backend.
        </Alert>
      )}
      {(status === 'unavailable' || status === 'timeout') && (
        <Alert tone="warning" title="The voice service is not answering">
          The catalogue could not be loaded right now{status === 'timeout' ? ' (it timed out)' : ''}. Check that VoiceAgent is running, then try again.
          <div>
            <Button size="sm" onClick={catalogue.reload}>
              Try again
            </Button>
          </div>
        </Alert>
      )}
      {status === 'ok' && data.configured === false && (
        <Alert tone="warning" title="The voice provider has no API key">
          {data.provider ?? 'The configured TTS provider'} is selected but its API key is not set in VoiceAgent, so previews and calls will fail until it is configured.
        </Alert>
      )}
      {status === 'ok' && data.note && <p className="field-hint">{data.note}</p>}

      {status === 'ok' && (
        <section className="card page-stack" aria-labelledby="voice-catalog" style={{ gap: 'var(--space-4)' }}>
          <h3 className="section-title" id="voice-catalog">
            Voice library
            <span className="muted" style={{ fontWeight: 400 }}>
              {' '}
              — {data.provider ?? 'provider'}{data.model ? ` · ${data.model}` : ''} · {voices.length} voices
            </span>
          </h3>
          <div className="toolbar toolbar-compact">
            <div className="search">
              <Search size={17} aria-hidden="true" />
              <input
                className="input"
                type="search"
                placeholder="Search by name, accent or style"
                aria-label="Search voices"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
            <select className="select" aria-label="Filter by language" value={language} onChange={(event) => setLanguage(event.target.value)}>
              <option value="">All languages</option>
              {ALL_MODES.map((mode) => (
                <option key={mode} value={mode}>
                  {modeLabel(mode)}
                </option>
              ))}
            </select>
            {providers.length > 1 && (
              <select className="select" aria-label="Filter by provider" value={provider} onChange={(event) => setProvider(event.target.value)}>
                <option value="">All providers</option>
                {providers.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            )}
          </div>
          {rows.length === 0 ? (
            <EmptyState icon={Volume2} title="No voices match">
              Try a different search or clear the filters.
            </EmptyState>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Voice</th>
                  <th scope="col">Provider</th>
                  <th scope="col">Languages</th>
                  <th scope="col">Preview</th>
                  <th scope="col">Select</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((voice) => (
                  <tr key={voice.id}>
                    <td>
                      <strong>{voice.name ?? voice.id}</strong>
                      {voice.name && voice.name !== voice.id && (
                        <>
                          {' '}
                          <code className="muted">{voice.id}</code>
                        </>
                      )}
                      {voiceMeta(voice) && <div className="muted">{voiceMeta(voice)}</div>}
                    </td>
                    <td>{voice.provider ?? <span className="muted">Default</span>}</td>
                    <td>
                      {(voice.languages ?? []).map((mode) => (
                        <span key={mode} className="badge">
                          {modeLabel(mode)}
                        </span>
                      ))}
                    </td>
                    <td>
                      <Button
                        size="sm"
                        icon={Play}
                        loading={preview?.voiceId === voice.id && preview.loading}
                        disabled={preview?.voiceId === voice.id && preview.loading}
                        onClick={() => playPreview(voice)}
                      >
                        Preview
                      </Button>
                    </td>
                    <td>
                      <Button size="sm" variant="outline" onClick={() => setPicker(voice)}>
                        Use for agent
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {preview?.error && (
            <Alert tone="error" title={`Preview failed for ${preview.name}`}>
              {preview.error.message}
            </Alert>
          )}
          {preview?.url && (
            <div>
              <p className="field-hint">
                Previewing <strong>{preview.name}</strong>
              </p>
              <audio controls autoPlay src={preview.url} aria-label={`Preview of ${preview.name}`} />
            </div>
          )}
        </section>
      )}

      <section className="card page-stack" aria-labelledby="voice-use" style={{ gap: 'var(--space-4)' }}>
        <h3 className="section-title" id="voice-use">
          Voices in use by your agents
        </h3>
        {agents.loading && <Skeleton height={80} />}
        {agents.error && <ErrorState error={agents.error} title="We couldn’t load your agents" onRetry={agents.reload} />}
        {agents.data?.length === 0 && <p className="muted">You have no agents yet.</p>}
        {agents.data?.length > 0 && (
          <>
            <div className="toolbar toolbar-compact">
              <div className="search">
                <Search size={17} aria-hidden="true" />
                <input
                  className="input"
                  type="search"
                  placeholder="Search by agent, provider or voice"
                  aria-label="Search voices in use"
                  value={agentQuery}
                  onChange={(event) => setAgentQuery(event.target.value)}
                />
              </div>
            </div>
            {agentRows.length === 0 ? (
              <p className="muted">Nothing matches “{agentQuery}”.</p>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Agent</th>
                    <th scope="col">Provider</th>
                    <th scope="col">Voice</th>
                    <th scope="col">Speed</th>
                    <th scope="col">Language</th>
                  </tr>
                </thead>
                <tbody>
                  {agentRows.map((agent) => {
                    const voiceId = agent.voice_config?.voice_id
                    const catalogueVoice = voices.find((voice) => voice.id === voiceId)
                    return (
                      <tr key={agent.id}>
                        <td>
                          <Link to={`/agents/${agent.id}`}>{agent.name}</Link>
                        </td>
                        <td>{agent.voice_config?.provider || <span className="muted">Default</span>}</td>
                        <td>{catalogueVoice?.name ?? voiceId ?? <span className="muted">Default voice</span>}</td>
                        <td>{agent.voice_config?.speed ?? 1}</td>
                        <td>{languageLabel(agent.language)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </>
        )}
      </section>

      <section className="card page-stack" aria-labelledby="voice-langs" style={{ gap: 'var(--space-4)' }}>
        <h3 className="section-title" id="voice-langs">
          Supported languages
        </h3>
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Language</th>
              <th scope="col">Stored tag</th>
              <th scope="col">Voice mode</th>
            </tr>
          </thead>
          <tbody>
            {AGENT_LANGUAGES.map((languageItem) => (
              <tr key={languageItem.value}>
                <td>{languageItem.label}</td>
                <td>
                  <code>{languageItem.value}</code>
                </td>
                <td>
                  <code>{languageItem.voiceLanguage}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {picker && (
        <Modal title={`Use “${picker.name ?? picker.id}” for which agent?`} onClose={() => setPicker(null)} busy={assigning}>
          <p className="muted">The agent’s voice settings are updated; its speaking speed is kept.</p>
          {(agents.data ?? []).length === 0 ? (
            <p className="muted">You have no agents yet. Create one in the studio first.</p>
          ) : (
            <ul className="page-stack" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {(agents.data ?? []).map((agent) => (
                <li key={agent.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)' }}>
                  <span>
                    <Link to={`/agents/${agent.id}`}>{agent.name}</Link>
                    <span className="muted"> · {languageLabel(agent.language)}</span>
                  </span>
                  <Button size="sm" loading={assigning} onClick={() => assignVoice(agent)}>
                    Select
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Modal>
      )}
    </div>
  )
}

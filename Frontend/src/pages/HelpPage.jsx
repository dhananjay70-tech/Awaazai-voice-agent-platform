import { Link } from 'react-router-dom'
import Alert from '../components/ui/Alert.jsx'

export default function HelpPage() {
  return (
    <div className="page-stack" style={{ maxWidth: 'var(--width-narrow)' }}>
      <div className="page-intro">
        <div>
          <h2>Help</h2>
          <p>How AwaazAI fits together and what works today.</p>
        </div>
      </div>

      <section className="card page-stack" aria-labelledby="help-start" style={{ gap: 'var(--space-4)' }}>
        <h3 className="section-title" id="help-start">
          Getting started
        </h3>
        <ol className="steps">
          <li>
            <strong>
              <Link to="/agents/new">Create an agent</Link>
            </strong>
            Pick a template or start blank, and give it a name, language and instructions.
          </li>
          <li>
            <strong>Shape it in the studio</strong>
            Edit the system prompt, the voice settings and the language, then save.
          </li>
          <li>
            <strong>
              <Link to="/playground">Test it</Link>
            </strong>
            Start a session, press Talk (or type) and listen to the reply.
          </li>
        </ol>
      </section>

      <section className="card page-stack" aria-labelledby="help-run" style={{ gap: 'var(--space-3)' }}>
        <h3 className="section-title" id="help-run">
          Running it locally
        </h3>
        <p className="muted">Three services work together. Start each in its own terminal:</p>
        <ul className="feature-list">
          <li>
            <span>
              <strong>Backend</strong> (accounts and agents) on port 8000
            </span>
          </li>
          <li>
            <span>
              <strong>VoiceAgent</strong> (speech and replies) on port 8001
            </span>
          </li>
          <li>
            <span>
              <strong>Frontend</strong> (this app) on port 5173
            </span>
          </li>
        </ul>
        <p className="field-hint">The Backend must have its VoiceAgent address configured for the Home page to show the voice service as reachable.</p>
      </section>

      <Alert tone="info" title="What is not available yet">
        Saved conversations, phone numbers, analytics and team management have no backend yet. Their pages say so, and nothing on them is simulated.
      </Alert>

      <Alert tone="info" title="Tools">
        Create HTTP API tools, use approved built-in functions, or connect an application on the Tools page, then attach the tools to an agent in its Tools tab. During a conversation the AI decides when to use an attached, enabled tool; the backend checks and runs it. Actions that change data ask the caller to confirm first. Secrets need TOOLS_ENCRYPTION_KEY in Backend/.env. Running your own code is not supported.
      </Alert>

      <Alert tone="info" title="Workflows">
        A workflow is an ordered list of steps (run a tool, run an approved function, call an API, summarize or extract from the conversation, check a condition) that starts when a call starts or ends, when the agent decides to act, or when you test it. A new workflow stays disabled until you enable it. Call-ended workflows run in the background after the conversation. Steps that change data need a person’s confirmation, so they work with manual and agent-action triggers only. Email, SMS, calendar and CRM actions are not built in: connect your own API with an HTTP API tool.
      </Alert>

      <Alert tone="info" title="Knowledge base">
        Upload PDF, TXT or CSV files or add a public website, then attach the sources to an agent in its studio. During a conversation the agent looks up the most relevant passages and answers from them. This needs GEMINI_API_KEY in Backend/.env (for embeddings) and BACKEND_BASE_URL in VoiceAgent/.env.
      </Alert>

      <Alert tone="warning" title="About voice tests">
        Voice tests use the agent’s saved prompt and knowledge, but not its saved voice settings yet. The voice service has no authentication, so tests only work against a service on your own machine. Your sign-in lasts 30 minutes and is lost when you reload the page; after that, tests keep working but stop using the agent’s knowledge until you sign in again.
      </Alert>
    </div>
  )
}

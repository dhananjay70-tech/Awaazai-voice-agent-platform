import { CalendarCheck } from 'lucide-react'
import { useState } from 'react'
import { appointmentTemplate } from '../../utils/workflows.js'
import Alert from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'

/**
 * Build the appointment workflow from the user's OWN scheduling tools. Nothing is invented: with no HTTP tool for a
 * scheduling service there is nothing to check or book with, so this explains what to configure instead of offering a fake.
 */
export default function AppointmentTemplateDialog({ catalog, agents, tools, onClose, onContinue }) {
  const template = catalog.templates.appointment
  const httpTools = tools.filter((tool) => tool.type === 'http')
  const [agentId, setAgentId] = useState(agents[0]?.id ?? '')
  const [availability, setAvailability] = useState('')
  const [booking, setBooking] = useState('')
  const [field, setField] = useState('available')
  const [problem, setProblem] = useState(null)

  function next(event) {
    event.preventDefault()
    const availabilityTool = httpTools.find((tool) => tool.name === availability)
    const bookingTool = httpTools.find((tool) => tool.name === booking)
    if (!agentId) return setProblem('Choose the agent.')
    if (!availabilityTool || !bookingTool) return setProblem('Choose both tools.')
    if (availabilityTool.id === bookingTool.id) return setProblem('Checking availability and booking need two different tools.')
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(field.trim())) return setProblem('The response field is a plain name such as available.')
    onContinue(appointmentTemplate({ agentId, availabilityTool, bookingTool, availableField: field.trim() }))
  }

  return (
    <Modal title="Appointment booking template" onClose={onClose}>
      <form className="page-stack" style={{ gap: 'var(--space-3)' }} onSubmit={next} noValidate>
        <p>
          The agent collects the details your scheduling service needs, <strong>checks availability with your service</strong>, asks the caller to <strong>confirm</strong>, books only if the service says the slot is free, and tells the caller it is booked only when the
          service confirms it.
        </p>
        {!template.available ? (
          <Alert tone="warning" title="A scheduling service is required">
            {template.requirement} Calendar, email and CRM integrations are not built in: you connect your own scheduling API through HTTP API tools.
          </Alert>
        ) : (
          <>
            <Field as="select" label="Agent" value={agentId} onChange={(event) => setAgentId(event.target.value)}>
              <option value="">Choose an agent…</option>
              {agents.map((agent) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name}
                </option>
              ))}
            </Field>
            <Field as="select" label="Tool that checks availability (read-only)" value={availability} onChange={(event) => setAvailability(event.target.value)}>
              <option value="">Choose a tool…</option>
              {httpTools.map((tool) => (
                <option key={tool.id} value={tool.name}>
                  {tool.name}
                </option>
              ))}
            </Field>
            <Field as="select" label="Tool that creates the booking" value={booking} onChange={(event) => setBooking(event.target.value)}>
              <option value="">Choose a tool…</option>
              {httpTools.map((tool) => (
                <option key={tool.id} value={tool.name}>
                  {tool.name}
                </option>
              ))}
            </Field>
            <Field label="Response field that says the slot is free" value={field} onChange={(event) => setField(event.target.value)} hint="The availability tool’s JSON answer must contain this field as true or false, e.g. {&quot;available&quot;: true}." />
            <p className="field-hint">The workflow’s inputs are exactly the inputs these two tools declare. You can review and change every step before saving.</p>
          </>
        )}
        {problem && (
          <p className="field-error" role="alert">
            {problem}
          </p>
        )}
        <div className="dialog-actions">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {!template.available && (
            <Button to="/tools" onClick={onClose}>
              Open Tools
            </Button>
          )}
          <Button type="submit" variant="primary" icon={CalendarCheck} disabled={!template.available}>
            Continue
          </Button>
        </div>
      </form>
    </Modal>
  )
}

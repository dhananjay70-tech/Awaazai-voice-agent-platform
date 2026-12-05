import { ROLE_LABELS } from '../../utils/workspaces.js'

/** Pick the workspace to work in. Renders nothing while there is only the personal workspace and `alwaysShow` is off. */
export default function WorkspaceSwitcher({ workspaces, active, onSelect, alwaysShow = false }) {
  if (!workspaces || !active || (!alwaysShow && workspaces.length < 2)) return null
  return (
    <label className="conv-date">
      Workspace
      <select className="select" aria-label="Workspace" value={active.id} onChange={(event) => onSelect(event.target.value)}>
        {workspaces.map((w) => (
          <option key={w.id} value={w.id}>
            {w.is_personal ? `${w.name} (personal)` : w.name} · {ROLE_LABELS[w.role]}
          </option>
        ))}
      </select>
    </label>
  )
}

import { useEffect, useId, useRef } from 'react'

/**
 * A modal built on the native <dialog> (focus trap, Escape, focus restore). Mount it only while it is needed; `busy`
 * blocks every way of dismissing it while a request runs. `children` is rendered inside .dialog-body.
 */
export default function Modal({ title, onClose, busy = false, wide = false, children }) {
  const ref = useRef(null)
  const titleId = useId()

  useEffect(() => {
    const dialog = ref.current
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      if (dialog?.open) dialog.close()
    }
  }, [])

  return (
    <dialog
      ref={ref}
      className={`dialog kb-dialog${wide ? ' tool-dialog' : ''}`}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) onClose()
      }}
      onClick={(event) => {
        if (event.target === ref.current && !busy) onClose()
      }}
    >
      <div className="dialog-body">
        <h2 className="dialog-title" id={titleId}>
          {title}
        </h2>
        {children}
      </div>
    </dialog>
  )
}

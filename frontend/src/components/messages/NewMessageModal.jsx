import { useState } from 'react'
import { api } from '../../api/client'
import { MESSAGE_BODY_MAX, MESSAGE_SUBJECT_MAX } from '../../lib/messages'
import TaskPicker from '../board/TaskPicker'
import { inputClass, primaryButton, secondaryButton } from '../board/detail/ui'
import WithPreview from '../MarkdownPreview'
import Modal from '../Modal'
import { ErrorLine } from './parts'
import PeoplePicker from './PeoplePicker'

function Switch({ checked, onChange, labelledBy, describedBy }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      onClick={() => onChange(!checked)}
      className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition ${
        checked ? 'border-series1 bg-series1' : 'border-baseline bg-surface-raised'
      }`}
    >
      <span
        aria-hidden="true"
        className={`absolute top-0.5 h-[1.125rem] w-[1.125rem] rounded-full shadow transition-all ${
          checked ? 'start-[1.4rem] bg-white' : 'start-0.5 bg-ink-muted'
        }`}
      />
    </button>
  )
}

export default function NewMessageModal({ people, user, onClose, onSent }) {
  const [to, setTo] = useState({ everybody: false, chosen: [] })
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')
  const [needsAnswer, setNeedsAnswer] = useState(false)
  const [task, setTask] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const addressed = to.everybody || to.chosen.length > 0
  const ready = addressed && subject.trim() && body.trim()

  function close() {
    if ((subject.trim() || body.trim()) && !window.confirm('Close this window? What you wrote is lost.')) return
    onClose()
  }

  async function submit(event) {
    event.preventDefault()
    if (!ready || busy) return
    setBusy(true)
    setError(null)
    try {
      onSent(
        await api.sendMessage({
          to: to.chosen.map((p) => p.id),
          everybody: to.everybody,
          subject: subject.trim(),
          body: body.trim(),
          needs_answer: needsAnswer,
          task_id: task?.id ?? null,
        }),
      )
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <Modal title="New message" onClose={close} wide>
      <form onSubmit={submit} className="space-y-4">
        <div>
          <label className="block text-sm font-medium" htmlFor="message-to">To</label>
          <PeoplePicker id="message-to" people={people} user={user} {...to} onChange={setTo} />
        </div>
        <div>
          <label className="block text-sm font-medium" htmlFor="message-subject">Subject</label>
          <input
            id="message-subject"
            dir="auto"
            required
            maxLength={MESSAGE_SUBJECT_MAX}
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
            placeholder="One line that says it"
            className={inputClass}
          />
        </div>
        <div>
          <label className="block text-sm font-medium" htmlFor="message-body">Message</label>
          <WithPreview value={body}>
            <textarea
              id="message-body"
              dir="auto"
              rows={7}
              maxLength={MESSAGE_BODY_MAX}
              value={body}
              onChange={(event) => setBody(event.target.value)}
              className={inputClass}
            />
          </WithPreview>
        </div>
        <div className="flex items-start gap-3 rounded-lg border border-hairline px-3 py-2.5">
          <Switch
            checked={needsAnswer}
            onChange={setNeedsAnswer}
            labelledBy="message-needs"
            describedBy="message-needs-help"
          />
          <div className="min-w-0 text-sm">
            <span id="message-needs" className="font-medium">Needs an answer</span>
            <p id="message-needs-help" className="text-xs text-ink-secondary">
              {needsAnswer
                ? 'Each person gets one email, and the message stays marked for them until they answer or you close it.'
                : 'Off: just for information. It shows in the app and sends no email.'}
            </p>
          </div>
        </div>
        <div>
          <label className="mb-1.5 block text-sm font-medium" htmlFor="message-task">Link a task (optional)</label>
          <TaskPicker id="message-task" value={task} onChange={setTask} includeClosed clearLabel="Remove" />
          {task && (
            <p className="mt-1 text-xs text-ink-secondary">
              Decisions about a task stay on the task. Write them there as a comment.
            </p>
          )}
        </div>
        {error && <ErrorLine>{error}</ErrorLine>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          {!addressed && (subject.trim() || body.trim()) && (
            <span className="me-auto text-xs text-ink-secondary">Pick who it goes to.</span>
          )}
          <button type="button" className={secondaryButton} onClick={close}>Cancel</button>
          <button type="submit" className={primaryButton} disabled={busy || !ready}>
            {busy ? 'Sending…' : 'Send'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

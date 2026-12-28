import { useRef, useState } from 'react'
import { isBot } from '../../lib/constants'
import { matchPeople } from '../../lib/messages'

const EVERYBODY = { id: 'everybody' }

function Chip({ label, onRemove }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded-full border border-hairline bg-surface py-0.5 pe-1 ps-2.5 text-sm">
      <span dir="auto" className="min-w-0 truncate">{label}</span>
      <button
        type="button"
        aria-label={`Remove ${label}`}
        onClick={onRemove}
        className="grid h-5 w-5 shrink-0 place-items-center rounded-full text-xs text-ink-secondary hover:bg-surface-raised hover:text-ink"
      >
        ✕
      </button>
    </span>
  )
}

/**
 * Who a message goes to: chips for the people picked, a search box, and
 * "Everybody" on top of the list. Arrow keys move, Enter picks, Backspace in
 * an empty box takes back the last one, Escape closes the list.
 */
export default function PeoplePicker({ id, people: loaded, user, chosen, everybody, onChange }) {
  const people = loaded ?? []
  const inputRef = useRef(null)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  // Nothing is marked until you type or move, so a stray Enter never picks Everybody.
  const [active, setActive] = useState(-1)

  const everyone = people.filter((p) => !isBot(p) && p.id !== user.id)
  const found = matchPeople(people, query, chosen, user.id)
  // Everybody covers the people; a bot still has to be named.
  const rows = everybody ? found.filter(isBot) : found
  const offerAll = !everybody && everyone.length > 1 && 'everybody'.startsWith(query.trim().toLowerCase())
  const options = offerAll ? [EVERYBODY, ...rows] : rows
  const listId = `${id}-list`
  const current = Math.min(active, options.length - 1)

  function pick(option) {
    if (option === EVERYBODY) onChange({ everybody: true, chosen: chosen.filter(isBot) })
    else onChange({ everybody, chosen: [...chosen, option] })
    setQuery('')
    setActive(-1)
    inputRef.current?.focus()
  }

  function onKeyDown(event) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (!open) setOpen(true)
      else if (event.key === 'ArrowDown') setActive(current + 1 < options.length ? current + 1 : 0)
      else setActive(current > 0 ? current - 1 : options.length - 1)
    } else if (event.key === 'Enter') {
      // Enter never sends the form from here.
      event.preventDefault()
      if (open && options[current]) pick(options[current])
    } else if (event.key === 'Escape' && open) {
      // Close the list, not the window around it.
      event.stopPropagation()
      event.nativeEvent.stopImmediatePropagation?.()
      setOpen(false)
    } else if (event.key === 'Backspace' && !query) {
      if (chosen.length) onChange({ everybody, chosen: chosen.slice(0, -1) })
      else if (everybody) onChange({ everybody: false, chosen })
    }
  }

  return (
    <div className="relative">
      <div
        className="mt-1.5 flex flex-wrap items-center gap-1.5 rounded-lg border border-hairline bg-surface-raised px-2 py-1.5 focus-within:border-series1 focus-within:ring-1 focus-within:ring-series1"
        onClick={() => inputRef.current?.focus()}
      >
        {everybody && (
          <Chip label={`Everybody (${everyone.length} people)`} onRemove={() => onChange({ everybody: false, chosen })} />
        )}
        {chosen.map((p) => (
          <Chip key={p.id} label={p.name} onRemove={() => onChange({ everybody, chosen: chosen.filter((c) => c.id !== p.id) })} />
        ))}
        <input
          ref={inputRef}
          id={id}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && options[current] ? `${listId}-${options[current].id}` : undefined}
          dir="auto"
          autoComplete="off"
          value={query}
          placeholder={chosen.length || everybody ? 'Add more' : 'Search by name'}
          onChange={(event) => {
            setQuery(event.target.value)
            setActive(event.target.value.trim() ? 0 : -1)
            setOpen(true)
          }}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          className="min-w-[7rem] flex-1 bg-transparent px-1 py-0.5 text-sm !outline-none"
        />
      </div>
      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-label="People"
          className="absolute inset-x-0 top-full z-10 mt-1 max-h-56 overflow-y-auto rounded-lg border border-hairline bg-surface shadow-lg"
        >
          {options.length === 0 && (
            <li className="px-3 py-2 text-sm text-ink-muted">{!loaded ? 'Loading people…' : query.trim() ? 'Nobody by that name.' : 'Nobody left to add.'}</li>
          )}
          {options.map((p, index) => (
            <li
              key={p.id}
              id={`${listId}-${p.id}`}
              role="option"
              aria-selected={index === current}
              // Mouse down, so the box keeps the focus.
              onMouseDown={(event) => {
                event.preventDefault()
                pick(p)
              }}
              onMouseEnter={() => setActive(index)}
              className={`flex cursor-pointer items-baseline gap-2 px-3 py-2 text-sm ${index === current ? 'bg-surface-raised' : ''}`}
            >
              {p === EVERYBODY ? (
                <>
                  <span className="font-medium">Everybody</span>
                  <span className="text-xs text-ink-muted">all {everyone.length} people with an account today</span>
                </>
              ) : (
                <>
                  <span dir="auto" className="min-w-0 truncate">{p.name}</span>
                  {p.handle && <span dir="ltr" className="shrink-0 text-xs text-ink-muted">@{p.handle}</span>}
                  {isBot(p) && <span className="shrink-0 text-xs text-series2">Bot</span>}
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

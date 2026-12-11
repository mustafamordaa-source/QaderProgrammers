// The agent fleet view on the Claude logins page (admins only). Pure helpers.

// Roles in the order a reader scans them: who writes code, who checks it, who decides.
const ROLE_ORDER = ['worker-be', 'worker-fe', 'reviewer', 'decider', 'video-decider', 'shaper', 'judge']

function roleRank(role) {
  const i = ROLE_ORDER.indexOf(role)
  return i === -1 ? ROLE_ORDER.length : i
}

// [{ server, roles: [{ role, seats: [...] }] }]: servers A to Z, roles in ROLE_ORDER
// then A to Z, seats by name inside each role.
export function groupSeats(seats) {
  const servers = new Map()
  for (const seat of seats || []) {
    const server = seat.server || '?'
    const role = seat.role || '?'
    if (!servers.has(server)) servers.set(server, new Map())
    const roles = servers.get(server)
    if (!roles.has(role)) roles.set(role, [])
    roles.get(role).push(seat)
  }
  return [...servers.keys()].sort().map((server) => ({
    server,
    roles: [...servers.get(server).entries()]
      .sort(([a], [b]) => roleRank(a) - roleRank(b) || a.localeCompare(b))
      .map(([role, list]) => ({ role, seats: [...list].sort((x, y) => String(x.name).localeCompare(String(y.name))) })),
  }))
}

// States the registry reports: run (a model process), up (session open), timer,
// cron, off, ABSENT (an always-on seat that is missing), ? (no live data).
export function stateTone(state) {
  if (state === 'run') return 'good'
  if (state === 'ABSENT') return 'critical'
  if (state === '?') return 'warning'
  return 'muted'
}

// A seat's mode carries "(park)" when the fleet mode does not list it.
export function isParked(mode) {
  return typeof mode === 'string' && mode.endsWith('(park)')
}

// The short label a claimed task shows to admins: "worker-be · default".
export function seatLine(seat) {
  if (!seat) return ''
  return [seat.role, seat.mode].filter(Boolean).join(' · ')
}

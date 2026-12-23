// The one way the page writes days and times: the browser's own clock, and the same day words everywhere.

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const STAMP = /\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?/g;

// Unix seconds, a Date, or the server's 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM[:SS]'.
const toDate = (x) => (x instanceof Date ? x
  : typeof x === 'number' ? new Date(x * 1000)
    : new Date(x.length === 10 ? `${x}T00:00` : x.replace(' ', 'T')));

export const clockText = (x) => toDate(x).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });

export function dayName(x, now = new Date()) {
  const d = toDate(x);
  const midnight = (v) => Date.UTC(v.getFullYear(), v.getMonth(), v.getDate());
  const n = Math.round((midnight(d) - midnight(now)) / 864e5);
  if (n === 0) return 'today';
  if (n === 1) return 'tomorrow';
  if (n === -1) return 'yesterday';
  if (Math.abs(n) < 7) return DAYS[d.getDay()];
  const year = d.getFullYear() === now.getFullYear() ? '' : ` ${d.getFullYear()}`;
  return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}${year}`;
}

export const whenText = (x, now) => `${dayName(x, now)} ${clockText(x)}`;

// A stored stamp with a time in it, or whatever else was stored, unchanged.
export const stampText = (s) => String(s || '').replace(STAMP, (m) => whenText(m));

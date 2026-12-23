// node tests/when.test.mjs
import assert from 'node:assert/strict';
import { clockText, dayName, whenText, stampText } from '../app/static/js/when.js';

const now = new Date(2026, 11, 23, 21, 0);
assert.equal(dayName('2026-12-23 23:59', now), 'today');
assert.equal(dayName('2026-12-24 00:10', now), 'tomorrow');
assert.equal(dayName('2026-12-22', now), 'yesterday');
assert.equal(dayName('2026-12-29 08:00', now), 'Tue');
assert.equal(dayName('2026-12-30 08:00', now), 'Wed 30 Dec');
assert.equal(dayName('2027-01-02 08:00', now), 'Sat 2 Jan 2027');
assert.equal(dayName(new Date(2026, 11, 24, 3, 25).getTime() / 1000, now), 'tomorrow');

const clock = new Date(2026, 11, 24, 1, 36).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
assert.equal(clockText('2026-12-24 01:36:12'), clock);
assert.equal(whenText('2026-12-24T01:36', now), `tomorrow ${clock}`);
assert.equal(stampText('Printer finished it 2026-12-24 01:36: a.gcode'), `Printer finished it ${whenText('2026-12-24 01:36')}: a.gcode`);
assert.equal(stampText('by hand'), 'by hand');
assert.equal(stampText(undefined), '');
console.log('when: ok');

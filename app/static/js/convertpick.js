// The spool the user picks for a colour in "Convert for my printer". No DOM: also runs in tests.

export function pickSpool(row, id, spools) {
  if (!id) {
    row.spool = null;
    row.hex = row.origHex;
    row.reason = 'keeping original colour';
    return true;
  }
  const sp = spools.find((s) => String(s.id) === id);
  if (!sp) return false;
  row.spool = sp;
  row.hex = sp.hex || row.origHex;
  row.reason = 'chosen by you';
  return true;
}

// Choosing other plates or another printer asks the server again: what the user picked stays, not its proposal.
export function keepPicks(picks, row, spools) {
  if (picks.has(row.slot)) pickSpool(row, picks.get(row.slot), spools);
}

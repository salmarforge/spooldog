// The one meaning of "how many are queued": items not printed yet and not parked, the one on the printer included.
export const toPrint = (items) => (items || []).filter((it) => it.status !== 'printed' && !it.wont_print);

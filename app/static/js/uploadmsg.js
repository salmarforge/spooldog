// What Home says around an upload: it offers a choice of place only when there is one.

export function uploadedMessage({ count, name, skipped = 0, filer = false, categories = 0 }) {
  const one = count === 1;
  const added = `Added ${one ? name : count + ' files'}${skipped ? ` (${skipped} skipped: not a model)` : ''}.`;
  const where = `${one ? 'It is' : 'They are'} under New uploads`;
  if (filer) return `${added} ${where} and, when ${one ? 'its place is' : 'their places are'} clear, ${one ? 'is' : 'are'} filed within about 3 minutes.`;
  if (categories) return `${added} ${where}: pick where ${one ? 'it goes' : 'they go'} there.`;
  return `${added} ${where} on Home. To sort ${one ? 'it' : 'them'}, add a category in Setup.`;
}

// The welcome's counts come from the index, which is a few seconds behind the files the page already lists.
export const saysEmptyWrongly = (counts, listed) => !counts.indexing && !counts.models && !counts.loose && listed > 0;

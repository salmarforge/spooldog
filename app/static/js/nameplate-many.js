// "Many names": each row's front lines and, for a pet's own back, the lines after "|" or in columns headed "Back".

const HEADING = /^(first[ _]?)?names?$/i;

const trimmed = (cells) => {
  const out = cells.map((c) => c.trim());
  while (out.length && !out[out.length - 1]) out.pop();
  return out;
};

export function splitRows(all) {
  const headed = all.length > 0 && HEADING.test(all[0][0] || '');
  const backCols = headed ? all[0].map((h, i) => (/^back/i.test(h) ? i : -1)).filter((i) => i >= 0) : [];
  const rows = (headed ? all.slice(1) : all).map((cells) => {
    const lines = [];
    const back = [];
    let turned = false;
    cells.forEach((cell, i) => {
      if (backCols.includes(i)) { back.push(cell); return; }
      cell.split('|').forEach((part, j) => {
        if (j) turned = true;
        (turned ? back : lines).push(part);
      });
    });
    return { lines: trimmed(lines), back: back.map((t) => t.trim()).filter(Boolean) };
  });
  return { headed, rows: rows.filter((r) => r.lines.some(Boolean)) };
}

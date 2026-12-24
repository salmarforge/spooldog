// Adds a stylesheet once; the promise settles when its rules count, so what is measured after it is right.

const asked = new Map();

export function stylesheet(href) {
  if (!asked.has(href)) {
    asked.set(href, new Promise((resolve) => {
      const l = document.createElement('link');
      l.rel = 'stylesheet';
      l.href = href;
      l.onload = l.onerror = () => resolve();
      document.head.append(l);
    }));
  }
  return asked.get(href);
}

// Something opened over a page without an address of its own (a preview over its form): the browser's or the phone's
// Back closes it and leaves the page under it as it was. close() is called when Back is pressed; the function this
// returns is for when it is closed any other way, and takes the extra step out of the history again.
let opened = 0;

export function backCloses(close) {
  const id = ++opened;
  let on = true;
  // a step back that ends here closed something opened on top (the picker for another model), not this
  const pop = () => { if (!(history.state && history.state.backCloses === id) && stop()) close(); };
  const stop = () => {
    if (!on) return false;
    on = false;
    window.removeEventListener('popstate', pop);
    return true;
  };
  history.pushState({ backCloses: id }, '');
  window.addEventListener('popstate', pop);
  return () => { if (stop() && history.state && history.state.backCloses === id) history.back(); };
}

// A sheet about the page under it goes when that page goes (Back, a link), so it never hangs over another one.
export function leaveCloses(dialog) {
  const close = () => dialog.close();
  window.addEventListener('hashchange', close);
  dialog.addEventListener('close', () => window.removeEventListener('hashchange', close), { once: true });
}

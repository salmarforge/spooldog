// Something opened over a page without an address of its own (a preview over its form): the browser's or the phone's
// Back closes it and leaves the page under it as it was. close() is called when Back is pressed; the function this
// returns is for when it is closed any other way, and takes the extra step out of the history again.
let opened = 0;

export function backCloses(close) {
  const id = ++opened;
  let on = true;
  const pop = () => { if (stop()) close(); };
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

// Small pictures, a few at a time. A browser opens about six connections to a site, and a picture that is drawn for
// the first time holds one for seconds: with all of them taken, the next folder or search waited behind the pictures
// of the page before.

const AT_ONCE = 3;
const urls = new WeakMap();          // img -> its address, until it is asked for
const waiting = new Set();           // near the screen, not asked for yet
const loading = new Set();
let near = null;

function stop(im) {                  // its page is gone: give the connection back; seen again, it loads again
  loading.delete(im);
  urls.set(im, im.src);
  im.removeAttribute('src');
  near.observe(im);
}

function next() {
  for (const im of loading) if (!im.isConnected) stop(im);
  for (const im of waiting) {
    if (loading.size >= AT_ONCE) return;
    waiting.delete(im);
    if (!im.isConnected) continue;
    near.unobserve(im);
    loading.add(im);
    im.src = urls.get(im);
  }
}

// Sets im.src when the picture comes near the screen and it is its turn.
export function loadPicture(im, url) {
  near ||= new IntersectionObserver((seen) => {
    for (const x of seen) {
      if (x.isIntersecting) waiting.add(x.target);
      else waiting.delete(x.target);
    }
    next();
  }, { rootMargin: '600px' });
  const done = () => { if (loading.delete(im)) next(); };
  im.addEventListener('load', done);
  im.addEventListener('error', done);
  urls.set(im, url);
  near.observe(im);
}

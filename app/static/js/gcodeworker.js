// Streams a G-code file through the parser off the main thread; the view ends the worker to stop it.
import { GcodeParser, TooBig } from './gcodeparse.js';

self.onmessage = async ({ data: { url, limit, maxBytes } }) => {
  try {
    const r = await fetch(url);
    if (!r.ok) throw new TooBig('The file could not be read.');
    const size = Number(r.headers.get('Content-Length')) || 0;
    if (size > maxBytes) {
      throw new TooBig(`This file is ${Math.round(size / 1e6)} MB, too big to read on this device (up to ${Math.round(maxBytes / 1e6)} MB).`);
    }
    const parser = new GcodeParser({ limit });
    const reader = r.body.getReader();
    let got = 0;
    let told = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parser.feed(value);
      got += value.length;
      if (size && performance.now() - told > 150) {
        told = performance.now();
        self.postMessage({ progress: got / size });
      }
    }
    const result = parser.finish();
    self.postMessage({ result }, [result.pos.buffer, result.meta.buffer, result.travel.buffer,
      result.layerStart.buffer, result.travelStart.buffer, result.layerZ.buffer]);
  } catch (e) {
    self.postMessage({ error: e instanceof TooBig ? e.message : 'This file could not be shown on this device.' });
  }
};

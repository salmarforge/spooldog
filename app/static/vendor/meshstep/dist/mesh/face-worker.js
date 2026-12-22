var __rewriteRelativeImportExtension = (this && this.__rewriteRelativeImportExtension) || function (path, preserveJsx) {
    if (typeof path === "string" && /^\.\.?\//.test(path)) {
        return path.replace(/\.(tsx)$|((?:\.d)?)((?:\.[^./]+?)?)\.([cm]?)ts$/i, function (m, tsx, d, ext, cm) {
            return tsx ? preserveJsx ? ".jsx" : ".js" : d && (!ext || !cm) ? m : (d + ext + "." + cm.toLowerCase() + "js");
        });
    }
    return path;
};
// SPDX-License-Identifier: AGPL-3.0-only
// meshStep — worker script of the parallel import (`meshstep/worker`): answers the pool's
// messages (face-serve.ts). Runs as a Node worker thread and as a browser module worker.
import { serveWorkerMessage } from "./face-serve.js";
if (typeof process !== "undefined" && !!process.versions?.node) {
    // The specifier is a variable so that a browser bundler does not try to resolve it.
    const spec = "node:worker_threads";
    void import(__rewriteRelativeImportExtension(/* @vite-ignore */ /* webpackIgnore: true */ spec)).then((wt) => {
        const port = wt.parentPort;
        if (!port)
            return; // imported outside a worker: nothing to serve
        port.on("message", (m) => serveWorkerMessage(m, (r, t) => port.postMessage(r, t)));
    });
}
else {
    const scope = globalThis;
    scope.onmessage = (ev) => serveWorkerMessage(ev.data, (r, t) => scope.postMessage(r, t ?? []));
}
//# sourceMappingURL=face-worker.js.map
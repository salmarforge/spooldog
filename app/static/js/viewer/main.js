// The 3D model viewer, put together from its parts. Loaded by ../viewer.js, which is what the site imports.
// AR, compare and measure are not imported here: they load when first used.

import { wire as wireOpen } from './open.js';
import { wire as wireMenu } from './menu.js';
import { wire as wireCut } from './cut.js';
import { wire as wirePanels } from './panels.js';
import { wire as wireQueuePane } from './queue-pane.js';
import { wire as wireEstimate } from './estimate.js';
import { wire as wireSize } from './size.js';
import { wire as wireDelete } from './delete.js';
import { wire as wirePhotos } from './photos.js';
import { wire as wireLoad } from './load.js';
import { wire as wirePlates } from './plates.js';

export { getActiveModel, hasOpenPanel, shownModel } from './state.js';
export { handleViewerEscape, handleViewerKey } from './menu.js';
export { resize } from './scene.js';
export { openViewer, closeViewer, stepModel } from './open.js';
export { openPanel } from './panels.js';
export { addRefs, addVersion } from './photos.js';
export { prefetchMesh } from './load.js';

export function initViewer() {
  wireOpen();
  wireMenu();
  wireCut();
  wirePanels();
  wireQueuePane();
  wireEstimate();
  wireSize();
  wireDelete();
  wirePhotos();
  wireLoad();
  wirePlates();
}

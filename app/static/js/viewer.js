// The 3D model viewer. Its parts are in viewer/; this is what the rest of the site imports.
// AR, compare and measure are not imported here: they load when first used.

import { wire as wireOpen } from './viewer/open.js';
import { wire as wireMenu } from './viewer/menu.js';
import { wire as wireCut } from './viewer/cut.js';
import { wire as wirePanels } from './viewer/panels.js';
import { wire as wireQueuePane } from './viewer/queue-pane.js';
import { wire as wireEstimate } from './viewer/estimate.js';
import { wire as wireSize } from './viewer/size.js';
import { wire as wireDelete } from './viewer/delete.js';
import { wire as wirePhotos } from './viewer/photos.js';
import { wire as wireLoad } from './viewer/load.js';

export { getActiveModel, hasOpenPanel, shownModel } from './viewer/state.js';
export { handleViewerEscape, handleViewerKey } from './viewer/menu.js';
export { resize } from './viewer/scene.js';
export { openViewer, closeViewer, stepModel } from './viewer/open.js';
export { openPanel } from './viewer/panels.js';
export { addRefs, addVersion } from './viewer/photos.js';
export { prefetchMesh } from './viewer/load.js';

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
}

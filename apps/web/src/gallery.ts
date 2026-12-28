import { createGalleryPage } from './features/datasets/page.js';
import { createVersionPage } from './features/versioning/page.js';
import type { GalleryRoute } from './router.js';
const versions = createVersionPage(document.getElementById('datasetWorkspace')!);
const page = createGalleryPage(
  document.getElementById('datasetWorkspace') as HTMLElement,
  document.getElementById('gallery-dialog') as HTMLDialogElement,
);
export const renderGallery = (route: GalleryRoute) =>
  route.versionView ? versions.render(route.datasetId, route.versionView) : page.render(route);
export function stopGallery() {
  page.stop();
  versions.stop();
}

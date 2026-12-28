import { createSemanticCaptionPage } from './features/semantic-caption/page.js';
const page = createSemanticCaptionPage(
  document.getElementById('semanticCaptionWorkspace') as HTMLElement,
  document.getElementById('semantic-caption-dialog') as HTMLDialogElement,
);
export const renderSemanticCaption = page.render;
export const stopSemanticCaption = page.stop;

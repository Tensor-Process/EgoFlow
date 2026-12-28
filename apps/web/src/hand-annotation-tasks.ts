import { createHandAnnotationPage } from './features/hand-annotation/page.js';
const page = createHandAnnotationPage(
  document.getElementById('handAnnotationWorkspace') as HTMLElement,
  document.getElementById('hand-task-dialog') as HTMLDialogElement,
);
export const renderHandAnnotation = page.render;
export const stopHandAnnotation = page.stop;
export { handTaskSummary } from './features/hand-annotation/summary.js';
export type { HandTask } from './features/hand-annotation/types.js';

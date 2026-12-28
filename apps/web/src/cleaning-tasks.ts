import { createCleaningPage } from './features/cleaning/page.js';
const page = createCleaningPage(
  document.getElementById('cleaningTasksWorkspace') as HTMLElement,
  document.getElementById('cleaning-task-dialog') as HTMLDialogElement,
);
export const renderCleaning = page.render;
export const stopCleaning = page.stop;

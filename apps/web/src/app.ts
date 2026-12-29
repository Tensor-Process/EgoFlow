import { setupLanguage, translate, msg, setAttr, setText } from './shared/format.js';
import { renderCleaning, stopCleaning } from './cleaning-tasks.js';
import { renderGallery, stopGallery } from './gallery.js';
import { renderHandAnnotation, stopHandAnnotation } from './hand-annotation-tasks.js';
import { renderModelRuntime, stopModelRuntime } from './model-runtime.js';
import { parseRoute, type AppRoute } from './router.js';
import { renderSemanticCaption, stopSemanticCaption } from './semantic-caption-tasks.js';

type PageRoute = Exclude<AppRoute, { page: 'redirect' }>;

const workspaces = {
  datasets: { id: 'datasetWorkspace', title: msg('数据管理') },
  cleaning: { id: 'cleaningTasksWorkspace', title: msg('数据清洗') },
  hand: { id: 'handAnnotationWorkspace', title: msg('手部标注') },
  semantic: { id: 'semanticCaptionWorkspace', title: msg('语义标注') },
  models: { id: 'modelRuntimeWorkspace', title: msg('模型管理') },
};

function setupSidebar(): void {
  const shell = document.getElementById('workbench-shell')!;
  const toggle = document.getElementById('sidebar-toggle')!;
  const shade = document.getElementById('sidebar-shade')!;
  const main = document.getElementById('workbench-main')!;
  const narrow = window.matchMedia?.('(max-width: 800px)');
  const preference = 'egoflow.sidebar.compact';
  let desktopCompact = false;
  let drawerOpen = false;

  try {
    desktopCompact = window.localStorage.getItem(preference) === 'true';
  } catch {
    // Storage may be disabled. Keep the preference for this page only.
  }

  function syncSidebar(): void {
    const compact = narrow?.matches ? !drawerOpen : desktopCompact;
    shell.classList.toggle('ef-compact', compact);
    shell.classList.toggle('ef-drawer', drawerOpen);
    shade.hidden = !drawerOpen;
    main.inert = drawerOpen;
    const label = compact ? msg('展开导航栏') : msg('收起导航栏');
    setAttr(toggle, 'title', label);
    setAttr(toggle, 'aria-label', label);
    toggle.setAttribute('aria-expanded', String(!compact));
  }

  function closeDrawer(): void {
    if (!drawerOpen) return;
    drawerOpen = false;
    syncSidebar();
    toggle.focus();
  }

  toggle.onclick = () => {
    if (narrow?.matches) {
      drawerOpen = !drawerOpen;
    } else {
      desktopCompact = !desktopCompact;
      try {
        window.localStorage.setItem(preference, String(desktopCompact));
      } catch {
        // The toggle also works without persistent storage.
      }
    }
    syncSidebar();
  };
  shade.onclick = closeDrawer;
  document.getElementById('sidebar-nav')!.addEventListener('click', (event) => {
    if (
      event.target instanceof Element &&
      event.target.closest('.ef-nav:not(#nav-annotation), .ef-subnav')
    ) {
      closeDrawer();
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeDrawer();
  });
  window.addEventListener('hashchange', closeDrawer);
  narrow?.addEventListener('change', () => {
    drawerOpen = false;
    syncSidebar();
  });
  syncSidebar();
}

function stopPages(): void {
  stopGallery();
  stopCleaning();
  stopHandAnnotation();
  stopSemanticCaption();
  stopModelRuntime();
}

function selectNavigation(id: string, selected: boolean): void {
  const node = document.getElementById(id)!;
  node.classList.toggle('ef-active', selected);
  if (selected) node.setAttribute('aria-current', 'page');
  else node.removeAttribute('aria-current');
}

function updateNavigation(route: PageRoute): void {
  const shell = document.getElementById('workbench-shell')!;
  shell.classList.toggle('ef-dataset-home', route.page === 'datasets' && route.view === 'list');
  shell.classList.toggle(
    'ef-dataset-setup',
    route.page === 'datasets' && (route.view === 'create' || route.view === 'import'),
  );
  const taskPage = route.page === 'cleaning' || route.page === 'hand' || route.page === 'semantic';
  shell.classList.toggle('ef-task-create', taskPage && route.view === 'create');
  shell.classList.toggle('ef-task-list', taskPage && route.view === 'list');
  shell.classList.toggle('ef-model-runtime', route.page === 'models');
  shell.classList.toggle(
    'ef-dataset-browser',
    route.page === 'datasets' &&
      ['samples', 'history', 'branches', 'releases'].includes(route.versionView ?? ''),
  );
  const handTaskSelected = route.page === 'datasets' && !!route.handTaskId;
  shell.classList.toggle(
    'ef-hand-samples',
    handTaskSelected && route.view === 'details' && !route.versionView,
  );
  const annotationSelected = route.page === 'hand' || route.page === 'semantic' || handTaskSelected;

  for (const [page, workspace] of Object.entries(workspaces)) {
    document.getElementById(workspace.id)!.hidden = page !== route.page;
  }
  selectNavigation('nav-datasets', route.page === 'datasets' && !handTaskSelected);
  selectNavigation('nav-cleaning', route.page === 'cleaning');
  selectNavigation('nav-models', route.page === 'models');
  selectNavigation('nav-hand', route.page === 'hand' || handTaskSelected);
  selectNavigation('nav-semantic', route.page === 'semantic');

  const annotationNav = document.getElementById('nav-annotation')!;
  annotationNav.classList.toggle('ef-active', annotationSelected);
  annotationNav.removeAttribute('aria-current');
  if (annotationSelected) {
    document.getElementById('annotation-subnav')!.hidden = false;
    annotationNav.setAttribute('aria-expanded', 'true');
  }

  const title = workspaces[route.page].title;
  setText(document.getElementById('workspace-title')!, title);
  document.title = `EgoFlow · ${translate(title)}`;
}

async function renderRoute(): Promise<void> {
  stopPages();
  const route = parseRoute(location.hash);
  if (route.page === 'redirect') {
    location.replace(route.hash);
    return;
  }
  updateNavigation(route);

  switch (route.page) {
    case 'datasets':
      await renderGallery(route);
      return;
    case 'cleaning':
      await renderCleaning(route.view === 'create');
      return;
    case 'hand':
      await renderHandAnnotation(route.view === 'create');
      return;
    case 'semantic':
      await renderSemanticCaption(route.view, route.taskId);
      return;
    case 'models':
      await renderModelRuntime();
      return;
  }
}

setupLanguage();
setupSidebar();
for (const page of ['datasets', 'cleaning', 'models']) {
  document.getElementById(`nav-${page}`)!.onclick = () => {
    location.hash = `/${page}`;
  };
}
document.getElementById('nav-annotation')!.onclick = () => {
  const group = document.getElementById('annotation-subnav')!;
  group.hidden = !group.hidden;
  document.getElementById('nav-annotation')!.setAttribute('aria-expanded', String(!group.hidden));
};
window.addEventListener('hashchange', () => void renderRoute());
void renderRoute();

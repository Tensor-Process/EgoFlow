export type GalleryRoute = {
  page: 'datasets';
  view: 'list' | 'create' | 'import' | 'details';
  datasetId: string;
  version: number;
  handTaskId: string;
  completedOnly?: boolean;
  versionView?: string;
};

export type AppRoute =
  | GalleryRoute
  | { page: 'cleaning' | 'hand'; view: 'list' | 'create' }
  | { page: 'semantic'; view: 'list' | 'create' | 'preview'; taskId: string }
  | { page: 'models' }
  | { page: 'redirect'; hash: string };

export function parseRoute(hash: string): AppRoute {
  const [pathname, search = ''] = (hash.replace(/^#/, '') || '/datasets').split('?');
  const path = pathname.split('/').filter(Boolean);

  if (path[0] === 'models') return { page: 'models' };
  if (path[0] === 'cleaning') {
    return { page: 'cleaning', view: path[1] === 'create' ? 'create' : 'list' };
  }
  if (path[0] === 'annotation') {
    if (!path[1]) return { page: 'redirect', hash: '#/annotation/semantic' };
    if (path[1] === 'hand') {
      return { page: 'hand', view: path[2] === 'create' ? 'create' : 'list' };
    }
    return {
      page: 'semantic',
      view: path[2] === 'create' ? 'create' : path[2] === 'tasks' && path[3] ? 'preview' : 'list',
      taskId: path[3] || '',
    };
  }
  const params = new URLSearchParams(search);
  const handTaskId = params.get('hand_task_id') || '';
  return {
    page: 'datasets',
    view: !path[1]
      ? 'list'
      : path[1] === 'create'
        ? 'create'
        : path[2] === 'import'
          ? 'import'
          : 'details',
    ...(['samples', 'timeline', 'history', 'branches', 'releases', 'diff', 'merge'].includes(
      path[2],
    )
      ? { versionView: path[2] }
      : {}),
    datasetId: path[1] || '',
    version: path[2] === 'versions' ? Number(path[3]) : 1,
    handTaskId,
    ...(handTaskId && params.get('completed_only') === '1' ? { completedOnly: true } : {}),
  };
}

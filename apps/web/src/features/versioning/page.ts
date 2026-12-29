import { msg, t, setHtml, setText, setAttr } from '../../shared/format.js';
import { applyToParent } from './actions.js';
import { openExports } from './exports.js';
import { icon } from '../datasets/player.js';
import { openTimeline } from '../timeline/page.js';
import { openCommand, submitCommand } from './commands.js';
import { requestJson } from '../../shared/api.js';
import {
  Workspace,
  branchSelect,
  snapshotSelect,
  button,
  esc,
  link,
  target,
  sampleKey,
  episodeCount,
  loadEpisodePage,
  type EpisodePage,
  type History,
  type Item,
  type Plan,
  type Delta,
} from './model.js';
import {
  branchActions,
  branches,
  historyActions,
  inspector,
  mountHistory,
  releaseActions,
  releases,
} from './history.js';
import {
  attachMedia,
  diffView,
  media,
  actionView,
  episodeActions,
  episodeView,
} from './samples.js';
import { estimate, mergeBody, mergeView } from './merge.js';

export function createVersionPage(root: HTMLElement) {
  let active: AbortController | undefined;
  function stop() {
    active?.abort();
    active = undefined;
  }
  async function render(dataset: string, view: string) {
    stop();
    active = new AbortController();
    const { signal } = active;
    const query = new URLSearchParams(location.hash.split('?')[1]);
    setHtml(root, `<p>${msg('正在读取版本历史…')}</p>`);
    try {
      const data = await requestJson<History>(
        '/api/datasets/' + encodeURIComponent(dataset) + '/history',
        { signal },
      );
      if (signal.aborted) return;
      if (!data.snapshots.length) throw new Error(msg('数据集尚未完成导入'));
      const w = new Workspace(data, signal, query);
      if (view === 'timeline') {
        root.innerHTML = '';
        openTimeline({
          history: data,
          sid: w.selected.id,
          branchId: w.branch.id,
          signal,
          index: Number(query.get('index')),
        });
        return;
      }
      const task = data.tasks.find((t) => t.task_id === query.get('task'));
      if (task?.result_id) {
        query.set('snapshot', task.result_id);
        query.set('branch', task.branch_id);
        view = 'samples';
      }
      await mount(w, view, root, () => render(dataset, view));
    } catch (e) {
      if (!signal.aborted)
        setHtml(
          root,
          /* HTML */ `<div class="vm">
            <p role="alert">${esc(e instanceof Error ? e.message : e)}</p>
            ${link('#/datasets', msg('返回数据管理'))}
          </div>`,
        );
    }
  }
  return { render, stop };
}

async function mount(w: Workspace, view: string, root: HTMLElement, reload: () => Promise<void>) {
  const { signal, query } = w;
  const manage = w.selected.action_count && query.get('manage') === 'actions';
  const tabs: Record<string, [string, string, ((w: Workspace) => string)?]> = {
    samples: [msg('样本浏览'), 'play-btn', manage ? undefined : episodeActions],
    history: [msg('版本历史'), 'clock', historyActions],
    branches: [msg('分支管理'), 'diagram-2', branchActions],
    releases: [msg('发布版本'), 'box', releaseActions],
  };
  const tabActions = tabs[view]?.[2];
  const active = tabs[view] ? view : 'history';
  const navigation = Object.entries(tabs)
    .map(
      ([key, [name, symbol]]) =>
        `<a class="tab ${active === key ? 'active' : ''}" href="${esc(w.url(key))}" ${active === key ? 'aria-current="page"' : ''}>${tabActions ? icon(symbol) : ''}${name}</a>`,
    )
    .join('');
  setHtml(
    root,
    /* HTML */ `<div class="vm ${tabActions ? 'episode-browser' : ''}">
      <div class="bt mb">
        <div class="row">
          ${link(
            '#/datasets',
            tabActions ? icon('arrow-left') + msg('数据管理') : msg('← 数据管理'),
          )}
          /
          <h1>${esc(w.data.name)}</h1>
        </div>
        ${tabActions
          ? ''
          : `<div class="row">${branchSelect(w)}${view === 'samples' ? snapshotSelect(w) : ''}</div>`}
      </div>
      <div class="tabs">${navigation} ${tabActions?.(w) ?? ''}</div>
      <p class="error" role="alert" hidden></p>
      <div data-body></div>
      <dialog class="vm" aria-label="${msg('版本操作')}"></dialog>
    </div>`,
  );
  const body = root.querySelector<HTMLElement>('[data-body]')!;
  const dialog = root.querySelector('dialog')!;
  const edits = new Map<string, string>();
  const pageSize = manage ? 12 : 24;
  let episodes: EpisodePage;
  let page = 0,
    items: Item[] = [],
    selected: Item | undefined;
  const left = query.get('left') || w.selected.id,
    right = query.get('right') || w.branch.head_id;
  let deltas: Delta[] = [],
    plan: Plan | undefined;
  let animation: AbortController | undefined, modalMedia: AbortController | undefined;
  let busy = false,
    estimateId = 0;
  window.addEventListener(
    'beforeunload',
    (e) => {
      if (edits.size) {
        e.preventDefault();
        e.returnValue = true;
      }
    },
    { signal },
  );
  const changed = () => {
    if (edits.size) return confirm(t('尚有未提交的语义修订，确定放弃吗？'));
    return true;
  };
  const close = () => {
    modalMedia?.abort();
    dialog.close();
    dialog.innerHTML = '';
  };
  signal.addEventListener(
    'abort',
    () => {
      animation?.abort();
      close();
    },
    { once: true },
  );
  dialog.addEventListener(
    'close',
    () => {
      if (!dialog.open) modalMedia?.abort();
    },
    { signal },
  );
  function report(e: unknown) {
    if (signal.aborted) return;
    const error = (dialog.open ? dialog : root).querySelector<HTMLElement>('.error')!;
    error.hidden = false;
    setText(error, e instanceof Error ? e.message : String(e));
    error.scrollIntoView({ block: 'nearest' });
  }
  function show(title: string, content: string, wide = false) {
    if (signal.aborted) return;
    modalMedia?.abort();
    modalMedia = new AbortController();
    dialog.classList.toggle('wide', wide);
    setAttr(dialog, 'aria-label', title ? msg('版本操作') : msg('训练导出'));
    setHtml(
      dialog,
      title
        ? /* HTML */ `<div class="bt mb">
              <h2>${title}</h2>
              ${button(msg('关闭'), 'close')}
            </div>
            <p class="error" role="alert" hidden></p>
            ${content}`
        : content,
    );
    if (!dialog.open) dialog.showModal();
    attachMedia(dialog, modalMedia.signal);
  }
  function drawSamples() {
    animation?.abort();
    animation = new AbortController();
    setHtml(
      body,
      manage
        ? actionView(w, items, selected, page, edits)
        : episodeView(w, episodes, page, pageSize),
    );
    attachMedia(body, animation.signal);
  }
  async function loadSamples(withinPage = 0): Promise<void> {
    const s = w.selected;
    const offset = page * pageSize;
    if (manage) {
      items = await w.request<Item[]>(
        `/snapshots/${s.id}/samples?offset=${offset}&limit=${pageSize}`,
      );
    } else {
      episodes = await loadEpisodePage(w.api, s, offset, pageSize, signal);
      items = episodes.items;
    }
    if (signal.aborted) return;
    if (page && !items.length) {
      page = 0;
      return loadSamples();
    }
    selected = items[withinPage] ?? items[0];
    drawSamples();
  }
  async function showEstimate() {
    const slot = body.querySelector<HTMLElement>('[data-estimate]');
    if (!slot) return;
    const id = ++estimateId;
    try {
      const p = await w.request<Plan>('/merge-preview', {
        ...mergeBody(body.querySelector('form')!),
        ...target(w.branch),
        request_id: crypto.randomUUID(),
      });
      if (id === estimateId)
        setHtml(
          slot,
          estimate(p) +
            (p.base_id ? `<small>${msg('共同祖先')} ` + w.label(p.base_id) + '</small>' : ''),
        );
    } catch (e) {
      if (id === estimateId) setText(slot, e instanceof Error ? e.message : msg('无法预览'));
    }
  }
  function go(next: string, params: Record<string, string> = {}) {
    if (signal.aborted) return;
    const url = w.url(next, params);
    if (location.hash === url) void reload();
    else location.hash = url;
  }
  async function action(cmd: string, id: string) {
    switch (cmd) {
      case 'close':
        close();
        break;
      case 'export':
        await openExports(w, id, dialog, show);
        break;
      case 'inspect':
        show(msg('快照详情'), inspector(w, w.get(id)));
        break;
      case 'branch':
      case 'rename':
      case 'archive':
      case 'release-export':
      case 'release':
      case 'edit':
      case 'restore':
        await openCommand(w, cmd, id, edits.size, show);
        break;
      case 'remove-action':
      case 'apply-parent': {
        if (!selected?.action_id) return;
        if (edits.size) throw new Error(msg('请先提交或撤销本页的语义修订'));
        if (cmd === 'apply-parent') {
          const result = await applyToParent(
            w,
            selected,
            body.querySelector<HTMLSelectElement>('[data-parent]')!.value,
          );
          if (result) go('timeline', result);
        } else if (
          confirm(t('在当前分支生成新快照并移除此动作？原快照、视频和父任务区间将保留。'))
        ) {
          const result = await w.request<{ snapshot_id: string }>('/remove-actions', {
            ...target(w.branch),
            request_id: crypto.randomUUID(),
            message: '移除动作样本',
            action_ids: [selected.action_id],
          });
          go('samples', { snapshot: result.snapshot_id, manage: 'actions' });
        }
        break;
      }
      case 'episode':
        go('timeline', { snapshot: w.selected.id, index: id });
        break;
      case 'select':
        selected = items.find((i) => sampleKey(i) === id);
        drawSamples();
        break;
      case 'next':
      case 'prev':
        page += cmd === 'next' ? 1 : -1;
        await loadSamples();
        break;
      case 'compare': {
        const [r, l] = Array.from(
          body.querySelectorAll<HTMLInputElement>('[data-compare]:checked'),
        ).map((v) => v.dataset.compare!);
        go('diff', { left: l, right: r });
        break;
      }
      case 'filter':
        setHtml(body, diffView(w, left, right, deltas, id));
        break;
      case 'refresh-diff':
        go('diff', {
          left: body.querySelector<HTMLSelectElement>('[data-left]')!.value,
          right: body.querySelector<HTMLSelectElement>('[data-right]')!.value,
        });
        break;
      case 'detail': {
        const a = plan?.spec.snapshot_id || left,
          b = plan?.spec.source_id || right;
        const [before, after] = await Promise.all([w.byStream(a, id), w.byStream(b, id)]);
        show(
          msg('样本差异 · 同步回放'),
          /* HTML */ `<div class="two">
            <div>
              <h2>${plan ? `${msg('目标')} ` : ''}${w.label(a)}</h2>
              ${media(w, w.get(a), before)}
            </div>
            <div>
              <h2>${plan ? `${msg('来源')} ` : ''}${w.label(b)}</h2>
              ${media(w, w.get(b), after)}
            </div>
          </div>`,
          true,
        );
        break;
      }
      case 'target':
      case 'source': {
        if (!plan) return;
        const choices = { ...plan.choices, [id]: cmd };
        if (id.endsWith('/hand') || id.endsWith('/calibration'))
          delete choices[id.split('/')[0] + '/camera_pair'];
        plan = await w.request<Plan>('/merge-plans/' + plan.id + '/resolutions', {
          revision: plan.revision,
          choices,
        });
        setHtml(body, mergeView(w, 1, plan));
        break;
      }
      case 'cancel-plan':
        await w.request('/merge-plans/' + plan!.id + '/cancel', { revision: plan!.revision });
        go('history');
        break;
      case 'next-step':
      case 'back':
        setHtml(body, mergeView(w, cmd === 'back' ? 1 : 2, plan));
        break;
      case 'merge':
      case 'history':
        go(cmd);
        break;
    }
  }
  function run(task: () => Promise<void>) {
    if (busy) return;
    busy = true;
    void task()
      .catch(report)
      .finally(() => {
        busy = false;
      });
  }
  root.addEventListener(
    'click',
    (e) => {
      if ((e.target as Element).closest('a') && !changed()) {
        e.preventDefault();
        return;
      }
      const el = (e.target as Element).closest<HTMLButtonElement>('[data-vm]');
      if (el) run(() => action(el.dataset.vm!, el.dataset.id || ''));
    },
    { signal },
  );
  root.addEventListener(
    'submit',
    (e) => {
      e.preventDefault();
      run(() => submitCommand(w, e.target as HTMLFormElement, edits, plan, go));
    },
    { signal },
  );
  root.addEventListener(
    'input',
    (e) => {
      const el = e.target as HTMLTextAreaElement,
        key = el.dataset.edit;
      if (!key) return;
      if (el.value.trim() === (selected?.description || '')) edits.delete(key);
      else edits.set(key, el.value);
      const submit = body.querySelector<HTMLButtonElement>('[data-vm=edit]')!;
      submit.disabled = !edits.size || Array.from(edits.values()).some((x) => !x.trim());
      setText(submit, `${msg('提交修订 ·')} ` + edits.size);
    },
    { signal },
  );
  root.addEventListener(
    'change',
    (e) => {
      const el = e.target as HTMLInputElement;
      if (el.matches('[data-branch],[data-snapshot]')) {
        if (changed())
          go(view, el.matches('[data-branch]') ? { branch: el.value } : { snapshot: el.value });
        else el.value = el.matches('[data-branch]') ? w.branch.id : w.selected.id;
      } else if (el.dataset.compare) {
        const n = body.querySelectorAll('[data-compare]:checked').length;
        body.querySelector<HTMLButtonElement>('[data-vm=compare]')!.disabled = n !== 2;
        body
          .querySelectorAll<HTMLInputElement>('[data-compare]')
          .forEach((v) => (v.disabled = !v.checked && n === 2));
      } else if (el.closest('[data-command=plan]')) {
        delete el.closest<HTMLFormElement>('form')!.dataset.request;
        void showEstimate();
      }
    },
    { signal },
  );
  switch (view) {
    case 'samples': {
      const requested = Number(query.get('index'));
      const total = manage ? w.selected.sample_count : episodeCount(w.selected);
      const index =
        Number.isSafeInteger(requested) && requested >= 0 && requested < total ? requested : 0;
      page = Math.floor(index / pageSize);
      await loadSamples(index % pageSize);
      if (!manage && query.has('index'))
        body.querySelector<HTMLButtonElement>(`[data-vm=episode][data-id="${index}"]`)?.focus();
      const rid = query.get('export');
      if (rid && w.data.releases.some((r) => r.id === rid && r.snapshot_id === w.selected.id)) {
        window.history.replaceState(null, '', w.url('samples', { snapshot: w.selected.id }));
        await action('export', rid);
      }
      break;
    }
    case 'branches':
      setHtml(body, branches(w));
      break;
    case 'releases':
      setHtml(body, releases(w));
      break;
    case 'diff':
      deltas = await w.request<Delta[]>(
        `/comparisons?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}`,
      );
      setHtml(body, diffView(w, left, right, deltas, 'all'));
      break;
    case 'merge': {
      if (query.has('plan'))
        plan = await w.request<Plan>('/merge-plans/' + encodeURIComponent(query.get('plan')!));
      if (plan?.cancelled || plan?.result_id) {
        go('history');
        return;
      }
      setHtml(body, mergeView(w, plan ? 1 : 0, plan));
      if (!plan) await showEstimate();
      break;
    }
    default:
      mountHistory(w, body);
  }
}

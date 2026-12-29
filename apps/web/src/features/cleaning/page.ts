import { inputKey, inputLabel, snapshotInputs } from '../../shared/tasks.js';
import { chooseTarget, taskTarget } from '../versioning/task-target.js';
import { pickerKeyboard, replaceContent, withBusyButton, openDialog } from '../../shared/dom.js';
import {
  systemMessage,
  msg,
  setText,
  setHtml,
  setAttr,
  escapeHtml as esc,
  formatNumber as num,
} from '../../shared/format.js';
import { PageLifecycle } from '../../shared/lifecycle.js';
import { createState } from './state.js';
import { createTemplates } from './templates.js';
import type { Capacity, Task, TaskPage, VersionOption } from './types.js';
export function createCleaningPage(root: HTMLElement, modal: HTMLDialogElement) {
  const state = createState();
  const templates = createTemplates(state);
  const lifecycle = new PageLifecycle();
  let lastDetail = '';

  function api<T>(path: string, body?: object, channel?: string): Promise<T> {
    return lifecycle.request<T>('/api/cleaning-tasks' + path, body, channel);
  }
  function error(reason: unknown) {
    if (!lifecycle.accepts(reason)) return;
    const message = reason instanceof Error ? reason.message : String(reason);
    const box = root.querySelector<HTMLElement>('#ct-error');
    if (box) {
      box.hidden = false;
      setText(box, message);
    } else
      replaceContent(
        root,
        `<p role="alert">${esc(message)}</p>
      ${templates.button(msg('重新加载'), 'reload')}`,
      );
  }
  function later(token: number, callback: () => Promise<void>) {
    if (token === state.epoch) lifecycle.poll(callback, error);
  }
  async function list(token: number) {
    const data = await api<TaskPage>(
      `?page=${state.page}&page_size=${state.pageSize}`,
      undefined,
      'list',
    );
    if (token !== state.epoch) return;
    state.capacity = data.capacity;
    const notice = root.querySelector<HTMLElement>('#ct-error');
    if (notice) notice.hidden = true;
    const max = Math.max(1, Math.ceil(data.total / state.pageSize));
    if (state.page > max) {
      state.page = max;
      await list(token);
      return;
    }
    const serialized = JSON.stringify(data);
    if (serialized !== state.lastList) {
      state.lastList = serialized;
      replaceContent(root, templates.listPage(data));
    }
    if (state.detailId && modal.open) {
      const t = await api<Task>('/' + state.detailId, undefined, 'detail');
      if (token === state.epoch && modal.open && state.detailId === t.id) renderDetail(t);
    }
    later(token, () => list(token));
  }
  function renderDetail(t: Task) {
    const html = templates.detailPage(t);
    // Preserve focus and mounted icons across polls that did not change the detail.
    if (modal.open && html === lastDetail) return;
    lastDetail = html;
    openDialog(modal, html);
  }
  async function showDetails(id: string) {
    const t = await api<Task>('/' + id, undefined, 'detail');
    state.detailId = id;
    renderDetail(t);
  }
  function updateSubmit() {
    const submit = root.querySelector<HTMLButtonElement>('#ct-submit');
    if (submit) submit.disabled = !state.sourceId || !state.capacity.available || state.submitting;
    const hint = root.querySelector<HTMLElement>('#ct-busy');
    if (hint) {
      hint.hidden = state.capacity.available;
      setText(hint, systemMessage(state.capacity.reason) || msg('已有清洗任务进行中'));
    }
  }
  async function create(token: number) {
    const [data, available] = await Promise.all([
      api<{ versions: VersionOption[] }>('/input-options'),
      api<Capacity>('/capacity'),
    ]);
    if (token !== state.epoch) return;
    state.versions = snapshotInputs(data.versions);
    state.capacity = available;
    replaceContent(root, templates.createPage());
    updateSubmit();
    later(token, () => refreshCapacity(token));
  }
  async function refreshCapacity(token: number) {
    const value = await api<Capacity>('/capacity');
    if (token !== state.epoch) return;
    state.capacity = value;
    updateSubmit();
    later(token, () => refreshCapacity(token));
  }
  function stopCleaning() {
    lifecycle.stop();
    state.submitting = false;
    state.epoch++;
    state.detailId = '';
    if (modal.open) modal.close();
  }
  async function renderCleaning(isCreate: boolean) {
    stopCleaning();
    lifecycle.start();
    state.creating = isCreate;
    const token = state.epoch;
    state.lastList = '';
    replaceContent(root, `<p class="ct-muted" role="status">${msg('正在读取清洗任务…')}</p>`);
    try {
      if (state.creating) {
        state.sourceId = '';
        state.query = '';
        state.selectedDataset = '';
        state.requestKey = crypto.randomUUID();
        await create(token);
      } else await list(token);
    } catch (e) {
      error(e);
    }
  }
  root.addEventListener('input', (e) => {
    const input = e.target as HTMLInputElement;
    if (input.id === 'ct-source-search') {
      state.query = input.value;
      const picker = root.querySelector('#ct-picker')!;
      const cascade = picker.querySelector('.ct-cascade')!;
      const temp = document.createElement('div');
      setHtml(temp, templates.renderPicker());
      cascade.replaceWith(temp.querySelector('.ct-cascade')!);
    }
  });
  root.addEventListener('change', (e) => {
    const target = e.target as HTMLSelectElement;
    if (target.id === 'ct-pagesize') {
      state.pageSize = Number(target.value);
      state.page = 1;
      void list(state.epoch).catch((e) => error(e));
    }
  });
  root.addEventListener('submit', (e) => {
    if ((e.target as HTMLElement).id !== 'ct-form') return;
    e.preventDefault();
    if (state.submitting || !state.capacity.available || !state.sourceId) return;
    state.submitting = true;
    updateSubmit();
    const token = state.epoch;

    void api<Task>('', {
      ...taskTarget(root),
      input_version_id: state.sourceId,
      // Internal storage for the run. Only a changed result creates a snapshot.
      output: { mode: 'new' },
      idempotency_key: state.requestKey,
    })
      .then(() => {
        if (token !== state.epoch) return;
        state.page = 1;
        location.hash = '/cleaning';
      })
      .catch((e) => {
        if (token !== state.epoch) return;
        error(e);
        void refreshCapacity(token).catch(error);
      })
      .finally(() => {
        if (token !== state.epoch) return;
        state.submitting = false;
        updateSubmit();
      });
  });
  async function click(e: Event) {
    const b = (e.target as Element).closest<HTMLButtonElement>('[data-clean]');
    if (!b || b.disabled) return;
    const action = b.dataset.clean!,
      id = b.dataset.id!;
    if (action === 'close') {
      state.detailId = '';
      lifecycle.cancel('detail');
      modal.close();
      return;
    }
    if (action === 'create') {
      location.hash = '/cleaning/create';
      return;
    }
    if (action === 'back') {
      location.hash = '/cleaning';
      return;
    }
    if (action === 'reload') {
      await renderCleaning(state.creating);
      return;
    }
    if (action === 'picker') {
      const picker = root.querySelector<HTMLElement>('#ct-picker')!;
      picker.hidden = !picker.hidden;
      b.setAttribute('aria-expanded', String(!picker.hidden));
      if (!picker.hidden) root.querySelector<HTMLInputElement>('#ct-source-search')?.focus();
      return;
    }
    if (action === 'dataset') {
      state.selectedDataset = id;
      replaceContent(root.querySelector<HTMLElement>('#ct-picker')!, templates.renderPicker());
      return;
    }
    if (action === 'source') {
      const v = state.versions.find((v) => inputKey(v) === id);
      if (!v?.selectable) return;
      state.sourceId = v.id;
      state.requestKey = crypto.randomUUID();

      chooseTarget(
        root,
        '#ct-snapshot-row',
        v,
        () => {
          state.requestKey = crypto.randomUUID();
        },
        templates.outputRow,
      );
      const toggle = root.querySelector<HTMLButtonElement>('#ct-source-toggle')!;
      const label = `${v.name} / ${inputLabel(v)}`;
      setText(toggle.querySelector('#ct-source-value')!, label);
      setAttr(toggle, 'title', label);
      toggle.setAttribute('aria-expanded', 'false');
      root.querySelector<HTMLElement>('#ct-picker')!.hidden = true;
      toggle.focus();
      setText(
        root.querySelector('#ct-inputnote')!,
        `${msg('已选择')} ${num(v.sample_count)} ${msg('条样本', v.sample_count)}`,
      );
      updateSubmit();
      return;
    }
    if (action === 'prev' || action === 'next') {
      state.page += action === 'prev' ? -1 : 1;
      await list(state.epoch);
      return;
    }
    if (action === 'details') {
      await showDetails(id);
      return;
    }
    if (action === 'terminate') {
      state.detailId = '';
      openDialog(modal, templates.terminatePage(id));
      return;
    }
    if (['pause', 'resume', 'confirm-terminate'].includes(action)) {
      const token = state.epoch;
      await withBusyButton(b, async () => {
        await api('/' + id + '/' + (action === 'confirm-terminate' ? 'terminate' : action), {});
        if (token !== state.epoch) return;
        if (modal.open) modal.close();
        state.lastList = '';
        await list(token);
      });
      return;
    }
  }
  root.addEventListener('click', (e) => {
    void click(e).catch((e) => error(e));
  });
  modal.addEventListener('click', (e) => {
    void click(e).catch((e) => {
      modal.close();
      error(e);
    });
  });
  modal.addEventListener('close', () => {
    lifecycle.cancel('detail');
    state.detailId = '';
    lastDetail = '';
  });
  root.addEventListener('keydown', (event) => {
    const picker = root.querySelector<HTMLElement>('#ct-picker');
    const toggle = root.querySelector<HTMLElement>('#ct-source-toggle');
    if (picker && toggle && !picker.hidden) pickerKeyboard(event, picker, toggle);
  });
  return { render: renderCleaning, stop: stopCleaning };
}

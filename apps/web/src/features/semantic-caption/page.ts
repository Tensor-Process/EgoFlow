import { openTimeline, type CandidateIndex } from '../timeline/page.js';
import type { History } from '../versioning/model.js';
import { inputKey, inputLabel, snapshotInputs } from '../../shared/tasks.js';
import { chooseTarget, taskTarget } from '../versioning/task-target.js';
import { openDialog, replaceContent, withBusyButton } from '../../shared/dom.js';
import { systemMessage, msg, setText, formatNumber as num } from '../../shared/format.js';
import { PageLifecycle } from '../../shared/lifecycle.js';
import { captionModes, createState, defaultMode, previewTarget } from './state.js';
import { createTemplates } from './templates.js';
import type { Capacity, CaptionMode, Options, Task, TaskPage } from './types.js';
export function createSemanticCaptionPage(root: HTMLElement, modal: HTMLDialogElement) {
  let timeline: AbortController | undefined;
  const state = createState();
  const templates = createTemplates(state);
  const lifecycle = new PageLifecycle();

  function api<T>(path: string, body?: object, channel?: string): Promise<T> {
    return lifecycle.request<T>('/api/semantic-caption-tasks' + path, body, channel);
  }
  function fail(error: unknown) {
    if (!lifecycle.accepts(error)) return;
    const target = root.querySelector<HTMLElement>('#sct-error');
    if (target) {
      target.hidden = false;
      setText(target, error instanceof Error ? error.message : String(error));
    }
  }
  function later(token: number, callback: () => Promise<void>) {
    if (token === state.epoch) lifecycle.poll(callback, fail);
  }
  async function list(token: number) {
    const serial = ++state.requestNo,
      data = await api<TaskPage>(
        `?page=${state.page}&page_size=${state.pageSize}`,
        undefined,
        'list',
      );
    if (token !== state.epoch || serial !== state.requestNo) return;
    state.capacity = data.capacity;
    const notice = root.querySelector<HTMLElement>('#sct-error');
    if (notice) notice.hidden = true;
    const max = Math.max(1, Math.ceil(data.total / state.pageSize));
    if (state.page > max) {
      state.page = max;
      await list(token);
      return;
    }
    const signature = JSON.stringify(data);
    if (signature !== state.lastList) {
      state.lastList = signature;
      replaceContent(root, templates.listPage(data));
    }
    later(token, () => list(token));
  }
  function canSubmit() {
    return (
      !state.submitting &&
      !!state.sourceId &&
      state.capacity.available &&
      !!state.capacity.model_revision &&
      !!state.options
    );
  }
  function updateSubmit() {
    const submit = root.querySelector<HTMLButtonElement>('#sct-submit');
    if (submit) submit.disabled = !canSubmit();
    const busy = root.querySelector<HTMLElement>('#sct-busy');
    if (busy) {
      busy.hidden = state.capacity.available;
      setText(busy, systemMessage(state.capacity.reason) || msg('已有语义任务进行中'));
    }
  }
  async function refreshCapacity(token: number) {
    const value = await api<Capacity>('/capacity');
    if (token !== state.epoch) return;
    state.capacity = value;
    updateSubmit();
    later(token, () => refreshCapacity(token));
  }
  async function create(token: number) {
    const data = await api<Options>('/input-options');
    if (token !== state.epoch) return;
    state.options = data;
    state.mode = defaultMode;
    state.capacity = data;
    state.versions = snapshotInputs(data.versions);
    state.language = data.languages.some((l) => l.value === 'zh-CN')
      ? 'zh-CN'
      : data.languages[0]?.value || 'en';
    replaceContent(root, templates.createPage(data));
    updateSubmit();
    later(token, () => refreshCapacity(token));
  }
  async function preview(token: number, identifier: string) {
    const serial = ++state.requestNo;
    const task = await api<Task>('/' + encodeURIComponent(identifier));
    if (token !== state.epoch || serial !== state.requestNo) return;
    const target = previewTarget(task);
    if (target?.kind === 'result') {
      location.replace(target.url);
      return;
    }
    if (!target) {
      if (task.result_mode !== 'annotations') {
        location.replace('#/annotation/semantic');
        return;
      }
      replaceContent(
        root,
        templates.heading(
          msg('语义标注预览'),
          task.status === 'running'
            ? msg('正在生成标注，首条样本完成后会自动打开候选预览。')
            : msg('此任务尚未提交结果快照。'),
          templates.button(msg('返回任务列表'), 'back'),
        ),
      );
      if (task.status === 'running') later(token, () => preview(token, identifier));
      return;
    }
    const datasetApi = '/api/datasets/' + encodeURIComponent(target.dataset);
    const sid = target.history.input_id;
    const path = `${datasetApi}/snapshots/${encodeURIComponent(sid)}/caption-tasks/${encodeURIComponent(identifier)}/candidates`;
    const candidates: CandidateIndex = {
      taskId: identifier,
      partial: target.partial,
      members: await lifecycle.request<CandidateIndex['members']>(path),
    };
    if (token !== state.epoch || serial !== state.requestNo) return;
    if (!candidates.members.length) {
      replaceContent(
        root,
        templates.heading(
          msg('语义标注预览'),
          msg('此任务暂无可预览的已完成样本。'),
          templates.button(msg('返回任务列表'), 'back'),
        ),
      );
      return;
    }
    const history = await lifecycle.request<History>(datasetApi + '/history');
    if (token !== state.epoch || serial !== state.requestNo) return;
    timeline = new AbortController();
    openTimeline({
      history,
      sid,
      candidates,
      branchId: target.history.branch_id,
      signal: timeline.signal,
      index: 0,
    });
  }
  function stopSemanticCaption() {
    timeline?.abort();
    timeline = undefined;
    lifecycle.stop();
    state.submitting = false;
    state.epoch++;
    state.requestNo++;
    if (modal.open) modal.close();
  }
  async function renderSemanticCaption(view: 'list' | 'create' | 'preview', taskId = '') {
    stopSemanticCaption();
    lifecycle.start();
    const token = state.epoch;
    state.lastList = '';
    replaceContent(root, templates.heading(msg('语义标注'), msg('正在读取任务…')));
    try {
      if (view === 'create') {
        state.sourceId = '';
        state.requestKey = crypto.randomUUID();
        await create(token);
      } else if (view === 'preview') {
        replaceContent(
          root,
          templates.heading(
            msg('语义标注预览'),
            msg('正在读取任务…'),
            templates.button(msg('返回任务列表'), 'back'),
          ),
        );
        await preview(token, taskId);
      } else await list(token);
    } catch (error) {
      if (token === state.epoch) fail(error);
    }
  }
  async function showDetails(id: string, token: number) {
    const task = await api<Task>('/' + encodeURIComponent(id), undefined, 'detail');
    if (token !== state.epoch) return;
    openDialog(modal, templates.detailPage(task));
  }
  async function click(event: Event) {
    const target = (event.target as Element).closest<HTMLButtonElement>('[data-caption]');
    if (!target || target.disabled) return;
    const action = target.dataset.caption!,
      id = target.dataset.id!,
      token = state.epoch;
    if (action === 'close') {
      lifecycle.cancel('detail');
      modal.close();
      return;
    }
    if (action === 'create') {
      location.hash = '/annotation/semantic/create';
      return;
    }
    if (action === 'back') {
      location.hash = '/annotation/semantic';
      return;
    }
    if (action === 'preview') {
      modal.close();
      location.hash = target.dataset.previewUrl!;
      return;
    }
    if (action === 'details') {
      await showDetails(id, token);
      return;
    }
    if (action === 'terminate') {
      openDialog(modal, templates.terminatePage(id));
      return;
    }
    if (['pause', 'resume', 'confirm-terminate'].includes(action)) {
      const token = state.epoch;
      await withBusyButton(target, async () => {
        await api(
          '/' +
            encodeURIComponent(id) +
            '/' +
            (action === 'confirm-terminate' ? 'terminate' : action),
          {},
        );
        if (token !== state.epoch) return;
        if (modal.open) modal.close();
        state.lastList = '';
        await list(token);
      });
      return;
    }
    if (action === 'prev' || action === 'next') {
      state.page += action === 'prev' ? -1 : 1;
      await list(token);
      return;
    }
  }
  root.addEventListener('click', (event) => {
    void click(event).catch(fail);
  });
  modal.addEventListener('click', (event) => {
    void click(event).catch(fail);
  });
  root.addEventListener('change', (event) => {
    const field = event.target as HTMLSelectElement | HTMLInputElement;
    if (field.id === 'sct-source') {
      const v = state.versions.find((v) => inputKey(v) === field.value && v.selectable);
      state.sourceId = v?.id ?? '';
      state.requestKey = crypto.randomUUID();
      setText(
        root.querySelector('#sct-source-value')!,
        v ? `${v.name} / ${inputLabel(v)}` : msg('请选择数据集 / 快照'),
      );
      setText(
        root.querySelector('#sct-count')!,
        v ? `${msg('已选择')} ${num(v.sample_count)} ${msg('条样本', v.sample_count)}` : '',
      );
      chooseTarget(
        root,
        '#sct-snapshot',
        v,
        () => {
          state.requestKey = crypto.randomUUID();
        },
        templates.outputBranch,
      );
      updateSubmit();
    }
    if (field.name === 'sct-mode') {
      state.mode = field.value as CaptionMode;
      state.requestKey = crypto.randomUUID();
      setText(root.querySelector('#sct-mode-note')!, captionModes[state.mode].note);
    }
    if (field.id === 'sct-language') {
      state.language = field.value;
      state.requestKey = crypto.randomUUID();
    }
    if (field.id === 'sct-pagesize') {
      state.pageSize = Number(field.value);
      state.page = 1;
      void list(state.epoch).catch(fail);
    }
  });
  root.addEventListener('submit', (event) => {
    if ((event.target as HTMLElement).id !== 'sct-form') return;
    event.preventDefault();
    if (!canSubmit()) return;
    const token = state.epoch;
    state.submitting = true;
    updateSubmit();
    void api<Task>('', {
      ...taskTarget(root),
      result_mode: 'annotations',
      task: state.mode,
      layers: captionModes[state.mode].layers,
      input_version_id: state.sourceId,
      model_revision: state.capacity.model_revision,
      language: state.language,
      idempotency_key: state.requestKey,
    })
      .then(() => {
        if (token === state.epoch) {
          state.page = 1;
          location.hash = '/annotation/semantic';
        }
      })
      .catch((error) => {
        if (token === state.epoch) {
          fail(error);
          void refreshCapacity(token).catch(fail);
        }
      })
      .finally(() => {
        if (token !== state.epoch) return;
        state.submitting = false;
        if (token === state.epoch) updateSubmit();
      });
  });
  modal.addEventListener('close', () => lifecycle.cancel('detail'));
  return { render: renderSemanticCaption, stop: stopSemanticCaption };
}

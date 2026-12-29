import { inputKey, inputLabel, snapshotInputs } from '../../shared/tasks.js';
import { chooseTarget, taskTarget } from '../versioning/task-target.js';
import { pickerKeyboard, replaceContent, withBusyButton, openDialog } from '../../shared/dom.js';
import { annotationOutputBranch } from '../../shared/components.js';
import { systemMessage, msg, setText, setHtml, formatNumber as num } from '../../shared/format.js';
import { PageLifecycle } from '../../shared/lifecycle.js';
import { createState } from './state.js';
import { createTemplates } from './templates.js';
import type { Capacity, HandTask, InputOptions, Preview, TaskPage } from './types.js';
export function createHandAnnotationPage(root: HTMLElement, modal: HTMLDialogElement) {
  const state = createState();
  const templates = createTemplates(state);
  const lifecycle = new PageLifecycle();

  function api<T>(
    path: string,
    body?: object,
    channel?: string,
    readOnly = body === undefined,
  ): Promise<T> {
    return lifecycle.request<T>('/api/hand-annotation-tasks' + path, body, channel, readOnly);
  }
  function fail(error: unknown) {
    if (!lifecycle.accepts(error)) return;
    const box = root.querySelector<HTMLElement>('#hat-error');
    if (box) {
      setText(box, error instanceof Error ? error.message : String(error));
      box.hidden = false;
    }
  }
  function schedule(token: number, callback: () => Promise<void>) {
    if (token === state.epoch) lifecycle.poll(callback, fail);
  }
  async function list(token: number) {
    const request = ++state.listRequest;
    const data = await api<TaskPage>(
      `?page=${state.page}&page_size=${state.pageSize}`,
      undefined,
      'list',
    );
    if (token !== state.epoch || request !== state.listRequest) return;
    state.capacity = data.capacity;
    const notice = root.querySelector<HTMLElement>('#hat-error');
    if (notice) notice.hidden = true;
    const max = Math.max(1, Math.ceil(data.total / state.pageSize));
    if (state.page > max) {
      state.page = max;
      await list(token);
      return;
    }
    const value = JSON.stringify(data);
    if (value !== state.lastList) {
      state.lastList = value;
      replaceContent(root, templates.listPage(data));
    }
    schedule(token, () => list(token));
  }
  function updateSubmit() {
    const submit = root.querySelector<HTMLButtonElement>('#hat-submit');
    if (submit)
      submit.disabled =
        state.submitting ||
        !state.sourceId ||
        !state.preview?.selectable ||
        !state.revision.trim() ||
        !state.capacity.available;
    const busy = root.querySelector<HTMLElement>('#hat-busy');
    if (busy) {
      busy.hidden = state.capacity.available;
      setText(busy, systemMessage(state.capacity.reason) || msg('已有手部任务进行中'));
    }
  }
  async function refreshCapacity(token: number) {
    const value = await api<Capacity>('/capacity');
    if (token !== state.epoch) return;
    state.capacity = value;
    updateSubmit();
    schedule(token, () => refreshCapacity(token));
  }
  async function create(token: number) {
    const [data, available] = await Promise.all([
      api<InputOptions>('/input-options'),
      api<Capacity>('/capacity'),
    ]);
    if (token !== state.epoch) return;
    state.versions = snapshotInputs(data.versions);
    state.capacity = available;
    state.revision = data.deployment_revision;
    replaceContent(root, templates.createPage(data));
    updateSubmit();
    schedule(token, () => refreshCapacity(token));
  }
  function stopHandAnnotation() {
    lifecycle.stop();
    state.submitting = false;
    state.epoch++;
    state.listRequest++;
    state.previewRequest++;
    if (modal.open) modal.close();
  }
  async function renderHandAnnotation(isCreate: boolean) {
    stopHandAnnotation();
    lifecycle.start();
    state.creating = isCreate;
    const token = state.epoch;
    state.lastList = '';
    replaceContent(
      root,
      templates.heading(isCreate ? msg('创建手部标注任务') : msg('手部标注'), msg('正在读取任务…')),
    );
    try {
      if (isCreate) {
        state.sourceId = '';
        state.selectedDataset = '';
        state.query = '';
        state.preview = null;
        state.requestKey = crypto.randomUUID();
        await create(token);
      } else await list(token);
    } catch (error) {
      if (token === state.epoch) fail(error);
    }
  }
  root.addEventListener('input', (event) => {
    const input = event.target as HTMLInputElement;
    if (input.id === 'hat-search') {
      state.query = input.value;
      const temp = document.createElement('div');
      setHtml(temp, templates.picker());
      root
        .querySelector('#hat-picker .ct-cascade')!
        .replaceWith(temp.querySelector('.ct-cascade')!);
    }
  });
  root.addEventListener('change', (event) => {
    const select = event.target as HTMLSelectElement;
    if (select.id === 'hat-pagesize') {
      state.pageSize = Number(select.value);
      state.page = 1;
      void list(state.epoch).catch(fail);
    }
  });
  root.addEventListener('submit', (event) => {
    if ((event.target as HTMLElement).id !== 'hat-form') return;
    event.preventDefault();
    if (
      state.submitting ||
      !state.capacity.available ||
      !state.sourceId ||
      !state.preview?.selectable ||
      !state.revision.trim()
    )
      return;
    const token = state.epoch;
    state.submitting = true;
    updateSubmit();
    void api<HandTask>('', {
      ...taskTarget(root),
      version_id: state.sourceId,
      deployment_revision: state.revision.trim(),
      idempotency_key: state.requestKey,
    })
      .then(() => {
        state.page = 1;
        if (token === state.epoch) location.hash = '/annotation/hand';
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
  async function click(event: Event) {
    const b = (event.target as Element).closest<HTMLButtonElement>('[data-hand]');
    if (!b || b.disabled) return;
    const action = b.dataset.hand!,
      id = b.dataset.id!;
    if (action === 'close') {
      lifecycle.cancel('detail');
      modal.close();
      return;
    }
    if (action === 'preview') {
      modal.close();
      location.hash = b.dataset.previewUrl!;
      return;
    }
    if (action === 'create') {
      location.hash = '/annotation/hand/create';
      return;
    }
    if (action === 'back') {
      location.hash = '/annotation/hand';
      return;
    }
    if (action === 'prev' || action === 'next') {
      state.page += action === 'prev' ? -1 : 1;
      await list(state.epoch);
      return;
    }
    if (action === 'picker') {
      const p = root.querySelector<HTMLElement>('#hat-picker')!;
      p.hidden = !p.hidden;
      b.setAttribute('aria-expanded', String(!p.hidden));
      if (!p.hidden) root.querySelector<HTMLInputElement>('#hat-search')?.focus();
      return;
    }
    if (action === 'dataset') {
      state.selectedDataset = id;
      replaceContent(root.querySelector<HTMLElement>('#hat-picker')!, templates.picker());
      return;
    }
    if (action === 'source') {
      const token = state.epoch;
      const v = state.versions.find((v) => inputKey(v) === id);
      if (!v?.selectable) return;
      state.sourceId = v.id;
      state.preview = null;
      state.requestKey = crypto.randomUUID();

      const toggle = root.querySelector<HTMLButtonElement>('#hat-source-toggle')!;
      root.querySelector<HTMLElement>('#hat-error')!.hidden = true;
      setText(root.querySelector('#hat-source-value')!, `${v.name} / ${inputLabel(v)}`);
      toggle.setAttribute('aria-expanded', 'false');
      root.querySelector<HTMLElement>('#hat-picker')!.hidden = true;
      toggle.focus();
      setText(
        root.querySelector('#hat-inputnote')!,
        `${msg('已选择')} ${num(v.sample_count)} ${msg('条样本', v.sample_count)}`,
      );
      const calibration = root.querySelector<HTMLElement>('#hat-calibration')!;
      const message = calibration.querySelector('span')!;
      calibration.classList.remove('hat-complete', 'hat-incomplete');
      setText(message, msg('正在检查标定覆盖…'));
      updateSubmit();
      chooseTarget(
        root,
        '#hat-snapshot',
        v,
        () => {
          state.requestKey = crypto.randomUUID();
        },
        annotationOutputBranch,
      );
      const request = ++state.previewRequest;
      let value: Preview;
      try {
        value = await api<Preview>(
          '/preview',
          { version_id: v.id, snapshot_id: v.targets?.[0]?.snapshot_id },
          'preview',
          true,
        );
      } catch (error) {
        if (token !== state.epoch || request !== state.previewRequest) return;
        setText(message, msg('标定检查失败'));
        calibration.classList.add('hat-incomplete');
        throw error;
      }
      if (token !== state.epoch || request !== state.previewRequest) return;
      state.preview = value;
      calibration.classList.add(value.selectable ? 'hat-complete' : 'hat-incomplete');
      setText(
        message,
        value.selectable
          ? `${msg('标定完整')} ${num(value.calibrated_count)}/${num(value.submitted_count)}`
          : `${msg('未绑定标定或分辨率不匹配的样本共')} ${num(value.submitted_count - value.calibrated_count)} ${msg('条，涉及')} ${value.missing_calibration.join(' ')}`,
      );
      updateSubmit();
      return;
    }
    const token = state.epoch;
    if (action === 'details' || action === 'info') {
      const t = await api<HandTask>('/' + id, undefined, 'detail');
      if (token !== state.epoch) return;
      if (action === 'details') {
        location.hash = `/datasets/${t.dataset_id}/versions/${t.version_no}?hand_task_id=${t.id}`;
        return;
      }
      openDialog(modal, templates.detailPage(t));
      return;
    }
    if (action === 'terminate') {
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
  root.addEventListener('click', (event) => {
    const token = state.epoch;
    void click(event).catch((error) => {
      if (token === state.epoch) fail(error);
    });
  });
  modal.addEventListener('click', (event) => {
    const token = state.epoch;
    void click(event).catch((error) => {
      if (token === state.epoch) {
        modal.close();
        fail(error);
      }
    });
  });
  root.addEventListener('keydown', (event) => {
    const picker = root.querySelector<HTMLElement>('#hat-picker');
    const toggle = root.querySelector<HTMLElement>('#hat-source-toggle');
    if (picker && toggle && !picker.hidden) pickerKeyboard(event, picker, toggle);
  });
  modal.addEventListener('close', () => lifecycle.cancel('detail'));
  return { render: renderHandAnnotation, stop: stopHandAnnotation };
}

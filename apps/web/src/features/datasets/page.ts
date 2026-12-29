import { openDialog, pickerKeyboard, replaceContent, withBusyButton } from '../../shared/dom.js';
import { cancelDirectoryPicker, pickDatasetDirectory } from '../../directory-picker.js';
import type { GalleryRoute } from '../../router.js';
import { ApiError } from '../../shared/api.js';
import {
  systemMessage,
  appendText,
  msg,
  t,
  setText,
  escapeHtml as escapeText,
  formatNumber as number,
} from '../../shared/format.js';
import { PageLifecycle } from '../../shared/lifecycle.js';
import type { HandTask } from '../hand-annotation/types.js';
import { openPreview, samplesPath } from './preview.js';
import { createState } from './state.js';
import { createTemplates } from './templates.js';
import type { DatasetRow, SamplePage, Version } from './types.js';
export function createGalleryPage(root: HTMLElement, dialog: HTMLDialogElement) {
  const state = createState();
  const templates = createTemplates(state);
  const lifecycle = new PageLifecycle();

  const notices = new Set<string>();
  let selectedSample = '';
  let closePreview: (() => void) | undefined;

  function request<T>(path: string, body?: object, channel?: string): Promise<T> {
    return lifecycle.request<T>('' + path, body, channel);
  }
  function navigate(path: string) {
    location.hash = path;
  }
  function showDialog(heading: string, body: string, actions: string) {
    openDialog(
      dialog,
      `<div class="ef-dialogheader"><h3>${heading}</h3></div>
    ${body}
    <div class="ef-dialogfooter">${actions}</div>`,
    );
  }
  function report(error: unknown) {
    if (!state.active || !lifecycle.accepts(error)) return;
    showDialog(
      msg('操作未完成'),
      /* HTML */ `<p>${escapeText(error instanceof Error ? error.message : error)}</p>`,
      templates.button(msg('知道了'), 'close'),
    );
  }
  function schedule(callback: () => Promise<void>) {
    lifecycle.poll(callback, report, 1200);
  }
  function stillCurrent(token: number) {
    return token === state.generation;
  }
  function showRename(id: string, name: string) {
    showDialog(
      msg('重命名数据集'),
      /* HTML */ `<form id="dataset-rename-form" data-id="${escapeText(id)}">
        <div class="ef-field">
          <label for="dataset-rename-name"
            >${msg('数据集名称')}<span class="ef-required">*</span></label
          >
          <div class="ef-inputbox">
            <input
              id="dataset-rename-name"
              required
              maxlength="50"
              autocomplete="off"
              value="${escapeText(name)}"
            /><span class="ef-charcount"
              ><span id="dataset-rename-count">${name.length}</span>/50</span
            >
          </div>
          <p id="dataset-rename-error" class="ef-formerror" role="alert" hidden></p>
        </div>
      </form>`,
      templates.button(msg('取消'), 'close') +
        `<button type="submit" form="dataset-rename-form" class="ef-button ef-primary">${msg('保存')}</button>`,
    );
    const input = document.getElementById('dataset-rename-name') as HTMLInputElement;
    input.focus();
    input.select();
  }
  function creationFailed(error: unknown) {
    if (error instanceof ApiError && error.code === 'DATASET_NAME_EXISTS') {
      showDialog(
        msg('数据集名称已存在'),
        `<p>${msg('已有同名数据集，请重新命名后再创建并导入。')}</p>`,
        templates.button(msg('重新命名'), 'edit-draft-name', true),
      );
    } else report(error);
  }
  function openMenuToggle() {
    return root.querySelector<HTMLButtonElement>('[data-dataset-menu][aria-expanded="true"]');
  }
  function positionMenu(toggle: HTMLButtonElement) {
    const menu = toggle.nextElementSibling as HTMLElement;
    const { top, bottom } = toggle.getBoundingClientRect();
    const below = window.innerHeight - bottom;
    menu.classList.toggle('ef-above', below < menu.offsetHeight + 6 && top > below);
  }
  function setMenu(toggle: HTMLButtonElement, open: boolean) {
    const previous = openMenuToggle();
    if (open && previous && previous !== toggle) setMenu(previous, false);
    toggle.setAttribute('aria-expanded', String(open));
    (toggle.nextElementSibling as HTMLElement).hidden = !open;
    if (open) positionMenu(toggle);
  }
  function dismissOutside(event: Event) {
    if (!state.active || state.currentRoute.view !== 'list') return;
    const toggle = openMenuToggle();
    if (toggle && !toggle.parentElement!.contains(event.target as Node)) setMenu(toggle, false);
  }
  document.addEventListener('click', dismissOutside);
  document.addEventListener('focusin', dismissOutside);
  root.addEventListener('keydown', (event) => {
    const split = (event.target as Element).closest('.ef-dataset-split');
    if (!split) return;
    const toggle = split.querySelector<HTMLButtonElement>('[data-dataset-menu]')!;
    const menu = toggle.nextElementSibling as HTMLElement;
    if (event.target === toggle && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      setMenu(toggle, true);
      const items = menu.querySelectorAll<HTMLButtonElement>('button:enabled');
      items[event.key === 'ArrowDown' ? 0 : items.length - 1]?.focus();
    } else if (!menu.hidden) pickerKeyboard(event, menu, toggle);
  });
  async function list(token: number) {
    const data = await request<{ datasets: DatasetRow[] }>('/api/datasets');
    if (!stillCurrent(token)) return;
    // Keep the disclosure and its focused action intact during import polling.
    const openMenu = openMenuToggle()?.dataset.datasetMenu;
    replaceContent(root, templates.listPage(data, openMenu));
    const toggle = openMenu && openMenuToggle();
    if (toggle) positionMenu(toggle);
    if (data.datasets.some((d) => d.can_delete === false)) schedule(() => list(token));
  }
  function basic() {
    replaceContent(root, templates.createPage());
  }
  async function configure(id: string, token: number) {
    const v = await request<Version>(`/api/datasets/${id}/versions/1/status`);
    if (!stillCurrent(token)) return;
    state.currentDataset = id;
    const running = v.import_status === 'importing',
      finished = v.import_status === 'succeeded';
    const fraction = v.total_count ? v.completed_count / v.total_count : 0;
    const percent =
      running && v.format_type === 'egodex'
        ? Math.floor(50 * ((v.stage === 'checking' ? 0 : 1) + fraction))
        : Math.floor(100 * fraction);
    replaceContent(root, templates.importPage(v, running, finished, percent));
    if (running) schedule(() => configure(id, token));
    if ((finished || v.import_status === 'failed') && !notices.has(v.id + v.import_status)) {
      notices.add(v.id + v.import_status);
      if (finished)
        showDialog(
          msg('导入成功'),
          /* HTML */ `<p>${msg('数据已完成检查并成功导入。')}</p>
            <div class="ef-dialogdetail">
              ${escapeText(v.name)} ${msg('· 主分支 · C001 ·')} ${number(v.total_count)}
              ${msg('条数据', v.total_count)}
            </div>`,
          templates.button(msg('返回数据管理 →'), 'import-complete', true),
        );
      else
        showDialog(
          v.format_type === 'raw_video' ? msg('视频导入失败') : msg('EgoDex 导入失败'),
          /* HTML */ `<p>
            ${escapeText(
              systemMessage(v.error_detail) || msg('所选文件夹未通过检查，请检查后重新选择。'),
            )}
          </p>`,
          templates.button(msg('取消'), 'close') +
            templates.button(msg('重新选择文件夹'), 'choose-folder', true),
        );
    }
  }
  async function details(id: string, token: number) {
    const [v, page, handTask] = await Promise.all([
      request<Version>(`/api/datasets/${id}/versions/${state.currentVersion}/status`),
      request<SamplePage>(samplesPath(state, state.cursor)),
      state.handTaskId
        ? request<HandTask>('/api/hand-annotation-tasks/' + encodeURIComponent(state.handTaskId))
        : Promise.resolve(null),
    ]);
    if (!stillCurrent(token)) return;
    if (v.semantic_task_id && !state.handTaskId) {
      navigate('/annotation/semantic/tasks/' + v.semantic_task_id);
      return;
    }
    state.currentDataset = id;
    replaceContent(root, templates.detailPage(id, v, page, selectedSample, handTask));
    root.querySelectorAll<HTMLButtonElement>('[data-preview]').forEach((button, index) => {
      button.addEventListener('click', () => {
        if (closePreview) return;
        closePreview = openPreview(v, page, index, state, [...state.pageHistory], () => {
          closePreview = undefined;
        });
      });
    });
    const selectors = root.querySelectorAll<HTMLButtonElement>('[data-native]');
    selectors.forEach((button) =>
      button.addEventListener('click', () => {
        const sample = page.items.find((s) => s.sample_id === button.dataset.native);
        const panel = root.querySelector<HTMLElement>('#ef-native-panel');
        if (!panel || !sample) return;
        selectedSample = sample.sample_id;
        selectors.forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
        replaceContent(panel, templates.annotationPanel(sample));
        panel.scrollTop = 0;
        if (window.matchMedia('(max-width: 700px)').matches)
          panel.scrollIntoView({ block: 'nearest' });
      }),
    );
    root.querySelectorAll<HTMLImageElement>('.ef-imagewrap img').forEach((img) =>
      img.addEventListener('error', () => {
        const original = img.dataset.original;
        if (original && img.getAttribute('src') !== original) {
          img.src = original;
          const note = img.closest('article')?.querySelector('.ef-samplestate span');
          if (note) appendText(note, ` ${msg('· 叠加图暂不可用')}`);
        } else {
          img.hidden = true;
          const placeholder = img.parentElement?.querySelector<HTMLElement>('.ef-imageplaceholder');
          if (placeholder) placeholder.hidden = false;
        }
      }),
    );
    if (
      handTask?.status === 'running' ||
      page.items.some((s) => s.hand && ['pending', 'running'].includes(s.hand.status))
    )
      schedule(() => details(id, token));
  }
  function stopGallery(): void {
    state.active = false;
    closePreview?.();
    lifecycle.stop();
    state.generation++;
    cancelDirectoryPicker();
    if (dialog.open) dialog.close();
  }
  async function renderGallery(route: GalleryRoute = state.currentRoute): Promise<void> {
    stopGallery();
    state.active = true;
    lifecycle.start();
    const token = state.generation;
    if (
      route.handTaskId !== state.handTaskId ||
      route.completedOnly !== state.currentRoute.completedOnly ||
      route.datasetId !== state.currentDataset ||
      route.version !== state.currentVersion
    ) {
      state.currentFilter = 'all';
      state.cursor = null;
      state.pageHistory = [null];
    }
    state.currentRoute = route;
    state.handTaskId = route.handTaskId;
    state.currentDataset = route.datasetId;
    state.currentVersion = route.version;
    try {
      if (route.view === 'create') {
        basic();
        return;
      }
      replaceContent(root, `<p class="ef-helper" role="status">${msg('正在读取数据…')}</p>`);
      if (route.view === 'import') await configure(route.datasetId, token);
      else if (route.view === 'details') await details(route.datasetId, token);
      else await list(token);
    } catch (error) {
      if (stillCurrent(token)) {
        replaceContent(
          root,
          templates.title(
            msg('读取失败'),
            msg('请检查服务连接后重试。'),
            templates.button(msg('重新加载'), 'retry'),
          ),
        );
        report(error);
      }
    }
  }
  document.getElementById('egoflow-app')!.addEventListener('click', (event) => {
    if (!state.active) return;
    const token = state.generation;
    const b = (event.target as Element).closest<HTMLButtonElement>('button');
    if (!b || b.disabled) return;
    void (async () => {
      if (b.dataset.datasetMenu) {
        setMenu(b, b.getAttribute('aria-expanded') !== 'true');
        return;
      }
      if (b.dataset.renameDataset || b.dataset.deleteDataset) {
        const toggle = openMenuToggle();
        if (toggle) {
          setMenu(toggle, false);
          toggle.focus({ preventScroll: true });
        }
      }
      if (b.dataset.renameDataset) {
        showRename(b.dataset.renameDataset, b.dataset.name || '');
        return;
      }
      if (b.dataset.viewDataset) {
        state.currentFilter = 'all';
        state.cursor = null;
        state.pageHistory = [null];
        navigate('/datasets/' + b.dataset.viewDataset + '/versions/' + (b.dataset.version || '1'));
        return;
      }
      if (b.dataset.deleteDataset) {
        showDialog(
          msg('删除数据集？'),
          /* HTML */ `<p>
            ${msg('将永久删除「')}${escapeText(b.dataset.name)}${msg(
              '」的全部版本、样本关联及清洗和标注任务记录。',
            )}
            ${msg('原始视频和标注文件会保留。此操作无法撤销。')}
          </p>`,
          templates.button(msg('取消'), 'close') +
            templates.button(msg('确认删除'), `delete:${b.dataset.deleteDataset}`, true),
        );
        return;
      }
      if (
        b.dataset.filter === 'all' ||
        b.dataset.filter === 'hand' ||
        b.dataset.filter === 'none'
      ) {
        state.currentFilter = b.dataset.filter;
        state.cursor = null;
        state.pageHistory = [null];
        await details(state.currentDataset, ++state.generation);
        root
          .querySelector<HTMLButtonElement>(`[data-filter="${state.currentFilter}"]`)
          ?.focus({ preventScroll: true });
        return;
      }
      const action = b.dataset.action;
      if (!action) return;
      if (action === 'close') {
        dialog.close();
        return;
      }
      if (action === 'edit-draft-name') {
        dialog.close();
        const input = document.getElementById('dataset-name') as HTMLInputElement;
        input?.focus();
        input?.select();
        return;
      }
      if (action === 'list' || action === 'import-complete') {
        dialog.close();
        navigate(state.handTaskId ? '/annotation/hand' : '/datasets');
        return;
      }
      if (action === 'create') {
        state.draftName = '';
        state.draftFormat = 'egodex';
        navigate('/datasets/create');
        return;
      }
      if (action === 'retry') {
        await renderGallery();
        return;
      }
      if (action.startsWith('configure:')) {
        navigate('/datasets/' + action.slice(10) + '/import');
        return;
      }
      if (action.startsWith('delete:')) {
        await withBusyButton(b, async () => {
          dialog.querySelector<HTMLButtonElement>('[data-action="close"]')!.disabled = true;
          setText(b, msg('删除中…'));
          await request('/api/datasets/' + action.slice(7) + '/delete', {
            confirm: 'delete_all_versions',
          });
          if (!stillCurrent(token)) return;
          dialog.close();
          await renderGallery();
        });
        return;
      }
      if (action === 'previous') {
        state.pageHistory.pop();
        state.cursor = state.pageHistory.at(-1) || null;
        await details(state.currentDataset, ++state.generation);
        return;
      }
      if (action === 'next') {
        state.cursor = b.dataset.cursor || null;
        state.pageHistory.push(state.cursor);
        await details(state.currentDataset, ++state.generation);
        return;
      }
      if (action === 'choose-folder' && !state.busy) {
        const selectedDataset = state.currentDataset,
          selectedGeneration = state.generation;
        state.busy = true;
        b.disabled = true;
        dialog.close();
        try {
          const directory = await pickDatasetDirectory(() => stillCurrent(selectedGeneration));
          if (directory && stillCurrent(selectedGeneration)) {
            await request(`/api/datasets/${selectedDataset}/import`, { directory });
            notices.clear();
            if (stillCurrent(selectedGeneration))
              await configure(selectedDataset, ++state.generation);
          }
        } finally {
          state.busy = false;
          b.disabled = false;
        }
      }
    })().catch(report);
  });
  root.addEventListener('input', (event) => {
    const input = event.target as HTMLInputElement;
    if (input.id === 'dataset-name') {
      state.draftName = input.value;
      const count = document.getElementById('dataset-name-count');
      if (count) count.textContent = String(state.draftName.length);
    }
  });
  root.addEventListener('submit', (event) => {
    if ((event.target as HTMLElement).id !== 'dataset-basic-form') return;
    event.preventDefault();
    if (state.busy) return;
    const token = state.generation;
    const input = document.getElementById('dataset-name') as HTMLInputElement;
    if (!input.value.trim()) {
      input.setCustomValidity(t('请填写数据集名称'));
      input.reportValidity();
      input.setCustomValidity('');
      return;
    }
    state.busy = true;
    const submit = root.querySelector<HTMLButtonElement>('[type="submit"]')!;
    submit.disabled = true;
    void request<Version>('/api/datasets', {
      name: input.value.trim(),
      format_type: state.draftFormat,
    })
      .then((v) => {
        if (stillCurrent(token)) navigate('/datasets/' + v.dataset_id + '/import');
      })
      .catch((error) => {
        if (stillCurrent(token)) creationFailed(error);
      })
      .finally(() => {
        state.busy = false;
        submit.disabled = false;
      });
  });
  dialog.addEventListener('input', (event) => {
    const input = event.target as HTMLInputElement;
    if (input.id !== 'dataset-rename-name') return;
    const count = document.getElementById('dataset-rename-count');
    if (count) count.textContent = String(input.value.length);
    const message = document.getElementById('dataset-rename-error');
    if (message) message.hidden = true;
  });
  dialog.addEventListener('submit', (event) => {
    const form = event.target as HTMLFormElement;
    if (form.id !== 'dataset-rename-form') return;
    event.preventDefault();
    if (state.renameBusy) return;
    const token = state.generation;
    const input = document.getElementById('dataset-rename-name') as HTMLInputElement;
    if (!input.value.trim()) {
      input.setCustomValidity(t('请填写数据集名称'));
      input.reportValidity();
      input.setCustomValidity('');
      return;
    }
    const submit = dialog.querySelector<HTMLButtonElement>('[type="submit"]')!;
    state.renameBusy = true;
    submit.disabled = true;
    input.readOnly = true;
    void request(`/api/datasets/${form.dataset.id}/rename`, { name: input.value.trim() })
      .then(async () => {
        if (form.isConnected && stillCurrent(token)) {
          dialog.close();
          await renderGallery();
        }
      })
      .catch((error) => {
        if (!form.isConnected || !stillCurrent(token)) return;
        const message = document.getElementById('dataset-rename-error')!;
        setText(message, error instanceof Error ? error.message : String(error));
        message.hidden = false;
        input.focus();
        input.select();
      })
      .finally(() => {
        state.renameBusy = false;
        submit.disabled = false;
        input.readOnly = false;
      });
  });
  root.addEventListener('keydown', (event) => {
    const target = event.target as HTMLElement;
    if (!target.dataset.filter || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key))
      return;
    event.preventDefault();
    const keys = ['all', 'hand', 'none'];
    const index = keys.indexOf(state.currentFilter);
    const key =
      event.key === 'Home'
        ? 'all'
        : event.key === 'End'
          ? 'none'
          : keys[(index + (event.key === 'ArrowRight' ? 1 : 2)) % 3];
    root.querySelector<HTMLButtonElement>(`[data-filter="${key}"]`)?.click();
  });
  root.addEventListener('change', (event) => {
    const field = event.target as HTMLInputElement;
    if (
      field.name === 'dataset-format' &&
      (field.value === 'egodex' || field.value === 'raw_video')
    ) {
      state.draftFormat = field.value;
    }
  });
  return { render: renderGallery, stop: stopGallery };
}

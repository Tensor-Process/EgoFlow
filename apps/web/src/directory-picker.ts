import { msg, setHtml, setText } from './shared/format.js';
import { requestJson } from './shared/api.js';

type PickerResult =
  | { mode: 'web' }
  | { mode: 'native'; cancelled: true }
  | { mode: 'native'; cancelled: false; directory: string };
type DirectoryPage = {
  root: string;
  path: string;
  parent: string | null;
  entries: { name: string; path: string }[];
  next_offset: number | null;
};
type Selection = { controller: AbortController; close: (() => void) | null };
let active: Selection | null = null;

function request<T>(path: string, selection: Selection, post = false): Promise<T> {
  return requestJson<T>(path, {
    signal: selection.controller.signal,
    body: post ? {} : undefined,
    errorMessage: msg('无法读取文件夹，请重试'),
  });
}

export function cancelDirectoryPicker(): void {
  const previous = active;
  active = null;
  previous?.controller.abort();
  previous?.close?.();
}

export async function pickDatasetDirectory(isCurrent: () => boolean): Promise<string | null> {
  cancelDirectoryPicker();
  const selection: Selection = { controller: new AbortController(), close: null };
  active = selection;
  try {
    const result = await request<PickerResult>('/api/dataset-directory', selection, true);
    if (active !== selection || !isCurrent()) return null;
    if (result.mode === 'web') return await browseDirectories(selection, isCurrent);
    return result.cancelled ? null : result.directory;
  } catch (error) {
    if (selection.controller.signal.aborted) return null;
    throw error;
  } finally {
    if (active === selection) active = null;
    selection.controller.abort();
    selection.close?.();
  }
}

function browseDirectories(selection: Selection, isCurrent: () => boolean): Promise<string | null> {
  return new Promise((resolve) => {
    const opener = document.activeElement;
    const dialog = document.createElement('dialog');
    dialog.className = 'ef-dialog ef-directory-dialog';
    dialog.setAttribute('aria-labelledby', 'directory-picker-title');
    setHtml(
      dialog,
      /* HTML */ ` <div class="ef-directory-header">
          <div>
            <h3 id="directory-picker-title">${msg('选择数据集文件夹')}</h3>
            <p>${msg('浏览 EgoFlow 运行机器上的文件夹')}</p>
          </div>
          <button
            type="button"
            class="ef-button ef-quiet"
            data-close
            aria-label="${msg('关闭目录选择')}"
          >
            ×
          </button>
        </div>
        <form class="ef-directory-address">
          <label for="directory-picker-path">${msg('目录路径')}</label>
          <div>
            <input
              id="directory-picker-path"
              autocomplete="off"
              spellcheck="false"
              placeholder="${msg('输入文件夹的绝对路径')}"
            /><button class="ef-button" type="submit">${msg('前往')}</button>
          </div>
        </form>
        <div class="ef-directory-toolbar">
          <button type="button" class="ef-button ef-quiet" data-parent disabled>
            ${msg('↑ 上级')}
          </button>
          <nav aria-label="${msg('当前目录')}" class="ef-directory-crumbs"></nav>
        </div>
        <div class="ef-directory-list" aria-busy="true">
          <div class="ef-directory-listhead">${msg('文件夹')}</div>
          <div data-entries></div>
        </div>
        <p class="ef-helper ef-directory-status" role="status" aria-live="polite">
          ${msg('正在读取文件夹…')}
        </p>
        <div class="ef-directory-error" hidden>
          <p class="ef-formerror" role="alert"></p>
          <button type="button" class="ef-button ef-quiet" data-retry>${msg('重试')}</button>
        </div>
        <button type="button" class="ef-button ef-quiet ef-directory-more" data-more hidden>
          ${msg('加载更多文件夹')}
        </button>
        <div class="ef-directory-selection">
          <span>${msg('当前选择')}</span><code data-selected>—</code>
        </div>
        <div class="ef-dialogfooter">
          <button type="button" class="ef-button ef-quiet" data-cancel>${msg('取消')}</button
          ><button type="button" class="ef-button ef-primary" data-confirm disabled>
            ${msg('选择并导入')}
          </button>
        </div>`,
    );
    const query = <T extends Element>(selector: string) => dialog.querySelector<T>(selector)!;
    const input = query<HTMLInputElement>('input');
    const confirm = query<HTMLButtonElement>('[data-confirm]');
    const parent = query<HTMLButtonElement>('[data-parent]');
    const more = query<HTMLButtonElement>('[data-more]');
    const entries = query<HTMLElement>('[data-entries]');
    const errorBox = query<HTMLElement>('.ef-directory-error');
    const status = query<HTMLElement>('.ef-directory-status');
    let page: DirectoryPage | null = null;
    let generation = 0;
    let finished = false;

    function finish(directory: string | null): void {
      if (finished) return;
      finished = true;
      generation++;
      selection.close = null;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
      resolve(directory);
    }
    selection.close = () => finish(null);

    function addBreadcrumbs(value: DirectoryPage): void {
      const crumbs = query<HTMLElement>('.ef-directory-crumbs');
      crumbs.replaceChildren();
      const parts = value.path.slice(value.root.length).split('/').filter(Boolean);
      let path = value.root;
      const names = [value.root === '/' ? msg('文件系统') : value.root, ...parts];
      names.forEach((name, index) => {
        if (index > 0) {
          path = path.replace(/\/$/, '') + '/' + name;
          const separator = document.createElement('span');
          separator.textContent = '/';
          separator.setAttribute('aria-hidden', 'true');
          crumbs.append(separator);
        }
        const target = path;
        const button = document.createElement('button');
        button.type = 'button';
        setText(button, name);
        if (index === names.length - 1) button.setAttribute('aria-current', 'location');
        button.addEventListener('click', () => {
          void load(target);
        });
        crumbs.append(button);
      });
    }

    async function load(path?: string, offset = 0): Promise<void> {
      const token = ++generation;
      confirm.disabled = true;
      more.disabled = true;
      errorBox.hidden = true;
      setText(status, msg('正在读取文件夹…'));
      query<HTMLElement>('.ef-directory-list').setAttribute('aria-busy', 'true');
      const params = new URLSearchParams({ offset: String(offset), limit: '100' });
      if (path !== undefined) params.set('path', path);
      try {
        const result = await request<DirectoryPage>(
          `/api/dataset-directory/entries?${params}`,
          selection,
        );
        if (finished || token !== generation || active !== selection || !isCurrent()) return;
        if (offset === 0 || page?.path !== result.path) entries.replaceChildren();
        for (const entry of result.entries) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'ef-directory-entry';
          const icon = document.createElement('span');
          icon.className = 'ef-directory-foldericon';
          icon.setAttribute('aria-hidden', 'true');
          const name = document.createElement('span');
          name.textContent = entry.name;
          const action = document.createElement('span');
          action.className = 'ef-directory-enter';
          setText(action, msg('进入 ›'));
          button.append(icon, name, action);
          button.addEventListener('click', () => {
            void load(entry.path);
          });
          entries.append(button);
        }
        if (!entries.childElementCount) {
          const empty = document.createElement('p');
          empty.className = 'ef-directory-empty';
          setText(empty, msg('没有子文件夹，可选择当前文件夹'));
          entries.append(empty);
        }
        page = result;
        input.value = result.path;
        query<HTMLElement>('[data-selected]').textContent = result.path;
        parent.disabled = result.parent === null;
        more.hidden = result.next_offset === null;
        more.disabled = false;
        confirm.disabled = false;
        setText(status, msg('选择后按数据集格式检查并导入'));
        addBreadcrumbs(result);
      } catch (error) {
        if (finished || token !== generation || selection.controller.signal.aborted) return;
        errorBox.hidden = false;
        setText(
          query<HTMLElement>('.ef-formerror'),
          error instanceof Error ? error.message : msg('读取失败，请重试'),
        );
        setText(status, msg('未选择新的文件夹'));
        more.hidden = true;
      } finally {
        if (!finished && token === generation)
          query<HTMLElement>('.ef-directory-list').setAttribute('aria-busy', 'false');
      }
    }

    query('form').addEventListener('submit', (event) => {
      event.preventDefault();
      void load(input.value);
    });
    input.addEventListener('input', () => {
      generation++;
      confirm.disabled = true;
      more.hidden = true;
      errorBox.hidden = true;
      setText(status, msg('输入路径后点击“前往”'));
      query<HTMLElement>('.ef-directory-list').setAttribute('aria-busy', 'false');
    });
    parent.addEventListener('click', () => {
      if (page?.parent) void load(page.parent);
    });
    more.addEventListener('click', () => {
      if (page?.next_offset !== null && page) void load(page.path, page.next_offset);
    });
    query('[data-retry]').addEventListener('click', () => {
      void load(input.value || undefined);
    });
    query('[data-close]').addEventListener('click', () => finish(null));
    query('[data-cancel]').addEventListener('click', () => finish(null));
    confirm.addEventListener('click', () => {
      if (page && !confirm.disabled && isCurrent()) finish(page.path);
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(null);
    });
    dialog.addEventListener('close', () => finish(null));
    document.getElementById('egoflow-app')!.append(dialog);
    dialog.showModal();
    input.focus();
    void load();
  });
}

import { ApiError, requestJson } from '../../shared/api.js';
import { branchLabel, escapeHtml as esc, snapshotCode } from '../../shared/format.js';
import {
  isDerived,
  episodeCount,
  loadEpisodePage,
  usesNativeHand,
  type History,
  type Item,
} from '../versioning/model.js';
import { createEditor } from './editor.js';
import { openSplit } from './split.js';
import { type Episode, type Receipt } from './model.js';
import { shell, workspace } from './view.js';

export type CandidateIndex = {
  taskId: string;
  partial: string;
  members: Pick<Item, 'item_id' | 'normalization_id'>[];
};
type PreviewOptions = {
  candidates?: CandidateIndex;
  history: History;
  sid: string;
  branchId: string;
  index: number;
  signal: AbortSignal;
};

export function openTimeline(options: PreviewOptions) {
  const { signal, candidates } = options;
  let { history, sid, branchId } = options;
  const api = '/api/datasets/' + encodeURIComponent(history.id);
  let index = Number.isSafeInteger(options.index) ? options.index : 0;
  let session: AbortController | undefined;
  let editor: ReturnType<typeof createEditor> | undefined;
  let busy = false,
    leaving = false;
  let retry: { signature: string; id: string } | undefined;
  let route = location.href;
  const dialog = document.createElement('dialog');
  dialog.className = 'tl';
  dialog.setAttribute('aria-label', '语义标注预览');
  dialog.innerHTML = shell(!!candidates);
  document.getElementById('egoflow-app')!.append(dialog);
  const find = <T extends HTMLElement = HTMLElement>(selector: string) =>
    dialog.querySelector<T>(selector)!;
  const body = find('.tl-body'),
    popup = find<HTMLDialogElement>('.tl-pop');
  find('[data-act=split]').hidden = !!candidates;
  const branch = () =>
    candidates
      ? undefined
      : history.branches.find((b) => b.id === branchId && !b.archived && b.head_id === sid);
  const snap = () => history.snapshots.find((s) => s.id === sid);
  let projectedCount: number | undefined;
  const projected = () => !candidates && isDerived(snap()!);
  const count = () => {
    const snapshot = snap();
    return candidates?.members.length ?? projectedCount ?? (snapshot ? episodeCount(snapshot) : 0);
  };
  const back = () =>
    candidates
      ? '#/annotation/semantic'
      : `#/datasets/${history.id}/samples?${new URLSearchParams({ branch: branchId, snapshot: sid, index: String(index) })}`;
  function leave() {
    leaving = true;
    location.hash = back();
  }
  function setBusy(value: boolean) {
    busy = value;
    body.inert = value;
    dialog
      .querySelectorAll<HTMLButtonElement>('[data-act=prev],[data-act=next]')
      .forEach((button) => {
        button.disabled =
          value || (button.dataset.act === 'prev' ? index <= 0 : index + 1 >= count());
      });
    find<HTMLButtonElement>('[data-act=split]').disabled = value || !editor;
    find<HTMLButtonElement>('[data-act=back]').disabled = value;
  }
  function fail(error: unknown) {
    if (signal.aborted) return;
    const message = error instanceof Error ? error.message : String(error);
    if (popup.open) {
      find('.tl-pop [role=alert]').textContent = message;
    } else if (editor) {
      const hint =
        error instanceof ApiError && error.status === 409
          ? '。修改仍保留在本页，可从当前快照新建分支。'
          : '';
      editor.report(message + hint, true);
      if (hint && !dialog.querySelector('[data-act=fork]')) {
        const fork = document.createElement('button');
        fork.textContent = '新建分支';
        fork.dataset.act = 'fork';
        find('.tl-panel footer').append(fork);
      }
    } else {
      body.innerHTML = `<div class="tl-empty" role="alert">${esc(message)} <button data-act="retry">重试</button></div>`;
    }
  }
  function header() {
    const b = branch();
    find('.tl-location').textContent =
      history.name +
      (candidates?.partial ? '　/　部分结果' : candidates ? '　/　候选预览' : '　/　语义标注预览');
    find('.tl-version').textContent =
      (candidates ? '候选 · 输入 ' : b ? branchLabel(b.name) + ' / ' : '') +
      snapshotCode(snap()!.snapshot_no);
    find('.tl-name span').textContent = index + 1 + ' / ' + count();
  }
  async function load(next: number, time = 0, notice = ''): Promise<void> {
    session?.abort();
    session = new AbortController();
    const scope = session.signal;
    editor = undefined;
    retry = undefined;
    body.innerHTML = '<div class="tl-empty" role="status">正在读取时间轴…</div>';
    find('.tl-name strong').textContent = '';
    const snapshot = snap();
    if (!snapshot || !count()) throw new Error('该快照没有可预览的样本');
    index = Math.min(Math.max(next, 0), count() - 1);
    const pathFor = (snapshotId: string) => api + '/snapshots/' + encodeURIComponent(snapshotId);
    let item: Pick<Item, 'item_id' | 'normalization_id' | 'projected_segments' | 'snapshot_id'>;
    if (candidates) item = candidates.members[index];
    else {
      const page = await loadEpisodePage(api, snapshot, index, 1, scope);
      if (scope.aborted) return;
      projectedCount = page.total;
      if (index >= page.total && page.total) return load(page.total - 1);
      item = page.items[0];
    }
    if (!item) throw new Error('找不到该快照成员');
    header();
    const source = item.snapshot_id ?? sid;
    const path = pathFor(source) + '/samples/' + encodeURIComponent(item.item_id);
    const query = candidates ? '?candidate_task_id=' + encodeURIComponent(candidates.taskId) : '';
    const ep = await requestJson<Episode>(path + '/timeline' + query, { signal: scope });
    if (scope.aborted) return;
    if (ep.item_id !== item.item_id || ep.snapshot_id !== source)
      throw new Error('快照与当前成员不匹配');
    if (item.projected_segments) {
      ep.segments = item.projected_segments;
      ep.segment_set_id = null;
      find('.tl-version').title =
        '完整视频、手部和标定来自 ' +
        snapshotCode(history.snapshots.find((s) => s.id === source)!.snapshot_no);
    } else find('.tl-version').title = '';
    find('.tl-name strong').textContent = ep.sample_name;
    find('.tl-name strong').title = ep.sample_name;
    const editable = projected() || !!branch();
    const candidateNotice = candidates?.partial
      ? `任务${candidates.partial} · 部分结果只读`
      : '模型候选 · 只读，尚未提交快照';
    body.innerHTML = workspace(editable, candidates ? candidateNotice : undefined);
    editor = createEditor(
      dialog,
      ep,
      usesNativeHand(item),
      editable,
      path + '/filmstrip',
      scope,
      time,
    );
    if (notice) editor.report(notice);
    if (!candidates) {
      const url = new URL(location.href);
      url.hash = `/datasets/${history.id}/timeline?${new URLSearchParams({ branch: branchId, snapshot: sid, index: String(index) })}`;
      window.history.replaceState(null, '', url);
      route = location.href;
    }
  }
  let afterFork: (() => Promise<void>) | undefined;
  function promptEpisodeBranch(next?: () => Promise<void>) {
    editor?.draft.validate();
    afterFork = next;
    const proposed = '区间标注-' + snapshotCode(snap()!.snapshot_no);
    let name = proposed;
    for (let i = 2; history.branches.some((b) => b.name === name); i++) name = proposed + '-' + i;
    pop(
      '保存为 Episode 分支',
      `<p>将完整视频、长程任务和当前快照的动作区间保存到新分支。原分支和切片保持不变。</p>
      <label>新分支名称<input maxlength="80" value="${esc(name)}" required autofocus></label>
      <div><button data-act="cancel">取消</button><button class="tl-primary" data-act="save-episodes">创建分支并保存</button></div>`,
    );
  }
  async function saveEpisodes() {
    if (!editor) return;
    const name = find<HTMLInputElement>('.tl-pop input').value.trim();
    if (!name) throw new Error('请填写分支名称');
    const { draft, time } = editor;
    const command = { name, item_id: draft.base.item_id, operations: draft.operations() };
    const signature = JSON.stringify(command);
    if (retry?.signature !== signature) retry = { signature, id: crypto.randomUUID() };
    const result = await requestJson<{ id: string; head_id: string }>(
      api + '/snapshots/' + encodeURIComponent(sid) + '/episode-branches',
      {
        body: { ...command, request_id: retry.id },
      },
    );
    if (signal.aborted) return;
    const updated = await requestJson<History>(api + '/history', { signal });
    if (signal.aborted) return;
    history = updated;
    branchId = result.id;
    sid = result.head_id;
    projectedCount = undefined;
    popup.close();
    await load(index, time, '已保存到 ' + snapshotCode(snap()!.snapshot_no));
    if (!signal.aborted) await afterFork?.();
    afterFork = undefined;
  }
  async function save() {
    const active = editor;
    if (!active?.dirty) return;
    active.pause();
    const { draft } = active;
    draft.validate();
    const dest = branch();
    if (!dest) throw new Error('历史快照只读，请先新建分支');
    const command = {
      branch_id: dest.id,
      revision: dest.revision,
      snapshot_id: sid,
      item_id: draft.base.item_id,
      expected_segment_set_id: draft.base.segment_set_id,
      message: '修订长程任务与动作区间',
      operations: draft.operations(),
    };
    const signature = JSON.stringify(command);
    if (retry?.signature !== signature) retry = { signature, id: crypto.randomUUID() };
    active.report('正在保存…');
    const result = await requestJson<Receipt>(api + '/annotation-edits', {
      body: { ...command, request_id: retry.id },
    });
    if (signal.aborted) return;
    const updated = await requestJson<History>(api + '/history', { signal });
    if (signal.aborted) return;
    history = updated;
    sid = result.snapshot_id;
    await load(
      index,
      active.time,
      result.changed ? '已保存到 ' + snapshotCode(snap()!.snapshot_no) : '内容无变化',
    );
  }
  function pop(title: string, content: string) {
    editor?.pause();
    popup.innerHTML = `<h2>${title}</h2>${content}<p role="alert"></p>`;
    popup.showModal();
  }
  let proceed: (() => Promise<void>) | undefined;
  async function navigate(next: () => Promise<void>) {
    if (!editor?.dirty) return next();
    proceed = next;
    pop(
      '有未保存的标注修订',
      '<p>切换前可以将修改保存到新快照。</p><div><button data-act="cancel">取消</button><button data-act="discard">放弃修改</button><button data-act="save-go" class="tl-primary">保存并继续</button></div>',
    );
  }
  async function splitPreview() {
    if (!editor || candidates) return;
    editor.pause();
    await navigate(async () => {
      if (editor?.dirty) await load(index, editor.time);
      if (projected()) return promptEpisodeBranch(splitPreview);
      if (editor && !signal.aborted)
        openSplit(popup, api, history, editor.draft.base, branch(), signal);
    });
    if (editor.dirty && popup.open)
      find('.tl-pop [data-act=discard]').textContent = '放弃修改并使用已保存版本';
  }
  async function action(name: string) {
    switch (name) {
      case 'prev':
      case 'next':
        return navigate(() => load(index + (name === 'prev' ? -1 : 1)));
      case 'back':
        return navigate(async () => leave());
      case 'retry':
        return load(index);
      case 'undo':
        if (confirm('放弃本条样本的所有未保存修改？')) return load(index, editor?.time);
        return;
      case 'save':
        if (projected()) return promptEpisodeBranch();
        return save();
      case 'save-episodes':
        return saveEpisodes();
      case 'split':
        return splitPreview();
      case 'fork':
        pop(
          '从当前快照新建分支',
          '<label>新分支名称<input required maxlength="80" autofocus></label><div><button data-act="cancel">取消</button><button class="tl-primary" data-act="create-branch">新建分支</button></div>',
        );
        return;
      case 'create-branch': {
        const name = find<HTMLInputElement>('.tl-pop input').value.trim();
        if (!name) throw new Error('请填写分支名称');
        const result = await requestJson<{ id: string }>(api + '/branches', {
          body: { snapshot_id: sid, name },
        });
        if (signal.aborted) return;
        history = await requestJson<History>(api + '/history', { signal });
        if (signal.aborted) return;
        branchId = result.id;
        popup.close();
        if (editor?.dirty) {
          header();
          find('[data-act=fork]').remove();
          editor.report('已新建分支，请保存修订');
          return;
        }
        return load(index, editor?.time, '已新建分支');
      }
      case 'cancel':
        popup.close();
        return;
      case 'save-go':
      case 'discard':
        popup.close();
        if (name === 'save-go' && projected()) return promptEpisodeBranch(proceed);
        if (name === 'save-go') await save();
        if (!signal.aborted) await proceed?.();
        return;
      default:
        editor?.action(name);
    }
  }
  async function run(fn: () => Promise<void>) {
    if (busy || signal.aborted) return;
    setBusy(true);
    try {
      await fn();
    } catch (error) {
      fail(error);
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }
  dialog.addEventListener('click', (e) => {
    const name = (e.target as Element).closest<HTMLElement>('[data-act]')?.dataset.act;
    if (!name) return;
    if (
      [
        'back',
        'next',
        'prev',
        'save',
        'retry',
        'undo',
        'create-branch',
        'save-episodes',
        'split',
        'save-go',
        'discard',
      ].includes(name)
    )
      void run(() => action(name));
    else if (!busy) void action(name).catch(fail);
  });
  dialog.oncancel = (e) => {
    e.preventDefault();
    void run(() => action('back'));
  };
  window.addEventListener(
    'beforeunload',
    (e) => {
      if (editor?.dirty) {
        e.preventDefault();
        e.returnValue = true;
      }
    },
    { signal },
  );
  window.addEventListener(
    'hashchange',
    (e) => {
      if (leaving || (!busy && !editor?.dirty)) return;
      if (!busy && confirm('尚有未保存的标注修订，确认放弃并离开？')) return;
      e.stopImmediatePropagation();
      window.history.replaceState(null, '', route);
    },
    { signal, capture: true },
  );
  signal.addEventListener(
    'abort',
    () => {
      session?.abort();
      popup.close();
      dialog.close();
      dialog.remove();
    },
    { once: true },
  );
  dialog.showModal();
  void run(() => load(index));
}

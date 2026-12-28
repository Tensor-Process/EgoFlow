import { ApiError, requestJson } from '../../shared/api.js';
import {
  branchName,
  code,
  esc,
  link,
  target,
  type History,
  type Branch,
} from '../versioning/model.js';
import { clock, type Episode } from './model.js';

type Choice = { item_id: string; name: string; count: number; segment_set_id: string | null };
type Action = {
  item_id: string;
  revision_id: string;
  track: string;
  description: string;
  start_us: number;
  end_us: number;
  first_frame: number;
  stop_frame: number;
};
type Plan = {
  plan_id: string;
  episodes: Choice[];
  tracks: string[];
  actions: Action[];
  excluded: Record<string, number>;
  parents: number;
  empty: number;
  hands: number;
  calibrations: number;
  auxiliary: number;
  gap_us: number;
  overlap_us: number;
};
const reasons: Record<string, string> = {
  other_track: '其他轨道',
  rejected: '已拒绝',
  needs_review: '待复核',
  not_approved: '未通过',
  no_description: '无有效描述',
  out_of_range: '越界',
  no_frame: '区间内无帧',
  unchecked: '未勾选',
};
const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

export function openSplit(
  popup: HTMLDialogElement,
  api: string,
  history: History,
  ep: Episode,
  branch: Branch | undefined,
  signal: AbortSignal,
) {
  const sid = ep.snapshot_id;
  const base = code(history.snapshots.find((s) => s.id === sid)!);
  const derived = history.snapshots.filter((s) => s.operation === 'split' && s.parents[0] === sid);
  const url = (snapshot: string, id?: string) =>
    `#/datasets/${history.id}/samples?` +
    new URLSearchParams({ snapshot, ...(id ? { branch: id } : {}) });
  const proposed = '动作-' + base;
  let name = proposed;
  for (let n = 2; history.branches.some((b) => b.name === name); n++) name = proposed + '-' + n;
  popup.classList.add('tl-split');
  popup.innerHTML = `<h2>拆分为独立样本</h2>
    <p>${base}　${esc(ep.sample_name)} · 方案 ${esc(ep.segment_set_id?.slice(0, 8) || '未标注')}</p>
    ${
      derived.length
        ? `<details><summary>查看派生快照 · ${derived.length}</summary>${derived
            .map((s) => {
              const head = history.branches.find((b) => !b.archived && b.head_id === s.id);
              return link(
                url(s.id, head?.id),
                code(s) +
                  ' · ' +
                  s.sample_count +
                  ' 个动作' +
                  (head ? ' · ' + branchName(head) : ''),
              );
            })
            .join('　')}</details>`
        : ''
    }
    <section class="tl-filters">
      <label>拆分范围<select name="scope"><option value="one">当前 Episode</option>
        <option value="some">勾选 Episode</option><option value="all">全部 Episode</option></select></label>
      <label>纳入动作<select name="review"><option value="default">排除待复核与已拒绝</option>
        <option value="approved">仅已通过</option><option value="all">包括待复核</option></select></label>
      <label>动作轨道<select name="track"><option value="">全部轨道</option></select></label>
    </section>
    <section class="tl-choices" hidden></section>
    <section class="tl-summary" aria-live="polite"><strong class="tl-estimate"></strong><p></p><small></small></section>
    <ol aria-label="选择动作"></ol>
    <section class="tl-filters">
      <label>输出位置<select name="dest"><option value="fork">新建分支并提交快照</option>
        ${branch ? `<option value="current">提交到当前分支 · ${branchName(branch)}</option>` : ''}</select></label>
      <label>新分支名称<input name="fork" maxlength="80" value="${esc(name)}"></label>
    </section>
    <small class="tl-effect"></small><p role="alert"></p>
    <div><button data-act="cancel">返回预览</button><button class="tl-primary" data-confirm disabled>确认拆分</button></div>`;
  const find = <T extends HTMLElement = HTMLElement>(q: string) => popup.querySelector<T>(q)!;
  const select = (name: string) => find<HTMLSelectElement>(`select[name=${name}]`);
  const scope = select('scope'),
    review = select('review'),
    track = select('track'),
    dest = select('dest');
  const choices = find('.tl-choices'),
    list = find('ol'),
    summary = find('.tl-estimate'),
    error = find('[role=alert]');
  const fork = find<HTMLInputElement>('[name=fork]'),
    confirm = find<HTMLButtonElement>('[data-confirm]');
  let pending: AbortController | undefined,
    writing = false;
  let ready: { plan: Plan; selection: object } | undefined;
  let retry: { signature: string; id: string } | undefined;
  const checked = (el: HTMLElement, on: boolean) =>
    Array.from(el.querySelectorAll<HTMLInputElement>('input'))
      .filter((i) => i.checked === on)
      .map((i) => i.value);
  function refresh() {
    const create = dest.value === 'fork';
    fork.parentElement!.hidden = !create;
    find('.tl-effect').textContent = create
      ? '只引用源视频。原分支和父快照保持不变。'
      : '当前分支将切换为动作样本。原 Episode 仍保留在历史快照中。';
    const count = ready?.plan.actions.length || 0;
    confirm.disabled = writing || !count || (create && !fork.value.trim());
    confirm.textContent = writing ? '正在提交…' : count ? `创建 ${count} 个动作样本` : '确认拆分';
  }
  async function estimate(recheck = false) {
    pending?.abort();
    pending = new AbortController();
    const req = pending.signal;
    ready = undefined;
    refresh();
    error.textContent = '';
    find('.tl-summary p').textContent = find('.tl-summary small').textContent = '';
    choices.hidden = scope.value !== 'some';
    const ids =
      scope.value === 'some' ? checked(choices, true) : scope.value === 'one' ? [ep.item_id] : null;
    if (!recheck) list.replaceChildren();
    if (ids && !ids.length && choices.childElementCount) {
      summary.textContent = '请至少勾选一个 Episode';
      return;
    }
    const selection = {
      snapshot_id: sid,
      item_ids: ids && !ids.length ? [ep.item_id] : ids,
      review: review.value,
      track: track.value || null,
      excluded_revisions: checked(list, false),
    };
    summary.textContent = '正在核对动作与视频帧…';
    try {
      const plan = await requestJson<Plan>(api + '/segment-splits/preview', {
        body: selection,
        signal: req,
      });
      if (req.aborted || signal.aborted) return;
      if (!choices.childElementCount)
        choices.innerHTML = plan.episodes
          .map(
            (e) =>
              `<label><input type="checkbox" value="${esc(e.item_id)}" ${ep.item_id === e.item_id ? 'checked' : ''}>${esc(e.name)} · ${e.count} 个动作 · ${esc(e.segment_set_id?.slice(0, 8) || '无区间')}</label>`,
          )
          .join('');
      if (!recheck) {
        track.innerHTML =
          '<option value="">全部轨道</option>' +
          plan.tracks.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
        track.value = selection.track || '';
        const names = new Map(plan.episodes.map((e) => [e.item_id, e.name]));
        list.innerHTML = plan.actions
          .map(
            (a) => `<li><label><input type="checkbox" value="${esc(a.revision_id)}" checked>
          <span>${esc(a.description)}<small>${esc(names.get(a.item_id) || '')} · ${esc(a.track)} · ${clock(a.start_us)} – ${clock(a.end_us)} · ${a.stop_frame - a.first_frame} 帧</small></span></label></li>`,
          )
          .join('');
      }
      const count = plan.actions.length;
      const excluded = Object.entries(plan.excluded).map(([key, n]) => reasons[key] + ' ' + n);
      summary.textContent = count
        ? `预计 ${count} 条独立样本，来自 ${plan.parents} 个 Episode`
        : '没有可拆分的动作，请检查区间和筛选条件';
      find('.tl-summary p').textContent =
        `手部 ${plan.hands}　标定 ${plan.calibrations}　传感器数据 ${plan.auxiliary}　缺口 ${clock(plan.gap_us, 2)}　重叠 ${clock(plan.overlap_us, 2)}`;
      find('.tl-summary small').textContent = [`无可用动作的任务 ${plan.empty}`, ...excluded].join(
        '　',
      );
      ready = { plan, selection };
      refresh();
    } catch (err) {
      if (!req.aborted) {
        summary.textContent = '预估失败，请重新选择范围或筛选条件';
        error.textContent = message(err);
      }
    }
  }
  for (const el of [scope, choices, track, review, list])
    el.onchange = () => {
      if (el === scope || el === choices) track.value = '';
      void estimate(el === list);
    };
  dest.onchange = fork.oninput = refresh;
  confirm.onclick = async () => {
    if (!ready || confirm.disabled) return;
    const command = {
      selection: ready.selection,
      plan_id: ready.plan.plan_id,
      target:
        dest.value === 'current' && branch
          ? target(branch)
          : { name: fork.value.trim(), snapshot_id: sid },
    };
    const signature = JSON.stringify(command);
    if (retry?.signature !== signature) retry = { signature, id: crypto.randomUUID() };
    writing = true;
    popup.inert = true;
    refresh();
    try {
      const result = await requestJson<{ snapshot_id: string; branch_id: string }>(
        api + '/segment-splits',
        { body: { ...command, request_id: retry.id }, signal },
      );
      if (signal.aborted) return;
      popup.close();
      location.hash = url(result.snapshot_id, result.branch_id);
    } catch (err) {
      error.textContent =
        message(err) +
        (err instanceof ApiError && err.code === 'HEAD_MOVED'
          ? '。可从本次预览的快照新建分支。'
          : '');
    } finally {
      popup.inert = false;
      writing = false;
      refresh();
    }
  };
  popup.oncancel = (e) => {
    if (writing) e.preventDefault();
  };
  popup.onclose = () => {
    if (popup.open) return;
    pending?.abort();
    popup.classList.remove('tl-split');
    popup.onclose = popup.oncancel = null;
  };
  popup.showModal();
  void estimate();
}

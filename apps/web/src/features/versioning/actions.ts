import { msg, t } from '../../shared/format.js';
import { requestJson } from '../../shared/api.js';
import { thumbnail } from '../timeline/axis.js';
import { createPlayer } from '../datasets/player.js';
import { clock, type Episode, type Thumb } from '../timeline/model.js';
import { branchName, button, esc, link, target, type Item, type Workspace } from './model.js';

// Both controls and overlays use the first included frame as local t=0.
// The media resource itself stays on the original video clock.
export function attachAction(panel: HTMLElement, signal: AbortSignal) {
  const startUs = Number(panel.dataset.start),
    endUs = Number(panel.dataset.end);
  const durationUs = endUs - startUs;
  const node = panel.querySelector<HTMLElement>('.ep-player')!;
  const seek = (us: number) => {
    video.currentTime = (startUs + Math.max(0, Math.min(durationUs - 1, us))) / 1e6;
  };
  const player = createPlayer(node, signal, {
    startUs,
    durationUs,
    onSeek: seek,
    formatTime: (us) => clock(us, 2),
  });
  const { video } = player;
  let frame = 0;
  let finished = false;
  function check() {
    if (signal.aborted) return;
    const us = Math.round(video.currentTime * 1e6);
    if (us >= endUs) {
      video.pause();
      finished = true;
      seek(durationUs - 1);
    } else if (us < startUs) seek(0);
  }
  function tick() {
    check();
    if (!video.paused && !signal.aborted) frame = requestAnimationFrame(tick);
  }
  video.addEventListener('loadedmetadata', () => seek(0), { signal });
  video.addEventListener(
    'play',
    () => {
      if (finished || video.currentTime * 1e6 >= endUs - 1) seek(0);
      finished = false;
      cancelAnimationFrame(frame);
      tick();
    },
    { signal },
  );
  video.addEventListener(
    'seeked',
    () => {
      if (video.currentTime * 1e6 < endUs - 1) finished = false;
      check();
    },
    { signal },
  );
  video.addEventListener('timeupdate', check, { signal });
  signal.addEventListener('abort', () => cancelAnimationFrame(frame), { once: true });
  player.load({ sample_name: panel.dataset.name! }, panel.dataset.video!);
}

export async function renderThumbnail(img: HTMLImageElement, signal: AbortSignal) {
  const [thumb] = await requestJson<Thumb[]>(img.dataset.thumb!, { signal });
  if (!thumb) throw new Error(msg('动作首帧不可用'));
  const frame = await thumbnail(thumb);
  if (!signal.aborted) img.replaceWith(frame);
}

export function parentLink(w: Workspace, item: Item) {
  const snapshot = item.parent_snapshot_id!;
  const branch = w.branches.find((b) => b.head_id === snapshot)?.id || w.branch.id;
  return link(
    w.url('timeline', { branch, snapshot, index: String(item.parent_position) }),
    `${msg('查看父任务 ·')} ` + w.label(snapshot),
  );
}
function parentBranches(w: Workspace, item: Item) {
  const descendants = new Set([item.parent_snapshot_id]);
  for (const s of [...w.data.snapshots].reverse()) {
    if (!s.action_count && s.parents.some((p) => descendants.has(p))) descendants.add(s.id);
  }
  return w.branches.filter((b) => descendants.has(b.head_id));
}
export function actionPanel(w: Workspace, item: Item, current: boolean) {
  const targets = parentBranches(w, item);
  const changed = item.description !== item.original_action;
  return `<section class="action-source">
    <small>${msg('父任务 ·')} ${esc(item.action_track || '')} · ${item.stop_frame! - item.first_frame!} ${msg('帧', item.stop_frame! - item.first_frame!)}</small>
    <p>${esc(item.parent_description || msg('未填写长程描述'))}</p>
    ${changed ? `<small>${msg('原区间描述')}</small><p>${esc(item.original_action || '')}</p>` : ''}
    ${
      changed && targets.length
        ? `<div class="row"><select aria-label="${msg('父任务目标分支')}" data-parent>
       ${targets.map((b) => `<option value="${esc(b.id)}">${branchName(b)} · ${w.label(b.head_id)}</option>`).join('')}
       </select>${button(msg('将修订应用到父任务区间'), 'apply-parent')}</div>`
        : ''
    }
    ${changed && !targets.length ? `<small>${msg('若要回写，请先从父快照新建分支。')}</small>` : ''}
    ${current ? button(msg('从当前快照移除动作'), 'remove-action') : ''}
  </section>`;
}

export async function applyToParent(w: Workspace, item: Item, branchId: string) {
  const branch = parentBranches(w, item).find((b) => b.id === branchId);
  if (!branch) throw new Error(msg('未找到父任务分支'));
  const parent = await w.byStream(branch.head_id, item.video_stream_id);
  if (!parent || parent.action_id) throw new Error(msg('父分支已不包含来源任务'));
  const ep = await w.request<Episode>(
    `/snapshots/${branch.head_id}/samples/${parent.item_id}/timeline`,
  );
  const seg = ep.segments.find((s) => s.segment_id === item.segment_id);
  if (!seg || seg.revision_id !== item.action_revision_id)
    throw new Error(msg('来源区间已删除或已修订，请返回父任务比较后再操作。'));
  if (
    !confirm(
      `${t('在分支「')}${branch.name}${t('」创建父任务快照？\n\n原描述')}　${seg.description}${t('\n新描述')}　${item.description}`,
    )
  )
    return;
  const result = await w.request<{ snapshot_id: string }>('/annotation-edits', {
    ...target(branch),
    request_id: crypto.randomUUID(),
    item_id: parent.item_id,
    expected_segment_set_id: ep.segment_set_id,
    message: '应用动作样本的描述修订',
    operations: [
      {
        op: 'edit',
        segment_id: seg.segment_id,
        expected_revision_id: seg.revision_id,
        description: item.description,
      },
    ],
  });
  return { snapshot: result.snapshot_id, branch: branch.id, index: String(parent.position) };
}

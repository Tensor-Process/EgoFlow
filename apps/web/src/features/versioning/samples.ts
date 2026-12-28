import { formatNumber } from '../../shared/format.js';
import { actionPanel, attachAction, parentLink, renderThumbnail } from './actions.js';
import { icon, playerMarkup } from '../datasets/player.js';
import { nativeStats } from '../datasets/annotations.js';
import { attachHands } from '../datasets/hand-overlay.js';
import {
  Workspace,
  branchSelect,
  snapshotSelect,
  sampleKey,
  type EpisodePage,
  isDerived,
  usesNativeHand,
  branchName,
  button,
  code,
  esc,
  labels,
  link,
  tag,
  type Delta,
  type Item,
  type Snapshot,
} from './model.js';

const handSource = (i: Item) =>
  (!i.hand_id ? '未标注' : usesNativeHand(i) ? 'EgoDex' : 'EgoHand') +
  (i.hand_id && (i.parent_hand_id || i.action_id) ? ' · 继承' : '');
const semanticSource = (i: Item) =>
  i.action_id
    ? i.description === i.original_action
      ? '动作区间'
      : '动作修订'
    : i.native_semantic_id
      ? 'EgoDex'
      : i.clip_id
        ? '模型切片'
        : i.semantic_id
          ? '人工修订'
          : '未标注';

export function media(w: Workspace, s: Snapshot, i: Item | undefined) {
  if (!i) return '<p>此快照不含该样本</p>';
  const path = `${w.api}/versions/${s.version_no}/samples/${i.item_id}`;
  return /* HTML */ `<section
    class="video-panel"
    data-video="${path}/video"
    data-name="${esc(i.sample_name)}"
    data-start="${i.first_pts_us ?? 0}"
    data-end="${i.end_us ?? 0}"
    data-hand="${i.hand_id ? path + '/hands?snapshot_id=' + s.id : ''}"
    data-source="${usesNativeHand(i) ? 'egodex' : 'egohand'}"
  >
    <div class="screen">
      ${i.action_id
        ? playerMarkup
        : `<video src="${path}/video" controls preload="metadata" playsinline></video><canvas hidden></canvas>`}
    </div>
    <div class="bt mt8">
      <span class="truncate">${esc(i.sample_name)}</span>${i.hand_id
        ? /* HTML */ `<label class="row"
            ><input role="switch" type="checkbox" checked />骨骼 · ${handSource(i)}</label
          >`
        : '无手部标注'}
    </div>
    <small data-hand-status role="status" hidden></small>
    <p>${tag(semanticSource(i), 'blue')}　${esc(i.description || '暂无语义描述')}</p>
    <small
      >标定
      ${esc(i.calibration_id?.slice(0, 8) || '缺失')}${i.start_us !== null
        ? ' · 原片 ' +
          (i.start_us / 1e6).toFixed(2) +
          ' – ' +
          ((i.end_us || 0) / 1e6).toFixed(2) +
          ' 秒'
        : ''}</small
    >${i.egodex
      ? `<details><summary>EgoDex 原生信息</summary>${nativeStats(i.egodex)}<p>${esc(i.egodex.task)} · ${esc(i.egodex.environment)}</p><p>${esc(i.egodex.objects.join(' · '))}</p><p>${i.egodex.image_width} × ${i.egodex.image_height} · 置信度轨迹 ${i.egodex.confidence_count} 条</p></details>`
      : ''}
  </section>`;
}

const thumbnailUrl = (id: string) => `/api/thumbnails/${encodeURIComponent(id)}/image`;

function thumbnail(i: Item, w: Workspace) {
  if (i.action_id)
    return `<img alt="动作首帧" data-thumb="${w.api}/snapshots/${w.selected.id}/samples/${i.item_id}/filmstrip?count=1">`;
  const overlay = i.hand_id && i.hand_thumbnail_id;
  const id = overlay || i.base_thumbnail_id;
  if (!id) return '<div class="blank">暂无缩略图</div>';
  const original = overlay && i.base_thumbnail_id ? thumbnailUrl(i.base_thumbnail_id) : '';
  return `<img loading="lazy" alt="" src="${thumbnailUrl(id)}" data-original="${original}">`;
}

function onThumbnailError(img: HTMLImageElement) {
  const fallback = img.dataset.original;
  const note = img.closest('.sample')?.querySelector<HTMLElement>('[data-preview-note]');
  if (note) note.hidden = false;
  if (fallback && fallback !== img.getAttribute('src')) {
    delete img.dataset.original;
    img.src = fallback;
    return;
  }
  const blank = document.createElement('div');
  blank.className = 'blank';
  blank.textContent = '暂无缩略图';
  img.replaceWith(blank);
}

export function attachMedia(root: HTMLElement, signal: AbortSignal) {
  for (const img of root.querySelectorAll<HTMLImageElement>('.sample img')) {
    if (img.dataset.thumb)
      void renderThumbnail(img, signal).catch(() => {
        if (!signal.aborted) onThumbnailError(img);
      });
    img.addEventListener('error', () => onThumbnailError(img), { signal });
  }
  const players = Array.from(root.querySelectorAll<HTMLVideoElement>('.video-panel video'));
  for (const v of players) {
    const panel = v.closest<HTMLElement>('.video-panel')!;
    const url = panel.dataset.hand;
    if (url)
      attachHands(
        v,
        panel.querySelector('canvas')!,
        panel,
        new URL(url, location.origin),
        panel.dataset.source === 'egodex' ? 'egodex' : 'egohand',
        signal,
        Number(panel.dataset.start),
      );
    if (panel.querySelector('.ep-player')) {
      attachAction(panel, signal);
      continue;
    }
    v.addEventListener(
      'error',
      () => {
        if (!v.src.includes('compatible')) v.src += '?compatible=true';
        else {
          const el = panel.querySelector<HTMLElement>('[role=status]')!;
          el.hidden = false;
          el.textContent = '视频不可用';
        }
      },
      { signal },
    );
    signal.addEventListener(
      'abort',
      () => {
        v.pause();
        v.removeAttribute('src');
        v.load();
      },
      { once: true },
    );
  }
  if (players.length === 2 && !root.querySelector('.ep-player')) {
    for (const v of players) {
      const other = players.find((o) => o !== v)!;
      const sync = () => {
        if (Math.abs(other.currentTime - v.currentTime) > 0.12) other.currentTime = v.currentTime;
      };
      v.addEventListener(
        'play',
        () => {
          sync();
          if (other.paused) void other.play().catch(() => v.pause());
        },
        { signal },
      );
      v.addEventListener('pause', () => other.pause(), { signal });
      v.addEventListener('seeked', sync, { signal });
    }
    players[1].muted = true;
  }
}

export function episodeActions(w: Workspace) {
  const s = w.selected;
  const release = w.data.releases?.find((r) => r.snapshot_id === s.id);
  return /* HTML */ `<div class="episode-actions">
    ${s.action_count
      ? link(w.url('samples', { snapshot: s.id, manage: 'actions' }), '管理独立动作')
      : ''}
    ${s.id !== w.branch.head_id && !isDerived(s) ? button('从此新建分支', 'branch', s.id) : ''}
    ${release
      ? button(icon('download') + '训练导出', 'export', release.id, true)
      : button(icon('download') + '发布并导出', 'release-export', s.id, true)}
  </div>`;
}

function episodeRow(w: Workspace, item: Item, index: number) {
  const name = esc(item.sample_name);
  const description = esc(item.description || '暂无长程任务描述');
  return /* HTML */ `<tr class="sample">
    <td>
      <button
        type="button"
        data-vm="episode"
        data-id="${index}"
        title="预览 ${name}"
        aria-label="预览 ${name}"
        aria-describedby="episode-description-${index}"
      >
        ${thumbnail(item, w)}
        <span class="episode-copy">
          <strong>${name}</strong>
          <span id="episode-description-${index}" title="${description}">${description}</span>
          ${item.hand_id
            ? `<small data-preview-note ${item.hand_thumbnail_id ? 'hidden' : ''}>首帧无骨骼预览</small>`
            : ''}
        </span>
      </button>
    </td>
    <td><span class="episode-label">动作数 </span>${formatNumber(item.segment_count ?? 0)}</td>
    <td><span class="episode-label">手部 </span>${handSource(item)}</td>
    <td>${item.calibration_id ? '已标定' : '无标定'}</td>
    <td>
      ${item.gap_count
        ? `<span class="episode-gap">${formatNumber(item.gap_count)} 处<span class="episode-label">待补标</span></span>`
        : '<span class="episode-none">–</span>'}
    </td>
  </tr>`;
}

export function episodeView(w: Workspace, list: EpisodePage, page: number, pageSize: number) {
  const s = w.selected;
  const stats = s.episode_stats ?? {
    episode_count: list.total,
    segment_count: list.segment_count,
    gap_count: list.gap_count ?? 0,
  };
  const start = page * pageSize;
  return /* HTML */ `<div class="episode-toolbar">
      <div class="episode-pickers">
        ${branchSelect(w, true)} ${snapshotSelect(w, true)}
        ${s.id !== w.branch.head_id ? tag('正在浏览 ' + code(s), 'blue') : ''}
      </div>
      <div class="episode-totals" role="group" aria-label="快照统计">
        <span>${formatNumber(stats.episode_count)} 个样本</span>
        <span>${formatNumber(stats.segment_count)} 个动作片段</span>
        <span class="${stats.gap_count ? 'episode-gap' : ''}"
          >${formatNumber(stats.gap_count)} 处待补标</span
        >
      </div>
    </div>
    <table class="episode-table" aria-label="Episode 列表">
      <thead>
        <tr>
          <th scope="col">样本</th>
          <th scope="col">动作数</th>
          <th scope="col">手部标注</th>
          <th scope="col">相机标定</th>
          <th scope="col">待补标</th>
        </tr>
      </thead>
      <tbody>
        ${list.items.map((item, n) => episodeRow(w, item, start + n)).join('') ||
        '<tr><td colspan="5">该快照没有 Episode。</td></tr>'}
      </tbody>
    </table>
    ${list.total > pageSize
      ? `<div class="end mt">${button('上一页', 'prev', '', false, !page)} ${page + 1} / ${Math.ceil(list.total / pageSize)} ${button('下一页', 'next', '', false, start + pageSize >= list.total)}</div>`
      : ''}`;
}

export function actionView(
  w: Workspace,
  items: Item[],
  selected: Item | undefined,
  page: number,
  edits: Map<string, string>,
) {
  const s = w.selected,
    current = s.id === w.branch.head_id;
  const stats = [
    ['独立动作', s.action_count],
    ['手部标注', s.hand_count],
    ['语义标注', s.semantic_count],
    ['标定', s.calibration_count],
  ];
  const key = selected ? sampleKey(selected) : '';
  return /* HTML */ `<div class="bt mb">
      <div class="row">
        ${tag(
          current ? branchName(w.branch) + ' / ' + code(s) : '正在浏览 ' + code(s),
          'blue',
        )}${stats
          .map(([title, count]) => /* HTML */ `<span>${title} <b>${count}</b></span>`)
          .join('')}
      </div>
      <div class="row">
        ${link(w.url('samples', { snapshot: s.id }), '返回 Episode 列表')}
        ${current
          ? button(
              '提交修订 · ' + edits.size,
              'edit',
              '',
              true,
              !edits.size || Array.from(edits.values()).some((v) => !v.trim()),
            )
          : tag('历史快照 · 只读', 'yellow') + button('从此新建分支', 'branch', s.id)}
      </div>
    </div>
    <div class="sample-layout">
      <section>
        <div class="sample-grid">
          ${items
            .map(
              (i) =>
                /* HTML */ `<button
                  class="sample ${i === selected ? 'selected' : ''}"
                  data-vm="select"
                  data-id="${esc(sampleKey(i))}"
                >
                  ${thumbnail(i, w)}
                  <div>
                    <strong class="truncate">${esc(i.sample_name)}</strong>
                    <div class="bt">
                      <small>手部 · ${handSource(i)}</small
                      ><small
                        >语义 · ${edits.has(sampleKey(i)) ? '已修改' : semanticSource(i)}</small
                      >
                    </div>
                    ${i.action_id
                      ? `<small>${i.stop_frame! - i.first_frame!} 帧 · ${esc(i.action_track || '')}</small>`
                      : i.hand_id
                        ? `<small data-preview-note ${i.hand_thumbnail_id ? 'hidden' : ''}>首帧无骨骼预览</small>`
                        : ''}
                  </div>
                </button>`,
            )
            .join('') || '<p>该快照没有样本。</p>'}
        </div>
        <div class="bt mt">
          <span>共 ${s.sample_count} 条</span>
          <div class="row">
            ${button('上一页', 'prev', '', false, !page)}${page + 1}${button(
              '下一页',
              'next',
              '',
              false,
              (page + 1) * 12 >= s.sample_count,
            )}
          </div>
        </div>
      </section>
      ${selected
        ? /* HTML */ `<aside class="box pad16">
            <div class="bt">
              <h2>样本详情</h2>
              ${parentLink(w, selected)}
            </div>
            ${media(w, s, selected)}
            ${current
              ? /* HTML */ `<label class="stack mt"
                    >修订语义描述<textarea data-edit="${key}" rows="4" maxlength="8192">
${esc(edits.get(key) ?? selected.description ?? '')}</textarea
                    >
                  </label>
                  <small>修订暂存于当前页面，提交后在${branchName(w.branch)}生成一个快照。</small>`
              : ''}
            ${selected.action_id ? actionPanel(w, selected, current) : ''}
          </aside>`
        : ''}
    </div>`;
}

export function diffView(
  w: Workspace,
  left: string,
  right: string,
  deltas: Delta[],
  filter: string,
) {
  const types = ['all', 'added', 'removed', 'hand', 'semantic', 'segments', 'calibration'];
  const filtered = (key: string) => deltas.filter((d) => key === 'all' || d.changes.includes(key));
  return /* HTML */ `<div class="bt mb">
      <h2>对比快照</h2>
      ${button('返回版本历史', 'history')}
    </div>
    <div class="row box pad16 mb">
      <select data-left aria-label="对比起点">
        ${w.snapshots(left)}
      </select>
      →
      <select data-right aria-label="对比终点">
        ${w.snapshots(right)}</select
      >${button('对比', 'refresh-diff', '', true)}
    </div>
    <div class="row mb">
      ${types
        .map((k) =>
          button((labels[k] || '全部') + ' ' + filtered(k).length, 'filter', k, k === filter),
        )
        .join('')}
    </div>
    <div class="box">
      ${filtered(filter)
        .map(
          (d) =>
            /* HTML */ `<div class="bt pad16 divider">
              <span>${esc(d.name)}</span>
              <div class="row">
                ${d.changes.map((k) => tag(labels[k], 'blue')).join('')}${button(
                  '查看差异',
                  'detail',
                  d.stream,
                )}
              </div>
            </div>`,
        )
        .join('') || '<p class="pad">当前范围没有变化。</p>'}
    </div>`;
}

import { icon } from '../datasets/player.js';
import { msg, setHtml, formatNumber, timestamp } from '../../shared/format.js';
import { episodeStats, coverage } from '../../shared/episode-stats.js';
import {
  Workspace,
  branchSelect,
  snapshotMessage,
  branchName,
  button,
  code,
  date,
  esc,
  link,
  tag,
  type Branch,
  type History,
  type Snapshot,
} from './model.js';

const operations: Record<string, string> = {
  import: msg('导入'),
  split: msg('拆分动作'),
  remove_actions: msg('移除动作'),
  cleaning: msg('清洗'),
  hand: msg('手部标注'),
  inherit: msg('切片标注补全'),
  semantic: msg('语义切片'),
  edit: msg('人工修订'),
  restore: msg('恢复'),
  merge_full: msg('完整合并'),
  merge_samples: msg('样本合并'),
  merge_annotations: msg('标注合并'),
};

export function graph(snapshots: Snapshot[], centers?: number[], width = 92) {
  // Walk newest first. Each occupied lane points to the next expected ancestor.
  const lanes: string[] = [];
  const colors = ['#3899ff', '#32d3ac', '#b08aff', '#f4be6a'];
  const positions = snapshots.map((s, i) => {
    let lane = lanes.indexOf(s.id);
    if (lane < 0) {
      lane = lanes.indexOf('');
      if (lane < 0) lane = lanes.length;
    }
    // Siblings keep separate lanes until their shared parent is reached.
    lanes.forEach((id, index) => {
      if (id === s.id) lanes[index] = '';
    });
    lanes[lane] = s.parents[0] || '';
    for (const id of s.parents.slice(1)) {
      if (!lanes.includes(id)) lanes.push(id);
    }
    return { s, lane, y: centers?.[i] ?? 36 + i * 72, color: colors[lane % colors.length] };
  });
  const step = Math.min(20, (width - 20) / Math.max(1, lanes.length - 1));
  const nodes = positions.map((n) => ({
    ...n,
    x: width / 2 + (n.lane - (lanes.length - 1) / 2) * step,
  }));
  const index = new Map(nodes.map((n) => [n.s.id, n]));
  const paths = nodes
    .map((n) =>
      [...n.s.parents, n.s.source_id]
        .map((id) => {
          const p = id && index.get(id);
          if (!p) return '';
          return `<path d="M${n.x} ${n.y} C${n.x} ${n.y + 28} ${p.x} ${p.y - 28} ${p.x} ${p.y}" fill="none" stroke="${n.color}" stroke-width="2" ${id === n.s.source_id ? 'stroke-dasharray="4 4"' : ''}/>`;
        })
        .join(''),
    )
    .join('');
  return `<svg width="100%" height="100%" role="img" aria-label="${msg('版本继承关系')}">${paths}${nodes.map((n) => `<circle cx="${n.x}" cy="${n.y}" r="5.5" fill="${n.color}" />`).join('')}</svg>`;
}

function refs(w: Workspace, s: Snapshot) {
  return (
    w.branches
      .filter((b) => b.head_id === s.id)
      .map((b) => tag(branchName(b), 'blue'))
      .join('') +
    w.data.releases
      .filter((r) => r.snapshot_id === s.id)
      .map((r) => tag(esc(r.name), 'green'))
      .join('') +
    (w.data.tasks.some((t) => t.result_id === s.id && t.state === 'detached')
      ? tag(msg('分支已变化 · 结果单独保存'), 'yellow')
      : '')
  );
}

function provenance(w: Workspace, s: Snapshot) {
  const operation =
    s.operation === 'semantic' &&
    s.parents.length &&
    w.get(s.parents[0]).version_id === s.version_id
      ? msg('语义标注')
      : operations[s.operation] || esc(s.operation);
  const parent = s.parents.length
    ? `${msg('父快照')} ` + s.parents.map((id) => w.label(id)).join(' + ')
    : msg('根快照');
  return [
    operation === esc(snapshotMessage(s)) ? '' : operation,
    parent,
    s.source_id && `${msg('引用')} ` + w.label(s.source_id),
  ]
    .filter(Boolean)
    .join(' · ');
}

function snapshotCells(stats: Snapshot['episode_stats']) {
  return stats
    ? /* HTML */ `<td class="snapshot-stat">
          ${formatNumber(stats.episode_count)}<span> ${msg('个样本', stats.episode_count)}</span>
        </td>
        <td class="snapshot-stat">
          ${formatNumber(stats.segment_count)}<span>
            ${msg('个动作片段', stats.segment_count)}</span
          >
        </td>
        <td class="snapshot-stat ${stats.gap_count ? 'episode-gap' : ''}">
          ${formatNumber(stats.gap_count)} ${msg('处')}<span>${msg('待补标')}</span>
        </td>`
    : `<td colspan="3"><small>${msg('Episode 统计暂不可用')}</small></td>`;
}

function historyRow(w: Workspace, s: Snapshot) {
  return /* HTML */ `<tr class="history-row">
    <td>
      <div class="history-id">
        <input type="checkbox" aria-label="${msg('选择')} ${code(s)}" data-compare="${esc(s.id)}" />
        <button class="textlink" data-vm="inspect" data-id="${esc(s.id)}" aria-haspopup="dialog">
          ${code(s)}
        </button>
      </div>
    </td>
    <td class="history-description">
      <div><strong>${esc(snapshotMessage(s))}</strong>${refs(w, s)}</div>
      <small>${provenance(w, s)}</small>
    </td>
    ${snapshotCells(s.episode_stats)}
    <td>${timestamp(s.created_at)}</td>
    <td>${link(w.url('samples', { snapshot: s.id }), msg('浏览'))}</td>
  </tr>`;
}

export function historyActions(w: Workspace) {
  return /* HTML */ `<div class="episode-actions">
    ${button(icon('diagram-2') + msg('合并版本'), 'merge', '', true, w.data.snapshots.length < 2)}
  </div>`;
}

export function historyView(w: Workspace) {
  const snaps = w.data.snapshots;
  return /* HTML */ `<div class="episode-toolbar">
      <div class="episode-pickers">
        ${branchSelect(w, true)}<span
          >${formatNumber(snaps.length)} ${msg('个快照', snaps.length)}</span
        >
      </div>
      <div class="episode-actions">
        ${button(msg('对比快照'), 'compare', '', false, true)}
        ${button(icon('plus') + msg('新建分支'), 'branch', w.selected.id)}
      </div>
    </div>
    ${w.data.plans
      .map(
        (p) =>
          /* HTML */ `<div class="bt box pad16 mb12">
            ${msg('待完成的合并 ·')}
            ${date(p.created_at)}${link(w.url('merge', { plan: p.id }), msg('继续处理 →'))}
          </div>`,
      )
      .join('')}
    <div class="history-plot">
      <div class="history-lanes">${graph(snaps)}</div>
      <table class="history-table" aria-label="${msg('版本历史')}">
        <thead>
          <tr>
            <th scope="col">${msg('快照')}</th>
            <th scope="col">${msg('版本说明')}</th>
            <th scope="col">${msg('样本数')}</th>
            <th scope="col">${msg('动作片段')}</th>
            <th scope="col">${msg('待补标')}</th>
            <th scope="col">${msg('创建时间')}</th>
            <th scope="col">${msg('操作')}</th>
          </tr>
        </thead>
        <tbody>
          ${snaps.map((s) => historyRow(w, s)).join('')}
        </tbody>
      </table>
    </div>
    <p class="history-legend">
      <span>${msg('实线表示父快照')}</span><span>${msg('虚线表示引用快照')}</span>${msg(
        '勾选两个快照可对比差异。',
      )}
    </p>`;
}

export function mountHistory(w: Workspace, body: HTMLElement) {
  setHtml(body, historyView(w));
  const lanes = body.querySelector<HTMLElement>('.history-lanes')!;
  const rows = Array.from(body.querySelectorAll('.history-row'));
  // Messages, refs and compact rows can wrap. Measure the actual row centers after layout.
  const observer = new ResizeObserver(() => {
    const { top, width } = lanes.getBoundingClientRect();
    const centers = rows.map((row) => {
      const rect = row.getBoundingClientRect();
      return rect.top - top + rect.height / 2;
    });
    setHtml(lanes, graph(w.data.snapshots, centers, width));
  });
  rows.forEach((row) => observer.observe(row));
  w.signal.addEventListener('abort', () => observer.disconnect(), { once: true });
}

export function inspector(w: Workspace, s: Snapshot) {
  return /* HTML */ `<div class="row">${tag(code(s), 'blue')}${refs(w, s)}</div>
    <h2>${esc(snapshotMessage(s))}</h2>
    <p>${date(s.created_at)}</p>
    <p>
      ${msg('父快照')}　${s.parents
        .map((id) => link(w.url('samples', { snapshot: id }), w.label(id)))
        .join(' + ') || msg('无')}
    </p>
    ${s.source_id ? /* HTML */ `<p>${msg('引用快照')}　${w.label(s.source_id)}</p>` : ''}
    <div class="box pad16 snapshot-overview">
      ${episodeStats(s.episode_stats)} ${coverage(s.episode_stats, true)}
    </div>
    <p>
      ${w.data.tasks
        .filter((t) => t.result_id === s.id)
        .map((t) => `${msg('任务')} ` + esc(t.task_id))
        .join('<br>')}
    </p>
    <small>${msg('清单 SHA-256')}　${esc(s.manifest_sha256)}</small>
    <div class="row mt">
      ${button(msg('新建分支'), 'branch', s.id)}${button(
        msg('发布版本', 1),
        'release',
        s.id,
      )}${button(msg('恢复到当前分支'), 'restore', s.id, false, s.id === w.branch.head_id)}
    </div>
    ${s.parents
      .map(
        (id) =>
          /* HTML */ `<p>
            ${link(
              w.url('diff', { left: id, right: s.id }),
              `${msg('与')} ${w.label(id)} ${msg('对比 →')}`,
            )}
          </p>`,
      )
      .join('')}`;
}

export function branchActions(w: Workspace) {
  return /* HTML */ `<div class="episode-actions">
    ${button(icon('plus') + msg('新建分支'), 'branch', w.selected.id, true)}
  </div>`;
}

function branchRow(w: Workspace, b: Branch) {
  const head = w.get(b.head_id);
  const main = b.name === 'main';
  const samples = w.url('samples', { branch: b.id });
  const name = branchName(b);
  return /* HTML */ `<tr>
    <td>
      <div class="branch-name">
        ${icon('diagram-2')} ${b.archived ? `<strong>${name}</strong>` : link(samples, name)}
        ${main ? tag(msg('默认'), 'blue') : b.archived ? tag(msg('已归档')) : ''}
      </div>
    </td>
    <td>
      <div class="branch-snapshot">
        ${icon('layers')}<span>${code(head)} · ${esc(snapshotMessage(head))}</span>
      </div>
    </td>
    ${snapshotCells(head.episode_stats)}
    <td>
      <div class="branch-actions">
        ${b.archived
          ? ''
          : `<div>
          ${link(samples, msg('浏览样本'))}
          ${link(w.url('merge', { branch: b.id }), msg('合并到此分支'))}
        </div>`}
        ${main
          ? ''
          : `<div>
          ${button(msg('重命名'), 'rename', b.id)}
          ${button(b.archived ? msg('重新启用') : msg('归档'), 'archive', b.id)}
        </div>`}
      </div>
    </td>
  </tr>`;
}

function listToolbar(w: Workspace, count: number, unit: string) {
  return /* HTML */ `<div class="episode-toolbar">
    <div class="episode-pickers">
      ${branchSelect(w, true)}<span>${formatNumber(count)} ${unit}</span>
    </div>
  </div>`;
}

export function branches(w: Workspace) {
  return /* HTML */ `${listToolbar(
      w,
      w.data.branches.length,
      msg('个分支', w.data.branches.length),
    )}
    <table class="branch-table" aria-label="${msg('分支管理')}">
      <thead>
        <tr>
          <th scope="col">${msg('分支')}</th>
          <th scope="col">${msg('最新快照')}</th>
          <th scope="col">${msg('样本数')}</th>
          <th scope="col">${msg('动作片段')}</th>
          <th scope="col">${msg('待补标')}</th>
          <th scope="col">${msg('操作')}</th>
        </tr>
      </thead>
      <tbody>
        ${w.data.branches.map((b) => branchRow(w, b)).join('')}
      </tbody>
    </table>`;
}

export function releaseActions(w: Workspace) {
  return /* HTML */ `<div class="episode-actions">
    ${button(icon('plus') + msg('发布版本', 1), 'release', w.selected.id, true)}
  </div>`;
}

function releaseRow(w: Workspace, r: History['releases'][number]) {
  const snapshot = w.get(r.snapshot_id);
  const manifest = `${w.api}/releases/${encodeURIComponent(r.id)}/manifest`;
  return /* HTML */ `<tr>
    <td>
      <div class="release-name">
        ${icon('tag')}
        <div>
          <strong>${esc(r.name)}</strong>
          ${r.message ? `<small>${esc(r.message)}</small>` : ''}
        </div>
      </div>
    </td>
    <td>
      <div class="release-snapshot">
        ${icon('layers')}${link(w.url('samples', { snapshot: r.snapshot_id }), code(snapshot))}
      </div>
    </td>
    ${snapshotCells(snapshot.episode_stats)}
    <td>${timestamp(r.created_at)}</td>
    <td>
      <div class="release-actions">
        <a download="manifest.json" href="${esc(manifest)}"
          >${icon('download')}${msg('下载清单')}</a
        >
        ${button(msg('训练导出'), 'export', r.id)}
      </div>
    </td>
  </tr>`;
}

export function releases(w: Workspace) {
  const items = w.data.releases;
  const toolbar = listToolbar(w, items.length, msg('个发布版本', items.length));
  if (!items.length)
    return /* HTML */ `${toolbar}
      <p class="release-empty">${msg('尚无发布版本。发布后，清单会固定到所选快照。')}</p>`;
  return /* HTML */ `${toolbar}
    <table class="release-table" aria-label="${msg('发布版本')}">
      <thead>
        <tr>
          <th scope="col">${msg('版本')}</th>
          <th scope="col">${msg('关联快照')}</th>
          <th scope="col">${msg('样本数')}</th>
          <th scope="col">${msg('动作片段')}</th>
          <th scope="col">${msg('待补标')}</th>
          <th scope="col">${msg('发布时间')}</th>
          <th scope="col">${msg('操作')}</th>
        </tr>
      </thead>
      <tbody>
        ${items.map((r) => releaseRow(w, r)).join('')}
      </tbody>
    </table>`;
}

import { systemMessage, formatNumber, msg } from '../../shared/format.js';
import { esc, date, button, type Workspace } from './model.js';

export const fields = {
  video: msg('视频'),
  hands: msg('手部骨骼'),
  semantics: msg('语义标注'),
  camera: msg('相机参数'),
};
export type Field = keyof typeof fields;
export type Unit = 'episode' | 'segment';
type Target = { id: string; version: string };
export type Format = {
  target: Target;
  label: string;
  files: string;
  video: string;
  paths: string[];
  locations: Partial<Record<Field, string>>;
  partitioned: boolean;
  required: Field[];
  segment_required: Field[];
  unavailable: string | null;
};
export type Spec = {
  schema_version: 2;
  target: Target;
  selection: { unit: Unit; item_ids?: string[]; parent_release_id?: string };
  content: Record<Field, boolean>;
  split: { eval_percent: number };
};
export type Receipt = {
  id: string;
  created_at: string;
  records: number;
  duration_us: number;
  size_bytes: number;
  sha256: string;
  snapshot_id: string;
  spec: Spec | { unit: Unit; format: string; media: string };
};
export type Info = {
  episode_projection: boolean;
  unit: Unit;
  history: Receipt[];
  targets: Format[];
  parents: {
    snapshot_id: string;
    release_id: string | null;
    name: string | null;
    episodes: number;
    members: number;
  }[];
};
export type Preview = {
  resolved?: { notes?: string[] };
  plan_id: string;
  episodes: number;
  segments: number;
  records: number;
  duration_us: number;
  frames: number;
  train: number;
  evaluation: number;
  parent_extra: number;
  changed: number;
  hands: number;
  calibrations: number;
  sensors: number;
  warnings: string[];
  blocked: string | null;
  issues: { episode_id: string; name: string; detail: string }[];
  retained_ids: string[];
};
export const icon = (name: string) =>
  `<svg aria-hidden="true"><use href="/player-icons.svg#${name}"/></svg>`;
export const action = (id: string, text: string, cls = 'textlink') =>
  `<button type="button" data-go="${id}" class="${cls}">${text}</button>`;
const symbols: Record<string, string> = { native: 'layers', egodex: 'film', lerobot: 'robot' };
const duration = (us: number) =>
  `${Math.floor(us / 60e6)} ${msg('分')} ${+((us % 60e6) / 1e6).toFixed(1)} ${msg('秒')}`;
export const size = (bytes: number) =>
  bytes < 1048576 ? (bytes / 1024).toFixed(1) + ' KB' : (bytes / 1048576).toFixed(1) + ' MB';

export function layout(w: Workspace, info: Info, id: string) {
  const release = w.data.releases.find((r) => r.id === id)!;
  const parents = info.parents.filter((p) => p.release_id);
  const options = info.targets
    .map(
      (f, i) => `<label title="${esc(systemMessage(f.unavailable) || '')}">
   <input type="radio" value="${i}" name="formatId" ${i === 0 ? 'checked' : ''} ${f.unavailable ? 'disabled' : ''}>
   ${icon(Object.hasOwn(symbols, f.target.id) ? symbols[f.target.id] : 'layers')}
   <span>${esc(f.label)}<small>${esc(systemMessage(f.unavailable) || (f.target.id === 'lerobot' ? 'v' + f.target.version + ' · ' : '') + systemMessage(f.files))}</small></span>
   <span class="selected">${icon('check-circle-fill')}</span></label>`,
    )
    .join('');
  return `<section id="export" class="vm-export">
    <header>
     <div class="row-title"><span class="accent">${icon('box-arrow-up')}</span><h2>${msg('训练导出')}</h2>
       <span class="dataset" title="${esc(w.data.name)}">${esc(w.data.name)}</span>
       <span class="source" title="${esc(release.name)}"><span>${esc(release.name)}</span> · ${w.label(release.snapshot_id)}</span></div>
     <div class="row-tools">${action('history', icon('clock-history') + msg('导出历史'), 'plain')}
       <button type="button" class="plain close" aria-label="${msg('关闭')}" data-vm="close">${icon('x-lg')}</button></div>
    </header>
    <div class="content" id="settings">
     <form id="configure" autocomplete="off">
      <fieldset id="fields">
       <section><h3 id="format-title">${msg('导出格式')}</h3>
        <div class="choices formats" role="radiogroup" aria-labelledby="format-title">${options}</div></section>
       <section><h3 id="unit-title">${msg('样本粒度')}</h3>
        <div class="choices units" role="radiogroup" aria-labelledby="unit-title">
         <label><input type="radio" name="unit" value="episode" checked><span>${msg('完整任务 · Episode')}<small>${msg('每个任务一条，保留完整视频')}</small></span></label>
         <label><input type="radio" name="unit" value="segment"><span>${msg('单个动作 · Segment')}<small>${msg('按动作切分，每个片段一条')}</small></span></label>
        </div>
        <div data-original hidden><label><input type="checkbox" name="original"> ${msg('改用父发布版本的原始标注')}</label></div>
        <section data-parent-source hidden><label>${msg('来源 Episode 发布版本')}<select name="parent">
        ${parents.length === 1 ? '' : `<option value="">${msg('选择已发布的父任务版本')}</option>`}
        ${parents.map((p) => `<option value="${esc(p.release_id)}">${esc(p.name)} · ${w.label(p.snapshot_id)} · ${p.episodes} ${msg('个任务', p.episodes)}</option>`).join('')}
        </select></label>
        ${info.parents
          .filter((p) => !p.release_id)
          .map(
            (p) =>
              `<p>${w.label(p.snapshot_id)} ${msg('尚未发布')}　${button(msg('发布来源版本'), 'release', p.snapshot_id)}</p>`,
          )
          .join('')}
        </section>
       </section>
       <section><div class="section-label"><h3 id="content-title">${msg('导出内容')}</h3><span class="muted" id="required"></span></div>
        <div class="checks" id="options" role="group" aria-labelledby="content-title" aria-describedby="required"></div></section>
       <section><div class="section-label"><h3>${msg('数据集划分')}</h3><span class="muted">${msg('同一任务的所有动作始终在同一集合')}</span></div>
        <div class="bar-legend split-labels"><span>${msg('训练集')} <b id="train"></b></span><span>${msg('评估集')} <b id="evaluation"></b></span></div>
        <input type="range" name="train_percent" id="split" min="0" max="100" step="1" value="90" aria-label="${msg('训练集比例')}">
       </section>
      </fieldset>
     </form>
     <aside id="estimate"><div class="preview-body">
      <div class="section-label"><h3>${msg('导出预览')}</h3><span id="state" role="status"></span></div>
      <div id="summary" aria-live="polite"></div>
      <div data-consent hidden><label><input type="checkbox" name="consent"> ${msg('确认使用父任务原时段和原标注')}</label></div>
      <div class="error" data-problem role="alert" tabindex="-1" hidden></div>
     </div></aside>
    </div>
    <section id="panel" hidden></section>
    <footer>
      <div class="footnote">${icon('info-circle')}<span id="note">${msg('固定版本')}<span> ${msg('· 导出不会修改源数据')}</span></span>
      <button class="textlink" type="button" id="jump" hidden>${msg('查看问题')}</button></div>
      <div class="row-tools" id="actions">${action('reset', msg('重置'), 'plain')}<button class="ef-button ef-primary" type="button" id="generate" data-generate disabled>${msg('生成训练包')}</button></div>
      <button class="ef-button" type="button" id="back" hidden>${msg('返回配置')}</button>
    </footer></section>`;
}

export function report(p: Preview, f: Format, spec: Spec, removed: number) {
  const line = (key: string, value: string) =>
    `<div class="statline"><span>${key}</span><strong>${esc(value)}</strong></div>`;
  const percent = spec.split.eval_percent;
  const note =
    percent === 0 || percent === 100
      ? percent
        ? msg('全部样本分入评估集。')
        : msg('全部样本分入训练集。')
      : p.records && (!p.train || !p.evaluation)
        ? msg('按任务分组后有一个集合为空，可调整比例。')
        : msg('按完整任务分组，实际比例可能略有偏差。');
  const coverage = [];
  if (spec.content.hands && p.hands < p.records)
    coverage.push(`${msg('手部')} ${p.hands}/${p.records}`);
  if (spec.content.camera && p.calibrations < p.records)
    coverage.push(`${msg('内参')} ${p.calibrations}/${p.records}`);
  if (spec.content.camera && p.sensors < p.records)
    coverage.push(`${msg('位姿')} ${p.sensors}/${p.records}`);
  return `<div class="snapshot">
    <span><small>${msg('样本数')}</small><b>${p.records} <small>${msg('条')}</small></b></span>
    <span><small>${msg('总时长')}</small><b>${duration(p.duration_us)}</b></span>
    <span><small>${msg('总帧数')}</small><b>${formatNumber(p.frames)}</b></span></div>
    ${removed ? `<div class="statline">${msg('已排除')} ${removed} ${msg('个任务', removed)} ${action('restore', msg('恢复全部'))}</div>` : ''}
    <div class="partition"><h3>${msg('实际划分')}</h3>
     <div class="bar" aria-hidden="true">${p.train ? `<span class="train"></span>` : ''}${p.evaluation ? `<span class="eval"></span>` : ''}</div>
     <div class="bar-legend"><span><i class="dot train"></i>${msg('训练集')} ${p.train} ${msg('条')}</span><span><i class="dot eval"></i>${msg('评估集')} ${p.evaluation} ${msg('条')}</span></div>
     <small>${note}</small></div>
    ${line(msg('来源'), `${p.episodes} ${msg('个任务 ·', p.episodes)} ${p.segments} ${msg('个动作', p.segments)}`)}
    ${line(msg('文件格式'), systemMessage(f.files))}${line(msg('视频保存方式'), systemMessage(f.video))}
    ${(p.resolved?.notes ?? []).map((note) => `<small>${esc(systemMessage(note))}</small>`).join('')}
    ${coverage.length ? line(msg('可用标注'), coverage.join(' · ')) : ''}
    ${spec.selection.parent_release_id ? `<small>${msg('将重新纳入')} ${p.parent_extra} ${msg('个区间，子侧有')} ${p.changed} ${msg('条描述修订。')}</small>` : ''}
    ${
      p.blocked
        ? `<div class="callout warn">${icon('exclamation-triangle-fill')}<div>${esc(systemMessage(p.blocked))}
       ${p.issues.length ? action('issues', msg('查看并处理')) : ''}</div></div>`
        : ''
    }
    ${action('files', icon('folder2-open') + msg('查看文件结构') + icon('chevron-right'), 'cta-link')}`;
}

export function historyRows(w: Workspace, info: Info, href: (d: Receipt) => string) {
  return (
    info.history
      .map((d) => {
        const s = d.spec;
        const label =
          'target' in s
            ? info.targets.find((f) => f.target.id === s.target.id)?.label || s.target.id
            : `Native · ${s.format.toUpperCase()} · ${s.media === 'mp4' ? msg('独立视频') : msg('本机引用')}`;
        const unit = 'selection' in s ? s.selection.unit : s.unit;
        return `<div class="history-row"><div>${esc(label)} · ${unit === 'episode' ? msg('完整任务') : msg('单个动作')} · ${d.records} ${msg('条 ·')} ${duration(d.duration_us)}
       <small>${w.label(d.snapshot_id)} · ${date(d.created_at)}</small>
       <details><summary>${msg('查看参数')}</summary><pre>${esc(JSON.stringify(s, null, 2))}</pre><small>SHA-256　${esc(d.sha256)}</small></details></div>
       <a download href="${href(d)}">${msg('下载 ZIP ·')} ${size(d.size_bytes)}</a></div>`;
      })
      .join('') || `<p>${msg('尚无导出记录')}</p>`
  );
}

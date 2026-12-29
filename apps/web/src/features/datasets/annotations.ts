import { msg, escapeHtml as esc, formatNumber as number } from '../../shared/format.js';
import { icon } from '../../shared/components.js';
import type { Sample, EgoDexSummary } from './types.js';

export const handLegend = `<div class="ef-handlegend">
  <span><i class="ef-dot"></i>${msg('左手')}</span><span><i class="ef-dot ef-rightdot"></i>${msg('右手')}</span>
</div>`;

export const handIcon =
  '<svg class="hat-hand" viewBox="0 0 24 24" aria-hidden="true"><use href="#nav-hand-icon"></use></svg>';

function semanticFields(data: EgoDexSummary) {
  const fields = [
    [msg('任务'), data.task],
    [msg('物体'), data.objects.join(' · ')],
    [msg('动作'), data.verbs.join(' · ')],
    [msg('环境'), data.environment],
  ];
  return `<dl class="ef-nativefields">${fields
    .filter(([, value]) => value)
    .map(([name, value]) => `<dt>${name}</dt><dd>${esc(value)}</dd>`)
    .join('')}</dl>`;
}

function semanticSection(sample: Sample, mode: 'gallery' | 'preview' | 'hand') {
  const preview = mode !== 'gallery';
  const data = sample.egodex;
  const selected = sample.snapshot_semantic;
  if (selected?.source === 'none')
    return `<h2>${msg('语义标注')}</h2><p class="ct-muted">${msg('暂无语义标注')}</p>`;
  if (selected && selected.source !== 'egodex') {
    const source = selected.source === 'manual' ? msg('人工修订') : msg('模型切片');
    return `<div class="sct-sectionline"><h2>${msg('语义标注')}</h2><span class="ef-format">${source}</span></div>
      ${preview ? '' : `<div class="sct-clipname ef-mono">${esc(sample.sample_name)}</div>`}
      <p class="sct-description" aria-live="polite">${esc(selected.description)}</p>`;
  }
  if (!data) return `<h2>${msg('语义标注')}</h2><p class="ct-muted">${msg('暂无语义标注')}</p>`;
  const heading = `<div class="sct-sectionline"><h2>${msg('语义标注')}</h2><span class="ef-format">EgoDex</span></div>`;
  const description = `<p class="sct-description" aria-live="polite">${esc(selected?.description ?? data.description ?? msg('无可确定的任务描述'))}</p>`;
  if (mode === 'hand') return heading + description;
  return `${heading}
    ${preview ? '' : `<div class="sct-clipname ef-mono">${esc(sample.sample_name)}</div>`}
    <p class="ct-muted">${data.duration_us ? (data.duration_us / 1e6).toFixed(2) + ` ${msg('秒 ·')} ` : ''}${number(data.frame_count)} ${msg('帧', data.frame_count)}</p>
    ${preview ? '' : '<div class="ct-formdivider"></div>'}
    ${description}${semanticFields(data)}`;
}

export function nativeStats(data: EgoDexSummary) {
  return `<dl class="ef-nativefields">
    <dt>${msg('关节数')}</dt><dd>${data.hand_joint_count}</dd>
    <dt>${msg('追踪帧数')}</dt><dd>${number(data.tracked_frames)} / ${number(data.frame_count)}</dd>
    <dt>${msg('平均置信度')}</dt><dd>${data.mean_hand_confidence == null ? msg('未提供') : (100 * data.mean_hand_confidence).toFixed(1) + '%'}</dd>
  </dl>`;
}

export function previewHandSource(sample: Sample) {
  if (sample.egodex_preview_snapshot_id) return 'egodex';
  return sample.has_hand_annotation ? sample.hand_source : null;
}

export function taskHandClass(sample: Sample) {
  const source = previewHandSource(sample);
  if (!sample.task_sample_status || !source) return '';
  return source === 'egodex' ? 'ef-task-egodex' : 'ef-task-egohand';
}

function handBadge(sample: Sample) {
  const source = previewHandSource(sample);
  if (!source) return '';
  const label = sample.egodex_preview_snapshot_id
    ? msg('EgoDex · 输入快照')
    : source === 'egodex'
      ? 'EgoDex'
      : 'EgoHand';
  return `<span class="ef-format ${taskHandClass(sample)}">${label}</span>`;
}

export function annotationPanel(sample: Sample) {
  const data = sample.egodex;
  const heading = `${semanticSection(sample, 'gallery')}
    <div class="ct-formdivider"></div>
    <div class="sct-sectionline"><h2>${msg('手部标注')}</h2>${handBadge(sample)}</div>`;
  const source = previewHandSource(sample);
  const overview = source ? handLegend : `<p class="ct-muted">${msg('暂无手部标注')}</p>`;
  if (!data) return heading + overview;
  const hands =
    source === 'egodex'
      ? nativeStats(data)
      : overview +
        `<details><summary>${msg('EgoDex 原生手部信息')}</summary>${nativeStats(data)}</details>`;
  return heading + hands + calibration(data);
}

function calibration(data: EgoDexSummary, preview?: Sample) {
  const k = data.intrinsic;
  return `<details><summary>${preview ? icon('chevron-right') : ''}${msg('相机标定与来源')}</summary>
      <p>${data.image_width} × ${data.image_height} ${msg('· 逐帧相机位姿')}</p>
      <p class="ef-mono">fx ${k[0][0].toFixed(2)} · fy ${k[1][1].toFixed(2)}<br>cx ${k[0][2]} · cy ${k[1][2]}</p>
      <p>${msg('原生内参，投影采用零畸变针孔近似。')}</p>
      <p>${msg('置信度轨迹')} ${data.confidence_count} ${msg('条')}</p>
      ${data.description_key ? `<p>${msg('描述字段')} ${esc(data.description_key)}</p>` : ''}
      ${preview ? `<p>${msg('视频帧数')} ${number(data.frame_count)} ${msg('帧', data.frame_count)}</p>` : ''}
      ${preview && (!preview.snapshot_semantic || preview.snapshot_semantic.source === 'egodex') ? semanticFields(data) : ''}
    </details>`;
}

export function previewPanel(sample: Sample, showHands: boolean) {
  const available = previewHandSource(sample);
  const native = available === 'egodex' && sample.egodex;
  return `${semanticSection(sample, 'preview')}
    <div class="ct-formdivider"></div>
    <div class="sct-sectionline"><h2>${msg('手部标注')}</h2>${handBadge(sample)}
      <input type="checkbox" role="switch" aria-label="${msg('显示手部标注')}"
        ${available ? (showHands ? 'checked' : '') : 'disabled'}>
    </div>
    <p role="status" class="ct-muted" hidden></p>
    ${available ? handLegend : `<p class="ct-muted">${msg('暂无手部标注')}</p>`}
    ${native ? nativeStats(native) : ''}`;
}

// The hand task keeps the active source above the sample metadata. Native
// calibration and semantic fields remain available without crowding the video.
export function handPreviewPanel(sample: Sample, position: string) {
  const source = previewHandSource(sample);
  const data = sample.egodex;
  return `<section>
    <div class="sct-sectionline"><h2>${handIcon}${msg('手部标注')}</h2>${handBadge(sample)}</div>
    ${source ? handLegend : `<p class="ct-muted">${sample.annotation_note === 'NO_HAND_DETECTED' ? msg('本次未检出手部') : msg('暂无手部标注')}</p>`}
    ${source === 'egodex' && data ? nativeStats(data) : ''}
  </section>
  <section>
    <h2>${msg('样本信息')}</h2>
    <dl class="ef-nativefields">
      <dt>${msg('视频时长')}</dt><dd data-duration>${data?.duration_us ? (data.duration_us / 1e6).toFixed(2) + ` ${msg('秒')}` : '—'}</dd>
      <dt>${msg('样本序号')}</dt><dd>${esc(position)}</dd>
    </dl>
  </section>
  <section>${semanticSection(sample, 'hand')}</section>
  ${data ? calibration(data, sample) : ''}`;
}

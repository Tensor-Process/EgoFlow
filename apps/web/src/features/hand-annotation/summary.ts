import { icon, statusBadge } from '../../shared/components.js';
import {
  systemMessage,
  msg,
  escapeHtml as esc,
  formatNumber as num,
  timestamp,
} from '../../shared/format.js';
import type { HandTask } from './types.js';
const names: Record<string, string> = {
  running: msg('进行中'),
  paused: msg('已暂停'),
  completed: msg('已完成'),
  terminated: msg('已终止'),
};
const pauseReasons: Record<string, string> = {
  GPU_MEMORY_INSUFFICIENT: msg('显存不足'),
  GPU_UNAVAILABLE: msg('GPU 不可用'),
  MODEL_NOT_CONFIGURED: msg('模型未配置'),
  MODEL_LOAD_FAILED: msg('模型加载失败'),
  MODEL_PROFILE_CHANGED: msg('模型配置已变化'),
};
const phases: Record<string, string> = {
  starting: msg('正在启动'),
  loading_model: msg('正在检查显存并加载模型'),
  pausing: msg('正在暂停'),
  stopping: msg('正在终止'),
  publishing: msg('正在保存结果'),
};
export function taskStatus(t: HandTask, inList = false) {
  const label =
    t.status === 'running'
      ? phases[t.phase] || names[t.status]
      : t.status === 'paused' && pauseReasons[t.last_error_code || '']
        ? `${msg('已暂停（')}${pauseReasons[t.last_error_code!]}${msg('）')}`
        : names[t.status];
  return statusBadge(t.status, label, inList);
}
export function progressBar(t: HandTask) {
  return /* HTML */ `<progress
    max="${Math.max(1, t.submitted_count)}"
    value="${t.progress_completed_count}"
    aria-label="${msg('任务')} ${t.task_no} ${msg('标注进度')}"
  ></progress>`;
}
export function progress(t: HandTask) {
  const done = t.progress_completed_count,
    pct = (100 * done) / Math.max(1, t.submitted_count);
  return /* HTML */ `<div class="ct-progress ct-${t.status}">
    <div>
      <span>${Number(pct.toFixed(1))}%</span>
      <span>${num(done)} / ${num(t.submitted_count)}</span>
    </div>
    ${progressBar(t)}
  </div>`;
}
export function handTaskNotes(t: HandTask) {
  return /* HTML */ `${t.backend === 'legacy' && t.status === 'paused'
    ? /* HTML */ `<p class="ct-note">
        ${msg('旧版远程任务无法继续。可终止任务后新建本地标注任务，已保存的结果会保留。')}
      </p>`
    : ''}
  ${t.error_detail
    ? /* HTML */ `<p class="ct-note">
        ${esc(systemMessage(t.error_detail, t.last_error_code || undefined))}${t.last_error_code
          ? /* HTML */ ` <span class="ef-mono">${esc(t.last_error_code)}</span>`
          : ''}
      </p>`
    : ''}`;
}
export function handTaskSummary(t: HandTask, snapshotHtml = '', partial = false) {
  return /* HTML */ `<section class="hat-summary" aria-label="${msg('手部标注任务摘要')}">
    <header class="ef-heading">
      <div class="ef-detailtitle">
        <h1>${partial ? msg('手部标注部分结果 · 只读') : msg('手部任务详情')}</h1>
        ${taskStatus(t, true)}
      </div>
      <button type="button" class="ef-button ef-quiet" data-action="list">
        ${icon('arrow-left')}${msg('返回任务列表')}
      </button>
    </header>
    ${snapshotHtml}
    <div class="hat-summaryline">
      <span class="ct-progress ct-${t.status}">
        ${t.status === 'completed' ? msg('标注进度') : msg('已完成')}
        ${num(t.progress_completed_count)} / ${num(t.submitted_count)} ${progressBar(t)}
      </span>
      <span>${msg('复用')} ${num(t.reused_count)} ${msg('条')}</span>
      <span>${msg('开始时间')} ${timestamp(t.started_at)}</span>
      ${t.finished_at
        ? `<span>${t.status === 'completed' ? msg('完成时间') : msg('终止时间')} ${timestamp(t.finished_at)}</span>`
        : ''}
    </div>
    ${handTaskNotes(t)}
    <div class="hat-summaryline">
      <span>${msg('待处理')} ${num(t.pending_count)}</span
      ><span>${msg('处理中')} ${num(t.running_count)}</span
      ><span>${msg('执行出错')} ${num(t.error_count)}</span
      ><span>${msg('结果待确认')} ${num(t.unknown_count)}</span>
    </div>
  </section>`;
}

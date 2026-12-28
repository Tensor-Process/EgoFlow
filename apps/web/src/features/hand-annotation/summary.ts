import { icon, statusBadge } from '../../shared/components.js';
import { escapeHtml as esc, formatNumber as num, timestamp } from '../../shared/format.js';
import type { HandTask } from './types.js';
const names: Record<string, string> = {
  running: '进行中',
  paused: '已暂停',
  completed: '已完成',
  terminated: '已终止',
};
const pauseReasons: Record<string, string> = {
  GPU_MEMORY_INSUFFICIENT: '显存不足',
  GPU_UNAVAILABLE: 'GPU 不可用',
  MODEL_NOT_CONFIGURED: '模型未配置',
  MODEL_LOAD_FAILED: '模型加载失败',
  MODEL_PROFILE_CHANGED: '模型配置已变化',
};
const phases: Record<string, string> = {
  starting: '正在启动',
  loading_model: '正在检查显存并加载模型',
  pausing: '正在暂停',
  stopping: '正在终止',
  publishing: '正在保存结果',
};
export function taskStatus(t: HandTask, inList = false) {
  const label =
    t.status === 'running'
      ? phases[t.phase] || names[t.status]
      : t.status === 'paused' && pauseReasons[t.last_error_code || '']
        ? `已暂停（${pauseReasons[t.last_error_code!]}）`
        : names[t.status];
  return statusBadge(t.status, label, inList);
}
export function progressBar(t: HandTask) {
  return /* HTML */ `<progress
    max="${Math.max(1, t.submitted_count)}"
    value="${t.progress_completed_count}"
    aria-label="任务 ${t.task_no} 标注进度"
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
        旧版远程任务无法继续。可终止任务后新建本地标注任务，已保存的结果会保留。
      </p>`
    : ''}
  ${t.error_detail
    ? /* HTML */ `<p class="ct-note">
        ${esc(t.error_detail)}${t.last_error_code
          ? /* HTML */ ` <span class="ef-mono">${esc(t.last_error_code)}</span>`
          : ''}
      </p>`
    : ''}`;
}
export function handTaskSummary(t: HandTask, snapshotHtml = '', partial = false) {
  return /* HTML */ `<section class="hat-summary" aria-label="手部标注任务摘要">
    <header class="ef-heading">
      <div class="ef-detailtitle">
        <h1>${partial ? '手部标注部分结果 · 只读' : '手部任务详情'}</h1>
        ${taskStatus(t, true)}
      </div>
      <button type="button" class="ef-button ef-quiet" data-action="list">
        ${icon('arrow-left')}返回任务列表
      </button>
    </header>
    ${snapshotHtml}
    <div class="hat-summaryline">
      <span class="ct-progress ct-${t.status}">
        ${t.status === 'completed' ? '标注进度' : '已完成'} ${num(t.progress_completed_count)} /
        ${num(t.submitted_count)} ${progressBar(t)}
      </span>
      <span>复用 ${num(t.reused_count)} 条</span>
      <span>开始时间 ${timestamp(t.started_at)}</span>
      ${t.finished_at
        ? `<span>${t.status === 'completed' ? '完成' : '终止'}时间 ${timestamp(t.finished_at)}</span>`
        : ''}
    </div>
    ${handTaskNotes(t)}
    <div class="hat-summaryline">
      <span>待处理 ${num(t.pending_count)}</span><span>处理中 ${num(t.running_count)}</span
      ><span>执行出错 ${num(t.error_count)}</span><span>结果待确认 ${num(t.unknown_count)}</span>
    </div>
  </section>`;
}

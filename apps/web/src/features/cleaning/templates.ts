import {
  actionButton,
  icon,
  taskCapacity,
  taskCreateButton,
  taskDetailHeader,
  pageHeading,
  pagination as taskPagination,
  statusBadge,
  versionPicker,
} from '../../shared/components.js';
import {
  systemMessage,
  msg,
  escapeHtml as esc,
  formatNumber as num,
  timestamp,
} from '../../shared/format.js';
import { taskLabels, taskSnapshotLabel } from '../../shared/tasks.js';
import type { State } from './state.js';
import type { Task, TaskPage } from './types.js';
const statuses: Record<string, string> = {
  running: msg('进行中'),
  paused: msg('已暂停'),
  completed: msg('已完成'),
  terminated: msg('已终止'),
};
const phases: Record<string, string> = {
  starting: msg('正在启动'),
  pausing: msg('正在暂停'),
  stopping: msg('正在终止'),
  publishing: msg('正在保存结果'),
};
const reasons: Record<string, string> = {
  USER_PAUSED: msg('已按请求暂停'),
  USER_TERMINATED: msg('已按请求终止'),
  WORKER_INTERRUPTED: msg('程序中断，已保留检查点'),
  WORKER_START_FAILED: msg('执行器启动失败，可重启'),
  EXECUTION_FAILED: msg('部分样本执行失败，可重启后重试'),
};
function snapshotCell(t: Task, side: 'input' | 'result', inDetail = false) {
  // Give each link a stable focus target when the open dialog refreshes.
  const id = inDetail ? ` id="ct-detail-${side}"` : '';
  const h = t.history;
  if (!h) {
    const label = side === 'input' ? t.input_label_snapshot : t.output_label_snapshot;
    const v = side === 'input' ? t.input_version_no : t.output_version_no;
    if (side === 'result' && t.status !== 'completed') return msg('未生成快照');
    return `<a${id} href="#/datasets/${esc(t.dataset_id)}/versions/${v}">${esc(label)}${msg('（历史样本集）')}</a>`;
  }
  const sid = side === 'input' ? h.input_id : h.result_id;
  const label = esc(taskSnapshotLabel(h, side));
  if (!sid) return t.status === 'terminated' ? msg('已终止，未生成快照') : label;
  const params = new URLSearchParams({ branch: h.branch_id, snapshot: sid });
  return `<a${id} href="#/datasets/${encodeURIComponent(t.dataset_id)}/samples?${esc(params.toString())}">${label}</a>`;
}

export function createTemplates(state: State) {
  function button(text: string, action: string, primary = false, extra = '') {
    return actionButton('clean', text, action, primary, extra);
  }
  function heading(title: string, subtitle: string, action = '') {
    return pageHeading(title, subtitle, action, 'ct-error');
  }
  function status(t: Task) {
    if (t.status !== 'running') {
      return statusBadge(t.status, statuses[t.status], true);
    }
    const done = Math.min(t.submitted_count, t.progress_completed_count),
      percent = done === t.submitted_count ? 100 : Math.min(99.9, (done * 100) / t.submitted_count);
    const label =
      phases[t.phase] || (done === t.submitted_count ? msg('正在保存结果') : msg('进行中'));
    return /* HTML */ `<div class="ct-progress">
      <div>
        ${statusBadge('running', label)}<span class="ef-mono">${Number(percent.toFixed(1))}%</span>
      </div>
      <progress
        max="${t.submitted_count}"
        value="${done}"
        aria-label="${msg('任务')} ${t.task_no} ${msg('清洗进度')}"
      ></progress
      ><small class="ef-mono">${num(done)} / ${num(t.submitted_count)}</small>
    </div>`;
  }
  function actions(t: Task) {
    return /* HTML */ `<div class="ct-rowactions">
      ${t.available_actions
        .map((a) =>
          button(
            taskLabels[a],
            a,
            false,
            `data-id="${t.id}" ${a === 'resume' && !state.capacity.available ? `disabled title="${esc(systemMessage(state.capacity.reason))}"` : ''}`,
          ),
        )
        .join('')}
    </div>`;
  }
  function renderPicker() {
    return versionPicker(
      state.versions,
      state.query,
      state.selectedDataset,
      'clean',
      'ct-source-search',
    );
  }
  function taskRow(t: Task) {
    return /* HTML */ `<tr>
      <td class="ct-number"><span class="ct-label">${msg('任务序号')}</span>${t.task_no}</td>
      <td>${timestamp(t.started_at)}</td>
      <td>
        <div class="ct-snapshot">
          ${icon('layers')}
          <span class="ct-label">${msg('输入快照')}</span>
          ${snapshotCell(t, 'input')}
        </div>
      </td>
      <td>
        <div class="ct-snapshot ct-result">
          ${icon('diagram-2')}
          <span class="ct-label">${msg('清洗结果')}</span>
          <div>
            ${snapshotCell(t, 'result')}
            ${t.status === 'completed'
              ? `<div class="ct-muted">${msg('保留')} ${num(t.accepted_count)} ${msg('条 · 剔除')} ${num(t.rejected_count)} ${msg('条')}</div>`
              : ''}
          </div>
        </div>
      </td>
      <td>${status(t)}</td>
      <td>${actions(t)}</td>
    </tr>`;
  }
  function listPage(data: TaskPage) {
    const createButton = taskCreateButton('clean');
    return (
      heading(msg('数据清洗'), msg('管理清洗任务，保留原始数据与每次检查结果。'), createButton) +
      taskCapacity(state.capacity, 'general', msg('已有清洗任务进行中')) +
      /* HTML */ `<section class="ct-panel">
        <table class="ct-table ct-cleaning" aria-label="${msg('清洗任务')}">
          <thead>
            <tr>
              ${[
                msg('任务序号'),
                msg('开始时间'),
                msg('输入快照'),
                msg('清洗结果'),
                msg('清洗状态'),
                msg('操作'),
              ]
                .map((t) => /* HTML */ `<th scope="col">${t}</th>`)
                .join('')}
            </tr>
          </thead>
          <tbody>
            ${data.tasks.map(taskRow).join('')}
          </tbody>
        </table>
        ${data.tasks.length
          ? ''
          : /* HTML */ `<div class="ef-empty">
              <h2>${msg('暂无清洗任务')}</h2>
              <p>${msg('选择已有快照，开始第一次清洗。')}</p>
              ${createButton}
            </div>`}
        ${taskPagination({
          total: data.total,
          page: state.page,
          size: state.pageSize,
          namespace: 'clean',
          selectId: 'ct-pagesize',
        })}
      </section>`
    );
  }
  const snapshotRule = msg('剔除样本时创建新快照，全部通过时沿用输入快照。');
  function outputRow(destination: string, fork: string, hasBranch: boolean) {
    return /* HTML */ `<div class="ct-setting">
      <label class="ct-destination">
        <span class="ct-setting-name">${icon('diagram-2')}${msg('输出分支')}</span>
        <span class="ct-selectbox">${destination}${icon('chevron-down')}</span>
      </label>
      <div class="ct-output-info">
        ${fork}
        ${hasBranch ? '' : `<p>${msg('该快照没有可直接提交的分支，请填写新分支名称。')}</p>`}
        <p>${snapshotRule}</p>
        <p>${msg('保留本次清洗记录，不自动发布版本。')}</p>
      </div>
    </div>`;
  }
  function createPage() {
    return (
      heading(
        msg('创建清洗任务'),
        msg('选择输入快照和输出分支，提交后自动开始清洗。'),
        `<button type="button" class="ef-button ef-quiet" data-clean="back">${icon('arrow-left')}${msg('返回任务列表')}</button>`,
      ) +
      /* HTML */ `<form id="ct-form">
        <section class="ct-settings">
          <h2>${msg('任务配置')}</h2>
          <div class="ct-setting" id="ct-snapshot-row">
            <label class="ct-setting-name" for="ct-source-toggle">
              ${icon('layers')}<span>${msg('输入快照')}<span class="ef-required">*</span></span>
            </label>
            <div class="ct-selectbox">
              <button
                id="ct-source-toggle"
                type="button"
                data-clean="picker"
                aria-expanded="false"
                aria-controls="ct-picker"
                aria-describedby="ct-source-value ct-inputnote"
              >
                <span id="ct-source-value">${msg('请选择数据集 / 快照')}</span>${icon(
                  'chevron-down',
                )}
              </button>
              <div id="ct-picker" class="ct-picker" hidden>${renderPicker()}</div>
            </div>
            <p id="ct-inputnote" role="status">${msg('仅可选择包含样本的快照。')}</p>
          </div>
          <div class="ct-setting">
            <span class="ct-setting-name">${icon('camera-video')}${msg('清洗规则')}</span>
            <div>
              <strong class="ct-policy"><span class="ef-dot"></span>${msg('视频质量清洗')}</strong>
              <p>${msg('检查黑屏、清晰度、视频完整性、时间轴和重复文件。')}</p>
              <p>${msg('保留通过样本的原始视频与标注引用。')}</p>
              <p class="ct-default-note">${snapshotRule}${msg('保留本次清洗记录。')}</p>
            </div>
          </div>
        </section>
        <div class="ct-formfooter">
          <div>
            <button id="ct-submit" type="submit" class="ef-button ef-primary" disabled>
              ${msg('提交')}</button
            >${button(msg('返回'), 'back')}
          </div>
          <p id="ct-busy" class="ct-note" role="status"></p>
        </div>
      </form>`
    );
  }
  function detailPage(t: Task) {
    const reason = t.pause_reason || t.termination_reason;
    return /* HTML */ `<div class="ct-detail">
      ${taskDetailHeader('clean', t.task_no, status(t))}
      <dl class="ct-detailgrid">
        <dt>${icon('clock')}${msg('开始时间')}</dt>
        <dd>${timestamp(t.started_at)}</dd>
        <dt>${icon('check-circle')}${msg('完成时间')}</dt>
        <dd>${timestamp(t.status === 'completed' ? t.finished_at : null)}</dd>
        ${t.status === 'terminated'
          ? /* HTML */ `<dt>${icon('stop-circle')}${msg('终止时间')}</dt>
              <dd>${timestamp(t.finished_at)}</dd>`
          : ''}
        <dt>${icon('layers')}${msg('输入快照')}</dt>
        <dd>${snapshotCell(t, 'input', true)}</dd>
        <dt class="ct-result">${icon('diagram-2')}${msg('清洗结果')}</dt>
        <dd>${snapshotCell(t, 'result', true)}</dd>
      </dl>
      <dl class="ct-counts">
        <div>
          <dt>${msg('提交数量')}</dt>
          <dd>${num(t.submitted_count)}</dd>
        </div>
        <div>
          <dt>${msg('通过数量')}</dt>
          <dd class="ct-green">${num(t.accepted_count)}</dd>
        </div>
        <div>
          <dt>${msg('不合格数量')}</dt>
          <dd>${num(t.rejected_count)}</dd>
        </div>
        <div class="ct-secondary">
          <dt>${msg('执行失败')}</dt>
          <dd>${num(t.error_count)}</dd>
        </div>
        <div class="ct-secondary">
          <dt>${msg('待处理')}</dt>
          <dd>${num(t.pending_count)}</dd>
        </div>
        <div class="ct-secondary">
          <dt>${msg('处理中')}</dt>
          <dd>${num(t.running_count)}</dd>
        </div>
      </dl>
      ${reason ? `<p class="ct-note">${esc(reasons[reason] || reason)}</p>` : ''}
      ${t.last_error_code ? `<p class="ef-mono">${esc(t.last_error_code)}</p>` : ''}
      <p class="ct-hint">
        ${icon('info-circle')}
        ${msg('执行失败不计为不合格。重启会保留已完成的判定，并重试未完成样本。')}
      </p>
      <footer>${button(msg('关闭'), 'close', false, 'id="ct-detail-dismiss"')}</footer>
    </div>`;
  }
  function terminatePage(id: string) {
    return `<div class="ef-dialoghead"><h2>${msg('终止清洗任务？')}</h2></div>
      <p>${msg('任务会在当前样本处理结束后终止，不生成结果快照。已保存的检查记录会保留。')}</p>
      <div class="ef-dialogactions">
        ${button(msg('取消'), 'close')}${button(
          msg('终止任务'),
          'confirm-terminate',
          true,
          `data-id="${id}"`,
        )}
      </div>`;
  }
  return {
    button,
    heading,
    status,
    actions,
    renderPicker,
    outputRow,
    listPage,
    createPage,
    detailPage,
    terminatePage,
  };
}

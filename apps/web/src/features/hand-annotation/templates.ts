import {
  actionButton,
  annotationOutputBranch,
  icon,
  taskCapacity,
  taskCreateButton,
  taskDetailHeader,
  pageHeading,
  pagination as taskPagination,
  versionPicker,
} from '../../shared/components.js';
import {
  systemMessage,
  msg,
  escapeHtml as esc,
  formatNumber as num,
  timestamp,
} from '../../shared/format.js';
import { sampleVersion, taskLabels } from '../../shared/tasks.js';
import type { State } from './state.js';
import { handTaskNotes, progress, progressBar, taskStatus } from './summary.js';
import type { HandTask, InputOptions, TaskPage } from './types.js';

function partialPreview(t: HandTask) {
  if ((t.status !== 'paused' && t.status !== 'terminated') || !t.progress_completed_count)
    return '';
  return `#/datasets/${encodeURIComponent(t.dataset_id)}/versions/${t.version_no}?hand_task_id=${encodeURIComponent(t.id)}&completed_only=1`;
}

function taskLabel(t: HandTask) {
  return esc(
    t.task_snapshot ? `${t.dataset_name} / ${sampleVersion(t, t.version_no)}` : t.label_snapshot,
  );
}

export function createTemplates(state: State) {
  function button(text: string, action: string, primary = false, extra = '') {
    return actionButton('hand', text, action, primary, extra);
  }
  function heading(title: string, subtitle: string, action = '') {
    return pageHeading(title, subtitle, action, 'hat-error');
  }
  function rowActions(t: HandTask) {
    return /* HTML */ `<div class="ct-rowactions">
      ${t.available_actions
        .map((a) =>
          button(
            taskLabels[a],
            a,
            false,
            `data-id="${t.id}" ${a === 'resume' && !state.capacity.available && state.capacity.active_task_id !== t.id ? `disabled title="${esc(systemMessage(state.capacity.reason))}"` : ''}`,
          ),
        )
        .join(' ')}
    </div>`;
  }
  function picker() {
    return versionPicker(state.versions, state.query, state.selectedDataset, 'hand', 'hat-search');
  }
  function taskRow(t: HandTask) {
    const label = taskLabel(t);
    const partial = partialPreview(t);
    const hasResult =
      t.status === 'completed' && t.task_snapshot && t.task_snapshot.state !== 'pending';
    const status = taskStatus(t, true);
    return /* HTML */ `<tr>
      <td>
        <div class="hat-dataset">
          ${icon('layers')}
          <a
            href="#/datasets/${t.dataset_id}/versions/${t.version_no}?hand_task_id=${t.id}"
            title="${label}"
            >${label}</a
          >
          <button
            type="button"
            class="hat-info"
            data-hand="info"
            data-id="${t.id}"
            aria-label="${msg('数据集快照及任务信息')}"
            title="${msg('任务 #')}${t.task_no}"
          >
            ${icon('info-circle')}
          </button>
        </div>
        ${partial
          ? `<a class="hat-result hat-partial" href="${esc(partial)}">${icon('play-btn')}${msg('预览部分结果')}</a>`
          : ''}
        ${hasResult
          ? `<a class="hat-result" href="#/datasets/${t.dataset_id}/history?task=${t.id}">${icon('diagram-2')}${msg('结果快照')}</a>`
          : ''}
      </td>
      <td><span class="ct-label">${msg('开始时间')}</span>${timestamp(t.started_at)}</td>
      <td>
        ${t.status === 'paused' && t.last_error_code
          ? `<button type="button" class="hat-errorstatus" data-hand="info" data-id="${t.id}">${status}</button>`
          : status}
      </td>
      <td>${progress(t)}</td>
      <td><span class="ct-label">${msg('数据量')}</span>${num(t.submitted_count)} ${msg('条')}</td>
      <td>${rowActions(t)}</td>
    </tr>`;
  }
  function listPage(data: TaskPage) {
    const createButton = taskCreateButton('hand');
    return (
      heading(msg('手部标注'), msg('管理手部标注任务，查看各分支的标注结果。'), createButton) +
      taskCapacity(state.capacity, 'hand', msg('已有手部任务进行中')) +
      /* HTML */ `<section class="ct-panel">
        <table class="ct-table hat-table" aria-label="${msg('手部标注任务')}">
          <thead>
            <tr>
              ${[
                msg('数据集/快照'),
                msg('开始时间'),
                msg('标注状态'),
                msg('标注进度'),
                msg('数据量'),
                msg('操作'),
              ]
                .map((s) => /* HTML */ `<th scope="col">${s}</th>`)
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
              <h2>${msg('暂无手部标注任务')}</h2>
              <p>${msg('选择已有数据集快照，开始第一次手部标注。')}</p>
              ${createButton}
            </div>`}
        ${taskPagination({
          total: data.total,
          page: state.page,
          size: state.pageSize,
          namespace: 'hand',
          selectId: 'hat-pagesize',
        })}
      </section>`
    );
  }
  function datasetFields() {
    return /* HTML */ `<div class="sct-pair sct-data">
      <div id="hat-snapshot">
        <label class="sct-label" for="hat-source-toggle">
          ${icon('layers')}<span>${msg('输入快照')}<span class="ef-required">*</span></span>
        </label>
        <div class="ct-selectbox">
          <button
            id="hat-source-toggle"
            type="button"
            class="ct-select-value"
            data-hand="picker"
            aria-expanded="false"
            aria-controls="hat-picker"
            aria-describedby="hat-inputnote"
          >
            <span id="hat-source-value">${msg('请选择数据集 / 快照')}</span>${icon('chevron-down')}
          </button>
          <div id="hat-picker" class="ct-picker" hidden>${picker()}</div>
        </div>
        <p id="hat-inputnote" role="status">${msg('仅可选择包含样本的快照。')}</p>
      </div>
      ${state.versions.some((v) => v.targets?.length)
        ? `<section data-branch-picker>${annotationOutputBranch(
            `<select disabled><option>${msg('请先选择输入快照')}</option></select>`,
            '',
            true,
          )}</section>`
        : ''}
    </div>`;
  }
  function annotationFields(data: InputOptions) {
    return /* HTML */ `<div class="sct-pair hat-camera">
        <div class="sct-field">
          <span id="hat-camera-label" class="sct-label"
            >${icon('camera-video')}${msg('相机标定')}</span
          >
          <div id="hat-calibration" role="status" aria-labelledby="hat-camera-label">
            ${icon('check-circle')}<span>${msg('选择快照后检查标定覆盖情况')}</span>
          </div>
        </div>
        <div class="hat-help">
          ${icon('info-circle')}
          <p>${msg('标注提交时选定的快照，保留原有标注。')}</p>
        </div>
      </div>
      <div class="sct-pair hat-runtime">
        <div class="sct-field">
          <label for="hat-connection" class="sct-label"
            >${icon('hdd-stack')}${msg('标注服务')}</label
          >
          <div>
            <textarea id="hat-connection" rows="1" readonly>${esc(data.connection)}</textarea>
            <p>${msg('每次启动与重启时自动校验可用性。')}</p>
          </div>
        </div>
        <div class="sct-field">
          <label for="hat-revision" class="sct-label">
            ${icon('box')}<span>${msg('模型版本')}<span class="ef-required">*</span></span>
          </label>
          <div>
            <textarea
              id="hat-revision"
              rows="1"
              placeholder="${msg('尚未配置本地模型')}"
              readonly
              required
            >
${esc(state.revision)}</textarea
            >
            <p>
              ${state.revision
                ? msg('标注结果将关联本次模型版本。')
                : msg('请配置 models/egohand/runtime.json 并重启工作台。')}
            </p>
          </div>
        </div>
      </div>`;
  }
  function createPage(data: InputOptions) {
    return (
      heading(
        msg('创建手部标注任务'),
        msg('选择数据集快照，提交后检查显存、加载模型并开始标注。'),
        `<button type="button" class="ef-button ef-quiet" data-hand="back">${icon('arrow-left')}${msg('返回任务列表')}</button>`,
      ) +
      /* HTML */ `<form id="hat-form">
        <div class="sct-rail">
          <section>
            <h2>${icon('circle')}${msg('选择数据集')}</h2>
            <div class="sct-settings">${datasetFields()}</div>
          </section>
          <section>
            <h2>${icon('circle')}${msg('标注配置')}</h2>
            <div class="sct-settings">${annotationFields(data)}</div>
          </section>
        </div>
        <div class="ct-formfooter">
          <div>
            <button type="submit" id="hat-submit" class="ef-button ef-primary" disabled>
              ${msg('提交')}</button
            >${button(msg('返回'), 'back')}
          </div>
          <p id="hat-busy" class="ct-note" role="status" hidden></p>
        </div>
      </form>`
    );
  }
  function detailPage(t: HandTask) {
    const partial = partialPreview(t);
    return /* HTML */ `<div class="ct-detail">
      ${taskDetailHeader('hand', t.task_no, taskStatus(t, true))}
      <div class="sct-detail-body hat-detail-body">
        <dl class="hat-snapshot">
          <dt>${icon('layers')}${msg('数据集 / 快照')}</dt>
          <dd>${taskLabel(t)}</dd>
        </dl>
        <dl class="sct-facts">
          <div ${t.finished_at ? 'class="hat-timed"' : ''}>
            <dt>${icon('clock')}${msg('开始时间')}</dt>
            <dd>${timestamp(t.started_at)}</dd>
          </div>
          ${t.finished_at
            ? /* HTML */ `<div>
                <dt>
                  ${icon('clock')}${t.status === 'completed' ? msg('完成时间') : msg('终止时间')}
                </dt>
                <dd>${timestamp(t.finished_at)}</dd>
              </div>`
            : ''}
          <div>
            <dt>${icon('repeat')}${msg('复用')}</dt>
            <dd>${num(t.reused_count)} ${msg('条')}</dd>
          </div>
        </dl>
        <dl class="sct-totals">
          <div class="ct-progress ct-${t.status}">
            <dt>${msg('标注进度')}</dt>
            <dd>
              ${num(t.progress_completed_count)} / ${num(t.submitted_count)} ${progressBar(t)}
            </dd>
          </div>
          <div>
            <dt>${msg('待处理')}</dt>
            <dd>${num(t.pending_count)} ${msg('条')}</dd>
          </div>
          <div>
            <dt>${msg('处理中')}</dt>
            <dd>${num(t.running_count)} ${msg('条')}</dd>
          </div>
          <div>
            <dt>${msg('执行出错')}</dt>
            <dd>${num(t.error_count)} ${msg('条')}</dd>
          </div>
          <div>
            <dt>${msg('结果待确认')}</dt>
            <dd>${num(t.unknown_count)} ${msg('条')}</dd>
          </div>
        </dl>
        ${handTaskNotes(t)}
      </div>
      <footer>
        ${partial
          ? button(msg('预览部分结果'), 'preview', false, `data-preview-url="${esc(partial)}"`)
          : ''}
        ${button(msg('关闭'), 'close')}
      </footer>
    </div>`;
  }
  function terminatePage(id: string) {
    return `<div class="ef-dialoghead"><h2>${msg('终止手部标注任务？')}</h2></div>
      <p>${msg('如有正在处理的视频，任务会在该视频处理结束后终止。已保存的标注结果会保留。')}</p>
      <div class="ef-dialogactions">
        ${button(msg('取消'), 'close')}${button(
          msg('终止任务'),
          'confirm-terminate',
          true,
          `data-id="${id}"`,
        )}
      </div>`;
  }
  return { button, heading, rowActions, picker, listPage, createPage, detailPage, terminatePage };
}

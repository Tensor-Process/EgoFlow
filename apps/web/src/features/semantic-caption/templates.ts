import {
  actionButton,
  annotationBranchNote,
  annotationOutputBranch,
  icon,
  taskCapacity,
  taskCreateButton,
  taskDetailHeader,
  pageHeading,
  statusBadge,
  pagination as taskPagination,
} from '../../shared/components.js';
import {
  taskDate,
  timestamp,
  escapeHtml as esc,
  formatNumber as num,
} from '../../shared/format.js';
import { inputKey, inputLabel, taskLabels, taskSnapshotLabel } from '../../shared/tasks.js';
import { captionModes, previewTarget, type State } from './state.js';
import type { Options, Task, TaskPage } from './types.js';
const statuses: Record<string, string> = {
  running: '进行中',
  paused: '已暂停',
  completed: '已完成',
  terminated: '已终止',
};
export function createTemplates(state: State) {
  function button(label: string, action: string, extra = '', primary = false) {
    return actionButton('caption', label, action, primary, extra);
  }
  function heading(title: string, subtitle: string, action = '') {
    return pageHeading(title, subtitle, action, 'sct-error');
  }
  function status(task: Task, view: 'list' | 'detail') {
    const label =
      task.requested_action === 'pause'
        ? '正在暂停'
        : task.requested_action === 'terminate'
          ? '正在终止'
          : statuses[task.status] || task.status;
    const badge = statusBadge(task.status, label, true);
    if (task.status !== 'running') return badge;
    const total = task.submitted_count,
      done = task.progress_completed_count,
      pct = total ? (100 * done) / total : 0;
    return /* HTML */ `<div class="ct-progress">
      <div>${badge}<span class="ef-mono">${Number(pct.toFixed(1))}%</span></div>
      <progress max="${Math.max(1, total)}" value="${done}" aria-label="标注进度"></progress>
      ${view === 'detail' ? '' : `<small>${num(done)} / ${num(total)}</small>`}
    </div>`;
  }
  function taskActions(task: Task) {
    return /* HTML */ `<div class="ct-rowactions">
      ${task.available_actions
        .map((action) =>
          button(
            taskLabels[action] || action,
            action,
            `data-id="${esc(task.id)}" ${action === 'resume' && !state.capacity.available ? `disabled title="${esc(state.capacity.reason)}"` : ''}`,
          ),
        )
        .join('')}
    </div>`;
  }
  function layerTitle(task: Task) {
    const definition = task.definition;
    if (definition?.task === 'event_steps') return '历史任务 · 指定事件';
    const layers = definition?.layers;
    if (layers?.includes('semantic')) {
      const both = layers.includes('segments');
      if (['caption.windows/1', 'caption.windows/2'].includes(definition?.planner_version ?? ''))
        return both ? '历史任务 · 整段摘要与动作' : '历史任务 · 整段摘要';
      return both ? captionModes.full.name : captionModes.overview.name;
    }
    return captionModes.segments.name;
  }
  function taskKind(task: Task) {
    if (task.result_mode !== 'annotations') {
      return task.output_version_id
        ? { title: '视频切片', count: num(task.clip_count) + ' 条' }
        : { title: '窗口候选', count: '' };
    }
    return {
      title: layerTitle(task),
      count:
        task.definition?.layers?.includes('segments') === false
          ? ''
          : num(task.candidate_segment_count ?? 0) + ' 个候选动作',
    };
  }
  function taskRow(task: Task, time: string) {
    const { title, count } = taskKind(task);
    const input = task.history ? taskSnapshotLabel(task.history, 'input') : task.input_label;
    const target = previewTarget(task);
    const output =
      target?.kind === 'candidates'
        ? target.partial
          ? '预览部分结果'
          : '查看已完成候选'
        : esc(task.history ? taskSnapshotLabel(task.history, 'result') : task.output_label);
    const id = encodeURIComponent(task.id);
    const preview = target
      ? `<a data-preview-id="${id}" href="${esc(target.url)}">${output}</a>`
      : output;
    const snapshot =
      target?.kind === 'result'
        ? `<a class="sct-history" data-history-id="${id}" href="#/datasets/${encodeURIComponent(target.dataset)}/history?task=${id}">结果快照</a>`
        : '';
    return /* HTML */ `<li class="sct-task">
      <div class="sct-state">
        ${status(task, 'list')}
        <time datetime="${esc(task.started_at)}">${time}</time>
      </div>
      <div class="sct-kind">
        <h3><span>#${esc(task.task_no || '—')}</span>${title}</h3>
        ${count ? `<small>${count}</small>` : ''}
      </div>
      <div class="sct-path">
        <div class="sct-input" role="group" aria-label="标注前数据集">
          ${icon('layers')}<span>${esc(input)}</span>
        </div>
        ${icon('arrow-right')}
        <div class="sct-output" role="group" aria-label="标注后数据集">
          ${icon('diagram-2')}<span>${preview}</span>
        </div>
      </div>
      ${snapshot}${taskActions(task)}
    </li>`;
  }

  function taskDays(items: Task[]) {
    const days = new Map<string, string[]>();
    for (const task of items) {
      const { day, time } = taskDate(task.started_at);
      const rows = days.get(day) ?? [];
      rows.push(taskRow(task, time));
      days.set(day, rows);
    }
    return [...days]
      .map(
        ([day, rows]) =>
          /* HTML */ ` <section class="sct-day">
            <h2>${icon('circle')}<time datetime="${day}">${day}</time></h2>
            <ol class="ct-panel" aria-label="${day} 的语义标注任务">
              ${rows.join('')}
            </ol>
          </section>`,
      )
      .join('');
  }

  function listPage(data: TaskPage) {
    return (
      heading(
        '语义标注',
        '查看 Episode 任务指令和 Segment 动作时间轴。',
        taskCreateButton('caption'),
      ) +
      taskCapacity(state.capacity, '任务', '执行器暂不可用') +
      (data.items.length
        ? `<div class="sct-rail">${taskDays(data.items)}</div>`
        : '<div class="ef-empty"><h2>暂无语义标注任务</h2><p>选择输入快照，开始第一次语义标注。</p></div>') +
      `<div class="ct-panel sct-pager">${taskPagination({
        total: data.total,
        page: state.page,
        size: state.pageSize,
        namespace: 'caption',
        selectId: 'sct-pagesize',
      })}</div>`
    );
  }
  function snapshotField() {
    return /* HTML */ `<div id="sct-snapshot">
      <label class="sct-label" for="sct-source">
        ${icon('layers')}<span>输入快照<span class="ef-required">*</span></span>
      </label>
      <div class="ct-selectbox">
        <select id="sct-source" aria-describedby="sct-count" required>
          <option value="">请选择数据集 / 快照</option>
          ${state.versions
            .map(
              (v) =>
                /* HTML */ `<option value="${esc(inputKey(v))}" ${v.selectable ? '' : 'disabled'}>
                  ${esc(v.name)} / ${esc(inputLabel(v))} · ${num(v.sample_count)}
                  条${v.disabled_reason ? ' · ' + esc(v.disabled_reason) : ''}
                </option>`,
            )
            .join('')}
        </select>
        <span id="sct-source-value" class="ct-select-value" aria-hidden="true"
          >请选择数据集 / 快照</span
        >
        ${icon('chevron-down')}
      </div>
      <p id="sct-count" role="status"></p>
      <p class="sct-branch-hint">${annotationBranchNote}</p>
    </div>`;
  }
  function modeField() {
    return /* HTML */ `<div class="sct-pair sct-mode-row">
      <div
        class="sct-field"
        role="radiogroup"
        aria-labelledby="sct-mode-label"
        aria-describedby="sct-mode-note"
      >
        <span id="sct-mode-label" class="sct-label">
          ${icon('camera-video')}<span>标注任务<span class="ef-required">*</span></span>
        </span>
        <div class="sct-choices">
          ${Object.entries(captionModes)
            .map(
              ([mode, { name }]) =>
                /* HTML */ `<label>
                  <input
                    type="radio"
                    name="sct-mode"
                    value="${mode}"
                    ${state.mode === mode ? 'checked' : ''}
                    required
                  />
                  ${name}
                </label>`,
            )
            .join('')}
        </div>
      </div>
      <div class="sct-help">
        ${icon('info-circle')}
        <p id="sct-mode-note" aria-live="polite">${captionModes[state.mode].note}</p>
      </div>
    </div>`;
  }
  function createPage(data: Options) {
    return (
      heading(
        '创建语义标注任务',
        '任务指令（Episode）说明整段视频要完成什么，动作标注（Segment）记录每一步做了什么、何时发生。',
        `<button type="button" class="ef-button ef-quiet" data-caption="back">${icon('arrow-left')}返回任务列表</button>`,
      ) +
      /* HTML */ `<form id="sct-form">
        <div class="sct-rail">
          <section>
            <h2>${icon('circle')}选择数据集</h2>
            <div class="sct-settings">
              <div class="sct-pair sct-data">${snapshotField()}</div>
            </div>
          </section>
          <section>
            <h2>${icon('circle')}标注配置</h2>
            <div class="sct-settings">
              ${modeField()}
              <div class="sct-pair">
                <div class="sct-field">
                  <label for="sct-language" class="sct-label">
                    ${icon('translate')}<span>输出语言<span class="ef-required">*</span></span>
                  </label>
                  <div class="ct-selectbox">
                    <select id="sct-language">
                      ${data.languages
                        .map(
                          (l) =>
                            /* HTML */ `<option
                              value="${esc(l.value)}"
                              ${l.value === state.language ? 'selected' : ''}
                            >
                              ${esc(l.label)}
                            </option>`,
                        )
                        .join('')}
                    </select>
                    ${icon('chevron-down')}
                  </div>
                </div>
                <div class="sct-field">
                  <span class="sct-label">${icon('box')}标注模型</span>
                  <span>EgoCaptioner · 本地模型</span>
                </div>
              </div>
            </div>
          </section>
        </div>
        <div class="ct-formfooter">
          <div>
            <button type="submit" class="ef-button ef-primary" id="sct-submit" disabled>提交</button
            >${button('返回', 'back')}
          </div>
          <p id="sct-busy" class="ct-note" role="status" hidden></p>
        </div>
      </form>`
    );
  }
  function detailCounts(task: Task) {
    if (task.result_mode !== 'annotations') {
      return /* HTML */ `<div>
        <dt>已完成切片</dt>
        <dd>${num(task.clip_count)}</dd>
      </div>`;
    }
    const review = task.needs_review_count ?? 0;
    return /* HTML */ `${task.definition?.layers?.includes('segments') === false
        ? ''
        : /* HTML */ `<div>
              <dt>候选动作</dt>
              <dd>${num(task.candidate_segment_count ?? 0)} 个</dd>
            </div>
            <div>
              <dt>待复核</dt>
              <dd class="${review ? 'sct-review' : ''}">${num(review)} 个</dd>
            </div>
            <div>
              <dt>覆盖空档</dt>
              <dd>${num(task.gap_count ?? 0)} 处</dd>
            </div>`}
      <div>
        <dt>部分标注未采用</dt>
        <dd>${num(task.skipped_layer_sample_count ?? 0)} 条样本</dd>
      </div>`;
  }
  function detailPage(task: Task) {
    const annotation = task.result_mode === 'annotations';
    const input = task.history ? taskSnapshotLabel(task.history, 'input') : task.input_label;
    const output = task.history ? taskSnapshotLabel(task.history, 'result') : task.output_label;
    const target = previewTarget(task);
    return /* HTML */ `<div class="ct-detail">
      ${taskDetailHeader('caption', task.task_no, status(task, 'detail'))}
      <div class="sct-detail-body">
        <dl class="sct-facts">
          <div>
            <dt>${icon('clock')}开始时间</dt>
            <dd>${timestamp(task.started_at)}</dd>
          </div>
          ${annotation
            ? /* HTML */ `<div>
                <dt>${icon('camera-video')}标注任务</dt>
                <dd>${layerTitle(task)}</dd>
              </div>`
            : ''}
          ${annotation && task.definition?.event
            ? /* HTML */ `<div>
                <dt>${icon('tag')}目标事件</dt>
                <dd>${esc(task.definition.event)}</dd>
              </div>`
            : ''}
          <div>
            <dt>${icon('translate')}输出语言</dt>
            <dd>${task.language === 'zh-CN' ? '中文' : 'English'}</dd>
          </div>
          <div class="sct-before">
            <dt>${icon('layers')}标注前数据</dt>
            <dd>${esc(input)}</dd>
          </div>
          <div class="sct-after">
            <dt>${icon('diagram-2')}标注后数据</dt>
            <dd>${esc(output)}</dd>
          </div>
        </dl>
        <dl class="sct-totals">
          <div class="sct-completion">
            <dt>原样本进度</dt>
            <dd class="ct-${esc(task.status)}">
              ${num(task.progress_completed_count)} / ${num(task.submitted_count)}
            </dd>
          </div>
          ${detailCounts(task)}
        </dl>
        ${task.error_code
          ? /* HTML */ `<p class="sct-error-code">
              执行错误 <span class="ef-mono">${esc(task.error_code)}</span>
            </p>`
          : ''}
      </div>
      <footer>
        ${target
          ? button(
              target.kind === 'result' ? '预览结果' : target.partial ? '预览部分结果' : '预览候选',
              'preview',
              `data-preview-url="${esc(target.url)}"`,
            )
          : ''}
        ${button('关闭', 'close', 'id="sct-detail-dismiss"')}
      </footer>
    </div>`;
  }
  function terminatePage(id: string) {
    return (
      '<div class="sct-dialoghead"><h2>终止语义标注任务？</h2></div><p>当前处理结束后终止，已完成的结果会保留，不生成结果快照。</p><div class="sct-dialogfooter">' +
      button('取消', 'close') +
      button('终止任务', 'confirm-terminate', `data-id="${esc(id)}"`, true) +
      '</div>'
    );
  }
  return {
    button,
    heading,
    listPage,
    createPage,
    outputBranch: annotationOutputBranch,
    detailPage,
    terminatePage,
  };
}

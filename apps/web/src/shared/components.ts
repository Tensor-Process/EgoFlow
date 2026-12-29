import { systemMessage, msg, escapeHtml as esc, formatNumber as num } from './format.js';
import type { TaskCapacity, TaskStatus, VersionOption } from './tasks.js';
import { inputKey, inputLabel } from './tasks.js';

export function icon(name: string) {
  return `<svg aria-hidden="true" width="20" height="20" fill="currentColor">
    <use href="/player-icons.svg#${name}"></use></svg>`;
}

export function actionButton(
  namespace: string,
  text: string,
  action: string,
  primary = false,
  attributes = '',
): string {
  return /* HTML */ `<button
    type="button"
    class="ef-button ${primary ? 'ef-primary' : 'ef-quiet'}"
    data-${namespace}="${esc(action)}"
    ${attributes}
  >
    ${esc(text)}
  </button>`;
}

export function pageHeading(title: string, subtitle: string, action = '', errorId = ''): string {
  return /* HTML */ `<div class="ef-heading">
      <div>
        <h1>${esc(title)}</h1>
        <p>${esc(subtitle)}</p>
      </div>
      ${action}
    </div>
    ${errorId ? `<p id="${errorId}" class="ct-error" role="alert" hidden></p>` : ''}`;
}

const statusIcons = {
  paused: 'pause-circle',
  completed: 'check-circle',
  terminated: 'stop-circle',
};

export function statusBadge(status: TaskStatus, label: string, inList = false): string {
  const marker = inList && status !== 'running' ? icon(statusIcons[status]) : '<i></i>';
  return /* HTML */ `<span class="ct-status ct-${status}">${marker}${esc(label)}</span>`;
}

export function taskCreateButton(namespace: 'clean' | 'hand' | 'caption') {
  return `<button type="button" class="ef-button ct-create" data-${namespace}="create">${icon('plus')}${msg('创建任务')}</button>`;
}

export function taskDetailHeader(
  namespace: 'clean' | 'caption' | 'hand',
  taskNo: number,
  status: string,
) {
  const closeId = {
    clean: 'ct-detail-close',
    caption: 'sct-detail-close',
    hand: 'hat-detail-close',
  }[namespace];
  return /* HTML */ `<header>
    <h2>
      ${icon('clipboard-check')}${msg('任务详情')}
      <span class="ef-mono">#${esc(taskNo || '—')}</span>
    </h2>
    <div class="ct-detailstatus">${status}</div>
    <button type="button" id="${closeId}" data-${namespace}="close" aria-label="${msg('关闭详情')}">
      ${icon('x-lg')}
    </button>
  </header>`;
}

export const annotationBranchNote = msg('任务完成后，标注结果将保存到所选分支。');

export function annotationOutputBranch(destination: string, fork: string, hasBranch: boolean) {
  return /* HTML */ `<label>
      <span class="sct-label">${icon('diagram-2')}${msg('输出分支')}</span>
      <span class="ct-selectbox">${destination}${icon('chevron-down')}</span>
    </label>
    ${fork}
    <p>${annotationBranchNote}</p>
    <p>
      ${hasBranch
        ? msg('内容变化时创建快照，内容不变时沿用输入快照。')
        : msg('该快照没有可直接提交的分支，请填写新分支名称。')}${msg('任务不会自动发布版本。')}
    </p>`;
}

export function taskCapacity(
  { available, reason }: TaskCapacity,
  task: 'hand' | 'general',
  busy: string,
) {
  return /* HTML */ `<div class="ct-capacity">
    <span
      >${icon('display')}${task === 'hand'
        ? msg('本地执行器 · 同时运行 1 个手部任务')
        : msg('本地执行器 · 同时运行 1 个任务')}</span
    >
    <span class="ct-availability ${available ? '' : 'ct-busy'}">
      ${available ? msg('空闲') : esc(systemMessage(reason) || busy)}
    </span>
  </div>`;
}

type PaginationOptions = {
  total: number;
  page: number;
  size: number;
  namespace: string;
  selectId: string;
};
export function pagination(options: PaginationOptions): string {
  const { total, page, size, namespace, selectId } = options;
  const max = Math.max(1, Math.ceil(total / size));
  return /* HTML */ `<div class="ct-pagination">
    <span>${msg('共')} ${num(total)} ${msg('个任务', total)}</span>
    <div>
      ${actionButton(
        namespace,
        '‹',
        'prev',
        false,
        `aria-label="${msg('上一页')}" ${page === 1 ? 'disabled' : ''}`,
      )}
      <span class="ct-pagenumber">${page}</span>
      <span>/ ${max}</span>${actionButton(
        namespace,
        '›',
        'next',
        false,
        `aria-label="${msg('下一页')}" ${page >= max ? 'disabled' : ''}`,
      )}
      <select id="${selectId}" aria-label="${msg('每页任务数')}">
        ${[10, 20, 50]
          .map(
            (value) =>
              `<option value="${value}" ${value === size ? 'selected' : ''}>${value} ${msg('条/页')}</option>`,
          )
          .join('')}
      </select>
    </div>
  </div>`;
}

export function versionPicker(
  versions: VersionOption[],
  query: string,
  selectedDataset: string,
  namespace: string,
  searchId: string,
): string {
  const datasets = [
    ...new Map(
      versions
        .filter((version) => version.name.toLowerCase().includes(query.toLowerCase()))
        .map((version) => [version.dataset_id, version]),
    ).values(),
  ];
  const dataset =
    datasets.find((v) => v.dataset_id === selectedDataset)?.dataset_id ?? datasets[0]?.dataset_id;
  return /* HTML */ `<input
      id="${searchId}"
      placeholder="${msg('搜索数据集名称')}"
      aria-label="${msg('搜索数据集名称')}"
      value="${esc(query)}"
    />
    <div class="ct-cascade">
      <div>
        ${datasets
          .map(
            (value) =>
              `<button type="button" data-${namespace}="dataset" data-id="${esc(value.dataset_id)}" class="${dataset === value.dataset_id ? 'ct-selected' : ''}">${esc(value.name)}<span>›</span></button>`,
          )
          .join('') || `<p class="ct-muted">${msg('没有匹配的数据集')}</p>`}
      </div>
      <div>
        ${versions
          .filter((version) => version.dataset_id === dataset)
          .map(
            (version) =>
              `<button type="button" data-${namespace}="source" data-id="${esc(inputKey(version))}" ${version.selectable ? '' : 'disabled'}><span>${esc(inputLabel(version))} <small>${num(version.sample_count)} ${msg('条')}</small></span>${version.disabled_reason ? `<small>${esc(systemMessage(version.disabled_reason))}</small>` : ''}</button>`,
          )
          .join('')}
      </div>
    </div>`;
}

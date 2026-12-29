import { requestJson } from './shared/api.js';
import { icon, pageHeading } from './shared/components.js';
import { uiLocale, translate, msg, setHtml, setText, escapeHtml as esc } from './shared/format.js';

// Live model monitoring shares the server-owned model manager; visiting never loads a model.
export type RuntimeGpu = {
  uuid: string;
  name: string;
  index: number | null;
  total_bytes: number;
  free_bytes: number;
  available_bytes: number;
  utilization_percent: number | null;
};
export type RuntimeInstance = {
  id: string;
  model_id: string;
  revision: string;
  state: string;
  gpu_uuid: string;
  pid: number | null;
  budget_bytes: number;
  used_bytes: number | null;
  active_leases: number;
  owners: string[];
  inflight: number;
  error: string | null;
};
export type RuntimeSnapshot = {
  server_instance_id: string;
  sampled_at: string;
  telemetry_error: string | null;
  gpus: RuntimeGpu[];
  instances: RuntimeInstance[];
  models: { model_id: string; revision: string; budget_bytes: number }[];
};
type Segment = { label: string; bytes: number; tone: string };
type Sample = { time: number; value: number | null };
const GiB = 1024 ** 3;
const POLL_MS = 2000;
const root = document.getElementById('modelRuntimeWorkspace') as HTMLElement;
const modal = document.getElementById('model-runtime-dialog') as HTMLDialogElement;
const finite = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0;
const gib = (bytes: number | null | undefined) => (finite(bytes) ? (bytes / GiB).toFixed(1) : '—');
const modelNames: Record<string, string> = { egohand: 'EgoHand', egocaptioner: 'EgoCaptioner' };
const modelName = (id: string) => modelNames[id] || id;
const liveInstance = (instance: RuntimeInstance) =>
  !['unloaded', 'failed'].includes(instance.state);
const gpuName = (gpu: RuntimeGpu, index: number) => `GPU ${gpu.index ?? index}`;
const statusNames: Record<string, string> = {
  loading: msg('加载中'),
  ready: msg('就绪'),
  busy: msg('推理中'),
  unloaded: msg('已卸载'),
  failed: msg('异常'),
};
let epoch = 0,
  active = false,
  loading = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let controller: AbortController | undefined;
let snapshot: RuntimeSnapshot | null = null;
let failure = '',
  lastUpdated = 0,
  selectedGpu = '',
  rangeMinutes = 15,
  selectedInstance = '';
const history = new Map<string, Sample[]>();

/** Partition physical memory once per PID. Missing attribution must not become zero usage. */
export function memorySegments(
  gpu: RuntimeGpu,
  instances: RuntimeInstance[],
  modelIds = [...new Set(instances.map((instance) => instance.model_id))],
): Segment[] {
  if (!finite(gpu.total_bytes) || gpu.total_bytes <= 0 || !finite(gpu.free_bytes)) return [];
  const free = Math.min(gpu.total_bytes, gpu.free_bytes);
  const used = gpu.total_bytes - free;
  const processes = new Map<number, Segment>();
  let unknown = false;
  for (const instance of instances.filter(liveInstance)) {
    if (instance.pid === null || !finite(instance.used_bytes)) {
      unknown = true;
      continue;
    }
    const previous = processes.get(instance.pid);
    if (previous) continue;
    processes.set(instance.pid, {
      label: modelName(instance.model_id),
      bytes: instance.used_bytes,
      tone: `model-${modelIds.indexOf(instance.model_id) % 4}`,
    });
  }
  const segments = [...processes.values()];
  const attributed = segments.reduce((sum, segment) => sum + segment.bytes, 0);
  // Device and process queries are not atomic. Never draw allocations larger than the GPU.
  if (attributed > used)
    return [
      { label: msg('已用（归属待同步）'), bytes: used, tone: 'other' },
      { label: msg('空闲'), bytes: free, tone: 'free' },
    ].filter((segment) => segment.bytes > 0);
  if (used > attributed)
    segments.push({
      label: unknown ? msg('其他 / 未归属') : msg('其他进程'),
      bytes: used - attributed,
      tone: 'other',
    });
  segments.push({ label: msg('空闲'), bytes: free, tone: 'free' });
  return segments.filter((segment) => segment.bytes > 0);
}

function state(instance: RuntimeInstance) {
  return /* HTML */ `<span class="mr-state mr-state-${esc(instance.state)}"
    ><i aria-hidden="true"></i>${esc(statusNames[instance.state] || instance.state)}</span
  >`;
}
function modelRows(instances: RuntimeInstance[]) {
  return /* HTML */ `<div class="mr-tablewrap">
    <table class="mr-table">
      <thead>
        <tr>
          <th scope="col">${msg('模型名称')}</th>
          <th scope="col">${msg('状态')}</th>
          <th scope="col">PID</th>
          <th scope="col">${msg('显存占用')}</th>
          <th scope="col">${msg('活跃任务')}</th>
          <th scope="col">${msg('当前请求')}</th>
          <th scope="col">${msg('操作')}</th>
        </tr>
      </thead>
      <tbody>
        ${instances
          .map(
            (instance) =>
              /* HTML */ `<tr>
                <td>
                  <strong title="${esc(instance.revision)}"
                    >${esc(modelName(instance.model_id))}</strong
                  >
                </td>
                <td>${state(instance)}</td>
                <td data-label="PID" class="ef-mono">${instance.pid ?? '—'}</td>
                <td data-label="${msg('显存占用')}" class="ef-mono">
                  ${gib(instance.used_bytes)}${finite(instance.used_bytes)
                    ? ' <span class="mr-unit">GiB</span>'
                    : ''}
                </td>
                <td data-label="${msg('活跃任务')}" class="ef-mono">${instance.active_leases}</td>
                <td data-label="${msg('当前请求')}" class="ef-mono">${instance.inflight}</td>
                <td>
                  <button
                    type="button"
                    class="ef-button mr-detail"
                    data-instance="${esc(instance.id)}"
                    aria-label="${msg('查看')} ${esc(modelName(instance.model_id))} ${msg(
                      '实例详情',
                    )}"
                  >
                    ${msg('查看详情')}
                  </button>
                </td>
              </tr>`,
          )
          .join('')}
      </tbody>
    </table>
  </div>`;
}

function gpuLane(gpu: RuntimeGpu, index: number, modelIds: string[]) {
  const instances = snapshot!.instances.filter(
    (instance) => instance.gpu_uuid === gpu.uuid && liveInstance(instance),
  );
  const segments = memorySegments(gpu, instances, modelIds).map((segment) => ({
    ...segment,
    share: (segment.bytes / gpu.total_bytes) * 100,
  }));
  const used =
    finite(gpu.total_bytes) && finite(gpu.free_bytes)
      ? Math.max(0, gpu.total_bytes - gpu.free_bytes)
      : null;
  const percent = used !== null && gpu.total_bytes > 0 ? (used / gpu.total_bytes) * 100 : null;
  const utilization =
    finite(gpu.utilization_percent) && gpu.utilization_percent <= 100
      ? gpu.utilization_percent
      : null;
  const label = gpuName(gpu, index);
  return /* HTML */ `<section class="mr-gpu" aria-label="${label} ${esc(gpu.name)}">
    <div class="mr-device">
      <div class="mr-device-name">
        ${icon('display')}
        <div>
          <h2>${label}</h2>
          <p>${esc(gpu.name)}</p>
        </div>
      </div>
      <div class="mr-util-label" title="${msg('GPU 利用率（整卡）')}">
        ${msg('整卡利用率')}
        <strong class="mr-util ef-mono">
          ${utilization ?? '—'}${utilization === null ? '' : '<span>%</span>'}
        </strong>
      </div>
      <div class="mr-chart" data-chart="${esc(gpu.uuid)}">
        <canvas
          role="img"
          aria-label="${label} ${msg('整卡利用率，最近')} ${rangeMinutes} ${msg('分钟')}"
        ></canvas
        ><span class="mr-chart-note"
          >${utilization === null ? msg('利用率暂不可用') : msg('正在采集趋势')}</span
        >
      </div>
    </div>
    <div class="mr-allocation">
      <div class="mr-allocation-head">
        <h3>${msg('显存分配')}</h3>
        <div class="mr-memory-value">
          ${msg('已用')} <strong>${gib(used)} / ${gib(gpu.total_bytes)} GiB</strong>${percent ===
          null
            ? ''
            : ` (${percent.toFixed(1)}%)`}
        </div>
      </div>
      ${segments.length
        ? /* HTML */ `<div
              class="mr-memorybar"
              role="img"
              aria-label="${esc(
                segments
                  .map((segment) => `${segment.label} ${gib(segment.bytes)} GiB`)
                  .join(msg('，')),
              )}"
            >
              ${segments
                .map(
                  (segment) =>
                    /* HTML */ `<div
                      class="mr-segment mr-${segment.tone}"
                      data-width="${segment.share}"
                      title="${esc(segment.label)} · ${gib(segment.bytes)} GiB"
                    ></div>`,
                )
                .join('')}
            </div>
            <ul class="mr-legend">
              ${segments
                .map(
                  (segment) =>
                    /* HTML */ `<li>
                      <i class="mr-${segment.tone}" aria-hidden="true"></i
                      ><span>${esc(segment.label)}</span
                      ><span class="ef-mono"
                        >${gib(segment.bytes)} GiB (${Number(segment.share.toFixed(1))}%)</span
                      >
                    </li>`,
                )
                .join('')}
            </ul>`
        : `<p class="mr-inline-empty">${msg('显存数据暂不可用')}</p>`}
      ${instances.length
        ? modelRows(instances)
        : `<div class="mr-no-models"><strong>${msg('当前没有运行模型')}</strong><p>${msg('标注任务开始后，模型将在此显示。')}</p></div>`}
    </div>
  </section>`;
}

function shell() {
  setHtml(
    root,
    /* HTML */ `${pageHeading(
        msg('模型管理'),
        msg('查看运行模型与 GPU 资源使用情况'),
        '<span class="mr-live" id="mr-live" role="status"></span>',
      )}
      <div class="mr-toolbar">
        <p id="mr-summary">${msg('正在读取模型运行状态…')}</p>
        <div class="mr-controls">
          <select id="mr-gpu-filter" aria-label="${msg('筛选 GPU')}">
            <option value="">${msg('全部 GPU')}</option>
          </select>
          <select id="mr-range" aria-label="${msg('趋势时间范围')}">
            ${[5, 15, 60]
              .map(
                (minutes) =>
                  /* HTML */ `<option
                    value="${minutes}"
                    ${minutes === rangeMinutes ? 'selected' : ''}
                  >
                    ${msg('最近')} ${minutes} ${msg('分钟')}
                  </option>`,
              )
              .join('')}
          </select>
          <button type="button" class="ef-button" id="mr-refresh">
            ${icon('arrow-repeat')}${msg('刷新')}
          </button>
        </div>
      </div>
      <div id="mr-error" class="mr-notice" role="status" hidden></div>
      <div id="mr-gpus" aria-busy="true"></div>
      <details class="mr-registered" id="mr-inactive" hidden>
        <summary>${msg('未运行模型')} <span></span></summary>
        <div class="mr-inactive-list"></div>
      </details>
      <p class="mr-footnote">
        ${msg('模型显存按进程统计，GPU 利用率为整卡指标。趋势记录本页打开后采集的数据。')}
      </p>`,
  );
}

const filterOptions = new WeakMap<HTMLSelectElement, string>();
function updateFilter() {
  const filter = root.querySelector<HTMLSelectElement>('#mr-gpu-filter')!;
  const options =
    `<option value="">${msg('全部 GPU')}</option>` +
    (snapshot?.gpus || [])
      .map(
        (gpu, index) =>
          /* HTML */ `<option value="${esc(gpu.uuid)}">
            ${gpuName(gpu, index)} · ${esc(gpu.name)}
          </option>`,
      )
      .join('');
  if (filterOptions.get(filter) !== options) {
    setHtml(filter, options);
    filterOptions.set(filter, options);
  }
  if (selectedGpu && !snapshot?.gpus.some((gpu) => gpu.uuid === selectedGpu)) selectedGpu = '';
  filter.value = selectedGpu;
}

function update() {
  const notice = root.querySelector<HTMLElement>('#mr-error')!;
  const error = failure || snapshot?.telemetry_error;
  notice.hidden = !error;
  setText(
    notice,
    failure
      ? `${msg('连接中断，正在重试。')}${snapshot ? msg('当前显示上次成功采集的数据。') : ''} ${failure}`
      : error
        ? `${msg('GPU 监控暂不可用，请检查 NVIDIA 驱动及 NVML。')}${error}`
        : '',
  );
  const live = root.querySelector<HTMLElement>('#mr-live')!;
  setHtml(
    live,
    /* HTML */ `<span class="mr-state ${error ? 'mr-stale' : ''}"
        ><i aria-hidden="true"></i>${error
          ? msg('数据暂不可用')
          : msg('实时监控 · 每 2 秒更新')}</span
      >${lastUpdated
        ? /* HTML */ `<time datetime="${new Date(lastUpdated).toISOString()}"
            >${error ? `${msg('上次更新')} ` : ''}${esc(
              new Date(lastUpdated).toLocaleTimeString(uiLocale(), { hour12: false }),
            )}</time
          >`
        : ''}`,
  );
  root.querySelector<HTMLButtonElement>('#mr-refresh')!.disabled = loading;
  const lanes = root.querySelector<HTMLElement>('#mr-gpus')!;
  lanes.setAttribute('aria-busy', String(loading));
  if (!snapshot) {
    setHtml(
      lanes,
      /* HTML */ `<div class="mr-empty">
        <h2>${failure ? msg('暂时无法连接模型服务') : msg('正在读取 GPU 资源…')}</h2>
        <p>
          ${failure ? msg('请检查本地服务，页面将自动重试。') : msg('模型与显存数据正在同步。')}
        </p>
      </div>`,
    );
    return;
  }
  updateFilter();
  const instances = snapshot.instances.filter(liveInstance);
  const total = snapshot.gpus.reduce((sum, gpu) => sum + gpu.total_bytes, 0);
  const used = snapshot.gpus.reduce(
    (sum, gpu) => sum + Math.max(0, gpu.total_bytes - gpu.free_bytes),
    0,
  );
  setHtml(
    root.querySelector<HTMLElement>('#mr-summary')!,
    `<span>${snapshot.telemetry_error ? msg('GPU 信息暂不可用') : `${snapshot.gpus.length} ${msg('张 GPU', snapshot.gpus.length)}`}</span>
    <span>${instances.length} ${msg('个运行实例', instances.length)}</span>${total > 0 ? `<span>${msg('显存占用')} <strong>${gib(used)} / ${gib(total)} GiB</strong></span>` : ''}`,
  );
  const focusedId = root.contains(document.activeElement)
    ? (document.activeElement as HTMLElement)?.dataset.instance
    : undefined;
  // Assign each model the same color on every GPU, even when filtering the list.
  const modelIds = [...new Set(instances.map((instance) => instance.model_id))];
  let lanesHtml =
    snapshot.gpus
      .map((gpu, index) => ({ gpu, index }))
      .filter(({ gpu }) => !selectedGpu || gpu.uuid === selectedGpu)
      .map(({ gpu, index }) => gpuLane(gpu, index, modelIds))
      .join('') ||
    /* HTML */ `<div class="mr-empty">
      <h2>${snapshot.telemetry_error ? msg('GPU 资源暂不可用') : msg('未检测到可用 GPU')}</h2>
      <p>
        ${snapshot.telemetry_error
          ? msg('恢复采集后将自动显示显卡与模型数据。')
          : msg('GPU 就绪后将在这里显示，模型由标注任务自动加载。')}
      </p>
    </div>`;
  const missingGpu = instances.filter(
    (instance) => !snapshot!.gpus.some((gpu) => gpu.uuid === instance.gpu_uuid),
  );
  if (missingGpu.length)
    lanesHtml += /* HTML */ `<section class="mr-orphan">
      <h2>${msg('运行实例 · 显卡信息暂不可用')}</h2>
      ${modelRows(missingGpu)}
    </section>`;
  setHtml(lanes, lanesHtml);
  // Individual CSSOM properties work with the app's strict CSP; inline style attributes do not.
  lanes.querySelectorAll<HTMLElement>('.mr-segment').forEach((segment) => {
    segment.style.width = `${Number(segment.dataset.width)}%`;
  });
  if (focusedId)
    [...lanes.querySelectorAll<HTMLButtonElement>('[data-instance]')]
      .find((button) => button.dataset.instance === focusedId)
      ?.focus({ preventScroll: true });
  const inactive = snapshot.models.filter(
    (model) => !instances.some((instance) => instance.model_id === model.model_id),
  );
  // Keep the native disclosure and its keyboard focus intact during polling.
  const inactiveRoot = root.querySelector<HTMLDetailsElement>('#mr-inactive')!;
  inactiveRoot.hidden = !inactive.length;
  if (!inactive.length) inactiveRoot.open = false;
  inactiveRoot.querySelector('summary span')!.textContent = String(inactive.length);
  setHtml(
    inactiveRoot.querySelector('.mr-inactive-list')!,
    inactive
      .map((model) => {
        const latest = snapshot!.instances
          .filter((instance) => instance.model_id === model.model_id)
          .at(-1);
        return /* HTML */ `<div>
          <strong>${esc(modelName(model.model_id))}</strong
          ><span>${esc(latest ? statusNames[latest.state] || latest.state : msg('未加载'))}</span
          ><span class="ef-mono" title="${esc(model.revision)}">${esc(model.revision)}</span
          >${latest?.error
            ? /* HTML */ `<span class="mr-error-text">${esc(latest.error)}</span>`
            : ''}
        </div>`;
      })
      .join(''),
  );
  drawCharts();
  if (modal.open) updateDetails();
}

function drawCharts() {
  root.querySelectorAll<HTMLElement>('[data-chart]').forEach((container) => {
    const canvas = container.querySelector('canvas')!;
    const context = canvas.getContext('2d');
    if (!context) return;
    const width = container.clientWidth,
      height = container.clientHeight,
      density = window.devicePixelRatio || 1;
    if (!width || !height) return;
    canvas.width = width * density;
    canvas.height = height * density;
    context.scale(density, density);
    const left = 40,
      right = width - 18,
      top = 10,
      bottom = height - 28;
    const now = Date.now(),
      from = now - rangeMinutes * 60000;
    context.font = `12px ${getComputedStyle(container).fontFamily}`;
    context.fillStyle = '#b8c2d0';
    context.strokeStyle = '#30363d';
    context.lineWidth = 1;
    context.textAlign = 'right';
    for (const value of [0, 25, 50, 75, 100]) {
      const y = bottom - (value / 100) * (bottom - top);
      context.beginPath();
      context.moveTo(left, y);
      context.lineTo(right, y);
      context.stroke();
      context.fillText(`${value}%`, left - 7, y + 4);
    }
    for (let index = 0; index <= 4; index++) {
      const x = left + (index / 4) * (right - left);
      context.beginPath();
      context.moveTo(x, top);
      context.lineTo(x, bottom);
      context.stroke();
      if (index % 2) continue;
      context.textAlign = 'center';
      context.fillText(
        new Date(from + (index / 4) * (now - from)).toLocaleTimeString(uiLocale(), {
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        }),
        x,
        height - 6,
      );
    }
    const samples = (history.get(container.dataset.chart!) || []).filter(
      (sample) => sample.time >= from && sample.time <= now,
    );
    const fill = context.createLinearGradient(0, top, 0, bottom);
    fill.addColorStop(0, 'rgba(11, 153, 255, 0.38)');
    fill.addColorStop(1, 'rgba(11, 153, 255, 0.02)');
    context.fillStyle = fill;
    context.strokeStyle = '#159fff';
    context.lineWidth = 2.5;
    context.lineJoin = 'round';
    const x = (time: number) => left + ((time - from) / (now - from)) * (right - left);
    const y = (value: number) => bottom - (value / 100) * (bottom - top);
    // Close each area separately so outages stay visible as gaps in the trend.
    let start: number | undefined,
      end = 0;
    const finishArea = () => {
      if (start === undefined) return;
      context.stroke();
      context.lineTo(x(end), bottom);
      context.lineTo(x(start), bottom);
      context.fill();
      start = undefined;
    };
    for (const sample of samples) {
      if (sample.value === null || sample.time - end >= 10000) finishArea();
      if (sample.value === null) continue;
      if (start === undefined) {
        context.beginPath();
        start = sample.time;
        context.moveTo(x(start), y(sample.value));
      } else {
        context.lineTo(x(sample.time), y(sample.value));
      }
      end = sample.time;
    }
    finishArea();
    const latest = samples.at(-1);
    if (latest?.value !== null && latest && now - latest.time < 10000) {
      context.fillStyle = '#d5ecff';
      context.shadowColor = '#299bf5';
      context.shadowBlur = 5;
      context.beginPath();
      context.arc(x(latest.time), y(latest.value), 3.5, 0, 2 * Math.PI);
      context.fill();
      context.shadowBlur = 0;
    }
    const note = container.querySelector<HTMLElement>('.mr-chart-note')!;
    const validCount = samples.filter((sample) => sample.value !== null).length;
    note.hidden = validCount >= 2 && !failure && latest?.value !== null;
    setText(
      note,
      failure
        ? msg('采集已中断')
        : latest?.value === null || !validCount
          ? msg('利用率暂不可用')
          : msg('正在采集趋势'),
    );
  });
}

function updateDetails() {
  const instance = snapshot?.instances.find((value) => value.id === selectedInstance);
  if (!instance) {
    modal.close();
    selectedInstance = '';
    return;
  }
  const gpu = snapshot!.gpus.find((value) => value.uuid === instance.gpu_uuid);
  const fields: [string, string][] = [
    [msg('模型状态'), state(instance)],
    [msg('模型版本'), esc(instance.revision)],
    [
      msg('所在显卡'),
      gpu
        ? `${gpuName(gpu, snapshot!.gpus.indexOf(gpu))} · ${esc(gpu.name)}`
        : esc(instance.gpu_uuid),
    ],
    [msg('进程 PID'), String(instance.pid ?? '—')],
    [msg('模型显存'), `${gib(instance.used_bytes)}${finite(instance.used_bytes) ? ' GiB' : ''}`],
    [msg('显存预算'), `${gib(instance.budget_bytes)} GiB`],
    [msg('活跃任务'), String(instance.active_leases)],
    [msg('当前请求'), String(instance.inflight)],
  ];
  const html = /* HTML */ `<div class="mr-dialog-head">
      <div>
        <h2>${esc(modelName(instance.model_id))}</h2>
        <p>${msg('模型实例详情')}${failure ? ` ${msg('· 上次采集数据')}` : ''}</p>
      </div>
      <button type="button" class="ef-button" data-model-close aria-label="${msg('关闭模型详情')}">
        ${msg('关闭')}
      </button>
    </div>
    <dl class="mr-detail-grid">
      ${fields
        .map(
          ([label, value]) =>
            /* HTML */ `<dt>${label}</dt>
              <dd>${value}</dd>`,
        )
        .join('')}
    </dl>
    ${instance.error ? /* HTML */ `<p class="mr-notice">${esc(instance.error)}</p>` : ''}
    <div class="mr-owners">
      <h3>${msg('关联任务')}</h3>
      ${instance.owners.length
        ? instance.owners
            .map((owner) => {
              const taskId = owner.split('/')[0];
              const validTask = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(
                taskId,
              );
              const href =
                instance.model_id === 'egocaptioner'
                  ? `#/annotation/semantic/tasks/${encodeURIComponent(taskId)}`
                  : instance.model_id === 'egohand'
                    ? '#/annotation/hand'
                    : '';
              return /* HTML */ `<p class="ef-mono">
                ${validTask && href
                  ? /* HTML */ `<a href="${href}">${esc(taskId)}</a>`
                  : esc(taskId)}
              </p>`;
            })
            .join('')
        : `<p>${msg('当前没有关联任务')}</p>`}
    </div>
    <p class="mr-footnote">${msg('模型随任务自动加载与释放。')}</p>`;
  if (modal.innerHTML !== translate(html)) {
    const focused = modal.contains(document.activeElement)
      ? (document.activeElement as HTMLElement)
      : null;
    const href = focused?.getAttribute('href');
    setHtml(modal, html);
    if (focused)
      (href
        ? [...modal.querySelectorAll('a')].find((link) => link.getAttribute('href') === href)
        : modal.querySelector<HTMLButtonElement>('[data-model-close]')
      )?.focus({ preventScroll: true });
  }
}

async function refresh(token: number) {
  if (!active || token !== epoch || loading || document.hidden) return;
  loading = true;
  const abort = new AbortController();
  controller = abort;
  const timeout = setTimeout(() => abort.abort(), 10000);
  try {
    const value = await requestJson<RuntimeSnapshot>('/api/model-status', {
      signal: abort.signal,
      cache: 'no-store',
    });
    if (token !== epoch || !active) return;
    if (
      !Array.isArray(value.gpus) ||
      !Array.isArray(value.instances) ||
      !Array.isArray(value.models)
    )
      throw new Error(msg('运行状态数据不完整'));
    if (snapshot && value.server_instance_id !== snapshot.server_instance_id) history.clear();
    snapshot = value;
    failure = '';
    lastUpdated = Date.now();
    for (const gpu of value.gpus) {
      const samples = history.get(gpu.uuid) || [];
      samples.push({
        time: lastUpdated,
        value:
          finite(gpu.utilization_percent) && gpu.utilization_percent <= 100
            ? gpu.utilization_percent
            : null,
      });
      history.set(
        gpu.uuid,
        samples.filter((sample) => sample.time >= lastUpdated - 3600000),
      );
    }
    for (const uuid of history.keys())
      if (!value.gpus.some((gpu) => gpu.uuid === uuid)) history.delete(uuid);
  } catch (error) {
    if (token !== epoch || !active) return;
    failure = abort.signal.aborted
      ? msg('采集请求超时')
      : error instanceof Error
        ? error.message
        : msg('采集失败');
    for (const [uuid, samples] of history) {
      samples.push({ time: Date.now(), value: null });
      history.set(
        uuid,
        samples.filter((sample) => sample.time >= Date.now() - 3600000),
      );
    }
  } finally {
    clearTimeout(timeout);
    if (token === epoch && active) {
      loading = false;
      controller = undefined;
      update();
      timer = setTimeout(() => void refresh(token), POLL_MS);
    }
  }
}

export function stopModelRuntime() {
  active = false;
  epoch++;
  loading = false;
  clearTimeout(timer);
  controller?.abort();
  controller = undefined;
  if (modal.open) modal.close();
  selectedInstance = '';
}
export async function renderModelRuntime() {
  stopModelRuntime();
  active = true;
  snapshot = null;
  failure = '';
  lastUpdated = 0;
  history.clear();
  shell();
  update();
  await refresh(epoch);
}
root.addEventListener('change', (event) => {
  const select = event.target as HTMLSelectElement;
  if (select.id === 'mr-gpu-filter') {
    selectedGpu = select.value;
    update();
  }
  if (select.id === 'mr-range') {
    rangeMinutes = Number(select.value);
    update();
  }
});
root.addEventListener('click', (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>('button');
  if (!button || button.disabled) return;
  if (button.id === 'mr-refresh') {
    clearTimeout(timer);
    void refresh(epoch);
  }
  if (button.dataset.instance) {
    selectedInstance = button.dataset.instance;
    updateDetails();
    if (!modal.open) modal.showModal();
  }
});
modal.addEventListener('click', (event) => {
  if ((event.target as Element).closest('[data-model-close], a')) modal.close();
});
document.addEventListener('visibilitychange', () => {
  if (active && !document.hidden) {
    clearTimeout(timer);
    void refresh(epoch);
  }
});
// The sidebar and scrollbar can change the chart width without a window resize.
if (window.ResizeObserver) {
  new ResizeObserver(() => {
    if (active) drawCharts();
  }).observe(root);
}

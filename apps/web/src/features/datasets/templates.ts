import { icon } from './player.js';
import { actionButton, pageHeading } from '../../shared/components.js';
import {
  systemMessage,
  localDate,
  msg,
  escapeHtml as escapeText,
  formatNumber as number,
  snapshotCode,
} from '../../shared/format.js';
import type { State } from './state.js';
import {
  annotationPanel,
  handIcon,
  handLegend,
  previewHandSource,
  taskHandClass,
} from './annotations.js';
import { sampleVersion } from '../../shared/tasks.js';
import { handTaskSummary } from '../hand-annotation/summary.js';
import type { HandTask } from '../hand-annotation/types.js';
import type { DatasetRow, Sample, SamplePage, Version } from './types.js';
const formatNames: Record<string, string> = { egodex: 'EgoDex', raw_video: msg('原始格式') };
const formatNotes = {
  egodex: msg('每个 MP4 需配对同名 HDF5 文件。导入前会校验相机内参、关节姿态和可选置信度。'),
  raw_video: msg('仅导入文件夹及子目录中的视频，无需标注文件。支持 MP4、MOV、MKV 等格式。'),
};

const statusNames: Record<string, string> = {
  created: msg('待导入'),
  importing: msg('导入中'),
  succeeded: msg('已完成'),
  failed: msg('导入失败'),
};
const fallbackLabels: Record<string, string> = {
  HAND_PREVIEW_PENDING: msg('预览生成中'),
  HAND_PREVIEW_RUNNING: msg('预览生成中'),
  HAND_PREVIEW_FAILED: msg('预览生成失败'),
  HAND_PREVIEW_MISSING: msg('预览暂不可用'),
  FIRST_FRAME_NO_DRAWABLE_HAND: msg('首帧无可绘制结果'),
};
export function createTemplates(state: State) {
  function button(label: string, action: string, primary = false) {
    return actionButton('action', label, action, primary);
  }
  function title(title: string, subtitle: string, action = '') {
    return pageHeading(title, subtitle, action);
  }
  function steps(second: boolean) {
    return /* HTML */ `<div class="ef-steps" aria-label="${msg('创建数据集步骤')}">
      <div
        class="ef-step ${second ? 'ef-done' : 'ef-current'}"
        ${second ? '' : 'aria-current="step"'}
      >
        ${second ? icon('check-circle') : '<span class="ef-stepnumber">1</span>'}${msg('基本信息')}
      </div>
      <div class="ef-stepline"></div>
      <div class="ef-step ${second ? 'ef-current' : ''}" ${second ? 'aria-current="step"' : ''}>
        <span class="ef-stepnumber">2</span>${msg('数据配置')}
      </div>
    </div>`;
  }
  function datasetSummary(row: DatasetRow) {
    if (!row.main_snapshot_no) {
      const status = statusNames[row.import_status || ''] || msg('尚未导入');
      return `<p>${escapeText(formatNames[row.format_type] || row.format_type)} · ${status}</p>`;
    }
    const stats = row.episode_stats;
    // The list omits the snapshot operation. Only the initial import can
    // be identified here without guessing whether a user wrote the message.
    const message =
      row.main_snapshot_no === 1 && row.main_message === '原始导入'
        ? msg('原始导入')
        : row.main_message;
    const description = `<p>${snapshotCode(row.main_snapshot_no)}${message ? ' · ' + escapeText(message) : ''}</p>`;
    if (!stats) return description + `<p>${msg('Episode 统计暂不可用')}</p>`;
    const total = number(stats.episode_count);
    return (
      description +
      /* HTML */ `<div class="ef-dataset-stats" role="group" aria-label="${msg('快照统计')}">
        <span>${total} ${msg('个样本', stats.episode_count)}</span>
        <span>${number(stats.segment_count)} ${msg('个动作片段', stats.segment_count)}</span>
        <span title="${msg('已采用手部标注的 Episode')}"
          >${msg('手部标注')} ${number(stats.hand_count)}/${total}</span
        >
        <span title="${msg('有长程描述或动作标注的 Episode')}"
          >${msg('语义标注')} ${number(stats.semantic_count)}/${total}</span
        >
        <span class="${stats.gap_count ? 'has-gaps' : ''}"
          >${number(stats.gap_count)} ${msg('处待补标', stats.gap_count)}</span
        >
      </div>`
    );
  }

  function datasetActions(
    d: DatasetRow,
    head: DatasetRow | undefined,
    resume: string,
    open: boolean,
  ) {
    const id = escapeText(d.id);
    const name = escapeText(d.name);
    let primary = resume;
    if (head) primary = `<a href="#/datasets/${id}/samples">${msg('浏览样本')}</a>`;
    else if (d.import_status === 'succeeded')
      primary = `<button data-view-dataset="${id}" data-version="${d.version_no}">${msg('查看样本')}</button>`;
    return /* HTML */ `<div class="ef-dataset-actions">
      ${head ? `<a href="#/datasets/${id}/history">${icon('clock')}${msg('版本历史')}</a>` : ''}
      <div class="ef-dataset-split">
        ${primary}
        <button
          type="button"
          data-dataset-menu="${id}"
          aria-label="${name} ${msg('的更多操作')}"
          aria-expanded="${open}"
          aria-controls="dataset-options-${id}"
          title="${msg('更多操作')}"
        >
          ${icon('chevron-down')}
        </button>
        <div id="dataset-options-${id}" class="ef-dataset-options" ${open ? '' : 'hidden'}>
          <button
            type="button"
            data-rename-dataset="${id}"
            data-name="${name}"
            aria-label="${msg('重命名数据集')} ${name}"
          >
            ${icon('pencil')}${msg('重命名')}
          </button>
          <button
            type="button"
            data-delete-dataset="${id}"
            data-name="${name}"
            aria-label="${msg('删除数据集')} ${name}"
            title="${escapeText(
              systemMessage(d.delete_disabled_reason) || msg('删除数据集及全部版本'),
            )}"
            ${d.can_delete ? '' : 'disabled'}
          >
            ${icon('trash3')}${msg('删除')}
          </button>
          ${!d.can_delete && d.delete_disabled_reason
            ? `<small>${escapeText(systemMessage(d.delete_disabled_reason))}</small>`
            : ''}
        </div>
      </div>
    </div>`;
  }

  function setupHeader(second: boolean) {
    return /* HTML */ `<nav class="ef-setup-crumb" aria-label="${msg('面包屑')}">
        <a id="dataset-setup-back" href="#/datasets">${icon('arrow-left')}${msg('数据管理')}</a>
        <span aria-hidden="true">/</span> ${msg('创建数据集')}
      </nav>
      <header class="ef-setup-heading">
        <h1>${second ? msg('导入数据集') : msg('填写基本信息')}</h1>
        ${steps(second)}
      </header>`;
  }

  function formatOption(format: State['draftFormat']) {
    return /* HTML */ `<label class="ef-format-option">
      <input
        type="radio"
        name="dataset-format"
        value="${format}"
        required
        ${state.draftFormat === format ? 'checked' : ''}
        aria-labelledby="format-${format}"
        aria-describedby="format-${format}-note"
      />
      <span>
        <strong id="format-${format}"
          >${icon(format === 'egodex' ? 'layers' : 'camera-video')}${formatNames[format]}</strong
        >
        <span id="format-${format}-note">${formatNotes[format]}</span>
      </span>
    </label>`;
  }

  function createPage() {
    return /* HTML */ `${setupHeader(false)}
      <form id="dataset-basic-form">
        <div class="ef-field">
          <label for="dataset-name">${msg('数据集名称')}<span class="ef-required">*</span></label>
          <div class="ef-inputbox">
            ${icon('database')}
            <input
              id="dataset-name"
              required
              maxlength="50"
              autocomplete="off"
              placeholder="${msg('请输入数据集名称')}"
              aria-describedby="dataset-name-limit"
              value="${escapeText(state.draftName)}"
            />
            <span class="ef-charcount" id="dataset-name-limit"
              ><span id="dataset-name-count">${state.draftName.length}</span> / 50</span
            >
          </div>
        </div>
        <fieldset>
          <legend>${msg('格式类型')}<span class="ef-required">*</span></legend>
          <div class="ef-format-options">${formatOption('egodex')}${formatOption('raw_video')}</div>
        </fieldset>
        <div class="ef-field">
          <strong>${msg('初始分支')}</strong>
          <div class="ef-initial-branch">
            <span>${icon('diagram-2')}${msg('主分支')}</span>
            <p>${msg('导入成功后自动创建首个快照。')}</p>
          </div>
        </div>
        <footer>
          ${button(msg('取消'), 'list')}
          <button type="submit" class="ef-button ef-primary">
            ${msg('创建并导入')} ${icon('arrow-right')}
          </button>
        </footer>
      </form>`;
  }
  function importProgress(v: Version, finished: boolean, percent: number) {
    const egodex = v.format_type === 'egodex';
    const checking = v.stage === 'checking';
    const publishing = v.stage === 'publishing';
    const verified = egodex && (finished || publishing || v.stage === 'importing');
    const heading = finished
      ? msg('导入完成')
      : publishing
        ? msg('正在保存快照')
        : checking
          ? msg('正在检查数据')
          : msg('正在导入数据');
    const note = finished
      ? msg('已在主分支创建首个快照。')
      : egodex
        ? msg('总进度包含格式校验和数据导入')
        : msg('总进度按已导入的视频数量计算');
    return /* HTML */ `<section
      class="ef-import-panel ${finished ? 'is-complete' : 'is-running'}"
      role="status"
    >
      <div class="ef-import-head">
        <h2>${icon(finished ? 'check-circle' : 'arrow-clockwise')}${heading}</h2>
        ${v.total_count ? `<strong>${percent}%</strong>` : ''}
      </div>
      <progress
        max="100"
        ${v.total_count ? `value="${percent}"` : ''}
        aria-label="${msg('导入总进度')}"
      ></progress>
      <p>${note}</p>
      <div class="ef-import-counts">
        ${verified ? `<span>${icon('check-circle')}${msg('格式校验通过')}</span>` : ''}
        ${v.total_count
          ? `<span>${checking ? msg('已检查') : msg('已导入')} <strong>${number(v.completed_count)} / ${number(v.total_count)}</strong> ${msg('个样本', v.total_count)}</span>`
          : `<span>${msg('正在统计样本数量…')}</span>`}
      </div>
    </section>`;
  }

  function importPage(v: Version, running: boolean, finished: boolean, percent: number) {
    const egodex = v.format_type === 'egodex';
    const failed = v.import_status === 'failed';
    const folderHint = egodex
      ? msg('支持任务目录或包含多个任务的根目录，每个 MP4 需配对同名 HDF5。')
      : msg('支持 MP4、MOV、MKV、AVI、WebM、M4V，仅读取视频。');
    const tasks: Record<string, string> = {
      checking: egodex
        ? msg('检查 EgoDex 配对、内参、姿态、置信度与视频帧数')
        : msg('检查目录结构'),
      importing: egodex ? msg('导入原生标注并生成首帧') : msg('校验视频并生成首帧'),
      publishing: msg('保存导入快照'),
    };
    const panel =
      running || finished
        ? importProgress(v, finished, percent)
        : /* HTML */ `<section class="ef-import-panel ef-import-pick ${failed ? 'is-failed' : ''}">
            <div>
              <h2>
                ${icon(failed ? 'exclamation-triangle-fill' : 'folder2-open')}${failed
                  ? msg('导入失败')
                  : msg('选择本地数据集文件夹')}
              </h2>
              <p>
                ${failed
                  ? escapeText(
                      systemMessage(v.error_detail) || msg('请检查数据格式后重新选择文件夹。'),
                    )
                  : msg('选择文件夹后，将自动检查格式并导入数据。')}
              </p>
            </div>
            ${button(failed ? msg('重新选择文件夹') : msg('选择文件夹'), 'choose-folder', true)}
          </section>`;
    return /* HTML */ `${setupHeader(true)}
      <div class="ef-import-target">
        <strong>${icon('database')}${escapeText(v.name)}</strong>
        <span aria-hidden="true">/</span>
        <span>${icon('diagram-2')}${msg('主分支')}</span>
        <span class="ef-format">${escapeText(formatNames[v.format_type] || v.format_type)}</span>
      </div>
      ${panel}
      <section class="ef-import-details">
        <h2>${msg('导入详情')}</h2>
        <dl>
          ${running
            ? `<dt>${icon('layers')}${msg('当前任务')}</dt><dd>${tasks[v.stage] || msg('正在处理…')}</dd>`
            : ''}
          <dt>${icon('folder')}${msg('源文件夹')}</dt>
          ${v.directory_uri
            ? `<dd class="ef-mono">${escapeText(decodeURI(v.directory_uri.replace(/^file:\/\//, '')))}</dd>`
            : `<dd>${folderHint}</dd>`}
          <dt>${icon('file-earmark-text')}${msg('导入内容')}</dt>
          <dd>
            ${egodex
              ? msg('原生骨骼、置信度和语义标注')
              : msg('仅导入文件夹及子目录中的视频流，忽略其他文件。')}
          </dd>
        </dl>
        ${egodex
          ? `<p>${icon('info-circle')}${msg('未绑定标定时，使用原生内参和零畸变近似。')}</p>`
          : ''}
      </section>`;
  }
  function detailPage(
    id: string,
    v: Version,
    page: SamplePage,
    selectedId = '',
    handTask: HandTask | null = null,
  ) {
    const hasDetails = (s: Sample) =>
      s.egodex || (s.snapshot_semantic && s.snapshot_semantic.source !== 'none');
    const selected =
      page.items.find((s) => hasDetails(s) && s.sample_id === selectedId) ||
      page.items.find(hasDetails);
    const labels = state.currentRoute.completedOnly
      ? { all: msg('本次已完成'), hand: msg('已检出手部'), none: msg('未检出手部') }
      : state.handTaskId
        ? { all: msg('全部'), hand: msg('本次已检出'), none: msg('暂无任务标注') }
        : {
            all: msg('全部'),
            hand: msg('手部标注'),
            none: v.format_type === 'egodex' ? msg('无手部标注') : msg('无标注信息'),
          };
    const name = escapeText(v.name);
    const version = escapeText(sampleVersion(page, v.version_no));
    const snapshot = `<div class="ef-detailsummary">
        ${
          handTask
            ? `${icon('layers')}<strong>${name} / ${version}</strong>`
            : `<strong>${name}</strong><span>/</span><span class="ef-mono">${version}</span>`
        }
        <span class="ef-format">${escapeText(formatNames[v.format_type] || v.format_type)}</span>
        <span class="ef-detailid ef-mono" title="${escapeText(id)}">${escapeText(id.slice(0, 8))}</span>
        ${
          page.task_snapshot?.state === 'pending'
            ? `<a class="ef-button" href="#/datasets/${encodeURIComponent(id)}/samples?snapshot=${encodeURIComponent(page.task_snapshot.snapshot_id)}">${msg('浏览输入快照')}</a>`
            : ''
        }
      </div>`;
    const heading = handTask
      ? handTaskSummary(handTask, snapshot, state.currentRoute.completedOnly)
      : `<div class="ef-detailheading">
          <div class="ef-detailtitle">${button('←', 'list')}<h1>${msg('数据集详情')}</h1></div>
          ${snapshot}
        </div>`;
    return `${heading}
    <div class="ef-sampletabs" role="tablist" aria-label="${msg('按手部标注状态筛选')}">
      ${(['all', 'hand', 'none'] as const)
        .map(
          (f) =>
            /* HTML */ `<button
              type="button"
              class="ef-sampletab"
              role="tab"
              id="gallery-tab-${f}"
              aria-selected="${state.currentFilter === f}"
              aria-controls="gallery-samples"
              data-filter="${f}"
            >
              ${labels[f]}<span class="ef-count">${number(page.counts[f])}</span>
            </button>`,
        )
        .join('')}
    </div>
    ${selected ? '<div class="sct-previewlayout ef-native-layout">' : ''}
    <section id="gallery-samples" role="tabpanel" aria-labelledby="gallery-tab-${state.currentFilter}">
      <div class="ef-galleryheading">
        <h2>${handTask ? icon('camera-video') : ''}${msg('样本列表')}</h2>
        ${state.currentFilter === 'none' && !page.items.some(previewHandSource) ? `<span>${msg('原始视频首帧')}</span>` : handLegend}
      </div>
      <div class="ef-gallery">
        ${page.items
          .map((s) => {
            const source = previewHandSource(s);
            let note =
              s.hand_source === 'egodex'
                ? msg('手部标注 · EgoDex')
                : s.has_hand_annotation
                  ? msg('手部标注 · EgoHand')
                  : labels.none;
            if (s.task_sample_status && s.task_sample_status !== 'succeeded')
              note =
                (
                  {
                    pending: msg('待标注'),
                    running: msg('标注中'),
                    error: msg('执行出错'),
                    unknown: msg('结果待确认'),
                  } as Record<string, string>
                )[s.task_sample_status] || note;
            if (s.egodex_preview_snapshot_id) note = `${msg('EgoDex 原生 ·')} ` + note;
            if (s.fallback_reason)
              note += ' · ' + (fallbackLabels[s.fallback_reason] || msg('预览暂不可用'));
            else if (
              !s.has_hand_annotation &&
              ['submitting', 'running', 'result_ready'].includes(s.hand_job_status || '')
            )
              note += ` ${msg('· 标注处理中')}`;
            else if (
              !s.has_hand_annotation &&
              ['failed', 'unknown'].includes(s.hand_job_status || '')
            )
              note +=
                ' · ' + (s.hand_job_status === 'failed' ? msg('标注失败') : msg('结果待确认'));
            else if (s.annotation_note === 'NO_HAND_DETECTED')
              note = state.handTaskId ? msg('本次未检出手部') : note + ` ${msg('· 未检出手部')}`;
            return /* HTML */ `<article class="ef-sample">
              <button
                class="ef-imagewrap"
                type="button"
                data-preview="${escapeText(s.sample_id)}"
                aria-label="${msg('预览视频')} ${escapeText(s.sample_name)}"
                aria-haspopup="dialog"
              >
                ${s.display_url
                  ? /* HTML */ `<img
                      src="${escapeText(s.display_url)}"
                      alt="${escapeText(s.sample_name)} ${msg('的视频首帧')}"
                      loading="lazy"
                      data-original="${escapeText(s.original?.url || '')}"
                    />`
                  : ''}<span class="ef-imageplaceholder" ${s.display_url ? 'hidden' : ''}
                  >${msg('缩略图暂不可用')}</span
                ><span class="ef-framebadge">${msg('首帧')}</span>
                <span class="ef-preview-hint" aria-hidden="true">${msg('播放预览')}</span>
              </button>
              <div class="ef-samplecaption">
                <div class="ef-samplename ef-mono">${escapeText(s.sample_name)}</div>
                <div
                  class="ef-samplestate ${taskHandClass(s) || (source ? 'ef-hasannotation' : '')}"
                >
                  ${handTask
                    ? source
                      ? handIcon
                      : '<i class="ef-dot"></i>'
                    : source
                      ? '♧'
                      : '·'}<span>${escapeText(note)}</span>
                </div>
                ${hasDetails(s)
                  ? `<button class="ef-native-select" type="button" data-native="${escapeText(s.sample_id)}" aria-label="${msg('查看')} ${escapeText(s.sample_name)} ${msg('的语义标注')}" aria-pressed="${s === selected}" aria-controls="ef-native-panel"></button>`
                  : ''}
              </div>
            </article>`;
          })
          .join('')}
      </div>
      ${
        page.items.length
          ? ''
          : /* HTML */ `<div class="ef-empty">
              <h2>
                ${state.currentFilter === 'all' ? msg('暂无样本') : msg('暂无符合条件的样本')}
              </h2>
              <p>
                ${v.publication_state !== 'published'
                  ? msg('样本集尚未就绪。')
                  : msg('当前筛选下没有样本。')}
              </p>
              ${v.import_status === 'created' || v.import_status === 'failed'
                ? button(msg('继续导入'), `configure:${id}`, true)
                : ''}
            </div>`
      }
      <div class="ef-galleryfooter">
        <span role="status"
          >${msg('本页')} ${page.items.length} ${msg('条，共')}
          ${number(page.counts[state.currentFilter as keyof typeof page.counts])} ${msg('条数据', page.counts[state.currentFilter as keyof typeof page.counts])}</span
        >
        <div>
          <button
            class="ef-button ef-quiet"
            data-action="previous"
            ${state.pageHistory.length < 2 ? 'disabled' : ''}
          >
            ${msg('上一页')}</button
          ><button
            class="ef-button ef-quiet"
            data-action="next"
            data-cursor="${escapeText(page.next_cursor || '')}"
            ${!page.next_cursor ? 'disabled' : ''}
          >
            ${msg('下一页')}
          </button>
        </div>
      </div>
    </section>
    ${selected ? `<aside class="sct-annotation" id="ef-native-panel" aria-label="${msg('选中样本的语义标注')}">${annotationPanel(selected)}</aside></div>` : ''}`;
  }
  function listPage(data: { datasets: DatasetRow[] }, openMenu?: string) {
    const groups = new Map<string, DatasetRow[]>();
    for (const row of data.datasets) {
      const versions = groups.get(row.id);
      if (versions) versions.push(row);
      else groups.set(row.id, [row]);
    }
    let snapshotCount = 0,
      releaseCount = 0;
    const rows = [...groups.values()]
      .map((versions) => {
        versions.sort((a, b) => a.version_no - b.version_no);
        const d = versions[0];
        const head = versions.find((v) => v.main_snapshot_no);
        snapshotCount += head?.snapshot_count ?? 0;
        releaseCount += head?.release_count ?? 0;
        const pendingImport = versions.find(
          (v) => v.import_status === 'created' || v.import_status === 'failed',
        );
        const resume = pendingImport
          ? button(
              pendingImport.import_status === 'failed' ? msg('重新导入') : msg('继续导入'),
              `configure:${d.id}`,
            )
          : !head && d.import_status === 'importing'
            ? button(msg('查看进度'), `configure:${d.id}`)
            : '';
        const canBrowse = head || d.import_status === 'succeeded';
        const path = '#/datasets/' + escapeText(d.id);
        const name = escapeText(d.name);

        return /* HTML */ `<section class="ef-dataset">
          <div class="ef-datasethead">
            <h2>
              ${head ? `<a href="${path}/samples">${name}</a><span>${msg('主分支')}</span>` : name}
            </h2>
            ${datasetActions(d, head, resume, openMenu === d.id)}
          </div>
          ${datasetSummary(head ?? d)}
          <div class="ef-dataset-meta">
            ${head
              ? /* HTML */ ` <a href="${path}/branches"
                    >${icon('diagram-2')}${number(head.branch_count ?? 0)}
                    ${msg('个分支', head.branch_count)}</a
                  >
                  <a href="${path}/history"
                    >${icon('layers')}${number(head.snapshot_count ?? 0)}
                    ${msg('个快照', head.snapshot_count)}</a
                  >
                  <a href="${path}/releases"
                    >${icon('box')}${number(head.release_count ?? 0)}
                    ${msg('个发布版本', head.release_count)}</a
                  >`
              : ''}
            <time datetime="${escapeText(d.created_at)}" title="${localDate(d.created_at, true)}">
              ${msg('创建于')} ${localDate(d.created_at)}
            </time>
            ${canBrowse ? resume : ''}
          </div>
        </section>`;
      })
      .join('');
    return (
      title(
        msg('数据管理'),
        `${number(groups.size)} ${msg('个数据集 ·', groups.size)} ${number(snapshotCount)} ${msg('个快照 ·', snapshotCount)} ${number(releaseCount)} ${msg('个发布版本', releaseCount)}`,
        `<button type="button" class="ef-button" data-action="create">${icon('plus')}${msg('创建数据集')}</button>`,
      ) +
      (rows ||
        /* HTML */ `<div class="ef-empty">
          <h2>${msg('暂无数据集')}</h2>
          <p>${msg('创建数据集，导入本地视频或 EgoDex 数据。')}</p>
        </div>`)
    );
  }
  return {
    button,
    title,
    steps,
    annotationPanel,
    createPage,
    importPage,
    detailPage,
    listPage,
  };
}

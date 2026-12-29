import { requestJson } from '../../shared/api.js';
import { msg, setAttr, setHtml, setText, escapeHtml as esc } from '../../shared/format.js';
import { handPreviewPanel, previewHandSource, previewPanel } from './annotations.js';
import { sampleVersion } from '../../shared/tasks.js';
import { attachHands } from './hand-overlay.js';
import { createPlayer, icon, playerMarkup, playerView } from './player.js';
import type { SamplePage, Version } from './types.js';
import type { State } from './state.js';

const PAGE_SIZE = 24;
type Scope = Pick<
  State,
  'currentDataset' | 'currentVersion' | 'currentFilter' | 'handTaskId' | 'currentRoute'
>;

export function samplesPath(scope: Scope, cursor: string | null) {
  const params = new URLSearchParams({ annotation: scope.currentFilter, limit: String(PAGE_SIZE) });
  if (cursor) params.set('cursor', cursor);
  if (scope.handTaskId) params.set('hand_task_id', scope.handTaskId);
  if (scope.currentRoute.completedOnly) params.set('completed_only', '1');
  return `/api/datasets/${scope.currentDataset}/versions/${scope.currentVersion}/samples?${params}`;
}

function filmstrip(page: SamplePage) {
  return page.items
    .map(
      (s, i) => `<button data-index="${i}" title="${esc(s.sample_name)}">
    <span class="ep-thumb">
      ${s.display_url ? `<img src="${esc(s.display_url)}" alt="">` : msg('暂无缩略图')}
      <span class="ep-current">${icon('bar-chart-fill')}</span>
    </span>
    <span class="ef-mono">${esc(s.sample_name)}</span>
  </button>`,
    )
    .join('');
}

function layout() {
  return `<header class="ep-header">
    <button class="ep-back">${icon('arrow-left')}${msg('返回列表')}</button>
    <span class="ep-version"></span>
    <div class="ep-title" aria-live="polite"><span class="ef-mono"></span><small></small></div>
  </header>
  <div class="ep-stage">
    <button class="ep-prev" aria-label="${msg('上一个样本')}">${icon('chevron-left')}</button>
    ${playerMarkup}
    <button class="ep-next" aria-label="${msg('下一个样本')}">${icon('chevron-right')}</button>
    <span role="alert" hidden></span>
  </div>
  <aside aria-label="${msg('样本标注')}"></aside>
  <nav aria-label="${msg('预览样本列表')}"></nav>`;
}

function handLayout(dataset: string, partial = false) {
  return `<header class="tl-header">
    <div><button class="ep-back">${icon('arrow-left')}${msg('返回样本浏览')}</button>
      <span class="tl-location" title="${esc(dataset)}">${esc(dataset)}　/　${partial ? msg('手部标注部分结果 · 只读') : msg('手部标注预览')}</span></div>
    <div class="tl-name" aria-live="polite">
      <button class="ep-prev" aria-label="${msg('上一个样本')}">${icon('chevron-left')}</button>
      <strong></strong><span></span>
      <button class="ep-next" aria-label="${msg('下一个样本')}">${icon('chevron-right')}</button>
    </div>
    <div class="tl-tools"><span class="ep-version tl-version"></span></div>
  </header>
  <div class="ep-stage">
    ${playerView(msg('显示骨架'))}
    <span data-hand-status role="status" hidden></span>
    <span role="alert" hidden></span>
  </div>
  <aside aria-label="${msg('样本标注')}"></aside>
  <section class="ep-samples">
    <h2>${icon('film')}${msg('样本列表')}</h2>
    <button class="ep-left" aria-label="${msg('向左滚动样本列表')}">${icon('chevron-left')}</button>
    <nav aria-label="${msg('预览样本列表')}"></nav>
    <button class="ep-right" aria-label="${msg('向右滚动样本列表')}">${icon('chevron-right')}</button>
  </section>`;
}

function bindRail(rail: HTMLElement, signal: AbortSignal) {
  const left = rail.parentElement!.querySelector<HTMLButtonElement>('.ep-left')!;
  const right = rail.parentElement!.querySelector<HTMLButtonElement>('.ep-right')!;
  function sync() {
    left.disabled = rail.scrollLeft < 1;
    right.disabled = rail.scrollWidth - rail.clientWidth - rail.scrollLeft < 1;
  }
  function scroll(direction: number) {
    rail.scrollBy(direction * rail.clientWidth, 0);
  }
  left.onclick = () => scroll(-1);
  right.onclick = () => scroll(1);
  rail.addEventListener('scroll', sync, { signal });
  return sync;
}

// The preview owns a separate cursor history. Closing it preserves the underlying
// filter, current gallery page, scroll position and focus on the invoking button.
export function openPreview(
  version: Version,
  page: SamplePage,
  index: number,
  scope: Scope,
  history: (string | null)[],
  onClose: () => void,
) {
  const session = new AbortController();
  let current = new AbortController();
  const dialog = document.createElement('dialog');
  const hand = Boolean(scope.handTaskId);
  dialog.className = hand ? 'ef-preview ep-hand' : 'ef-preview';
  setAttr(dialog, 'aria-label', hand ? msg('手部标注预览') : msg('样本视频预览'));
  setHtml(dialog, hand ? handLayout(version.name, scope.currentRoute.completedOnly) : layout());
  const breadcrumb = dialog.querySelector<HTMLElement>('.ep-version')!;
  const panel = dialog.querySelector('aside')!;
  const rail = dialog.querySelector('nav')!;
  const name = dialog.querySelector<HTMLElement>('.ep-title span, .tl-name strong')!;
  const counter = dialog.querySelector<HTMLElement>('.ep-title small, .tl-name span')!;
  const previous = dialog.querySelectorAll<HTMLButtonElement>('.ep-prev, [data-act="prev"]');
  const next = dialog.querySelectorAll<HTMLButtonElement>('.ep-next, [data-act="next"]');
  const syncRail = hand ? bindRail(rail, session.signal) : null;
  const stage = dialog.querySelector<HTMLElement>('.ep-stage')!;
  const toggle = stage.querySelector<HTMLInputElement>('[role="switch"]');
  const alert = dialog.querySelector<HTMLElement>('[role="alert"]')!;
  const player = createPlayer(dialog.querySelector<HTMLElement>('.ep-player')!, session.signal);
  let showHands = true;
  let paging = false;

  function revealSelected() {
    rail.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    syncRail?.();
  }

  function select(i: number) {
    current.abort();
    current = new AbortController();
    index = i;
    const sample = page.items[index];
    const snapshot = sampleVersion(page, version.version_no);
    setAttr(breadcrumb, 'title', `${version.name} / ${snapshot}`);
    setText(breadcrumb, hand ? snapshot : `${version.name} / ${snapshot}`);
    const base = `/api/datasets/${page.dataset_id}/versions/${page.dataset_version}/samples/${encodeURIComponent(sample.sample_id)}`;
    const ordinal = (history.length - 1) * PAGE_SIZE + index + 1;
    name.title = sample.sample_name;
    name.textContent = sample.sample_name;
    const position = `${ordinal} / ${page.counts[scope.currentFilter]}`;
    counter.textContent = position;
    previous.forEach((button) => {
      button.disabled = index === 0 && history.length === 1;
    });
    next.forEach((button) => {
      button.disabled = index === page.items.length - 1 && !page.next_cursor;
    });
    alert.hidden = true;
    rail.querySelector('[aria-current]')?.removeAttribute('aria-current');
    const thumb = rail.querySelector<HTMLButtonElement>(`[data-index="${i}"]`)!;
    thumb.setAttribute('aria-current', 'true');
    revealSelected();
    const source = previewHandSource(sample);
    if (toggle) {
      setHtml(panel, handPreviewPanel(sample, position));
      toggle.checked = Boolean(source) && showHands;
      toggle.disabled = !source;
      stage.querySelector<HTMLElement>('[data-hand-status]')!.hidden = true;
      if (!sample.egodex?.duration_us) {
        player.video.addEventListener(
          'loadedmetadata',
          () => {
            const seconds = player.video.duration;
            if (Number.isFinite(seconds) && seconds > 0)
              setText(
                panel.querySelector('[data-duration]')!,
                seconds.toFixed(2) + ` ${msg('秒')}`,
              );
          },
          { signal: current.signal },
        );
      }
    } else {
      setHtml(panel, previewPanel(sample, showHands));
    }
    panel.scrollTop = 0;
    // Paging removes old thumbnails, and at either end the clicked button
    // becomes disabled. Keep keyboard navigation inside the open dialog.
    if (!dialog.contains(document.activeElement) || document.activeElement?.matches(':disabled'))
      player.video.focus({ preventScroll: true });
    player.load(sample, base + '/video');
    if (source) {
      const url = new URL(base + '/hands', location.origin);
      if (sample.egodex_preview_snapshot_id)
        url.searchParams.set('snapshot_id', sample.egodex_preview_snapshot_id);
      else if (scope.handTaskId) url.searchParams.set('hand_task_id', scope.handTaskId);
      attachHands(player.video, player.canvas, toggle ? stage : panel, url, source, current.signal);
    }
  }

  async function move(step: -1 | 1) {
    if (paging || (step === -1 ? previous : next)[0].disabled) return;
    if (page.items[index + step]) return select(index + step);
    const cursor = step === 1 ? page.next_cursor : (history.at(-2) ?? null);
    paging = true;
    try {
      const result = await requestJson<SamplePage>(samplesPath(scope, cursor), {
        signal: session.signal,
      });
      if (session.signal.aborted) return;
      if (!result.items.length) throw new Error(msg('样本列表已更新'));
      if (step === 1) history.push(cursor);
      else history.pop();
      page = result;
      setHtml(rail, filmstrip(page));
      select(step === 1 ? 0 : page.items.length - 1);
    } catch {
      if (!session.signal.aborted) {
        setText(alert, msg('读取样本失败，请重试。'));
        alert.hidden = false;
      }
    } finally {
      paging = false;
    }
  }

  function close() {
    if (session.signal.aborted) return;
    current.abort();
    session.abort();
    dialog.close();
    dialog.remove();
    onClose();
  }

  dialog.onchange = (event) => {
    const input = event.target;
    if (input instanceof HTMLInputElement && input.matches('[role="switch"]'))
      showHands = input.checked;
  };
  previous.forEach((button) => (button.onclick = () => void move(-1)));
  next.forEach((button) => (button.onclick = () => void move(1)));
  rail.onclick = (event) => {
    const button = (event.target as Element).closest<HTMLButtonElement>('button');
    if (button && !paging && Number(button.dataset.index) !== index)
      select(Number(button.dataset.index));
  };
  dialog.querySelector<HTMLButtonElement>('.ep-back')!.onclick = close;
  dialog.onclose = close;
  dialog.onkeydown = (event) => {
    if (
      event.altKey ||
      event.metaKey ||
      event.ctrlKey ||
      (event.target as Element).matches('select, input')
    )
      return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      void move(event.key === 'ArrowLeft' ? -1 : 1);
    } else if (event.code === 'Space' && !(event.target as Element).closest('button, summary')) {
      event.preventDefault();
      player.togglePlayback();
    }
  };
  setHtml(rail, filmstrip(page));
  window.addEventListener('resize', revealSelected, { signal: session.signal });
  document.getElementById('egoflow-app')!.append(dialog);
  dialog.showModal();
  player.video.tabIndex = 0;
  player.video.focus({ preventScroll: true });
  select(index);
  return close;
}

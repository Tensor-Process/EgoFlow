import { requestJson } from '../../shared/api.js';
import { icon } from '../datasets/player.js';
import { msg, setText, setHtml, setAttr, escapeHtml as esc } from '../../shared/format.js';
import { clock, pad, type Draft, type Edge, type Segment, type Thumb } from './model.js';

type AxisEvents = {
  seek: (us: number) => void;
  select: (s: Segment) => void;
  drag: (s: Segment, edge: Edge, time: number) => void;
  pause: () => void;
};
function boundary(us: number) {
  return us % 1e6 === 0 ? clock(us, 0) : clock(us).replace(/\.?0+$/, '');
}
const percent = (n: number) => n * 100 + '%';
function position(node: HTMLElement, start: number, width?: number) {
  node.style.left = percent(start);
  if (width !== undefined) node.style.width = percent(width);
}

// Decode the API's real JPEGs off the main thread. No data: or blob: image URL
// is necessary under the workbench's same-origin content security policy.
export async function thumbnail(frame: Thumb) {
  const bytes = Uint8Array.from(atob(frame.jpeg_base64), (c) => c.charCodeAt(0));
  const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
  const canvas = document.createElement('canvas');
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  canvas.getContext('2d')!.drawImage(bitmap, 0, 0);
  bitmap.close();
  canvas.title = clock(frame.time_us);
  return canvas;
}

export function createAxis(
  root: HTMLElement,
  draft: Draft,
  canEdit: boolean,
  endpoint: string,
  events: AxisEvents,
  signal: AbortSignal,
) {
  const find = <T extends HTMLElement = HTMLElement>(selector: string) =>
    root.querySelector<T>(selector)!;
  const viewport = find('.tl-scroll'),
    plot = find('.tl-plot'),
    head = find('.tl-head');
  const ticks = find('.tl-ticks'),
    film = find('.tl-film'),
    rows = find('.tl-rows');
  const zoom = find<HTMLInputElement>('.tl-axis-top input'),
    gapButton = find<HTMLButtonElement>('[data-act=gap]');
  const duration = draft.base.duration_us;
  let current = 0,
    selected = '',
    scale = 1;
  let pending: AbortController | undefined,
    timer = 0,
    lastFilm = '';
  let drag: { segment: Segment; edge: Edge; id: number } | undefined;
  let scrub = false;
  const nodes = new Map<string, HTMLButtonElement>();
  function render() {
    const tracks = [...new Set(draft.segments.map((s) => s.track))].sort((a, b) =>
      a === b ? 0 : a === 'main' ? -1 : b === 'main' ? 1 : a.localeCompare(b),
    );
    if (!tracks.length) tracks.push('main');
    const missing = draft.gaps;
    setText(
      gapButton,
      missing.length ? missing.length + ` ${msg('处待补标', missing.length)}` : msg('已完整覆盖'),
    );
    gapButton.disabled = !missing.length;
    setHtml(
      find('.tl-labels'),
      `<div></div><div>${icon('film')}${msg('视频')}</div><div>${icon('layers')}Episode</div>` +
        tracks
          .map(
            (t) =>
              `<div title="${esc(t)}">${icon('list-ul')}<span>${tracks.length === 1 && t === 'main' ? 'Segment' : esc(t === 'main' ? 'Segment' : t)}</span></div>`,
          )
          .join(''),
    );
    setText(find('.tl-whole'), draft.description || msg('任务指令待补标'));
    nodes.clear();
    rows.replaceChildren();
    const lanes = new Map(
      tracks.map((track) => {
        const lane = document.createElement('div');
        lane.className = 'tl-track';
        rows.append(lane);
        return [track, lane] as const;
      }),
    );
    for (const gap of missing) {
      const button = document.createElement('button');
      button.className = 'tl-gap';
      button.dataset.gap = String(gap.start_us);
      setText(button, msg('待补标'));
      setAttr(
        button,
        'title',
        `${msg('待补标')} ` + clock(gap.start_us) + ' – ' + clock(gap.end_us),
      );
      position(button, gap.start_us / duration, (gap.end_us - gap.start_us) / duration);
      lanes.get(tracks[0])!.append(button);
    }
    draft.segments.forEach((s, i) => {
      const button = document.createElement('button');
      button.className = 'tl-segment';
      button.dataset.segment = s.segment_id;
      button.setAttribute('aria-pressed', String(selected === s.segment_id));
      const label = pad(i + 1) + '  ' + (s.description || msg('未填写描述'));
      const title = label + ' · ' + clock(s.start_us) + ' – ' + clock(s.end_us);
      setAttr(button, 'title', title);
      setHtml(
        button,
        `<strong>${pad(i + 1)}<span></span></strong><small>${boundary(s.start_us)} – ${boundary(s.end_us)}</small>` +
          (canEdit
            ? `<span data-handle="start_us" title="${msg('拖动起点')}"></span><span data-handle="end_us" title="${msg('拖动终点')}"></span>`
            : ''),
      );
      setText(button.querySelector('strong span')!, '  ' + (s.description || msg('未填写描述')));
      setAttr(button, 'aria-label', title);
      if (s.review_state === 'needs_review') button.classList.add('tl-review-needed');
      if (s.review_state === 'rejected') button.classList.add('tl-rejected');
      position(button, s.start_us / duration, (s.end_us - s.start_us) / duration);
      lanes.get(s.track)!.append(button);
      nodes.set(s.segment_id, button);
    });
  }
  function highlight(id: string) {
    nodes.get(selected)?.setAttribute('aria-pressed', 'false');
    selected = id;
    nodes.get(id)?.setAttribute('aria-pressed', 'true');
  }
  function move(time: number, follow: boolean) {
    current = time;
    const t = Math.min(1, Math.max(0, time / duration));
    position(head, t);
    const x = t * plot.clientWidth;
    if (
      follow &&
      !drag &&
      !scrub &&
      (x < viewport.scrollLeft || x > viewport.scrollLeft + viewport.clientWidth)
    )
      viewport.scrollLeft = Math.max(0, x - viewport.clientWidth * 0.25);
  }
  function drawRuler() {
    const width = plot.clientWidth;
    if (!width) return;
    const minStep = (duration * 90) / width;
    const unit = 10 ** Math.floor(Math.log10(minStep));
    const step = Math.max(
      1,
      Math.ceil(([1, 2, 5, 10].find((i) => unit * i >= minStep) ?? 10) * unit),
    );
    const precision = step >= 1e6 ? 0 : step >= 1e5 ? 1 : 3;
    ticks.replaceChildren();
    const left = (duration * viewport.scrollLeft) / width;
    const right = left + (duration * viewport.clientWidth) / width;
    for (let t = Math.floor(left / step) * step; t <= Math.min(duration, right + step); t += step) {
      const tick = document.createElement('span');
      tick.textContent = clock(t, precision);
      position(tick, t / duration);
      if (!t) tick.className = 'tl-first';
      if (duration - t < step * 0.55) tick.className = 'tl-last';
      ticks.append(tick);
      const half = document.createElement('i');
      if (t + step / 2 < duration) {
        position(half, (t + step / 2) / duration);
        ticks.append(half);
      }
    }
  }
  async function loadFilm() {
    const width = plot.clientWidth;
    if (!width || signal.aborted) return;
    const span = (duration * viewport.clientWidth) / width;
    const left = (duration * viewport.scrollLeft) / width;
    const start = Math.max(0, Math.floor(left - span * 0.25));
    const end = Math.min(duration, Math.ceil(left + span * 1.25));
    const count = Math.max(1, Math.min(24, Math.round(((end - start) * width) / duration / 115)));
    const query = `?start_us=${start}&end_us=${end}&count=${count}`;
    pending?.abort();
    if (lastFilm === query) return;
    const request = new AbortController();
    pending = request;
    try {
      const data = await requestJson<Thumb[]>(endpoint + query, { signal: request.signal });
      if (request.signal.aborted) return;
      const images = await Promise.all(data.map(thumbnail));
      if (request.signal.aborted) return;
      film.replaceChildren(...images);
      if (!images.length) setText(film, msg('此范围内无可用帧'));
      position(film, start / duration, (end - start) / duration);
      lastFilm = query;
    } catch {
      if (!request.signal.aborted) {
        setText(film, msg('缩略图暂不可用，仍可点击时间轴定位'));
        position(film, start / duration, (end - start) / duration);
        lastFilm = '';
      }
    }
  }
  function changed() {
    drawRuler();
    window.clearTimeout(timer);
    timer = window.setTimeout(() => void loadFilm(), 180);
  }
  const observer = new ResizeObserver(changed);
  observer.observe(viewport);
  viewport.addEventListener('scroll', changed, { signal });
  signal.addEventListener(
    'abort',
    () => {
      observer.disconnect();
      pending?.abort();
      window.clearTimeout(timer);
    },
    { once: true },
  );
  function magnify(value: number) {
    const anchor = current / duration;
    const relative = anchor * plot.clientWidth - viewport.scrollLeft;
    zoom.value = String(value);
    scale = 2 ** Number(zoom.value);
    plot.style.width = percent(scale);
    viewport.scrollLeft =
      anchor * plot.clientWidth -
      (relative >= 0 && relative <= viewport.clientWidth ? relative : viewport.clientWidth / 2);
    changed();
  }
  zoom.oninput = () => magnify(Number(zoom.value));
  find('[data-act=in]').onclick = () => magnify(Number(zoom.value) + 1);
  find('[data-act=out]').onclick = () => magnify(Number(zoom.value) - 1);
  find('[data-act=fit]').onclick = () => magnify(0);
  gapButton.onclick = () => {
    const gaps = draft.gaps;
    const next = gaps.find((g) => g.start_us > current) ?? gaps[0];
    if (next) {
      events.pause();
      events.seek(next.start_us);
    }
  };
  function at(e: PointerEvent) {
    const box = plot.getBoundingClientRect();
    return Math.round(duration * Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)));
  }
  plot.onpointerdown = (e) => {
    if (e.button !== 0) return;
    const el = e.target as HTMLElement;
    const edge = el.closest<HTMLElement>('[data-handle]')?.dataset.handle as Edge | undefined;
    if (el.closest('button') && !edge) return;
    events.pause();
    if (edge && canEdit) {
      const segment = draft.segments.find((x) => x.segment_id === selected);
      if (!segment) return;
      drag = { segment, edge, id: e.pointerId };
    } else {
      scrub = true;
      events.seek(at(e));
    }
    plot.setPointerCapture(e.pointerId);
  };
  plot.onpointermove = (e) => {
    if (drag && drag.id === e.pointerId) events.drag(drag.segment, drag.edge, at(e));
    else if (scrub) events.seek(at(e));
  };
  plot.onlostpointercapture = () => {
    drag = undefined;
    scrub = false;
  };
  plot.onclick = (e) => {
    const button = (e.target as HTMLElement).closest('button');
    if (!button) return;
    if (button.dataset.gap !== undefined) {
      events.pause();
      events.seek(Number(button.dataset.gap));
    }
    const segment = draft.segments.find((s) => s.segment_id === button.dataset.segment);
    if (segment) events.select(segment);
  };
  plot.onkeydown = (e) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      events.pause();
      events.seek(current + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 1000000 : 100000));
    }
  };
  render();
  changed();
  return { render, highlight, move };
}

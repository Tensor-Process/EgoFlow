import { msg, setText } from '../../shared/format.js';
import { requestJson } from '../../shared/api.js';
import type { Sample } from './types.js';

type HandOverlay = {
  source: Sample['hand_source'];
  width: number;
  height: number;
  edges: [number, number][];
  timestamp_us: number[];
  points: number[][];
  next_us: number | null;
};

// Match presentation timestamps instead of assuming a constant frame rate.
export function frameAt(times: number[], us: number): number {
  let lo = 0,
    hi = times.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (times[mid] <= us) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

function draw(ctx: CanvasRenderingContext2D, block: HandOverlay, index: number) {
  const { width, height, edges } = block;
  const canvas = ctx.canvas;
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.clearRect(0, 0, width, height);
  const xy = block.points[index];
  if (!xy) return;

  // Each hand is 25 consecutive (x,y) pairs. Missing joints have negative coordinates.
  const scale = Math.max(1, width / 720);
  ctx.lineWidth = scale;
  ctx.lineCap = 'round';
  ctx.fillStyle = '#fff';
  for (const [side, color] of ['#46e16e', '#5a87ff'].entries()) {
    const offset = side * 50;
    ctx.strokeStyle = color;
    ctx.beginPath();
    for (const [a, b] of edges) {
      const i = offset + 2 * a,
        j = offset + 2 * b;
      if (xy[i] < 0 || xy[j] < 0) continue;
      ctx.moveTo(xy[i], xy[i + 1]);
      ctx.lineTo(xy[j], xy[j + 1]);
    }
    ctx.stroke();
    for (let i = offset; i < offset + 50; i += 2) {
      if (xy[i] < 0) continue;
      ctx.beginPath();
      ctx.arc(xy[i], xy[i + 1], scale * 1.45, 0, 2 * Math.PI);
      ctx.fill();
      ctx.stroke();
    }
  }
}

export function attachHands(
  video: HTMLVideoElement,
  canvas: HTMLCanvasElement,
  panel: HTMLElement,
  url: URL,
  source: Sample['hand_source'],
  signal: AbortSignal,
  offsetUs = 0,
) {
  const toggle = panel.querySelector<HTMLInputElement>('[role="switch"]')!;
  const status =
    panel.querySelector<HTMLElement>('[data-hand-status]') ??
    panel.querySelector<HTMLElement>('[role="status"]')!;
  const ctx = canvas.getContext('2d')!;
  const blocks: HandOverlay[] = [];
  let pending = false;
  let frameId = 0;
  let time = 0;

  async function load(us: number) {
    if (pending || signal.aborted) return;
    pending = true;
    try {
      url.searchParams.set('start_us', String(us));
      const block = await requestJson<HandOverlay>(url.href, { signal });
      if (signal.aborted) return;
      if (block.source !== source) throw new Error(msg('标注来源已变化'));
      if (!block.timestamp_us.length || block.timestamp_us[0] > us)
        throw new Error(msg('标注时间戳与视频不匹配'));
      blocks.push(block);
      if (blocks.length > 2) blocks.shift();
      status.hidden = true;
    } catch {
      if (signal.aborted) return;
      toggle.checked = false;
      setText(status, msg('手部标注加载失败，可重新开启重试。'));
      status.hidden = false;
    } finally {
      pending = false;
    }
    render();
  }

  function render() {
    if (signal.aborted) return;
    if (!toggle.checked || video.error) {
      if (!canvas.hidden) canvas.hidden = true;
      return;
    }
    const us = Math.max(0, Math.round(time * 1e6) - offsetUs);
    const block = blocks.find(
      (b) => b.timestamp_us[0] <= us && (b.next_us === null || us < b.next_us),
    );
    if (!block) {
      canvas.hidden = true;
      setText(status, msg('正在加载手部标注…'));
      status.hidden = false;
      void load(us);
      return;
    }
    if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
      canvas.hidden = true;
      return;
    }
    const index = frameAt(block.timestamp_us, us);
    draw(ctx, block, index);
    if (canvas.hidden) canvas.hidden = false;
    const next = block.next_us;
    if (next !== null && next - us < 2e6 && !blocks.some((b) => b.timestamp_us[0] === next))
      void load(next);
  }

  function update() {
    time = video.currentTime;
    render();
  }
  function onFrame(_: number, frame: VideoFrameCallbackMetadata) {
    time = frame.mediaTime;
    render();
    frameId = video.requestVideoFrameCallback(onFrame);
  }

  toggle.addEventListener(
    'change',
    () => {
      status.hidden = true;
      render();
    },
    { signal },
  );
  video.addEventListener('seeked', update, { signal });
  video.addEventListener('loadeddata', update, { signal });
  if ('requestVideoFrameCallback' in HTMLVideoElement.prototype) {
    frameId = video.requestVideoFrameCallback(onFrame);
    signal.addEventListener('abort', () => video.cancelVideoFrameCallback(frameId), { once: true });
  } else {
    video.addEventListener('timeupdate', update, { signal });
  }
  render();
}

import { msg, setAttr, setText } from '../../shared/format.js';
import type { Sample } from './types.js';
import { icon } from '../../shared/components.js';
export { icon };

// The timeline and the hand task use the same transport, with a non-overlapping
// control bar. Other previews keep their compact, overlaid player.
export function playerView(handLabel?: string) {
  return `<div class="ep-player${handLabel ? ' ep-workbench' : ''}">
  <video playsinline muted preload="auto"></video>
  <canvas aria-hidden="true" hidden></canvas>
  <div class="ep-message" role="status"></div>
  <div class="ep-controls">
    ${handLabel ? `<button data-act="prev" aria-label="${msg('上一条视频')}" title="${msg('上一条视频')}">${icon('skip-start-fill')}</button>` : ''}
    <button class="ep-play" aria-label="${msg('播放')}">${icon('play-fill')}</button>
    ${handLabel ? `<button data-act="next" aria-label="${msg('下一条视频')}" title="${msg('下一条视频')}">${icon('skip-end-fill')}</button>` : ''}
    <span class="ep-time"></span>
    <input type="range" aria-label="${msg('播放进度')}" step="any" min="0" value="0" disabled />
    ${handLabel ? `<label class="ep-hands">${handLabel}<input type="checkbox" role="switch" /></label>` : ''}
    <button class="ep-volume" aria-label="${msg('取消静音')}">${icon('volume-mute')}</button>
    <select aria-label="${msg('播放速度')}">
      ${[0.25, 0.5, 0.75, 1, 1.25, 1.5, 2]
        .map(
          (speed) => `<option value="${speed}" ${speed === 1 ? 'selected' : ''}>${speed}×</option>`,
        )
        .join('')}
    </select>
    <button class="ep-fullscreen" aria-label="${msg('全屏')}">${icon('fullscreen')}</button>
  </div>
</div>`;
}

export const playerMarkup = playerView();

function clock(t: number, tenths: boolean) {
  const pad = (n: number) => String(Math.floor(n)).padStart(2, '0');
  return pad(t / 60) + ':' + pad(t % 60) + (tenths ? '.' + (Math.floor(t * 10) % 10) : '');
}

function setIcon(button: HTMLButtonElement, label: string, name: string) {
  setAttr(button, 'aria-label', label);
  setAttr(button, 'title', label);
  button.innerHTML = icon(name);
}

// Controls and the video element live for the entire preview session. Only the
// source and its annotation listeners change when switching samples.
export function createPlayer(
  container: HTMLElement,
  signal: AbortSignal,
  range?: {
    startUs: number;
    durationUs: number;
    onSeek: (us: number) => void;
    formatTime: (us: number) => string;
  },
) {
  const video = container.querySelector('video')!;
  const canvas = container.querySelector('canvas')!;
  const message = container.querySelector<HTMLElement>('.ep-message')!;
  const time = container.querySelector<HTMLElement>('.ep-time')!;
  const seek = container.querySelector<HTMLInputElement>('input[type="range"]')!;
  const tenths = container.classList.contains('ep-workbench');
  const rate = container.querySelector('select')!;
  const play = container.querySelector<HTMLButtonElement>('.ep-play')!;
  const volume = container.querySelector<HTMLButtonElement>('.ep-volume')!;
  const fullscreen = container.querySelector<HTMLButtonElement>('.ep-fullscreen')!;
  let compatible = false;

  function renderTime() {
    const duration = range
      ? range.durationUs / 1e6
      : Number.isFinite(video.duration)
        ? video.duration
        : 0;
    const current = Math.min(
      duration,
      Math.max(0, video.currentTime - (range?.startUs ?? 0) / 1e6),
    );
    time.textContent = range
      ? range.formatTime(Math.round(current * 1e6)) + ' / ' + range.formatTime(range.durationUs)
      : clock(current, tenths) + ' / ' + clock(duration, tenths);
    seek.disabled = !duration;
    seek.max = String(duration);
    seek.value = String(current);
    setAttr(seek, 'aria-valuetext', time.textContent);
  }
  function start() {
    void video.play().catch((error) => {
      if (error.name === 'NotAllowedError') setText(message, msg('点击播放'));
    });
  }
  function togglePlayback() {
    if (video.paused) start();
    else video.pause();
  }
  function load(
    sample: Pick<Sample, 'sample_name'> & Partial<Pick<Sample, 'original'>>,
    videoUrl: string,
  ) {
    video.pause();
    canvas.hidden = true;
    video.setAttribute('aria-label', sample.sample_name);
    video.poster = sample.original?.url || '';
    setText(message, msg('正在加载视频…'));
    compatible = false;
    video.src = videoUrl;
    renderTime();
    if (!range) start();
  }

  function loadCompatible() {
    compatible = true;
    canvas.hidden = true;
    setText(message, msg('正在生成兼容预览…'));
    video.src += '?compatible=true';
    if (!range) start();
  }

  video.onerror = () => {
    if (!video.error || signal.aborted) return;
    const { code } = video.error;
    if (
      !compatible &&
      (code === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED || code === MediaError.MEDIA_ERR_DECODE)
    ) {
      return loadCompatible();
    }
    canvas.hidden = true;
    setText(message, msg('视频无法播放，请检查源文件和 FFmpeg。'));
  };
  video.onloadeddata = () => {
    message.textContent = '';
  };
  video.onloadedmetadata = () => {
    // A supported audio track can mask an unsupported video codec.
    if (!compatible && !video.videoWidth) return loadCompatible();
    video.playbackRate = Number(rate.value);
    renderTime();
  };
  video.onplay = () => setIcon(play, msg('暂停'), 'pause-fill');
  video.onpause = () => setIcon(play, msg('播放'), 'play-fill');
  video.ontimeupdate = renderTime;
  video.onclick = play.onclick = togglePlayback;
  seek.oninput = () => {
    if (range) range.onSeek(Math.round(Number(seek.value) * 1e6));
    else video.currentTime = Number(seek.value);
  };
  rate.onchange = () => {
    video.playbackRate = Number(rate.value);
  };
  volume.onclick = () => {
    video.muted = !video.muted;
    if (video.muted) setIcon(volume, msg('取消静音'), 'volume-mute');
    else setIcon(volume, msg('静音'), 'volume-up');
  };
  fullscreen.hidden = !document.fullscreenEnabled;
  fullscreen.onclick = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void container.requestFullscreen();
  };
  document.addEventListener(
    'fullscreenchange',
    () => {
      if (document.fullscreenElement === container)
        setIcon(fullscreen, msg('退出全屏'), 'fullscreen-exit');
      else setIcon(fullscreen, msg('全屏'), 'fullscreen');
    },
    { signal },
  );
  signal.addEventListener(
    'abort',
    () => {
      video.pause();
      video.removeAttribute('src');
      video.load();
    },
    { once: true },
  );
  return { video, canvas, load, togglePlayback };
}

import { msg, setAttr } from '../../shared/format.js';
import { createPlayer } from '../datasets/player.js';
import { attachHands } from '../datasets/hand-overlay.js';
import { clock, type Episode, type Interval } from './model.js';

// The video and hand overlay stay on the source clock. Only the controls,
// playhead and draft see episode-relative timestamps.
export function playback(
  root: HTMLElement,
  ep: Episode,
  native: boolean,
  signal: AbortSignal,
  onTime: (time: number, follow: boolean) => void,
  onSeek: (time: number) => void,
  onMode: () => void,
  onContextEnd: () => void,
) {
  const container = root.querySelector<HTMLElement>('.ep-player')!;
  const offset = ep.scope.start_us;
  const end = ep.duration_us;
  const player = createPlayer(container, signal, {
    startUs: offset,
    durationUs: end,
    onSeek,
    formatTime: (us) => clock(us, 1),
  });
  const { video, canvas } = player;
  const toggle = container.querySelector<HTMLInputElement>('[role="switch"]')!;
  toggle.checked = Boolean(ep.hands_url);
  toggle.disabled = !ep.hands_url;
  if (ep.hands_url)
    attachHands(
      video,
      canvas,
      root.querySelector('.tl-stage')!,
      new URL(ep.hands_url, location.origin),
      native ? 'egodex' : 'egohand',
      signal,
    );
  else setAttr(toggle.closest('label')!, 'title', msg('此快照没有手部标注'));
  let cue: { mode: 'loop' | 'context'; range: Interval } | undefined;
  let frame = 0;
  let requested = 0;
  function move(us: number) {
    requested = Math.max(0, Math.min(us, end));
    if (video.readyState >= 1) video.currentTime = (offset + requested) / 1e6;
    onTime(requested, true);
  }
  function reset() {
    cue = undefined;
    onMode();
  }
  function tick() {
    if (signal.aborted || video.readyState < 1 || video.seeking) return;
    let t = Math.round(video.currentTime * 1e6) - offset;
    const stop = cue?.range.end_us ?? end;
    if (t >= stop || video.ended) {
      if (cue?.mode === 'loop') {
        move(cue.range.start_us);
        if (video.paused) void video.play().catch(reset);
        return;
      }
      video.pause();
      if (t > stop && !video.ended) video.currentTime = (offset + stop) / 1e6;
      t = stop;
      if (cue) {
        onContextEnd();
        reset();
      }
    }
    onTime(Math.max(0, t), !video.paused);
  }
  function animate() {
    tick();
    if (!video.paused && !signal.aborted) frame = requestAnimationFrame(animate);
  }
  video.addEventListener('loadedmetadata', () => move(requested), { signal });
  video.addEventListener(
    'play',
    () => {
      if (!video.seeking && video.currentTime * 1e6 - offset >= end) move(0);
      cancelAnimationFrame(frame);
      animate();
    },
    { signal },
  );
  video.addEventListener('pause', () => cancelAnimationFrame(frame), { signal });
  video.addEventListener('seeked', tick, { signal });
  video.addEventListener('ended', tick, { signal });
  signal.addEventListener('abort', () => cancelAnimationFrame(frame), { once: true });
  player.load({ sample_name: ep.sample_name }, ep.video_url);
  return {
    pause: () => video.pause(),
    toggle: player.togglePlayback,
    move,
    reset,
    get mode() {
      return cue?.mode;
    },
    cue(mode: 'loop' | 'context', range: Interval) {
      if (cue?.mode === mode) {
        reset();
        return;
      }
      cue = { mode, range: { ...range } };
      onMode();
      move(range.start_us);
      void video.play().catch(reset);
    },
  };
}

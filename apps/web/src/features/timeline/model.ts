import { msg } from '../../shared/format.js';
// All editable coordinates are integer microseconds on the episode-local clock.
export type Interval = { start_us: number; end_us: number };
export type Edge = keyof Interval;
type Review = 'unreviewed' | 'needs_review' | 'approved' | 'rejected';
export type Segment = Interval & {
  segment_id: string;
  revision_id: string;
  track: string;
  description: string;
  review_state: Review;
  origin: string;
};
export type Episode = {
  snapshot_id: string;
  item_id: string;
  sample_name: string;
  scope: Interval & { reference_stream_id: string; episode_id: string | null };
  duration_us: number;
  video_url: string;
  hands_url: string | null;
  hand_id: string | null;
  calibration_id: string | null;
  description: string | null;
  segment_set_id: string | null;
  segments: Segment[];
};
export type Receipt = {
  snapshot_id: string;
  revision: number;
  changed: boolean;
  created_ids: Record<string, string>;
};
export type Thumb = { time_us: number; jpeg_base64: string };
export const pad = (n: number) => String(n).padStart(2, '0');
export function clock(us: number, precision = 3) {
  const t = Math.max(0, Math.round(us));
  const base = pad(Math.floor(t / 60000000)) + ':' + pad(Math.floor(t / 1e6) % 60);
  return precision
    ? base +
        '.' +
        String(t % 1e6)
          .padStart(6, '0')
          .slice(0, precision)
    : base;
}
export function parseTime(text: string) {
  const match = /^(?:(\d+):([0-5]?\d)|(\d+))(?:\.(\d{1,6}))?$/.exec(text.trim());
  if (!match) throw new Error(msg('请输入分:秒.毫秒，或直接输入秒数'));
  const [, minutes, seconds, total, fraction] = match;
  const us =
    (total ? Number(total) : Number(minutes) * 60 + Number(seconds)) * 1e6 +
    Number((fraction ?? '').padEnd(6, '0'));
  if (!Number.isSafeInteger(us)) throw new Error(msg('时间超出有效范围'));
  return us;
}
export const contains = (s: Interval, time: number) => s.start_us <= time && time < s.end_us;
export function gaps(items: Interval[], duration: number) {
  let cursor = 0;
  const missing: Interval[] = [];
  for (const s of [...items].sort((a, b) => a.start_us - b.start_us)) {
    if (cursor < s.start_us) missing.push({ start_us: cursor, end_us: s.start_us });
    cursor = Math.max(cursor, s.end_us);
  }
  if (cursor < duration) missing.push({ start_us: cursor, end_us: duration });
  return missing;
}
export function contextRange(s: Interval, duration: number) {
  return { start_us: Math.max(0, s.start_us - 1e6), end_us: Math.min(duration, s.end_us + 1e6) };
}
const order = (a: Segment, b: Segment) => a.start_us - b.start_us || a.track.localeCompare(b.track);
export class Draft {
  description: string;
  segments: Segment[];
  private originals: Map<string, Segment>;
  constructor(readonly base: Episode) {
    this.description = base.description ?? '';
    this.segments = base.segments.map((s) => ({ ...s }));
    this.originals = new Map(base.segments.map((s) => [s.segment_id, s]));
  }
  get gaps() {
    return gaps(this.segments, this.base.duration_us);
  }
  at(time: number, preferred?: string) {
    return (
      this.segments.find((s) => s.segment_id === preferred && contains(s, time)) ??
      this.segments.find((s) => contains(s, time))
    );
  }
  add(gap: Interval, description: string) {
    const item: Segment = {
      ...gap,
      description,
      track: 'main',
      segment_id: crypto.randomUUID(),
      revision_id: '',
      review_state: 'unreviewed',
      origin: 'human',
    };
    this.segments.push(item);
    this.segments.sort(order);
    return item;
  }
  adjust(s: Segment, range: Interval) {
    const { start_us: a, end_us: b } = range;
    if (a < 0 || b > this.base.duration_us || a >= b)
      throw new Error(msg('起点必须早于终点，且不能超出长程任务'));
    if (this.segments.some((x) => x !== s && x.track === s.track && x.start_us < b && x.end_us > a))
      throw new Error(msg('与同一轨道的动作重叠，请先调整相邻边界'));
    s.start_us = a;
    s.end_us = b;
    this.segments.sort(order);
  }
  operations() {
    const ops: object[] = [];
    if (this.description.trim() !== (this.base.description ?? '').trim())
      ops.push({ op: 'edit_overview', description: this.description.trim() });
    const ids = new Set(this.segments.map((s) => s.segment_id));
    for (const s of this.base.segments)
      if (!ids.has(s.segment_id))
        ops.push({ op: 'remove', segment_id: s.segment_id, expected_revision_id: s.revision_id });
    for (const s of this.segments) {
      const { segment_id, start_us, end_us, track, review_state } = s;
      const description = s.description.trim();
      const old = this.originals.get(segment_id);
      if (!old) {
        ops.push({ op: 'add', client_id: segment_id, track, start_us, end_us, description });
        continue;
      }
      const change: Record<string, unknown> = {};
      if (start_us !== old.start_us || end_us !== old.end_us)
        Object.assign(change, { start_us, end_us });
      if (description !== old.description.trim()) change.description = description;
      if (review_state !== old.review_state) change.review_state = review_state;
      if (Object.keys(change).length)
        ops.push({ op: 'edit', segment_id, expected_revision_id: old.revision_id, ...change });
    }
    return ops;
  }
  validate() {
    if (this.base.description && !this.description.trim()) throw new Error(msg('任务指令不能为空'));
    const empty = this.segments.findIndex((s) => !s.description.trim());
    if (empty >= 0) throw new Error(`${msg('请填写第')} ${empty + 1} ${msg('个动作的描述')}`);
  }
}

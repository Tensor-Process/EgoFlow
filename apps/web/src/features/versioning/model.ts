import { icon } from '../datasets/player.js';
import type { EpisodeStats } from '../../shared/episode-stats.js';
import type { EgoDexSummary } from '../datasets/types.js';
import {
  systemMessage,
  localDate,
  msg,
  branchLabel,
  escapeHtml,
  snapshotCode,
} from '../../shared/format.js';
import { requestJson } from '../../shared/api.js';
export const esc = escapeHtml;
export type Branch = {
  id: string;
  name: string;
  head_id: string;
  revision: number;
  archived: number;
};
export type Snapshot = {
  episode_stats?: EpisodeStats | null;
  id: string;
  version_id: string;
  version_no: number;
  snapshot_no: number;
  message: string;
  operation: string;
  created_at: string;
  sample_count: number;
  clip_count?: number;
  action_count?: number;
  segment_count?: number;
  hand_count: number;
  semantic_count: number;
  calibration_count: number;
  parents: string[];
  source_id: string | null;
  manifest_sha256: string;
};
export const isDerived = (s: Snapshot) => !!(s.clip_count || s.action_count);
export type EpisodePage = {
  total: number;
  segment_count: number;
  gap_count?: number;
  items: Item[];
};
export const episodeCount = (s: Snapshot) => s.episode_stats?.episode_count ?? s.sample_count;

// Only action snapshots need grouping by source. Native snapshots can page directly.
export async function loadEpisodePage(
  api: string,
  snapshot: Snapshot,
  offset: number,
  limit: number,
  signal: AbortSignal,
): Promise<EpisodePage> {
  const path = api + '/snapshots/' + encodeURIComponent(snapshot.id);
  const query = `?offset=${offset}&limit=${limit}`;
  if (isDerived(snapshot)) return requestJson<EpisodePage>(path + '/episodes' + query, { signal });
  return {
    total: episodeCount(snapshot),
    segment_count: snapshot.episode_stats?.segment_count ?? snapshot.segment_count ?? 0,
    gap_count: snapshot.episode_stats?.gap_count,
    items: await requestJson<Item[]>(path + '/samples' + query, { signal }),
  };
}

export const sampleKey = (item: Item) => item.action_id ?? item.video_stream_id;
export type Item = {
  snapshot_id?: string;
  gap_count?: number;
  projected_segments?: import('../timeline/model.js').Segment[] | null;
  action_id?: string;
  parent_snapshot_id?: string;
  parent_position?: number;
  parent_description?: string | null;
  original_action?: string;
  action_track?: string;
  action_revision_id?: string;
  segment_id?: string;
  first_pts_us?: number;
  first_frame?: number;
  stop_frame?: number;
  egodex: EgoDexSummary | null;
  item_id: string;
  sample_name: string;
  video_stream_id: string;
  position: number;
  segment_count?: number | null;
  hand_id: string | null;
  semantic_id: string | null;
  calibration_id: string | null;
  description: string | null;
  native_semantic_id: string | null;
  native_hand_id: string | null;
  normalization_id?: string | null;
  parent_hand_id: string | null;
  clip_id: string | null;
  start_us: number | null;
  end_us: number | null;
  base_thumbnail_id: string | null;
  hand_thumbnail_id: string | null;
};
// Pinned clip artifacts use the parent normalization when one exists.
// Older sample responses only exposed the native annotation identifier.
export const usesNativeHand = (item: {
  normalization_id?: string | null;
  native_hand_id?: string | null;
}) =>
  item.normalization_id === undefined ? !!item.native_hand_id : item.normalization_id === null;
export type History = {
  id: string;
  name: string;
  format_type: string;
  branches: Branch[];
  snapshots: Snapshot[];
  releases: {
    id: string;
    name: string;
    message: string;
    snapshot_id: string;
    created_at: string;
  }[];
  tasks: {
    task_id: string;
    state: string;
    input_id: string;
    result_id: string | null;
    branch_id: string;
  }[];
  plans: { id: string; created_at: string }[];
};
export type Delta = { name: string; stream: string; changes: string[] };
export type Plan = {
  id: string;
  spec: {
    snapshot_id: string;
    source_id: string;
    branch_id: string;
    scope: string;
    rule: string | null;
    layers: string[];
  };
  base_id: string | null;
  changes: Delta[];
  choices: Record<string, string>;
  conflicts: Record<string, string>;
  revision: number;
  count: number;
  previous_count: number;
  cancelled: number;
  result_id: string | null;
};
export const labels: Record<string, string> = {
  added: msg('新增样本'),
  removed: msg('移除样本'),
  hand: msg('手部标注'),
  semantic: msg('语义标注'),
  segments: msg('动作区间'),
  calibration: msg('标定'),
  camera_pair: msg('骨骼与标定'),
  sample: msg('样本'),
  samples: msg('仅合并样本'),
  annotations: msg('仅合并标注'),
  full: msg('完整合并'),
  union: msg('并集'),
  intersection: msg('交集'),
  target_only: msg('仅目标独有'),
  source_only: msg('仅来源独有'),
};
// Only machine-issued operations have predictable summary text. Free-form
// commit messages on edits, merges, restores and releases stay verbatim.
export function snapshotMessage(s: Snapshot) {
  return ['import', 'cleaning', 'semantic', 'hand', 'inherit'].includes(s.operation)
    ? systemMessage(s.message)
    : s.message;
}
export const code = (s: Snapshot) => snapshotCode(s.snapshot_no);
export const date = (value: string) => localDate(value, true);
export const branchName = (b: Branch) => esc(branchLabel(b.name));
export const target = (b: Branch) => ({
  branch_id: b.id,
  snapshot_id: b.head_id,
  revision: b.revision,
});
export const button = (name: string, action: string, id = '', primary = false, disabled = false) =>
  `<button type="button" class="ef-button ${primary ? 'ef-primary' : ''}" data-vm="${action}" data-id="${esc(id)}" ${disabled ? 'disabled' : ''}>${name}</button>`;
export const tag = (name: string, color = '') => `<span class="pill ${color}">${name}</span>`;
export const link = (url: string, name: string) => `<a href="${esc(url)}">${name}</a>`;
// Keep the full option labels in a native select even when the toolbar is narrow.
function picker(symbol: string, label: string, select: string) {
  return /* HTML */ `<label class="episode-picker" title="${label}">
    ${icon(symbol)}<span aria-hidden="true">${label}</span>${icon('chevron-down')}${select}
  </label>`;
}

export function branchSelect(w: Workspace, compact = false) {
  const select = `<select aria-label="${msg('当前分支')}" data-branch>${w.branchOptions()}</select>`;
  return compact
    ? picker(
        'diagram-2',
        branchName(w.branch) + ` ${msg('· 最新')} ` + w.label(w.branch.head_id),
        select,
      )
    : select;
}

export function snapshotSelect(w: Workspace, compact = false) {
  const s = w.selected;
  const select = `<select aria-label="${msg('浏览快照')}" data-snapshot>${w.snapshots(s.id)}</select>`;
  return compact ? picker('layers', code(s) + ' · ' + esc(snapshotMessage(s)), select) : select;
}

const options = (list: { id: string; label: string }[], selected: string) =>
  list
    .map(
      (x) =>
        `<option value="${esc(x.id)}" ${selected === x.id ? 'selected' : ''}>${x.label}</option>`,
    )
    .join('');
export class Workspace {
  constructor(
    readonly data: History,
    readonly signal: AbortSignal,
    readonly query: URLSearchParams,
  ) {}
  get api() {
    return '/api/datasets/' + this.data.id;
  }
  get branches() {
    return this.data.branches.filter((b) => !b.archived);
  }
  get branch() {
    return this.branches.find((b) => b.id === this.query.get('branch')) || this.branches[0];
  }
  get selected() {
    return this.get(this.query.get('snapshot') || this.branch.head_id);
  }
  get(id: string) {
    const s = this.data.snapshots.find((s) => s.id === id);
    if (!s) throw new Error(msg('找不到快照'));
    return s;
  }
  label(id: string) {
    return code(this.get(id));
  }
  url(view: string, params: Record<string, string> = {}) {
    return (
      `#/datasets/${this.data.id}/${view}?` +
      new URLSearchParams({ branch: this.branch.id, ...params })
    );
  }
  snapshots(selected: string) {
    return options(
      this.data.snapshots.map((s) => ({
        id: s.id,
        label:
          code(s) +
          ' · ' +
          esc(snapshotMessage(s)) +
          this.branches
            .filter((b) => b.head_id === s.id)
            .map((b) => ' · ' + branchName(b))
            .join(''),
      })),
      selected,
    );
  }
  branchOptions() {
    return options(
      this.branches.map((b) => ({
        id: b.id,
        label: branchName(b) + ` ${msg('· 最新')} ` + this.label(b.head_id),
      })),
      this.branch.id,
    );
  }
  request<T = { id: string }>(path: string, body?: object) {
    return requestJson<T>(this.api + path, { body, signal: this.signal });
  }
  async byStream(id: string, stream: string) {
    return (
      await this.request<Item[]>(
        '/snapshots/' + encodeURIComponent(id) + '/samples?stream=' + encodeURIComponent(stream),
      )
    )[0];
  }
}

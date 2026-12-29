import { msg, branchLabel, snapshotCode } from './format.js';

export type TaskSnapshot = {
  snapshot_id: string;
  snapshot_no: number;
  branch_name: string;
  state: 'pending' | 'committed' | 'unchanged' | 'detached';
};

export function sampleVersion(page: { task_snapshot?: TaskSnapshot | null }, version: number) {
  const task = page.task_snapshot;
  if (!task) return msg('样本集 V') + version;
  const branch = branchLabel(task.branch_name);
  const code = snapshotCode(task.snapshot_no);
  switch (task.state) {
    case 'pending':
      return `${msg('目标')} ${branch} ${msg('/ 输入')} ${code}`;
    case 'detached':
      return `${msg('独立快照')} ${code}${msg('（未合入')}${branch}${msg('）')}`;
    case 'unchanged':
      return `${branch} / ${code}${msg('（无变更）')}`;
    case 'committed':
      return `${branch} / ${code}`;
  }
}

export type TaskStatus = 'running' | 'paused' | 'completed' | 'terminated';
export type TaskHistory = {
  dataset_name: string;
  branch_id: string;
  branch_name: string;
  input_id: string;
  input_no: number;
  result_id: string | null;
  result_no: number | null;
  state: TaskSnapshot['state'];
};

export function taskSnapshotLabel(h: TaskHistory, side: 'input' | 'result') {
  const branch = branchLabel(h.branch_name);
  if (side === 'input') return `${h.dataset_name} / ${snapshotCode(h.input_no)}`;
  if (h.result_no == null) return `${msg('目标分支 ·')} ${branch}`;
  const code = snapshotCode(h.result_no);
  if (h.state === 'detached')
    return `${msg('独立快照')} ${code}${msg('（未合入')}${branch}${msg('）')}`;
  if (h.state === 'unchanged') return `${branch} ${msg('· 沿用')} ${code}${msg('（内容无变化）')}`;
  return `${branch} / ${code}`;
}
export type TaskAction = 'details' | 'pause' | 'terminate' | 'resume';
export type TaskControl = Exclude<TaskAction, 'details' | 'resume'>;
export type TaskCapacity = {
  available: boolean;
  reason: string | null;
  active_task_id?: string | null;
};
export type TaskTarget = {
  snapshot_id: string;
  snapshot_no: number;
  branch_id: string | null;
  name: string | null;
  revision: number | null;
};
export type VersionOption = {
  targets?: TaskTarget[];
  id: string;
  dataset_id: string;
  name: string;
  version_no: number;
  sample_count: number;
  selectable: boolean;
  disabled_reason: string | null;
};

// A sample set can back several snapshots. Only the selected snapshot determines
// the branch target. Its original sample-set ID is still needed by task execution.
export function snapshotInputs<T extends VersionOption>(versions: T[]): T[] {
  const inputs: T[] = [];
  for (const v of versions) {
    if (!v.targets) {
      inputs.push(v);
      continue;
    }
    const snapshots = new Map<string, TaskTarget[]>();
    for (const t of v.targets) {
      const group = snapshots.get(t.snapshot_id) ?? [];
      group.push(t);
      snapshots.set(t.snapshot_id, group);
    }
    for (const targets of snapshots.values()) inputs.push({ ...v, targets });
  }
  const order = new Map(versions.map((v, index) => [v.dataset_id, index]));
  const rank = (v: T) =>
    v.targets?.some((t) => t.name === 'main') ? 0 : v.targets?.[0]?.branch_id ? 1 : 2;
  return inputs.sort(
    (a, b) =>
      order.get(a.dataset_id)! - order.get(b.dataset_id)! ||
      rank(a) - rank(b) ||
      (b.targets?.[0]?.snapshot_no ?? 0) - (a.targets?.[0]?.snapshot_no ?? 0),
  );
}

export const inputKey = (v: VersionOption) => v.targets?.[0]?.snapshot_id ?? v.id;

export function inputLabel(v: VersionOption) {
  const first = v.targets?.[0];
  if (!first) return msg('原始样本集');
  const branches = v.targets!.flatMap((t) => (t.name ? [branchLabel(t.name)] : []));
  return `${branches.join(msg('、')) || msg('历史快照')} · ${snapshotCode(first.snapshot_no)}`;
}
export const taskLabels: Record<TaskAction, string> = {
  details: msg('查看详情'),
  pause: msg('暂停任务'),
  terminate: msg('终止任务'),
  resume: msg('重启'),
};

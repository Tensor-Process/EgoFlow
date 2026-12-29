import { msg } from '../../shared/format.js';
import type { Capacity, CaptionMode, Options, Task, Version } from './types.js';

export const captionModes = {
  full: {
    name: msg('生成任务指令并分段标注动作'),
    note: msg(
      '为整段视频生成一句任务指令，再标注每个动作的起止时间和内容。\n例如，「给遥控器装上电池」可分为打开电池盖、装入电池、合上电池盖。',
    ),
    layers: ['segments', 'semantic'],
  },
  overview: {
    name: msg('仅生成任务指令'),
    note: msg(
      '用一句指令说明整段视频要完成的任务。保留已有的动作分段和描述。\n例如，「给遥控器装上电池」。',
    ),
    layers: ['semantic'],
  },
  segments: {
    name: msg('仅分段标注动作'),
    note: msg(
      '按动作划分片段，标注每段的起止时间和动作内容。保留已有的任务指令。\n例如，0–2 秒打开电池盖，2–5 秒装入电池，5–6 秒合上电池盖。',
    ),
    layers: ['segments'],
  },
} as const;
export const defaultMode: CaptionMode = 'segments';

export function previewTarget(task: Task) {
  const { dataset_id: dataset, history } = task;
  if (!dataset || !history) return null;
  if (history.result_id) {
    const params = new URLSearchParams({ branch: history.branch_id, snapshot: history.result_id });
    return {
      kind: 'result',
      dataset,
      url: `#/datasets/${encodeURIComponent(dataset)}/samples?${params}`,
    } as const;
  }
  const partial = task.status === 'paused' || task.status === 'terminated' ? task.status : '';
  const hasResults =
    task.result_mode === 'annotations' ||
    (!!partial && task.result_mode === 'legacy_clips' && task.clip_count > 0);
  if (hasResults && task.progress_completed_count > 0)
    return {
      kind: 'candidates',
      partial,
      dataset,
      history,
      url: `#/annotation/semantic/tasks/${encodeURIComponent(task.id)}`,
    } as const;
  return null;
}

export type State = {
  epoch: number;
  requestNo: number;
  page: number;
  pageSize: number;
  capacity: Capacity;
  versions: Version[];
  options: Options | null;
  sourceId: string;
  mode: CaptionMode;
  language: string;
  requestKey: string;
  submitting: boolean;
  lastList: string;
};
export function createState(): State {
  return {
    epoch: 0,
    requestNo: 0,
    page: 1,
    pageSize: 10,
    capacity: {
      available: false,
      reason: msg('正在检查模型'),
      model_revision: null,
      active_task_id: null,
    },
    versions: [],
    options: null,
    sourceId: '',
    language: 'zh-CN',
    mode: defaultMode,
    requestKey: '',
    submitting: false,
    lastList: '',
  };
}

import type { TaskCapacity, TaskHistory, VersionOption } from '../../shared/tasks.js';
import type { TaskAction, TaskControl, TaskStatus } from '../../shared/tasks.js';
export type Capacity = TaskCapacity & {
  active_task_id: string | null;
  model_revision: string | null;
};
export type Version = VersionOption & { next_version_no: number };
export type CaptionMode = 'full' | 'overview' | 'segments';
export type Task = {
  history?: TaskHistory | null;
  result_mode?: 'annotations' | 'legacy_clips';
  definition?: {
    task?: CaptionMode | 'event_steps';
    layers?: string[];
    event?: string | null;
    planner_version?: string;
  };
  candidate_segment_count?: number;
  gap_count?: number;
  needs_review_count?: number;
  skipped_layer_sample_count?: number;
  id: string;
  task_no: number;
  status: TaskStatus;
  phase?: string;
  input_label: string;
  output_label: string;
  dataset_id?: string;
  input_version_id?: string;
  output_version_id?: string;
  language: string;
  started_at: string;
  finished_at: string | null;
  submitted_count: number;
  progress_completed_count: number;
  clip_count: number;
  requested_action: TaskControl | null;
  error_code: string | null;
  available_actions: TaskAction[];
};
export type TaskPage = {
  items: Task[];
  total: number;
  page: number;
  page_size: number;
  capacity: Capacity;
};
export type Options = {
  versions: Version[];
  languages: { value: string; label: string }[];
  model_id: string;
} & Capacity;

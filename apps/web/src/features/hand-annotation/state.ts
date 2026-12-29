import { msg } from '../../shared/format.js';
import type { Capacity, Preview, VersionOption } from './types.js';
export type State = {
  epoch: number;
  listRequest: number;
  previewRequest: number;
  page: number;
  pageSize: number;
  creating: boolean;
  submitting: boolean;
  capacity: Capacity;
  versions: VersionOption[];
  sourceId: string;
  selectedDataset: string;
  query: string;
  revision: string;
  requestKey: string;
  lastList: string;
  preview: Preview | null;
};
export function createState(): State {
  return {
    epoch: 0,
    listRequest: 0,
    previewRequest: 0,
    page: 1,
    pageSize: 10,
    creating: false,
    submitting: false,
    capacity: { available: false, active_task_id: null, reason: msg('正在检查执行器') },
    versions: [],
    sourceId: '',
    selectedDataset: '',
    query: '',
    revision: '',
    requestKey: '',
    lastList: '',
    preview: null,
  };
}

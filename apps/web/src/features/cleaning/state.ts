import { msg } from '../../shared/format.js';
import type { Capacity, VersionOption } from './types.js';
export type State = {
  epoch: number;
  page: number;
  pageSize: number;
  creating: boolean;
  submitting: boolean;
  capacity: Capacity;
  versions: VersionOption[];
  sourceId: string;
  selectedDataset: string;
  query: string;
  requestKey: string;
  detailId: string;
  lastList: string;
};
export function createState(): State {
  return {
    epoch: 0,
    page: 1,
    pageSize: 10,
    creating: false,
    submitting: false,
    capacity: { available: false, reason: msg('正在检查执行器') },
    versions: [],
    sourceId: '',
    selectedDataset: '',
    query: '',
    requestKey: '',
    detailId: '',
    lastList: '',
  };
}

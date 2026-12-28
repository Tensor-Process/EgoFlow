import type { SampleFilter } from './types.js';
import type { GalleryRoute } from '../../router.js';
export type State = {
  generation: number;
  draftFormat: 'egodex' | 'raw_video';
  draftName: string;
  currentDataset: string;
  currentVersion: number;
  currentFilter: SampleFilter;
  cursor: string | null;
  pageHistory: (string | null)[];
  handTaskId: string;
  busy: boolean;
  currentRoute: GalleryRoute;
  active: boolean;
  renameBusy: boolean;
};
export function createState(): State {
  return {
    generation: 0,
    draftFormat: 'egodex',
    draftName: '',
    currentDataset: '',
    currentVersion: 1,
    currentFilter: 'all',
    cursor: null,
    pageHistory: [null],
    handTaskId: '',
    busy: false,
    currentRoute: {
      page: 'datasets',
      view: 'list',
      datasetId: '',
      version: 1,
      handTaskId: '',
    },
    active: false,
    renameBusy: false,
  };
}

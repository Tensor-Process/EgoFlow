import { msg, formatNumber } from './format.js';

type EpisodeCounts = {
  episode_count: number;
  segment_count: number;
  gap_count: number;
};
export type EpisodeStats = EpisodeCounts & {
  hand_count: number;
  semantic_count: number;
  calibration_count: number;
};

// The snapshot totals are independent of the exported unit and record filters.
export function episodeStats(stats: EpisodeCounts | null | undefined, compact = false) {
  if (!stats) return `<small class="episode-unavailable">${msg('Episode 统计暂不可用')}</small>`;
  return `<span class="episode-stats${compact ? ' compact' : ''}" aria-label="${msg('快照统计')}">
    <span><small>${msg('Episode 样本')}</small> <b>${formatNumber(stats.episode_count)}</b></span>
    <span><small>Segment</small> <b>${formatNumber(stats.segment_count)}</b></span>
    <span class="${stats.gap_count ? 'has-gaps' : ''}"><small>${msg('待补标区间')}</small> <b>${formatNumber(stats.gap_count)}</b></span>
  </span>`;
}

export function coverage(stats: EpisodeStats | null | undefined, calibration = false) {
  if (!stats) return '';
  const ratio = (count: number) => formatNumber(count) + ' / ' + formatNumber(stats.episode_count);
  return `<span class="episode-coverage">
    <span title="${msg('已采用手部标注的 Episode')}"><small>${msg('手部标注')}</small> ${ratio(stats.hand_count)}</span>
    <span title="${msg('有长程描述或动作标注的 Episode')}"><small>${msg('语义标注')}</small> ${ratio(stats.semantic_count)}</span>
    ${calibration ? `<span><small>${msg('相机标定')}</small> ${ratio(stats.calibration_count)}</span>` : ''}
  </span>`;
}

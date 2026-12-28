import { icon, playerView } from '../datasets/player.js';
import { escapeHtml as esc } from '../../shared/format.js';
import { clock, pad, type Segment, type Interval } from './model.js';

export const control = (action: string, name: string, label: string, text = '') =>
  `<button type="button" data-act="${action}" aria-label="${label}" title="${label}">${icon(name)}${text}</button>`;

export function shell(fromTask: boolean) {
  return `<header class="tl-header">
    <div>${control('back', 'arrow-left', fromTask ? '返回任务列表' : '返回样本浏览', fromTask ? '返回任务列表' : '返回样本浏览')}
      <span class="tl-location"></span></div>
    <div class="tl-name">${control('prev', 'chevron-left', '上一个 Episode')}<strong></strong><span></span>${control('next', 'chevron-right', '下一个 Episode')}</div>
    <div class="tl-tools"><span class="tl-version"></span>${control('split', 'scissors', '拆分预览', '拆分预览')}</div>
    </header><section class="tl-body"></section>
    <dialog class="tl-pop" aria-label="时间轴操作"></dialog>`;
}
export function workspace(canEdit: boolean, candidateNotice?: string) {
  return `<section class="tl-stage">${playerView('手部标注')}<div class="tl-hand-note" data-hand-status role="status" hidden></div></section>
   <aside class="tl-panel">
    <section class="tl-overview">
      <div class="tl-line"><h2>${icon('layers')}任务指令</h2><span>Episode</span>${canEdit ? control('overview', 'pencil', '编辑任务指令') : ''}</div>
      <p tabindex="0"></p><textarea rows="2" maxlength="8192" aria-label="Episode 任务指令" placeholder="用一句话写出要执行的任务" hidden></textarea>
    </section>
    <section class="tl-current"></section>
    <footer><span class="tl-result" role="status"></span>
      ${canEdit ? control('undo', 'arrow-counterclockwise', '放弃所有修改') + '<button class="tl-primary" data-act="save" disabled>保存修订</button>' : candidateNotice ? `<span class="tl-readonly">${esc(candidateNotice)}</span>` : '<span class="tl-readonly">历史快照 · 只读</span><button data-act="fork">从此新建分支</button>'}
    </footer>
   </aside>
   <section class="tl-axis" aria-label="双层时间轴">
    <div class="tl-axis-top"><h2>${icon('film')}时间轴</h2><button data-act="gap"></button>
        <div>${control('out', 'dash', '缩小时间轴')}<input type="range" min="0" max="7" value="0" step="0.1" aria-label="时间轴缩放">${control('in', 'plus', '放大时间轴')}${control('fit', 'arrows-angle-expand', '适配完整时间轴')}</div>
      </div>
      <div class="tl-grid"><div class="tl-labels"></div>
      <div class="tl-scroll"><div class="tl-plot" tabindex="0" aria-label="点击时间轴跳转，方向键前后移动">
        <div class="tl-ticks"></div><div class="tl-film">正在读取缩略图…</div>
        <div class="tl-whole"></div><div class="tl-rows"></div><div class="tl-head">${icon('caret-down-fill')}</div>
      </div></div></div>
   </section>`;
}
export function editorView(
  s: Segment | undefined,
  index: number,
  count: number,
  gap: Interval | undefined,
  canEdit: boolean,
) {
  const title = `<div class="tl-line"><h2>${icon('list-ul')}当前动作</h2><span>Segment ${index < 0 ? '—' : pad(index + 1)} / ${pad(count)}</span>
    <div class="tl-arrows">${control('before', 'chevron-left', '上一个动作')}${control('after', 'chevron-right', '下一个动作')}</div></div>`;
  if (!s)
    return (
      title +
      `<div class="tl-blank">${gap ? `<b>待补标</b>　${clock(gap.start_us)} – ${clock(gap.end_us)}` : '已到任务末尾'}
    ${gap && canEdit ? '<div><button data-act="add">添加动作</button><button data-act="wait">标为等待</button></div>' : ''}</div>`
    );
  const read = canEdit ? '' : 'readonly';
  return (
    title +
    `<textarea aria-label="动作描述" maxlength="8192" rows="3" placeholder="填写当前动作" ${read}>${esc(s.description)}</textarea>
   <div class="tl-times">${(['start_us', 'end_us'] as const).map((key, i) => `<label>${i ? '终点' : '起点'}<input type="text" inputmode="decimal" data-edge="${key}" value="${clock(s[key])}" ${read} spellcheck="false" /></label>`).join('')}</div>
   <div class="tl-actions">
     ${control('rewind', 'skip-start-fill', '后退 1 秒')}${control('forward', 'skip-end-fill', '前进 1 秒')}
     ${control('context', 'arrow-repeat', '前后各 1 秒', '前后各 1 秒')}
     ${control('loop', 'repeat', '循环当前段', '循环当前段')}
   </div>
   <div class="tl-review">${s.track === 'main' ? '' : `<span>${esc(s.track)}</span>`}
     <select aria-label="动作复核状态" ${canEdit && s.revision_id ? '' : 'disabled'}>
     ${Object.entries({
       unreviewed: '未复核',
       needs_review: '待复核',
       approved: '已通过',
       rejected: '已拒绝',
     })
       .map(
         ([key, label]) =>
           `<option value="${key}" ${s.review_state === key ? 'selected' : ''}>${label}</option>`,
       )
       .join('')}</select>
     <span class="tl-lock" hidden>已锁定编辑</span>
     ${canEdit ? control('delete', 'trash3', '删除当前动作') : ''}</div>`
  );
}

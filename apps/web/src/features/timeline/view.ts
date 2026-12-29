import { icon, playerView } from '../datasets/player.js';
import { msg, escapeHtml as esc } from '../../shared/format.js';
import { clock, pad, type Segment, type Interval } from './model.js';

export const control = (action: string, name: string, label: string, text = '') =>
  `<button type="button" data-act="${action}" aria-label="${label}" title="${label}">${icon(name)}${text}</button>`;

export function shell(fromTask: boolean) {
  return `<header class="tl-header">
    <div>${control('back', 'arrow-left', fromTask ? msg('返回任务列表') : msg('返回样本浏览'), fromTask ? msg('返回任务列表') : msg('返回样本浏览'))}
      <span class="tl-location"></span></div>
    <div class="tl-name">${control('prev', 'chevron-left', msg('上一个 Episode'))}<strong></strong><span></span>${control('next', 'chevron-right', msg('下一个 Episode'))}</div>
    <div class="tl-tools"><span class="tl-version"></span>${control('split', 'scissors', msg('拆分预览'), msg('拆分预览'))}</div>
    </header><section class="tl-body"></section>
    <dialog class="tl-pop" aria-label="${msg('时间轴操作')}"></dialog>`;
}
export function workspace(canEdit: boolean, candidateNotice?: string) {
  return `<section class="tl-stage">${playerView(msg('手部标注'))}<div class="tl-hand-note" data-hand-status role="status" hidden></div></section>
   <aside class="tl-panel">
    <section class="tl-overview">
      <div class="tl-line"><h2>${icon('layers')}${msg('任务指令')}</h2><span>Episode</span>${canEdit ? control('overview', 'pencil', msg('编辑任务指令')) : ''}</div>
      <p tabindex="0"></p><textarea rows="2" maxlength="8192" aria-label="${msg('Episode 任务指令')}" placeholder="${msg('用一句话写出要执行的任务')}" hidden></textarea>
    </section>
    <section class="tl-current"></section>
    <footer><span class="tl-result" role="status"></span>
      ${canEdit ? control('undo', 'arrow-counterclockwise', msg('放弃所有修改')) + `<button class="tl-primary" data-act="save" disabled>${msg('保存修订')}</button>` : candidateNotice ? `<span class="tl-readonly">${esc(candidateNotice)}</span>` : `<span class="tl-readonly">${msg('历史快照 · 只读')}</span><button data-act="fork">${msg('从此新建分支')}</button>`}
    </footer>
   </aside>
   <section class="tl-axis" aria-label="${msg('双层时间轴')}">
    <div class="tl-axis-top"><h2>${icon('film')}${msg('时间轴')}</h2><button data-act="gap"></button>
        <div>${control('out', 'dash', msg('缩小时间轴'))}<input type="range" min="0" max="7" value="0" step="0.1" aria-label="${msg('时间轴缩放')}">${control('in', 'plus', msg('放大时间轴'))}${control('fit', 'arrows-angle-expand', msg('适配完整时间轴'))}</div>
      </div>
      <div class="tl-grid"><div class="tl-labels"></div>
      <div class="tl-scroll"><div class="tl-plot" tabindex="0" aria-label="${msg('点击时间轴跳转，方向键前后移动')}">
        <div class="tl-ticks"></div><div class="tl-film">${msg('正在读取缩略图…')}</div>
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
  const title = `<div class="tl-line"><h2>${icon('list-ul')}${msg('当前动作')}</h2><span>Segment ${index < 0 ? '—' : pad(index + 1)} / ${pad(count)}</span>
    <div class="tl-arrows">${control('before', 'chevron-left', msg('上一个动作'))}${control('after', 'chevron-right', msg('下一个动作'))}</div></div>`;
  if (!s)
    return (
      title +
      `<div class="tl-blank">${gap ? `<b>${msg('待补标')}</b>　${clock(gap.start_us)} – ${clock(gap.end_us)}` : msg('已到任务末尾')}
    ${gap && canEdit ? `<div><button data-act="add">${msg('添加动作')}</button><button data-act="wait">${msg('标为等待')}</button></div>` : ''}</div>`
    );
  const read = canEdit ? '' : 'readonly';
  return (
    title +
    `<textarea aria-label="${msg('动作描述')}" maxlength="8192" rows="3" placeholder="${msg('填写当前动作')}" ${read}>${esc(s.description)}</textarea>
   <div class="tl-times">${(['start_us', 'end_us'] as const).map((key, i) => `<label>${i ? msg('终点') : msg('起点')}<input type="text" inputmode="decimal" data-edge="${key}" value="${clock(s[key])}" ${read} spellcheck="false" /></label>`).join('')}</div>
   <div class="tl-actions">
     ${control('rewind', 'skip-start-fill', msg('后退 1 秒'))}${control('forward', 'skip-end-fill', msg('前进 1 秒'))}
     ${control('context', 'arrow-repeat', msg('前后各 1 秒'), msg('前后各 1 秒'))}
     ${control('loop', 'repeat', msg('循环当前段'), msg('循环当前段'))}
   </div>
   <div class="tl-review">${s.track === 'main' ? '' : `<span>${esc(s.track)}</span>`}
     <select aria-label="${msg('动作复核状态')}" ${canEdit && s.revision_id ? '' : 'disabled'}>
     ${Object.entries({
       unreviewed: msg('未复核'),
       needs_review: msg('待复核'),
       approved: msg('已通过'),
       rejected: msg('已拒绝'),
     })
       .map(
         ([key, label]) =>
           `<option value="${key}" ${s.review_state === key ? 'selected' : ''}>${label}</option>`,
       )
       .join('')}</select>
     <span class="tl-lock" hidden>${msg('已锁定编辑')}</span>
     ${canEdit ? control('delete', 'trash3', msg('删除当前动作')) : ''}</div>`
  );
}

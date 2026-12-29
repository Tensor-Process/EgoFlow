import { msg, t, setText, setHtml, setAttr } from '../../shared/format.js';
import { icon } from '../datasets/player.js';
import { createAxis } from './axis.js';
import {
  clock,
  contains,
  contextRange,
  Draft,
  parseTime,
  type Edge,
  type Episode,
  type Interval,
  type Segment,
} from './model.js';
import { playback } from './playback.js';
import { editorView } from './view.js';

export function createEditor(
  root: HTMLElement,
  base: Episode,
  native: boolean,
  canEdit: boolean,
  filmUrl: string,
  signal: AbortSignal,
  initialTime = 0,
) {
  const draft = new Draft(base);
  const find = <T extends HTMLElement = HTMLElement>(sel: string) => root.querySelector<T>(sel)!;
  const panel = find('.tl-current'),
    overview = find('.tl-overview p');
  const overviewField = find<HTMLTextAreaElement>('.tl-overview textarea');
  const status = find('.tl-result');
  const save = find<HTMLButtonElement>('[data-act=save]');
  let selected: Segment | undefined, gap: Interval | undefined;
  let time = initialTime,
    locked = false,
    contextEnded = false;
  function report(message: string, error = false) {
    setText(status, message);
    status.classList.toggle('tl-error', error);
  }
  function refresh() {
    if (!canEdit) return;
    const dirty = !!draft.operations().length;
    save.disabled = !dirty;
    find('[data-act=undo]').hidden = !dirty;
    report(dirty ? msg('有未保存的修改') : '');
    setText(overview, draft.description || msg('任务指令待补标'));
  }
  function mode() {
    for (const name of ['loop', 'context']) {
      panel
        .querySelector(`[data-act=${name}]`)
        ?.setAttribute('aria-pressed', String(player.mode === name));
    }
    const lock = panel.querySelector<HTMLElement>('.tl-lock');
    if (lock) lock.hidden = !locked;
  }
  function draw() {
    const index = selected ? draft.segments.indexOf(selected) : -1;
    setHtml(panel, editorView(selected, index, draft.segments.length, gap, canEdit));
    find<HTMLButtonElement>('[data-act=before]').disabled = selected
      ? index === 0
      : !draft.segments.some((s) => s.end_us <= time);
    find<HTMLButtonElement>('[data-act=after]').disabled = selected
      ? index === draft.segments.length - 1
      : !draft.segments.some((s) => s.start_us > time);
    axis.highlight(selected?.segment_id ?? '');
    mode();
  }
  function follow(force = false) {
    const next = draft.at(time, selected?.segment_id);
    if (!force && (next ? next === selected : !selected && gap && contains(gap, time))) return;
    selected = next;
    gap = next ? undefined : draft.gaps.find((g) => contains(g, time));
    draw();
  }
  function update(us: number, followHead: boolean) {
    time = us;
    axis.move(us, followHead);
    if (contextEnded && !followHead) return;
    contextEnded = false;
    if (!locked && !player.mode) follow();
  }
  function unlock() {
    contextEnded = false;
    locked = false;
    player.reset();
  }
  function seek(us: number) {
    unlock();
    player.move(us);
  }
  function select(s: Segment) {
    unlock();
    selected = s;
    gap = undefined;
    player.move(s.start_us);
    draw();
  }
  function edit() {
    player.pause();
    locked = true;
    player.reset();
  }
  function changeTime(s: Segment, edge: Edge, value: number) {
    if (s[edge] === value) return;
    edit();
    try {
      draft.adjust(s, { start_us: s.start_us, end_us: s.end_us, [edge]: value });
      axis.render();
      refresh();
      player.move(value);
      const field = find<HTMLInputElement>(`[data-edge=${edge}]`);
      field.value = clock(value);
    } catch (error) {
      report((error as Error).message, true);
    }
  }
  const player = playback(root, base, native, signal, update, seek, mode, () => {
    contextEnded = true;
  });
  const axis = createAxis(
    root,
    draft,
    canEdit,
    filmUrl,
    { seek, select, drag: changeTime, pause: player.pause },
    signal,
  );
  setText(overview, draft.description || msg('任务指令待补标'));
  overviewField.value = draft.description;
  time = Math.min(time, base.duration_us);
  follow(true);
  axis.move(time, true);
  refresh();
  if (time) player.move(time);
  overviewField.oninput = () => {
    draft.description = overviewField.value;
    refresh();
    setText(find('.tl-whole'), draft.description || msg('任务指令待补标'));
  };

  panel.addEventListener(
    'focusin',
    (e) => {
      if (
        canEdit &&
        (e.target instanceof HTMLTextAreaElement ||
          e.target instanceof HTMLInputElement ||
          e.target instanceof HTMLSelectElement)
      )
        player.pause();
    },
    { signal },
  );
  panel.addEventListener(
    'input',
    (event) => {
      const field = event.target;
      if (!selected || !canEdit) return;
      if (field instanceof HTMLTextAreaElement) {
        edit();
        selected.description = field.value;
        axis.render();
        refresh();
      } else if (field instanceof HTMLInputElement) edit();
    },
    { signal },
  );
  panel.addEventListener(
    'change',
    (e) => {
      if (!selected || !canEdit) return;
      const field = e.target;
      if (field instanceof HTMLSelectElement) {
        edit();
        selected.review_state = field.value as Segment['review_state'];
        axis.render();
        refresh();
      } else if (field instanceof HTMLInputElement) {
        const key = field.dataset.edge as Edge;
        try {
          if (field.value !== clock(selected[key]))
            changeTime(selected, key, parseTime(field.value));
        } catch (error) {
          report((error as Error).message, true);
        }
        field.value = clock(selected[key]);
      }
    },
    { signal },
  );
  panel.addEventListener(
    'keydown',
    (e) => {
      if (!(e.target instanceof HTMLInputElement) || !selected || !canEdit) return;
      if (e.key === 'Enter') e.target.blur();
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        e.preventDefault();
        const edge = e.target.dataset.edge as Edge;
        changeTime(
          selected,
          edge,
          selected[edge] + (e.key === 'ArrowUp' ? 1 : -1) * (e.shiftKey ? 100000 : 1000),
        );
      }
    },
    { signal },
  );
  function action(name: string) {
    if (name === 'overview' && canEdit) {
      player.pause();
      const editing = overviewField.hidden;
      overview.hidden = editing;
      overviewField.hidden = !editing;
      const button = find('[data-act=overview]');
      const label = editing ? msg('收起任务指令编辑') : msg('编辑任务指令');
      setAttr(button, 'title', label);
      setAttr(button, 'aria-label', label);
      button.innerHTML = icon(editing ? 'check2' : 'pencil');
      if (editing) overviewField.focus();
    }
    if (name === 'before' || name === 'after') {
      const index = selected ? draft.segments.indexOf(selected) : -1;
      const s = selected
        ? draft.segments[index + (name === 'before' ? -1 : 1)]
        : name === 'before'
          ? [...draft.segments].reverse().find((s) => s.end_us <= time)
          : draft.segments.find((s) => s.start_us > time);
      if (s) select(s);
    }
    if ((name === 'add' || name === 'wait') && gap && canEdit) {
      const s = draft.add(gap, name === 'wait' ? '等待' : '');
      axis.render();
      select(s);
      edit();
      refresh();
      if (name === 'add') panel.querySelector('textarea')!.focus();
    }
    if (!selected) return;
    if (name === 'loop' || name === 'context') {
      contextEnded = false;
      locked = false;
      player.cue(name, name === 'loop' ? selected : contextRange(selected, base.duration_us));
    }
    if (name === 'rewind' || name === 'forward') {
      player.pause();
      seek(time + (name === 'rewind' ? -1 : 1) * 1e6);
    }
    if (name === 'delete' && canEdit && confirm(t('删除当前动作？保存修订后生效。'))) {
      player.pause();
      unlock();
      const start = selected.start_us;
      draft.segments = draft.segments.filter((s) => s !== selected);
      selected = undefined;
      axis.render();
      seek(start);
      follow(true);
      refresh();
    }
  }
  window.addEventListener(
    'keydown',
    (e) => {
      if (
        root.querySelector('dialog[open]') ||
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLSelectElement ||
        e.target instanceof HTMLTextAreaElement
      )
        return;
      if (e.code === 'Space' && !(e.target instanceof HTMLButtonElement)) {
        e.preventDefault();
        player.toggle();
      }
    },
    { signal },
  );
  return {
    draft,
    action,
    report,
    pause: player.pause,
    get time() {
      return time;
    },
    get dirty() {
      return !!draft.operations().length;
    },
  };
}

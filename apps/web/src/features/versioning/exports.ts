import { systemMessage, msg, setText, setHtml, setAttr } from '../../shared/format.js';
import { requestJson } from '../../shared/api.js';
import { esc, type Workspace } from './model.js';
import type { Info, Field, Preview, Receipt, Spec, Unit } from './export-view.js';

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

export async function openExports(
  w: Workspace,
  id: string,
  dialog: HTMLDialogElement,
  show: (title: string, content: string, wide: boolean) => void,
) {
  const api = w.api + '/releases/' + encodeURIComponent(id) + '/exports';
  const info = await requestJson<Info>(api + '?schema_version=2', { signal: w.signal });
  if (w.signal.aborted) return;
  if (!info.targets?.length)
    throw new Error(msg('当前工作台服务尚未加载新版导出功能，请重启服务后刷新页面。'));
  // A running server may still have the previous static routes after a frontend rebuild.
  const { action, fields, historyRows, icon, layout, report, size } =
    await import('./export-view.js').catch((cause) => {
      throw new Error(msg('导出界面加载失败，请刷新页面。若仍然失败，请重启工作台服务。'), {
        cause,
      });
    });
  if (w.signal.aborted) return;
  show('', layout(w, info, id), true);
  const root = dialog.querySelector<HTMLElement>('.vm-export')!;
  const find = <T extends HTMLElement = HTMLElement>(q: string) => root.querySelector<T>(q)!;
  const input = (name: string) => find<HTMLInputElement>(`[name="${name}"]`);
  const checked = (name: string) => input(name).checked;
  const format = () =>
    info.targets[Number(find<HTMLInputElement>('[name=formatId]:checked').value)];
  const unit = () => find<HTMLInputElement>('[name=unit]:checked').value as Unit;
  const parent = () =>
    info.unit === 'segment' &&
    unit() === 'episode' &&
    (!info.episode_projection || checked('original'));
  const send = find<HTMLButtonElement>('[data-generate]');
  const settings = find('#settings'),
    panel = find('#panel'),
    output = find('#summary'),
    error = find('[data-problem]'),
    state = find('#state');
  const href = (d: Receipt) => `${api}/${encodeURIComponent(d.id)}/download`;
  const preferences = new Map<string, boolean>();
  let pending: AbortController | undefined,
    timer = 0,
    busy = false,
    removed = 0,
    itemIds: string[] | undefined;
  let ready: { plan: Preview; spec: Spec } | undefined;
  let retry: { id: string; signature: string } | undefined;
  const keys = Object.keys(fields) as Field[];
  function choices() {
    const f = format();
    const required = new Set([...f.required, ...(unit() === 'segment' ? f.segment_required : [])]);
    setText(
      find('#required'),
      required.size === keys.length
        ? msg('此格式需包含全部内容')
        : [...required].map((k) => fields[k]).join(msg('、')) + msg('必选'),
    );
    setHtml(
      find('#options'),
      keys
        .map((k) => {
          const locked = required.has(k);
          return `<label><input type="checkbox" name="${k}" ${locked || (preferences.get(k) ?? true) ? 'checked' : ''} ${locked ? 'disabled' : ''}>${fields[k]}</label>`;
        })
        .join(''),
    );
  }
  function refresh() {
    const p = ready?.plan;
    send.disabled = busy || !p || !!p.blocked || (parent() && !checked('consent'));
    setHtml(
      send,
      busy
        ? msg('正在生成并校验…')
        : icon('file-earmark-zip') +
            msg('生成训练包') +
            (p && !p.blocked ? ` · ${p.records} ${msg('条')}` : ''),
    );
    find('#jump').hidden =
      !panel.hidden || (!p?.blocked && error.hidden && find('[data-consent]').hidden);
  }
  function showPanel(title: string, html: string) {
    settings.hidden = find('#actions').hidden = true;
    panel.hidden = find('#back').hidden = false;
    setHtml(panel, `<h3 tabindex="-1">${title}</h3>${html}`);
    panel.scrollTop = 0;
    find('#panel h3').focus();
    refresh();
  }
  function back() {
    panel.hidden = find('#back').hidden = true;
    settings.hidden = find('#actions').hidden = false;
    refresh();
    find('[name=formatId]:checked').focus({ preventScroll: true });
  }
  function fail(e: unknown) {
    setText(error, message(e));
    error.hidden = false;
    setText(state, msg('需要处理'));
    state.className = 'blocked';
    refresh();
  }
  async function preview(spec: Spec, signal: AbortSignal) {
    try {
      const plan = await requestJson<Preview>(api + '/preview', { body: spec, signal });
      if (signal.aborted || !root.isConnected) return;
      ready = { plan, spec };
      find('[data-consent]').hidden = !parent() || !!plan.blocked;
      setHtml(output, report(plan, format(), spec, removed));
      if (plan.train) find('.bar .train').style.flex = String(plan.train);
      if (plan.evaluation) find('.bar .eval').style.flex = String(plan.evaluation);
      state.className = plan.blocked ? 'blocked' : '';
      setHtml(
        state,
        plan.blocked
          ? icon('exclamation-triangle-fill') + msg('需要处理')
          : icon('check-circle-fill') + msg('预检通过'),
      );
      refresh();
    } catch (e) {
      if (signal.aborted || !root.isConnected) return;
      ready = undefined;
      setHtml(
        output,
        action('retry', msg('重新预检')) +
          (removed ? '　' + action('restore', msg('恢复全部')) : ''),
      );
      fail(e);
    }
  }
  function restore() {
    itemIds = undefined;
    removed = 0;
  }
  function update(name = '') {
    if (busy) return;
    if (name === 'consent') {
      refresh();
      return;
    }
    if (name === 'unit') input('original').checked = false;
    if (name === 'original' || name === 'parent') restore();
    if (!name || name === 'formatId' || name === 'unit') choices();
    clearTimeout(timer);
    pending?.abort();
    ready = undefined;
    input('consent').checked = false;
    error.hidden = true;
    find('[data-original]').hidden =
      unit() !== 'episode' || !info.episode_projection || !info.parents.some((p) => p.release_id);
    find('[data-parent-source]').hidden = !parent();
    find('[data-consent]').hidden = true;
    const value = Number(input('train_percent').value);
    find('#split').style.setProperty('--train', value + '%');
    find('#train').textContent = value + '%';
    find('#evaluation').textContent = 100 - value + '%';
    setAttr(
      find('#split'),
      'aria-valuetext',
      `${msg('训练集')} ${value}${msg('%，评估集')} ${100 - value}%`,
    );
    refresh();
    state.className = '';
    setText(state, msg('正在预检…'));
    output.textContent = '';
    if (parent() && !input('parent').value) {
      fail(msg('请先选择已发布的父任务版本'));
      return;
    }
    if (format().unavailable) {
      fail(systemMessage(format().unavailable));
      return;
    }
    const spec: Spec = {
      schema_version: 2,
      target: format().target,
      selection: {
        unit: unit(),
        item_ids: itemIds,
        parent_release_id: parent() ? input('parent').value : undefined,
      },
      content: {
        video: checked('video'),
        hands: checked('hands'),
        camera: checked('camera'),
        semantics: checked('semantics'),
      },
      split: { eval_percent: 100 - value },
    };
    pending = new AbortController();
    const signal = pending.signal;
    timer = window.setTimeout(() => void preview(spec, signal), name === 'train_percent' ? 180 : 0);
  }
  function details(p: Preview) {
    const f = format();
    const paths = !f.partitioned
      ? f.paths
      : [
          ...['train', 'evaluation'].flatMap((split, i) =>
            (i ? p.evaluation : p.train) ? f.paths.map((s) => `dataset/${split}/${s}`) : [],
          ),
          'egoflow/manifest.json',
          'egoflow/records.jsonl',
          'egoflow/frames/…',
        ];
    showPanel(
      msg('文件结构'),
      `<p>${esc(f.label)} · ${esc(f.target.version)}</p>
     <div class="table-wrap"><table><thead><tr><th>${msg('导出内容')}</th><th>${msg('保存位置')}</th></tr></thead>
     <tbody>${keys
       .filter(checked)
       .map((k) => `<tr><td>${fields[k]}</td><td>${esc(systemMessage(f.locations[k]))}</td></tr>`)
       .join('')}
     <tr><td>${msg('数据集划分')}</td><td>${f.partitioned ? msg('按实际划分生成目录，空集合省略') : msg('records.jsonl 中的 split')}</td></tr>
     </tbody></table></div>
     ${p.warnings.map((s) => `<p>${esc(systemMessage(s))}</p>`).join('')}<pre>${esc(paths.join('\n'))}</pre>`,
    );
  }
  function issues(p: Preview) {
    showPanel(
      msg('处理不兼容样本'),
      `<p>${msg('排除任务会一并移除它的所有动作，其他任务的划分不变。')}</p>
     <div class="table-wrap"><table><thead><tr><th>${msg('受影响的任务')}</th><th>${msg('原因')}</th></tr></thead>
     <tbody>${p.issues.map((i) => `<tr><td>${esc(i.name)}</td><td>${esc(systemMessage(i.detail))}</td></tr>`).join('')}</tbody></table></div>
     <div class="row-tools">${p.retained_ids.length ? action('exclude', `${msg('排除这')} ${p.issues.length} ${msg('个任务并预检', p.issues.length)}`, 'ef-button ef-primary') : ''}
     ${format().target.id !== 'native' ? action('native', msg('改用 Native'), 'ef-button') : ''}</div>`,
    );
  }
  find<HTMLFormElement>('#configure').onsubmit = (e) => e.preventDefault();
  root.oninput = (e) => {
    const el = e.target as HTMLInputElement;
    if (el.type === 'checkbox' && Object.hasOwn(fields, el.name))
      preferences.set(el.name, el.checked);
    update(el.name);
  };
  root.addEventListener('click', (e) => {
    if (busy) return;
    const key = (e.target as HTMLElement).closest<HTMLElement>('[data-go]')?.dataset.go;
    if (key === 'history')
      showPanel(msg('导出历史'), '<div data-deliveries>' + historyRows(w, info, href) + '</div>');
    if (key === 'reset') {
      find<HTMLFormElement>('form').reset();
      preferences.clear();
      restore();
      update();
    }
    if (key === 'restore') {
      restore();
      update();
    }
    if (key === 'retry') update();
    if (!ready) return;
    const p = ready.plan;
    if (key === 'files') details(p);
    if (key === 'issues') issues(p);
    if (key === 'exclude' && p.retained_ids.length) {
      itemIds = p.retained_ids;
      removed += p.issues.length;
      back();
      update();
    }
    if (key === 'native') {
      const idx = info.targets.findIndex((f) => f.target.id === 'native');
      find<HTMLInputElement>(`input[name=formatId][value="${idx}"]`).checked = true;
      back();
      update('formatId');
    }
  });
  find('#jump').onclick = () => {
    const el = error.hidden
      ? root.querySelector<HTMLElement>('[data-go=issues]') ||
        (!find('[data-consent]').hidden ? input('consent') : state)
      : error;
    el.scrollIntoView({ block: 'center' });
    el.focus();
  };
  find('#back').onclick = back;
  send.onclick = async () => {
    if (send.disabled || !ready) return;
    const cmd = {
      plan_id: ready.plan.plan_id,
      spec: ready.spec,
      confirm_parent: parent() && checked('consent'),
    };
    const signature = JSON.stringify(cmd);
    if (signature !== retry?.signature) retry = { id: crypto.randomUUID(), signature };
    busy = true;
    error.hidden = true;
    refresh();
    find<HTMLFieldSetElement>('fieldset').disabled = input('consent').disabled = true;
    setText(find('#note'), msg('完成后可从导出历史下载'));
    try {
      const d = await requestJson<Receipt>(api, { body: { ...cmd, request_id: retry.id } });
      if (!root.isConnected) return;
      info.history.unshift(d);
      retry = undefined;
      showPanel(
        msg('导出完成'),
        `<div class="success" data-result>${icon('check-circle-fill')}<h3>${esc(format().label)} · ${d.records} ${msg('条记录', d.records)}</h3>
      <p>${msg('训练集')} ${ready.plan.train} ${msg('条，评估集')} ${ready.plan.evaluation} ${msg('条')}</p>
      <a class="ef-button" download href="${href(d)}">${msg('下载训练包 ·')} ${size(d.size_bytes)}</a></div>`,
      );
    } catch (e) {
      if (!root.isConnected) return;
      fail(e);
      error.scrollIntoView({ block: 'nearest' });
    } finally {
      busy = false;
      find<HTMLFieldSetElement>('fieldset').disabled = input('consent').disabled = false;
      setHtml(find('#note'), `${msg('固定版本')}<span> ${msg('· 导出不会修改源数据')}</span>`);
      refresh();
    }
  };
  const cancel = (e: Event) => {
    if (!panel.hidden) {
      e.preventDefault();
      back();
    }
  };
  dialog.addEventListener('cancel', cancel);
  dialog.addEventListener(
    'close',
    () => {
      clearTimeout(timer);
      pending?.abort();
      dialog.removeEventListener('cancel', cancel);
    },
    { once: true },
  );
  update();
}

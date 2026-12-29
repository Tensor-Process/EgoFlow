import type { VersionOption } from '../../shared/tasks.js';
import { msg, setHtml, branchLabel, snapshotCode } from '../../shared/format.js';
import { esc } from './model.js';

export function chooseTarget(
  root: HTMLElement,
  anchor: string,
  v: VersionOption | undefined,
  onChange: () => void,
  render?: (destination: string, fork: string, hasBranch: boolean) => string,
) {
  root.querySelector('[data-branch-picker]')?.remove?.();
  if (!v?.targets?.length) return;
  const host = document.createElement('section');
  host.dataset.branchPicker = '';
  const options = v.targets;
  const snapshot = options[0];
  const destination = /* HTML */ `<select required data-destination>
    ${options
      .map((t, i) =>
        t.branch_id
          ? /* HTML */ `<option value="${i}">${msg('提交到')}${esc(branchLabel(t.name!))}</option>`
          : '',
      )
      .join('')}
    <option value="fork-${esc(snapshot.snapshot_id)}">
      ${msg('从')} ${snapshotCode(snapshot.snapshot_no)} ${msg('新建分支')}
    </option>
  </select>`;
  const forkField = /* HTML */ `<label data-fork
    >${msg('新分支名称')}<input maxlength="80" pattern=".*\\S.*"
  /></label>`;
  if (render) {
    setHtml(host, render(destination, forkField, !!snapshot.branch_id));
  } else {
    host.className = 'vm box pad16 mt';
    setHtml(
      host,
      /* HTML */ `<label>${msg('输出分支')}${destination}</label>${forkField}
        <small
          >${snapshot.branch_id
            ? msg('内容变化时创建快照，内容不变时沿用输入快照。')
            : msg('该快照没有可直接提交的分支，请填写新分支名称。')}${msg(
            '任务不会自动发布版本。',
          )}</small
        >`,
    );
  }
  root.querySelector(anchor)!.after(host);
  const select = host.querySelector('select')!,
    input = host.querySelector('input')!;
  function update() {
    const fork = select.value.startsWith('fork-');
    host.querySelector<HTMLElement>('[data-fork]')!.hidden = !fork;
    input.required = fork;
    const t = options[Number(select.value)];
    host.dataset.target = JSON.stringify(
      fork
        ? { name: input.value.trim(), snapshot_id: select.value.slice(5) }
        : t
          ? { branch_id: t.branch_id, revision: t.revision, snapshot_id: t.snapshot_id }
          : null,
    );
  }
  select.onchange = () => {
    update();
    onChange();
  };
  input.oninput = () => {
    update();
    onChange();
  };
  update();
}

export function taskTarget(root: HTMLElement) {
  const value = root.querySelector<HTMLElement>('[data-branch-picker]')?.dataset?.target;
  return value ? { target: JSON.parse(value) } : {};
}

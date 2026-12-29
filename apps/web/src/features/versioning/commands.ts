import { msg } from '../../shared/format.js';
import { Workspace, branchName, button, esc, target, type Delta, type Plan } from './model.js';
import { mergeBody } from './merge.js';

export async function openCommand(
  w: Workspace,
  cmd: string,
  id: string,
  editCount: number,
  show: (title: string, content: string) => void,
) {
  function form(title: string, cmd: string, id: string, fields: string, label: string) {
    show(
      title,
      /* HTML */ `<form data-command="${cmd}" data-id="${id}" class="stack">
        ${fields}
        <div class="end">
          ${button(msg('取消'), 'close')}<button class="ef-button ef-primary">${label}</button>
        </div>
      </form>`,
    );
  }
  const b = w.data.branches.find((v) => v.id === id);
  const input = (label: string, value = '') =>
    /* HTML */ `<label
      >${label}<input name="name" required maxlength="80" value="${esc(value)}"
    /></label>`;
  const pick = () =>
    /* HTML */ `<label
      >${msg('选择快照')}<select name="snapshot_id">
        ${w.snapshots(id)}
      </select></label
    >`;
  const message = (value: string) =>
    /* HTML */ `<label
      >${msg('提交说明')}<input required name="message" maxlength="512" value="${esc(value)}"
    /></label>`;
  switch (cmd) {
    case 'branch':
      form(msg('新建分支'), cmd, id, pick() + input(msg('分支名称')), msg('创建分支'));
      break;
    case 'rename':
      form(msg('重命名分支'), cmd, id, input(msg('分支名称'), b!.name), msg('保存'));
      break;
    case 'archive':
      form(
        b!.archived ? msg('启用分支') : msg('归档分支'),
        cmd,
        id,
        '<p>' + branchName(b!) + ` ${msg('的快照将全部保留。')}</p>`,
        msg('确认'),
      );
      break;
    case 'release-export':
    case 'release':
      form(
        cmd === 'release-export' ? msg('发布后选择导出粒度') : msg('发布版本', 1),
        cmd,
        id,
        pick() +
          input(msg('版本名称')) +
          `<label>${msg('发布说明')}<textarea name="message" maxlength="512"></textarea></label><small>${msg('发布后不可更改指向的快照。')}</small>`,
        cmd === 'release-export' ? msg('发布并继续') : msg('确认发布'),
      );
      break;
    case 'restore': {
      const changes = await w.request<Delta[]>(`/comparisons?left=${w.branch.head_id}&right=${id}`);
      form(
        msg('恢复历史快照'),
        cmd,
        id,
        /* HTML */ `<p>${msg('将')}${branchName(w.branch)}${msg('恢复至')} ${w.label(id)} ${msg('的内容。涉及')} ${changes.length} ${msg('条样本，所有中间快照仍可查看。')}</p>` +
          message(`${msg('恢复到')} ` + w.label(id)),
        msg('生成新快照'),
      );
      break;
    }
    case 'edit':
      form(
        msg('提交语义修订'),
        cmd,
        id,
        /* HTML */ `<p>${branchName(w.branch)} · ${w.label(w.branch.head_id)}${msg('，共')} ${editCount} ${msg('条修改', editCount)}</p>` +
          message(msg('人工修订语义描述')),
        msg('提交快照'),
      );
      break;
  }
}

export async function submitCommand(
  w: Workspace,
  f: HTMLFormElement,
  edits: Map<string, string>,
  plan: Plan | undefined,
  go: (view: string, params?: Record<string, string>) => void,
) {
  const cmd = f.dataset.command!,
    id = f.dataset.id || '';
  const fields: Record<string, string> = {};
  new FormData(f).forEach((value, key) => {
    fields[key] = String(value);
  });
  const commit = {
    ...target(w.branch),
    request_id: (f.dataset.request ??= crypto.randomUUID()),
    message: fields.message,
  };
  if (cmd === 'plan') {
    const result = await w.request('/merge-plans', {
      ...target(w.branch),
      ...mergeBody(f),
      request_id: commit.request_id,
    });
    go('merge', { plan: result.id });
    return;
  }
  if (cmd === 'branch') {
    const created = await w.request('/branches', fields);
    go('samples', { branch: created.id });
    return;
  }
  if (cmd === 'rename' || cmd === 'archive') {
    const b = w.data.branches.find((b) => b.id === id)!;
    await w.request('/branches/update', {
      ...target(b),
      ...fields,
      ...(cmd === 'archive' ? { archived: !b.archived } : {}),
    });
    go('branches', { branch: w.data.branches[0].id });
    return;
  }
  if (cmd === 'release' || cmd === 'release-export') {
    const result = await w.request('/releases', fields);
    if (cmd === 'release-export')
      go('samples', { snapshot: fields.snapshot_id, export: result.id });
    else go('releases');
    return;
  }
  if (cmd === 'restore') await w.request('/restore', { ...commit, from_snapshot_id: id });
  if (cmd === 'edit') {
    await w.request('/edits', { ...commit, descriptions: Object.fromEntries(edits) });
    edits.clear();
  }
  if (cmd === 'confirm')
    await w.request('/merge-plans/' + plan!.id + '/commit', {
      revision: plan!.revision,
      message: fields.message,
    });
  go('history', { branch: plan?.spec.branch_id || w.branch.id });
}

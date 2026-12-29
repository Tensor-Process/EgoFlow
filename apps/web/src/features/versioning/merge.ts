import { msg } from '../../shared/format.js';
import { Workspace, button, esc, labels, tag, type Plan } from './model.js';

function scope(w: Workspace) {
  const left = w.branch.head_id,
    right = w.data.snapshots.find((s) => s.id !== left);
  if (!right) return `<p>${msg('请先在分支上提交修改，产生另一个快照。')}</p>`;
  return /* HTML */ `<form data-command="plan">
    <div class="box pad mb">
      <h2>${msg('合并方向')}</h2>
      <div class="row mt">
        <label class="flex"
          >${msg('来源快照')}<select name="source_id" required>
            ${w.snapshots(right.id)}
          </select></label
        >→
        <label class="flex"
          >${msg('目标分支')}<select data-branch>
            ${w.branchOptions()}
          </select></label
        >
      </div>
    </div>
    <div class="two">
      <section class="box pad">
        <h2>${msg('合并范围')}</h2>
        ${['samples', 'annotations', 'full']
          .map(
            (k, i) =>
              /* HTML */ `<div class="choice">
                <label class="row"
                  ><input
                    type="radio"
                    name="scope"
                    value="${k}"
                    ${i === 1 ? 'checked' : ''}
                  /><strong>${labels[k]}</strong></label
                >
                <small
                  >${[
                    msg('共同样本保留目标标注，新增样本携带来源标注'),
                    msg('保留目标样本，只处理双方共有样本'),
                    msg('以共同祖先为基准合并全部修改，记录两个父快照'),
                  ][i]}</small
                >
                ${i === 0
                  ? /* HTML */ `<select name="rule" aria-label="${msg('样本集合规则')}">
                      ${['union', 'intersection', 'target_only', 'source_only']
                        .map((k) => /* HTML */ `<option value="${k}">${labels[k]}</option>`)
                        .join('')}
                    </select>`
                  : i === 1
                    ? /* HTML */ `<div class="row mt12">
                        ${['hand', 'semantic', 'segments', 'calibration']
                          .map(
                            (k) =>
                              /* HTML */ `<label
                                ><input
                                  type="checkbox"
                                  name="layer"
                                  value="${k}"
                                  ${k === 'semantic' ? 'checked' : ''}
                                />
                                ${labels[k]}</label
                              >`,
                          )
                          .join('')}
                      </div>`
                    : ''}
              </div>`,
          )
          .join('')}
      </section>
      <section class="box pad">
        <h2>${msg('预计变化')}</h2>
        <div data-estimate class="mt">${msg('正在计算…')}</div>
      </section>
    </div>
    <div class="end mt">
      ${button(msg('取消'), 'history')}<button class="ef-button ef-primary">
        ${msg('预览差异 →')}
      </button>
    </div>
  </form>`;
}

export function mergeBody(form: HTMLFormElement) {
  const values = new FormData(form);
  const scope = String(values.get('scope'));
  return {
    scope,
    source_id: String(values.get('source_id')),
    rule: scope === 'samples' ? values.get('rule') : null,
    layers: scope === 'annotations' ? values.getAll('layer') : [],
  };
}
export function estimate(p: Plan) {
  const count = (k: string) => p.changes.filter((d) => d.changes.includes(k)).length;
  return /* HTML */ `<div class="bt mb12">
      ${msg('样本数量')} <b>${p.previous_count} → ${p.count}</b>
    </div>
    ${['added', 'removed', 'hand', 'semantic', 'segments', 'calibration']
      .map((k) => `<p class="bt">${labels[k]}<b>${count(k)} ${msg('条')}</b></p>`)
      .join('')}
    <p class="bt">
      ${msg('待解决冲突')}
      ${tag(String(Object.keys(p.conflicts).length - Object.keys(p.choices).length), 'yellow')}
    </p>`;
}

export function mergeView(w: Workspace, step: number, p?: Plan) {
  const heading = /* HTML */ `<div class="bt mb">
      <h2>${msg('合并版本')}</h2>
      ${button(msg('返回版本历史'), 'history')}
    </div>
    <div class="steps mb">
      ${[msg('选择范围'), msg('预览差异'), msg('确认合并')]
        .map(
          (s, i) => /* HTML */ `<span class="${step === i ? 'active' : ''}">${i + 1}　${s}</span>`,
        )
        .join('')}
    </div>`;
  if (!p) return heading + scope(w);
  const spec = p.spec;
  const open = Object.keys(p.conflicts).filter((k) => !p.choices[k]);
  const target = w.data.branches.find((b) => b.id === spec.branch_id)!;
  const direction = /* HTML */ `<div class="box pad16 mb">
    ${tag(labels[spec.scope], 'blue')} ${spec.layers.map((k) => labels[k]).join(msg('、'))}
    ${spec.rule ? labels[spec.rule] : ''}　${w.label(spec.source_id)} → ${esc(target.name)} ·
    ${w.label(spec.snapshot_id)} ${p.base_id ? `　${msg('共同祖先')} ` + w.label(p.base_id) : ''}
  </div>`;
  if (step === 2)
    return (
      heading +
      direction +
      /* HTML */ `<form class="box pad" data-command="confirm">
        ${estimate(p)}
        <p>
          ${spec.scope === 'full'
            ? msg('将记录两个父快照。')
            : msg('仅目标快照是父快照，另行记录引用来源。')}
          ${msg('来源分支保持原状。')}
        </p>
        <label
          >${msg('提交说明')}<input
            name="message"
            required
            maxlength="512"
            value="${labels[spec.scope]} ${msg('· 来自')} ${w.label(spec.source_id)}"
        /></label>
        <div class="end mt">
          ${button(msg('上一步'), 'back')}<button class="ef-button ef-primary">
            ${msg('确认合并')}
          </button>
        </div>
      </form>`
    );
  return (
    heading +
    direction +
    /* HTML */ `<div class="two">
        <section class="box pad16">
          <h2>${msg('冲突处理 ·')} ${open.length} ${msg('项待解决')}</h2>
          ${Object.entries(p.conflicts)
            .map(
              ([key, reason]) =>
                /* HTML */ `<div class="divider pad16">
                  <div class="bt">
                    <b>${labels[key.split('/')[1]]} · ${esc(key.slice(0, 8))}</b>${button(
                      msg('查看差异'),
                      'detail',
                      key.split('/')[0],
                    )}
                  </div>
                  <p>${esc(reason)}</p>
                  <div class="row">
                    ${button(msg('保留目标'), 'target', key, p.choices[key] === 'target')}${button(
                      msg('采用来源'),
                      'source',
                      key,
                      p.choices[key] === 'source',
                    )}
                  </div>
                </div>`,
            )
            .join('') || `<p>${msg('没有冲突')}</p>`}
        </section>
        <section class="box pad16">${estimate(p)}</section>
      </div>
      <h2 class="mt">${msg('将要提交的变化')}</h2>
      ${p.changes
        .map(
          (d) =>
            /* HTML */ `<div class="bt divider pad16">
              ${esc(d.name)}　${d.changes.map((k) => labels[k]).join(msg('、'))}${button(
                msg('查看差异'),
                'detail',
                d.stream,
              )}
            </div>`,
        )
        .join('')}
      <div class="end mt">
        ${button(msg('放弃计划'), 'cancel-plan')}${button(
          msg('下一步 →'),
          'next-step',
          '',
          true,
          !!open.length || (!p.changes.length && spec.scope !== 'full'),
        )}
      </div>`
  );
}

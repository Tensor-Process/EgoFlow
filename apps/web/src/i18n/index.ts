import common from './common.js';
import cleaning from './cleaning.js';
import datasets from './datasets.js';
import hand from './hand-annotation.js';
import semantic from './semantic-caption.js';
import models from './models.js';
import timeline from './timeline.js';
import versioning from './versioning.js';
import exports from './exports.js';
import server from './server.js';

// The source messages are also the Chinese catalog. A missing English entry
// is a type error at each msg()/t() call site.
const english = {
  ...common,
  ...cleaning,
  ...datasets,
  ...hand,
  ...semantic,
  ...models,
  ...timeline,
  ...versioning,
  ...exports,
  ...server,
};
type Key = keyof typeof english;
type Locale = 'zh-CN' | 'en';
type Preference = Locale | 'auto';
const storageKey = 'egoflow.ui.locale';
const preference = (value: string | null): Preference =>
  value === 'zh-CN' || value === 'en' ? value : 'auto';
let locale: Locale = 'zh-CN';

export function resolveLocale(saved: string | null, languages: readonly string[]): Locale {
  if (saved === 'en' || saved === 'zh-CN') return saved;
  for (const language of languages) {
    const primary = language.split('-')[0].toLowerCase();
    if (primary === 'zh') return 'zh-CN';
    if (primary === 'en') return 'en';
  }
  return 'en';
}

export const uiLocale = () => locale;
export function t(key: Key, count?: number): string {
  if (locale === 'zh-CN') return key;
  return english[key].replace(/\((es|s)\)/g, (_, suffix) => (count === 1 ? '' : suffix));
}

// Templates are composed as strings, sometimes once at module load. Mark
// only UI literals. Resolve them *after* HTML parsing as text or attribute
// values, so translated copy never becomes markup. A per-page prefix keeps
// arbitrary dataset names, descriptions and paths out of the binding syntax.
const dom = typeof document !== 'undefined' && !!document.createTreeWalker;
const prefix = '\uE000' + Math.random().toString(36).slice(2) + ':';
const token = new RegExp(prefix + '([a-z]?)(-?\\d+)\\uE001', 'g');
const keys = Object.keys(english) as Key[];
const ids = new Map(keys.map((key, i) => [key, i]));
export function msg(key: Key, count?: number): string {
  return dom ? prefix + (count === 1 ? 's' : '') + ids.get(key) + '\uE001' : t(key, count);
}

const errorKeys = new Map<string, Key>([
  ['DATASET_NAME_EXISTS', '数据集名称已存在，请重新命名'],
  ['DATASET_BUSY', '请先结束该数据集的导入、清洗或标注任务'],
  ['DATASET_NOT_FOUND', '数据集不存在或已删除'],
  ['HISTORY_NOT_FOUND', '未找到指定数据集、分支或快照'],
  ['HEAD_MOVED', '目标分支已变化，请刷新并重新比较'],
  ['PROTECTED_BRANCH', '主分支不能重命名或归档'],
  ['PLAN_CHANGED', '合并计划已更新或关闭，请刷新页面'],
  ['CLEANING_WORKER_BUSY', '已有清洗任务进行中'],
  ['GPU_MEMORY_INSUFFICIENT', '显存不足'],
  ['GPU_UNAVAILABLE', 'GPU 不可用'],
  ['MODEL_NOT_CONFIGURED', '模型未配置'],
  ['MODEL_LOAD_FAILED', '模型加载失败'],
  ['TASK_NOT_FOUND', '任务不存在'],
  ['EXPORT_NOT_FOUND', '导出文件已不可用，请重新导出'],
]);
export function systemMessage(value?: string | null, code?: string): string {
  if (value != null && typeof value !== 'string') return String(value);
  if (value && Object.hasOwn(english, value)) return msg(value as Key);
  if (value?.startsWith('缺少依赖 ')) return msg('缺少依赖') + value.slice(4);
  const match = value?.match(/^(\d+) 个任务不符合导出要求$/);
  if (match) return match[1] + ' ' + msg('个任务不符合导出要求', +match[1]);
  const key = code && errorKeys.get(code);
  if (!key) return value || '';
  return value ? msg(key) + ' · ' + value : msg(key);
}

function formatDate(ms: number, withTime: boolean) {
  const date = new Date(ms);
  if (withTime) return date.toLocaleString(locale, { hour12: false });
  return date.toLocaleDateString(locale === 'zh-CN' ? 'sv-SE' : 'en-US');
}
export function localDate(value: string, withTime = false): string {
  const ms = new Date(value).getTime();
  if (!Number.isFinite(ms)) return '—';
  return dom ? prefix + (withTime ? 'd' : 'a') + ms + '\uE001' : formatDate(ms, withTime);
}

export function translate(source: string): string {
  return source.replace(token, (_, kind, id) =>
    kind === 'a' || kind === 'd'
      ? formatDate(+id, kind === 'd')
      : t(keys[+id], kind === 's' ? 1 : undefined),
  );
}

// Keep bindings on individual Text/Attr nodes, not the page. Removing a
// component also releases its bindings. A switch never remounts controls,
// video elements, dialogs, or live task subscriptions.
const bindings = new WeakMap<Node, string>();
function bind(node: Node, shell = false) {
  let source = node.nodeValue || '';
  if (shell) {
    const key = source.trim();
    if (Object.hasOwn(english, key) && !node.parentElement?.hasAttribute('lang'))
      source = source.replace(key, msg(key as Key));
  }
  if (!source.includes(prefix)) return;
  bindings.set(node, source);
  node.nodeValue = translate(source);
}
function visit(root: Node, apply: (node: Node) => void) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node instanceof Element) {
      for (const attr of node.attributes) apply(attr);
    } else apply(node);
  }
}
export function setHtml(element: Element, html: string) {
  element.innerHTML = html;
  if (dom && html.includes(prefix)) visit(element, bind);
}

export function appendText(element: Element, text: string) {
  const node = document.createTextNode(text);
  bind(node);
  element.append(node);
}

export function setText(element: Element, text: string) {
  element.textContent = text;
  if (dom && element.firstChild) bind(element.firstChild);
}
export function setAttr(element: Element, name: string, value: string) {
  element.setAttribute(name, value);
  if (!dom) return;
  const attr = element.getAttributeNode(name)!;
  bindings.delete(attr);
  bind(attr);
}

export function setupLanguage() {
  if (!dom) return;
  const root = document.getElementById('egoflow-app')!;
  const button = document.getElementById('language-toggle')!;
  const mode = document.getElementById('language-mode') as HTMLSelectElement;
  let saved: Preference = 'auto';
  try {
    saved = preference(localStorage.getItem(storageKey));
  } catch {
    // The switch remains usable when browser storage is disabled.
  }
  visit(root, (node) => bind(node, true));

  function apply() {
    locale = resolveLocale(
      saved,
      navigator.languages?.length ? navigator.languages : [navigator.language || 'en'],
    );
    document.documentElement.lang = locale;
    visit(root, (node) => {
      const source = bindings.get(node);
      if (source) node.nodeValue = translate(source);
    });
    document.title = 'EgoFlow · ' + document.getElementById('workspace-title')!.textContent;
    const target = locale === 'en' ? '中文' : 'English';
    const label = button.querySelector('span')!;
    label.textContent = target;
    label.lang = locale === 'en' ? 'zh-CN' : 'en';
    button.title = locale === 'en' ? 'Switch to Chinese' : '切换到英文';
    mode.value = saved;
    document.documentElement.removeAttribute('data-language-pending');
  }
  function choose(value: Preference) {
    saved = value;
    try {
      localStorage.setItem(storageKey, saved);
    } catch {
      // Remember the selection for the current page.
    }
    apply();
  }
  button.onclick = () => choose(locale === 'en' ? 'zh-CN' : 'en');
  mode.onchange = () => choose(preference(mode.value));
  window.addEventListener('languagechange', () => {
    if (saved === 'auto') apply();
  });
  window.addEventListener('storage', (event) => {
    if (event.key !== storageKey && event.key !== null) return;
    saved = preference(event.newValue);
    apply();
  });
  apply();
}

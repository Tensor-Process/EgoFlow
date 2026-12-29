import { msg, uiLocale, localDate } from '../i18n/index.js';
export * from '../i18n/index.js';
const htmlEntities: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

export function escapeHtml(value: unknown): string {
  return String(value ?? '').replace(/[&<>"']/g, (character) => htmlEntities[character]);
}

export function formatNumber(value: number): string {
  return value.toLocaleString(uiLocale());
}

export const snapshotCode = (n: number) => 'C' + String(n).padStart(3, '0');
export const branchLabel = (name: string) => (name === 'main' ? msg('主分支') : name);

export function taskDate(value: string) {
  const date = new Date(value);
  return {
    day: date.toLocaleDateString('sv-SE'),
    time: date.toLocaleTimeString(uiLocale(), { hour12: false }),
  };
}

export function timestamp(value: string | null): string {
  if (!value) return '—';
  const { time } = taskDate(value);
  return `<time datetime="${escapeHtml(value)}">${localDate(value)} ${time}</time>`;
}

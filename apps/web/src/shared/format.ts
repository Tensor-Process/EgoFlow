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
  return value.toLocaleString('zh-CN');
}

export const snapshotCode = (n: number) => 'C' + String(n).padStart(3, '0');
export const branchLabel = (name: string) => (name === 'main' ? '主分支' : name);

export function taskDate(value: string) {
  const date = new Date(value);
  return {
    day: date.toLocaleDateString('sv-SE'),
    time: date.toLocaleTimeString('zh-CN', { hour12: false }),
  };
}

export function timestamp(value: string | null): string {
  if (!value) return '—';
  const { day, time } = taskDate(value);
  return `<time datetime="${escapeHtml(value)}">${day} ${time}</time>`;
}

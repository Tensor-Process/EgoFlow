import { setHtml } from './format.js';
const busyButtons = new Map<string, Map<HTMLButtonElement, boolean>>();

function actionSelector(element: HTMLElement): string {
  if (element.id) return `#${CSS.escape(element.id)}`;
  const attributes = [...element.attributes].filter(
    (attribute) => attribute.name.startsWith('data-') && attribute.name !== 'data-options',
  );
  return attributes.length
    ? element.tagName.toLowerCase() +
        attributes
          .map((attribute) => `[${attribute.name}="${CSS.escape(attribute.value)}"]`)
          .join('')
    : '';
}

export function replaceContent(root: HTMLElement, html: string): void {
  const active = document.activeElement as HTMLElement | null;
  const selector = active && root.contains?.(active) ? actionSelector(active) : '';
  const scrollTop = root.scrollTop;
  setHtml(root, html);
  root.scrollTop = scrollTop;
  for (const [selector, buttons] of busyButtons) {
    root.querySelectorAll<HTMLButtonElement>(selector).forEach((button) => {
      if (!buttons.has(button)) buttons.set(button, button.disabled);
      button.disabled = true;
    });
  }
  if (selector) root.querySelector<HTMLElement>(selector)?.focus({ preventScroll: true });
}

export function openDialog(dialog: HTMLDialogElement, html: string): void {
  replaceContent(dialog, html);
  if (!dialog.open) dialog.showModal();
}

export async function withBusyButton(
  button: HTMLButtonElement,
  operation: () => Promise<void>,
): Promise<void> {
  const selector = button.attributes ? actionSelector(button) : '';
  if (selector && busyButtons.has(selector)) return;
  const buttons = new Map([[button, button.disabled]]);
  if (selector) busyButtons.set(selector, buttons);
  button.disabled = true;
  try {
    await operation();
  } finally {
    if (selector) busyButtons.delete(selector);
    for (const [element, disabled] of buttons) {
      if (element.isConnected !== false) element.disabled = disabled;
    }
  }
}

export function pickerKeyboard(
  event: KeyboardEvent,
  picker: HTMLElement,
  toggle: HTMLElement,
): void {
  const target = event.target as HTMLElement;
  if (event.key === 'Escape') {
    picker.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
    toggle.focus();
    return;
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
  const buttons = [...picker.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')];
  if (!buttons.length) return;
  event.preventDefault();
  const index = buttons.indexOf(target as HTMLButtonElement);
  const next =
    event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? buttons.length - 1
        : (index + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length;
  buttons[next].focus();
}

import { requestJson } from './api.js';

export class SupersededRequest extends Error {}

export class PageLifecycle {
  private version = 0;
  private active = false;
  private requests = new Map<string, AbortController>();
  private timer: ReturnType<typeof setTimeout> | undefined;

  start(): void {
    this.stop();
    this.active = true;
  }

  stop(): void {
    this.active = false;
    this.version++;
    clearTimeout(this.timer);
    for (const controller of this.requests.values()) controller.abort();
    this.requests.clear();
  }

  accepts(error: unknown): boolean {
    return this.active && !(error instanceof SupersededRequest);
  }

  cancel(channel: string): void {
    this.requests.get(channel)?.abort();
    this.requests.delete(channel);
  }

  async request<T>(
    url: string,
    body?: object,
    channel = url.split('?')[0],
    readOnly = body === undefined,
  ): Promise<T> {
    const version = this.version;
    const controller = new AbortController();
    const read = readOnly;
    if (read) {
      this.cancel(channel);
      this.requests.set(channel, controller);
    }
    const current = () =>
      this.active &&
      version === this.version &&
      (!read || this.requests.get(channel) === controller);
    try {
      const result = await requestJson<T>(url, {
        body,
        signal: read ? controller.signal : undefined,
      });
      if (!current()) throw new SupersededRequest();
      return result;
    } catch (error) {
      if (!current() || controller.signal.aborted) throw new SupersededRequest();
      throw error;
    } finally {
      if (this.requests.get(channel) === controller) this.requests.delete(channel);
    }
  }

  poll(callback: () => Promise<void>, report: (error: unknown) => void, delay = 1500): void {
    clearTimeout(this.timer);
    const version = this.version;
    this.timer = setTimeout(
      async () => {
        if (!this.active || version !== this.version) return;
        try {
          await callback();
        } catch (error) {
          if (!this.accepts(error) || version !== this.version) return;
          report(error);
          this.poll(callback, report, delay);
        }
      },
      document.hidden ? Math.max(5000, delay) : delay,
    );
  }
}

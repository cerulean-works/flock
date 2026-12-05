import { afterEach, expect, it, vi } from 'vitest';
import { ProjectCurves } from './project-curves.ts';

afterEach(() => vi.unstubAllGlobals());

it('joins a warm read, gives a scroll priority, and fills only the newly plotted run', async () => {
	const frames: FrameRequestCallback[] = [];
	vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f));
	const pending: (() => void)[] = [];
	const read = vi.fn(() => new Promise<void>((resolve) => pending.push(resolve)));
	const queue = new ProjectCurves(
		50,
		() => 'history',
		read,
		() => {},
		new AbortController().signal
	);
	queue.warm([0, 1, 2], [40, 41]);
	frames.shift()!(0);
	expect(read).toHaveBeenNthCalledWith(1, [0, 1, 2], [40, 41], 'history');
	queue.show([0, 7], [40, 41]);
	frames.shift()!(0);
	expect(read).toHaveBeenNthCalledWith(2, [7], [40, 41], 'history');
	expect(queue.state([0, 7], [40, 41])).toBe('loading');
	for (const finish of pending.splice(0)) finish();
	await Promise.resolve();
	await Promise.resolve();
	expect(queue.state([0, 7], [40, 41])).toBe('ready');
	queue.show([0, 1], [40, 41, 42]);
	frames.shift()!(0);
	expect(read).toHaveBeenNthCalledWith(3, [0, 1], [42], 'history');
});

it('drops queued work when the page changes', () => {
	let frame!: FrameRequestCallback;
	vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => {
		frame = f;
		return 1;
	});
	const read = vi.fn();
	const controller = new AbortController();
	const queue = new ProjectCurves(
		2,
		() => 'system',
		read,
		() => {},
		controller.signal
	);
	queue.warm([0], [1]);
	controller.abort();
	frame(0);
	expect(read).not.toHaveBeenCalled();
});

it('reuses settled pairs when the same page gains a new read session', async () => {
	let frame!: FrameRequestCallback;
	vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
		frame = callback;
		return 1;
	});
	const covered = new Set<number>();
	const read = vi.fn(async () => {});
	const start = (signal: AbortSignal) =>
		new ProjectCurves(
			50,
			() => 'history',
			read,
			() => {},
			signal,
			covered
		);
	const previous = new AbortController();
	start(previous.signal).warm([2], [0]);
	frame(0);
	await Promise.resolve();
	previous.abort();
	const next = start(new AbortController().signal);
	next.show([2], [0, 1]);
	frame(0);
	expect(read).toHaveBeenNthCalledWith(2, [2], [1], 'history');
});

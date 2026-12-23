import { describe, expect, it } from 'vitest';
import {
	clusters,
	issueUrl,
	panelElement,
	samePoint,
	whereOf,
	type CommentThread
} from './comments.ts';

const LINK = 'https://flock.test/lab/p?thread=3';

function thread(...bodies: string[]): CommentThread {
	return {
		id: 3,
		anchor: { page: 'runs', element: 'panel/train/loss', point: null },
		run_name: null,
		detached: false,
		resolved: false,
		can_resolve: false,
		comments: bodies.map((body, id) => ({
			id,
			author: { id: 1, name: 'Mei', avatar_url: null },
			body,
			created_at: 0,
			can_delete: false
		}))
	};
}
const open = (th: CommentThread) => new URL(issueUrl('lab/repo', th, 'train/loss', LINK));

describe('issueUrl', () => {
	it("fills in GitHub's new-issue page with the thread and a link back", () => {
		const url = open(thread('Why the jump?\nAt 6,000.', 'A shard boundary & more #1'));
		expect(url.origin + url.pathname).toBe('https://github.com/lab/repo/issues/new');
		expect(url.searchParams.get('title')).toBe('Why the jump?');
		expect(url.searchParams.get('body')).toBe(
			`**Mei**\n\nWhy the jump?\nAt 6,000.\n\n**Mei**\n\nA shard boundary & more #1\n\n[train/loss](${LINK})`
		);
	});

	it('takes names as text', () => {
		const where = 'x](https://evil.example) [y';
		const url = new URL(issueUrl('lab/repo', thread('hm'), where, LINK));
		expect(url.searchParams.get('body')).toContain(`[x\\](https://evil.example) \\[y](${LINK})`);
	});

	it.each([
		['Latin', 'word '.repeat(4000)],
		['Chinese', '訓練損失'.repeat(2500)],
		['emoji', '🐦'.repeat(5000)]
	])('cuts a long thread (%s) to a URL GitHub takes, keeping the link', (_, body) => {
		const url = open(thread(body, body));
		expect(url.href.length).toBeLessThanOrEqual(7500);
		expect(url.href.length).toBeGreaterThan(7400);
		const text = url.searchParams.get('body')!;
		expect(text.endsWith(`…\n\n[train/loss](${LINK})`)).toBe(true);
		expect(text).not.toContain('\ufffd'); // no half characters
		expect([...url.searchParams.get('title')!].length).toBeLessThanOrEqual(80);
	});
});

describe('samePoint', () => {
	it('compares fields, whatever their order', () => {
		const row = { kind: 'run', run: 'r1' } as const;
		expect(samePoint(row, { run: 'r1', kind: 'run' })).toBe(true);
		expect(samePoint(row, { run: 'r2', kind: 'run' })).toBe(false);
		expect(samePoint(row, null)).toBe(false);
		expect(samePoint(null, null)).toBe(true);
	});
});

describe('clusters', () => {
	it('joins pins that would cover each other', () => {
		const at = (x: number, y: number) => ({ x, y });
		const pins = [at(0, 0), at(10, 5), at(23, 0), at(30, 0), at(0, 40)];
		expect(clusters(pins, 24)).toEqual([[pins[0], pins[1], pins[2]], [pins[3]], [pins[4]]]);
	});
});

describe('panelElement', () => {
	it('has none for a panel only its viewer has', () => {
		expect(panelElement('custom:mb2k3f9z')).toBeNull();
	});
});

describe('whereOf', () => {
	const loss = panelElement('train/loss')!;
	it('names the element and the point', () => {
		expect(whereOf(loss, null)).toBe('train/loss');
		const step = { kind: 'step', run: 'r1', metric: 'train/loss', step: 6200 } as const;
		expect(whereOf(loss, step, 'base')).toBe('train/loss · base · Step 6,200');
		expect(whereOf(loss, step)).toBe('train/loss · r1 · Step 6,200');
		const range = { kind: 'range', axis: '_step', start: 100, end: 2500 } as const;
		expect(whereOf(loss, range)).toBe('train/loss · Step 100 – 2,500');
		expect(whereOf('runs', { kind: 'run', run: 'r1' }, 'base')).toBe('Runs table · base');
	});
	it('reads system metrics at a runtime', () => {
		const point = { kind: 'step', run: 'r1', metric: 'system.gpu', step: 185 } as const;
		expect(whereOf(panelElement('system:gpu')!, point)).toContain('Runtime 3m');
	});
	it('takes an element it has no name for', () => {
		expect(whereOf('constructor', null)).toBe('constructor');
	});
});

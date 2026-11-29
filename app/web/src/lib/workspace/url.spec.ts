import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

/** A fresh `url.ts`: the size picked last is module state. */
async function fresh(cookie?: string) {
	vi.resetModules();
	const url = await import('./url.ts');
	// After importing: modules it imports take a document for a browser's.
	if (cookie !== undefined) vi.stubGlobal('document', { cookie });
	return url;
}

describe('runs per page', () => {
	// Its first import loads SvelteKit's modules: slower than a test may take.
	beforeAll(() => import('./url.ts'), 30_000);

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('is 50 unless the URL or the size last picked says another offered size', async () => {
		const url = await fresh();
		expect(url.PAGE_SIZE).toBe(50);
		expect(url.readRunQuery(new URLSearchParams()).size).toBe(50);
		expect(url.readRunQuery(new URLSearchParams(), 250).size).toBe(250);
		expect(url.readRunQuery(new URLSearchParams('size=25'), 250).size).toBe(25);
		expect(url.readRunQuery(new URLSearchParams('size=33'), 250).size).toBe(250);
		expect(url.cookieSize('500')).toBe(500);
		expect(url.cookieSize('7')).toBe(50);
		expect(url.cookieSize(undefined)).toBe(50);
	});

	it('remembers the size picked, on any project, in a cookie the server reads', async () => {
		const url = await fresh('');
		expect(url.lastSize(100)).toBe(100); // the cookie's, from the first call on
		url.rememberSize(250);
		expect(document.cookie).toMatch(/^flock_page_size=250;.*path=\//);
		expect(url.lastSize(100)).toBe(250);
		url.rememberSize(30); // not offered: ignored
		expect(url.lastSize(100)).toBe(250);
	});

	it('leaves the size out of links exactly when it is the one remembered', async () => {
		const url = await fresh('');
		url.lastSize(250);
		const q = url.readRunQuery(new URLSearchParams('size=50'), 250);
		const params = new URLSearchParams();
		url.applyRunQuery(params, q);
		expect(params.get('size')).toBe('50'); // else it would open at 250
		url.applyRunQuery(params, { ...q, size: 250 });
		expect(params.has('size')).toBe(false);
	});

	it('never keeps a size on the server, where requests share the module', async () => {
		const url = await fresh();
		expect(url.lastSize(250)).toBe(250);
		expect(url.lastSize(100)).toBe(100);
	});
});

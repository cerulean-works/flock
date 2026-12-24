import type { Cookies } from '@sveltejs/kit';
import { describe, expect, it } from 'vitest';
import { keepCode, safeNext, takeCode } from './session.ts';

describe('safeNext', () => {
	it.each(['/', '/flock/bert?view=charts#x', '/a//b', '/訓練'])('keeps %j', (next) =>
		expect(safeNext(next)).toBe(next)
	);
	it.each([null, '', 'evil.com', '//evil.com', '/\\evil.com', '/\t/evil.com', '/\n/evil.com'])(
		'refuses %j',
		(next) => expect(safeNext(next)).toBe('/')
	);
});

describe('a one-time code', () => {
	const jar = (code?: string) => {
		const kept = new Map(code ? [['flock_code', code]] : []);
		return {
			get: (name: string) => kept.get(name),
			set: (name: string, value: string) => void kept.set(name, value),
			delete: (name: string) => void kept.delete(name)
		} as unknown as Cookies;
	};
	it('works once, in the browser it was sent to', () => {
		const cookies = jar('mine');
		expect(takeCode(cookies, 'mine')).toBe(true);
		expect(takeCode(cookies, 'mine')).toBe(false);
	});
	it('can be kept by this server', () => {
		const cookies = jar();
		keepCode(cookies, 'mine');
		expect(takeCode(cookies, 'mine')).toBe(true);
	});
	it('is refused in any other', () => {
		expect(takeCode(jar(), 'theirs')).toBe(false);
		expect(takeCode(jar(), '')).toBe(false);
		expect(takeCode(jar('mine'), 'theirs')).toBe(false);
	});
});

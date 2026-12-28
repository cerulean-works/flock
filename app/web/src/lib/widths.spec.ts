import { describe, expect, it } from 'vitest';
import { NAME_W, readWidth } from './widths.ts';

describe('readWidth', () => {
	it('reads a saved width, kept within bounds', () => {
		expect(readWidth(NAME_W, '420')).toBe(420);
		expect(readWidth(NAME_W, '10')).toBe(NAME_W.min);
		expect(readWidth(NAME_W, '9000')).toBe(NAME_W.max);
		expect(readWidth(NAME_W, '300.6')).toBe(301);
	});

	it('falls back to the initial width', () => {
		expect(readWidth(NAME_W, undefined)).toBe(NAME_W.initial);
		expect(readWidth(NAME_W, '')).toBe(NAME_W.initial);
		expect(readWidth(NAME_W, 'wide')).toBe(NAME_W.initial);
	});
});

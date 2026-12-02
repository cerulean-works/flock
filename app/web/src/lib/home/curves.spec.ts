import { describe, expect, it } from 'vitest';
import { sparkPoints } from './curves.ts';

describe('sparkPoints', () => {
	it('spans each sampled point envelope, so a spike between samples shows (D248)', () => {
		const curve = {
			x: [0, 50, 99, 150],
			y: [1, 2, null, 3],
			lo: [1, -5, 0, null],
			hi: [8, 2, 0, null]
		};
		expect(sparkPoints(curve)).toEqual([
			[0, 1, 1, 8],
			[50, 2, -5, 2],
			[150, 3, 3, 3]
		]);
	});

	it('draws the values alone without an envelope', () => {
		expect(sparkPoints({ x: [0, 1], y: [4, Infinity] })).toEqual([[0, 4, 4, 4]]);
	});
});

import { describe, expect, it } from 'vitest';
import { SUMMARY_MAX, searchSummary } from './summary.ts';

describe('searchSummary', () => {
	it('keeps the first sentence', () => {
		expect(searchSummary('Proxy runs for the recipe. Then a long story.')).toBe(
			'Proxy runs for the recipe'
		);
	});

	it('stops at the first line', () => {
		expect(searchSummary('Ablations of the mixer\n\nMore below')).toBe('Ablations of the mixer');
	});

	it('drops leading heading marks and emphasis', () => {
		expect(searchSummary('## **Imprint** sweep! Next')).toBe('Imprint sweep');
	});

	it('keeps a dot inside a word or number', () => {
		expect(searchSummary('Qwen2.5 on v1.2 data. Rest')).toBe('Qwen2.5 on v1.2 data');
	});

	it('caps a sentence that runs on', () => {
		const long = 'word '.repeat(2000);
		expect(searchSummary(long).length).toBeLessThanOrEqual(SUMMARY_MAX);
	});

	it('answers empty for blank text', () => {
		expect(searchSummary('   ')).toBe('');
	});
});

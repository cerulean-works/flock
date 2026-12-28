import { describe, expect, it } from 'vitest';
import { pickLocale } from './locale.ts';

describe('pickLocale', () => {
	it.each([
		['zh-TW,zh;q=0.9,en;q=0.8', 'zh-TW'],
		['zh-Hant', 'zh-TW'],
		['zh-HK', 'zh-TW'],
		['fr-FR, zh-TW;q=0.7, en;q=0.5', 'zh-TW'],
		['en;q=0.5, zh-TW;q=0.9', 'zh-TW'],
		['en-US,en;q=0.9,zh-TW;q=0.8', 'en'],
		// Simplified Chinese isn't written here, so its readers get English.
		['zh-CN,zh;q=0.9', 'en'],
		['zh', 'en'],
		['zh-TW;q=0', 'en'],
		['fr', 'en'],
		['*', 'en'],
		['en-abc, zh-TW-x-y-z, ;;q=q', 'en'],
		['', 'en']
	])('reads %j as %s', (header, locale) => {
		expect(pickLocale(undefined, header)).toBe(locale);
	});

	it('keeps the language picked in the app over the browser’s', () => {
		expect(pickLocale('en', 'zh-TW')).toBe('en');
		expect(pickLocale('zh-TW', 'en')).toBe('zh-TW');
		expect(pickLocale('xx', 'zh-TW')).toBe('zh-TW');
		expect(pickLocale(undefined, null)).toBe('en');
	});
});

import { readFileSync, readdirSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { literals } from '#lib/testing/literals.ts';
import { NOT_WORDS } from '#lib/testing/not-words.ts';
import en from './en/index.ts';
import zhTW from './zh-TW/index.ts';

const SRC = new URL('../../', import.meta.url);

/** Every source file that can draw text, by its path under `src`. */
const files = new Map(
	readdirSync(SRC, { recursive: true, encoding: 'utf8' })
		.filter((f) => /\.(svelte|ts)$/.test(f) && !/\.(spec|d)\.ts$|^lib\/(testing|i18n)\//.test(f))
		.map((f) => [f, readFileSync(new URL(f, SRC), 'utf8')])
);
const found = [...files].map(([file, code]) => ({ file, found: literals(file, code) }));

/** Each message file's own keys, before the index spreads them into one table. */
const areas = import.meta.glob<Record<string, unknown>>('./{en,zh-TW}/*.ts', {
	eager: true,
	import: 'default'
});

describe('messages', () => {
	it('are the same in every language', () => {
		expect(Object.keys(zhTW).sort()).toEqual(Object.keys(en).sort());
		for (const key of Object.keys(en) as (keyof typeof en)[])
			expect(typeof zhTW[key], key).toBe(typeof en[key]);
	});

	it('have one file each, so none hides another', () => {
		const keys = Object.entries(areas)
			.filter(([file]) => file.startsWith('./en/') && !file.endsWith('/index.ts'))
			.flatMap(([, messages]) => Object.keys(messages));
		expect(keys.filter((key, i) => keys.indexOf(key) !== i)).toEqual([]);
		expect(keys.length).toBe(Object.keys(en).length);
	});

	it('are all in use', () => {
		const code = [...files.values()].join('\n');
		expect(Object.keys(en).filter((key) => !code.includes(`'${key}'`))).toEqual([]);
	});

	it('hold every word the app draws', () => {
		const written = found.flatMap(({ file, found }) =>
			found
				.filter((f) => f.kind === 'literal' && !NOT_WORDS[file]?.includes(f.text))
				.map((f) => `${file}: ${f.text}`)
		);
		expect(written).toEqual([]);
	});

	it('are read when text is drawn, not as a module loads', () => {
		const early = found.flatMap(({ file, found }) =>
			found.filter((f) => f.kind === 'early').map((f) => `${file}: ${f.text}`)
		);
		expect(early).toEqual([]);
	});

	it('have no exception left over', () => {
		const texts = new Map(found.map(({ file, found }) => [file, found.map((f) => f.text)]));
		const stale = Object.entries(NOT_WORDS).flatMap(([file, words]) =>
			words.filter((w) => !texts.get(file)?.includes(w)).map((w) => `${file}: ${w}`)
		);
		expect(stale).toEqual([]);
	});
});

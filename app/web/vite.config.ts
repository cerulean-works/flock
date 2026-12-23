import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vitest/config';
import { playwright } from '@vitest/browser-playwright';
import type { Plugin } from 'vite';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';

/**
 * SvelteKit leaves this package out of the server's bundle, but the Docker image has no
 * node_modules. Its state is on `globalThis`, so bundling it is safe.
 */
const bundleTracingApi: Plugin = {
	name: 'bundle-tracing-api',
	apply: 'build',
	applyToEnvironment: ({ name }) => name === 'ssr',
	enforce: 'pre',
	resolveId: {
		filter: { id: /^@opentelemetry\/api$/ },
		handler: () => fileURLToPath(import.meta.resolve('@opentelemetry/api'))
	}
};

export default defineConfig({
	plugins: [
		bundleTracingApi,
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},

			// A Node server (`node build`), as the Docker image runs it.
			adapter: adapter(),
			// The address people open (`http://localhost:3000`), for form posts' origin check. Without
			// it the origin comes from each request, assumed to be https unless PROTOCOL_HEADER says
			// otherwise; set at build time (the Docker image's FLOCK_WEB_URL build arg). Paths are absolute:
			// server redirects use the same `resolve()` links as pages, and a relative one would
			// resolve against the page the browser is on rather than the action that answered.
			paths: {
				origin: process.env.FLOCK_WEB_URL?.replace(/\/+$/, '') || undefined,
				relative: false
			},
			// SvelteKit's own spans for requests, loads and actions (src/lib/server/traces.ts).
			tracing: { server: true }
		})
	],
	test: {
		expect: { requireAssertions: true },
		setupFiles: ['src/lib/testing/messages.ts'],
		projects: [
			{
				extends: './vite.config.ts',
				test: {
					name: 'client',
					browser: {
						enabled: true,
						provider: playwright(),
						instances: [{ browser: 'chromium', headless: true }]
					},
					include: ['src/**/*.svelte.{test,spec}.{js,ts}'],
					exclude: ['src/lib/server/**']
				}
			},

			{
				extends: './vite.config.ts',
				test: {
					name: 'server',
					environment: 'node',
					include: ['src/**/*.{test,spec}.{js,ts}'],
					exclude: ['src/**/*.svelte.{test,spec}.{js,ts}']
				}
			}
		]
	}
});

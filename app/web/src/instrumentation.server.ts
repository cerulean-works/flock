import { configureTracing } from '#lib/server/traces.ts';

// SvelteKit loads this file before the rest of the server.
configureTracing();

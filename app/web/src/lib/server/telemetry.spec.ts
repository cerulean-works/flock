import { context, SpanKind, SpanStatusCode, trace } from '@opentelemetry/api';
import { AsyncLocalStorageContextManager } from '@opentelemetry/context-async-hooks';
import {
	AlwaysOffSampler,
	InMemorySpanExporter,
	SimpleSpanProcessor,
	TracerProvider
} from '@opentelemetry/sdk-trace';
import { error, type RequestEvent } from '@sveltejs/kit';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { call, configureLogging, handling, logger, unexpected } from './telemetry.ts';
import { clean } from './traces.ts';

const API = 'http://api.flock.test';
const SECRET = 'inv-51c7e7';

let printed: string[];
const lines = () => printed.map((line) => JSON.parse(line));
const exporter = new InMemorySpanExporter();

/** Tracing as `traces.ts` sets it up, with the spans kept here or, like without a collector, not. */
function record(spans: boolean) {
	trace.disable();
	trace.setGlobalTracerProvider(
		spans
			? new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] })
			: new TracerProvider({ sampler: new AlwaysOffSampler() })
	);
}

beforeEach(() => {
	printed = [];
	vi.spyOn(process.stdout, 'write').mockImplementation((line) => !!printed.push(String(line)));
	for (const method of ['debug', 'log', 'info', 'warn', 'error'] as const)
		vi.spyOn(console, method);
	configureLogging('debug', 'json');
	context.setGlobalContextManager(new AsyncLocalStorageContextManager());
	record(true);
});
afterEach(() => {
	exporter.reset();
	trace.disable();
	context.disable();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
	vi.unstubAllEnvs();
});

/** A request for `path`, as SvelteKit hands it to the `handle` hook, in the span it records. */
function visit(
	path: string,
	answer: (event: RequestEvent) => Response | Promise<Response>,
	{
		route = '/invite/[token]' as string | null,
		params = {},
		signal = undefined as AbortSignal | undefined,
		isSubRequest = false
	} = {}
) {
	const url = `https://flock.test${path}`;
	const event = {
		request: new Request(url, { signal }),
		url: new URL(url),
		route: { id: route },
		params,
		locals: { user: { id: 7, email: 'ada@flock.test' } },
		isSubRequest
	} as unknown as RequestEvent;
	return trace
		.getTracer('sveltekit')
		.startActiveSpan('sveltekit.handle.root', { attributes: { 'http.url': url } }, async (span) => {
			try {
				return await handling(event, () => answer(event));
			} finally {
				span.end();
			}
		});
}

describe('lines', () => {
	it('are JSON with their own keys first, which no field replaces', () => {
		logger('flock-ui.test').info('dataset opened', { bytes: 3, level: 'mine', org: null });
		expect(printed[0]).toMatch(
			/^\{"time":"[^"]+Z","level":"info","logger":"flock-ui.test","message":"dataset opened","bytes":3\}\n$/
		);
	});

	it('below the level are left out', () => {
		configureLogging('warning', 'json');
		logger('flock-ui.test').info('dataset opened');
		expect(printed).toEqual([]);
	});

	it('are text when asked for', () => {
		configureLogging('info', 'text');
		logger('flock-ui.test').warning('slow', { count: 2 });
		expect(printed[0]).toMatch(/Z WARNING flock-ui.test: slow count=2\n$/);
	});

	it('include what the framework prints', () => {
		console.log('Listening on %s', 'http://0.0.0.0:3000');
		expect(lines()[0]).toMatchObject({
			level: 'info',
			message: 'Listening on http://0.0.0.0:3000'
		});
	});

	it('refuse settings that mean nothing', () => {
		expect(() => configureLogging('loud', 'json')).toThrow('FLOCK_LOG_LEVEL');
		expect(() => configureLogging('info', 'xml')).toThrow('FLOCK_LOG_FORMAT');
	});
});

describe('a request', () => {
	it.each([
		[200, 'debug'],
		[303, 'debug'],
		[404, 'info'],
		[502, 'warning']
	])('answered %i is one line at %s', async (status, level) => {
		await visit('/acme/bert', () => new Response(null, { status }), {
			route: '/(app)/[entity]/[project]',
			params: { entity: 'acme', project: 'bert' }
		});
		const [span] = exporter.getFinishedSpans();
		expect(lines()).toEqual([
			expect.objectContaining({
				level,
				message: 'request',
				method: 'GET',
				route: '/(app)/[entity]/[project]',
				status,
				duration_ms: expect.any(Number),
				org: 'acme',
				project: 'bert',
				user: 7,
				trace_id: span.spanContext().traceId
			})
		]);
		expect(span.name).toBe('GET /(app)/[entity]/[project]');
		expect(span.status.code).toBe(status >= 500 ? SpanStatusCode.ERROR : SpanStatusCode.UNSET);
	});

	it('over 2 seconds is INFO', async () => {
		vi.spyOn(performance, 'now').mockReturnValueOnce(-3000);
		await handling(
			{
				request: new Request('https://flock.test/'),
				route: { id: '/' },
				params: {},
				locals: {}
			} as unknown as RequestEvent,
			() => new Response()
		);
		expect(lines()[0]).toMatchObject({ level: 'info', status: 200 });
	});

	it('of a page to this server itself has no line', async () => {
		await visit('/api/orgs', () => new Response(null, { status: 404 }), { isSubRequest: true });
		expect(lines()).toEqual([]);
	});

	it('the browser gave up on is a 499, not an error', async () => {
		await visit(
			'/acme',
			(event) => {
				unexpected(event, new DOMException('aborted', 'AbortError'));
				return new Response(null, { status: 500 });
			},
			{ signal: AbortSignal.abort() }
		);
		expect(lines()).toEqual([expect.objectContaining({ level: 'info', status: 499 })]);
	});

	it('that fails unexpectedly has one ERROR line, with the stacks', async () => {
		await visit('/acme', (event) => {
			const reason = new Error('no answer from https://me:hunter1@s3.test?t=hunter2@hunter3 yet');
			const error = new TypeError('no such thing', { cause: reason });
			reason.cause = error; // a circle ends
			unexpected(event, error);
			return new Response(null, { status: 500 });
		});
		const failure = lines().filter((line) => line.level === 'error');
		expect(failure).toEqual([
			expect.objectContaining({ message: 'unexpected error', error_type: 'TypeError' })
		]);
		expect(failure[0].traceback).toMatch(
			/^TypeError: no such thing\n\s+at [^]*\nCaused by Error: no answer from https:\/\/s3\.test yet\n\s+at /
		);
	});
});

describe('a call to another service', () => {
	it.each([true, false])('sends Flock’s API the trace (recording: %s)', async (recording) => {
		record(recording);
		const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response());
		vi.stubGlobal('fetch', fetch);
		await visit('/acme', async () => {
			await call('flock-api', `${API}/api/v1/me`, { headers: { authorization: 'Bearer jwt' } });
			return call('canopy', 'http://canopy.test/api/slurm');
		});
		const [api, canopy] = fetch.mock.calls.map(([, init]) => new Headers(init!.headers));
		expect(api.get('traceparent')).toMatch(
			new RegExp(`^00-${lines()[0].trace_id}-[0-9a-f]{16}-01$`)
		);
		expect(api.get('authorization')).toBe('Bearer jwt');
		expect(canopy.has('traceparent')).toBe(false);
		expect(exporter.getFinishedSpans()).toHaveLength(recording ? 3 : 0);
	});

	it('is logged when it starts to fail and when it works again', async () => {
		configureLogging('info', 'json');
		const refused = new TypeError('fetch failed', { cause: new Error('connect ECONNREFUSED') });
		const fetch = vi.fn().mockRejectedValueOnce(refused).mockRejectedValueOnce(refused);
		vi.stubGlobal('fetch', fetch.mockResolvedValue(new Response()));
		for (let i = 0; i < 4; i++) await call('flock-api', `${API}/api/v1/me`).catch(() => {});
		expect(lines()).toEqual([
			expect.objectContaining({
				level: 'warning',
				message: "a service can't be reached",
				peer: 'flock-api',
				error: 'Error: connect ECONNREFUSED'
			}),
			expect.objectContaining({ level: 'info', message: 'a service answers again' })
		]);
	});
});

it('leaves tokens, queries, emails and error texts out of lines and spans', async () => {
	vi.stubGlobal(
		'fetch',
		vi.fn(async (url: string) => {
			// What SvelteKit records of a redirect, and of an error.
			const span = trace.getActiveSpan()!;
			span.setAttribute('sveltekit.load.result.location', `/login?next=${SECRET}`);
			span.recordException(new Error(`no invitation ${SECRET}`));
			span.setStatus({ code: SpanStatusCode.ERROR, message: `no invitation ${SECRET}` });
			throw new TypeError(`Failed to parse URL from ${url}`, {
				cause: new TypeError('Invalid URL')
			});
		})
	);
	await visit(
		`/invite/${SECRET}?token=${SECRET}`,
		async (event) => {
			await call('flock-api', `${API}/api/v1/invites/${SECRET}?token=${SECRET}`).catch(() => {});
			try {
				JSON.parse(`${SECRET} is not JSON`);
			} catch (e) {
				unexpected(event, e);
			}
			error(500, `no invitation ${SECRET}`);
		},
		{ params: { token: SECRET } }
	).catch(() => {});

	const spans = exporter.getFinishedSpans();
	expect(lines().map((line) => line.message)).toEqual([
		"a service can't be reached",
		'unexpected error',
		'request'
	]);
	expect(spans.map((span) => span.name)).toEqual(['flock-api GET', 'GET /invite/[token]']);
	expect(JSON.stringify(spans.map((span) => span.attributes))).toContain(SECRET); // cleaned next

	const sent = spans.map(clean).map(({ name, kind, attributes, events, status }) => ({
		name,
		kind,
		attributes,
		events,
		status
	}));
	expect(sent.map((span) => span.kind)).toEqual([SpanKind.CLIENT, SpanKind.SERVER]);
	for (const text of [printed.join(''), JSON.stringify(sent)]) {
		expect(text).not.toContain(SECRET);
		expect(text).not.toContain('ada@flock.test');
		expect(text).not.toContain('flock.test/');
	}
});

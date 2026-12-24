import { AsyncLocalStorage } from 'node:async_hooks';
import { format } from 'node:util';
import { isHttpError, isRedirect, type RequestEvent } from '@sveltejs/kit';
import {
	context,
	isSpanContextValid,
	ROOT_CONTEXT,
	SpanKind,
	SpanStatusCode,
	trace
} from '@opentelemetry/api';

/**
 * This server's log lines and its calls to other services, by the standard all of Flock follows
 * (052, in `app/api/docs/agents`): a fixed message, and values as fields. `traces.ts` sends the
 * spans. Neither may hold a token, an email, or a URL, which can carry either.
 */

const LEVELS = { debug: 10, info: 20, warning: 30, error: 40 };
type Level = keyof typeof LEVELS;
type Fields = Record<string, string | number | boolean | Error | null | undefined>;

let threshold = LEVELS.info;
let json = !process.stdout.isTTY;

/** The request being answered, whose organization, project, run and user its lines carry. */
const current = new AsyncLocalStorage<RequestEvent>();

/** Applies `FLOCK_LOG_LEVEL` and `FLOCK_LOG_FORMAT`, once the server starts. */
export function configureLogging(level: string, form: string) {
	if (!Object.hasOwn(LEVELS, level))
		throw new Error(`FLOCK_LOG_LEVEL must be debug, info, warning or error, got '${level}'`);
	if (!['auto', 'json', 'text'].includes(form))
		throw new Error(`FLOCK_LOG_FORMAT must be auto, json or text, got '${form}'`);
	threshold = LEVELS[level as Level];
	json = form === 'json' || (form === 'auto' && !process.stdout.isTTY);
	if (!json) return;
	// What the framework prints itself, such as the address it listens on, is a line of JSON too.
	const log = logger('console');
	console.debug = (...args) => log.debug(format(...args));
	console.log = console.info = (...args) => log.info(format(...args));
	console.warn = (...args) => log.warning(format(...args));
	console.error = (...args) => {
		const text = format(...args);
		// Node prints its own warnings this way: `(node:1) ExperimentalWarning: …`.
		log[/^\(node:\d+\)/.test(text) ? 'warning' : 'error'](text);
	};
}

/** The innermost cause: Node's `fetch failed` says nothing, and what's under it does. */
const causeOf = (error: Error) => chainOf(error).at(-1)!;

/** An error and its causes, outermost first. */
function chainOf(error: Error): Error[] {
	const chain = new Set<Error>();
	let next: unknown = error;
	while (next instanceof Error && !chain.has(next)) {
		chain.add(next);
		next = next.cause;
	}
	return [...chain];
}

/**
 * An error in a line. A syntax error quotes the text it couldn't read, which may be secret, and
 * so may what follows the host of a URL.
 */
function textOf(error: Error) {
	const { name, message, code } = error as NodeJS.ErrnoException;
	const said = error instanceof SyntaxError ? '' : message || code;
	const text = said?.replace(
		/((?<!\w)\w{1,20}:\/\/)(?:[^\s/?#'"@]*@)?([^\s/?#'"]*)[^\s'"]*/g,
		'$1$2'
	);
	return text ? `${name}: ${text}` : name;
}

/** An error's stack, and those of its causes. */
function tracebackOf(error: Error): string {
	return chainOf(error)
		.map((e) => {
			const frames = e.stack?.split('\n').filter((line) => /^\s+at /.test(line)) ?? [];
			return [textOf(e), ...frames].join('\n');
		})
		.join('\nCaused by ');
}

function requestFields(): Fields {
	const event = current.getStore();
	if (!event) return {};
	const { entity, org = entity, project, run } = event.params as Record<string, string | undefined>;
	return { org, project, run, user: event.locals.user?.id };
}

function write(level: Level, name: string, message: string, given: Fields) {
	if (LEVELS[level] < threshold) return;
	const fields = Object.fromEntries(
		Object.entries({ ...requestFields(), ...given })
			.filter(([, value]) => value != null)
			.map(([key, value]) => [key, value instanceof Error ? textOf(causeOf(value)) : value])
	);
	const span = trace.getActiveSpan()?.spanContext();
	const ids =
		span && isSpanContextValid(span) ? { trace_id: span.traceId, span_id: span.spanId } : {};
	const time = new Date().toISOString();
	if (json) {
		const own = { time, level, logger: name, message, ...ids };
		// Its own keys come first, and again last so that no field can replace one.
		process.stdout.write(`${JSON.stringify({ ...own, ...fields, ...own })}\n`);
		return;
	}
	const { traceback, ...shown } = { ...fields, ...ids } as Record<string, unknown>;
	const trailing = Object.entries(shown).map(([key, value]) => ` ${key}=${value}`);
	process.stdout.write(
		`${time} ${level.toUpperCase()} ${name}: ${message}${trailing.join('')}\n` +
			(traceback ? `${traceback}\n` : '')
	);
}

/** Logs as `name`: always the same message for the same event, and what it's about as fields. */
export function logger(name: string) {
	return {
		debug: (message: string, fields: Fields = {}) => write('debug', name, message, fields),
		info: (message: string, fields: Fields = {}) => write('info', name, message, fields),
		warning: (message: string, fields: Fields = {}) => write('warning', name, message, fields),
		error: (message: string, fields: Fields = {}) => write('error', name, message, fields)
	};
}

const requests = logger('flock-ui.request');
const calls = logger('flock-ui.calls');

/** Milliseconds since `started` (`performance.now()`), for a `duration_ms` field. */
const since = (started: number) => Math.round((performance.now() - started) * 10) / 10;

/** Past this, a successful request is worth a line at the default level. */
const SLOW_MS = 2000;

/**
 * Answers a request, names its span by its route, and logs it once. What a success changed has a
 * line of its own in Flock's API, so it's DEBUG here; refused and slow ones are INFO, and 5xx
 * answers WARNING. An event stream counts as answered once it's open.
 */
export async function handling(
	event: RequestEvent,
	answer: () => Response | Promise<Response>
): Promise<Response> {
	const started = performance.now();
	const { method, signal } = event.request;
	const route = event.route.id ?? '(none)';
	const span = trace.getActiveSpan();
	span?.updateName(`${method} ${route}`);

	const done = (answered: number) => {
		// The browser left before the answer, so nobody saw the failure that caused.
		const status = answered >= 500 && signal.aborted ? 499 : answered;
		span?.setAttributes({ 'http.request.method': method, 'http.response.status_code': status });
		if (status >= 500) span?.setStatus({ code: SpanStatusCode.ERROR });
		if (event.isSubRequest) return; // part of a page's request, which has a line
		const duration_ms = since(started);
		const level =
			status >= 500 ? 'warning' : status >= 400 || duration_ms >= SLOW_MS ? 'info' : 'debug';
		requests[level]('request', { method, route, status, duration_ms });
	};

	return current.run(event, async () => {
		try {
			const response = await answer();
			done(response.status);
			return response;
		} catch (e) {
			done(isHttpError(e) || isRedirect(e) ? e.status : 500);
			throw e;
		}
	});
}

/** Logs an error nothing handled, unless it's only that the browser left. */
export function unexpected(event: RequestEvent, error: unknown) {
	if (event.request.signal.aborted) return;
	const cause = error instanceof Error ? error : new Error(String(error));
	current.run(event, () =>
		requests.error('unexpected error', {
			route: event.route.id ?? '(none)',
			error_type: cause.name,
			traceback: tracebackOf(cause)
		})
	);
}

/** Logs outside of any request, from work that one happened to start. */
export const outside = (log: () => void) => current.exit(() => context.with(ROOT_CONTEXT, log));

/** Whether spans are sent to a collector, by the standard variables. */
export function exportsTraces() {
	const { env } = process;
	return (
		!!(env.OTEL_EXPORTER_OTLP_ENDPOINT || env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT) &&
		env.OTEL_SDK_DISABLED?.toLowerCase() !== 'true' &&
		env.OTEL_TRACES_EXPORTER !== 'none'
	);
}

/** Calls that fail now: logged when they start to and when they work again, not each time. */
const failing = new Set<string>();

function record(peer: string, call: string, problem?: Fields) {
	if (!problem) {
		if (failing.delete(call)) calls.info('a service answers again', { peer });
	} else {
		calls[failing.has(call) ? 'debug' : 'warning']("a service can't be reached", {
			peer,
			...problem
		});
		failing.add(call);
	}
}

/**
 * `fetch` from another service, in a span of its own and logged if it can't be reached. Flock's
 * API gets the trace too, exported or not, so that both services' lines share its id.
 */
export function call(peer: 'flock-api' | 'canopy', url: string, init: RequestInit = {}) {
	const method = init.method ?? 'GET';
	const attributes = { 'http.request.method': method, 'peer.service': peer };
	return trace
		.getTracer('flock-ui')
		.startActiveSpan(`${peer} ${method}`, { kind: SpanKind.CLIENT, attributes }, async (span) => {
			// Canopy's few paths fail separately, and its refusals are in no log of Flock's.
			const key = peer === 'canopy' ? url.replace(/\?.*/s, '') : peer;
			try {
				const res = await fetch(url, peer === 'flock-api' ? traced(init) : init);
				span.setAttribute('http.response.status_code', res.status);
				if (res.status >= 500) span.setStatus({ code: SpanStatusCode.ERROR });
				record(peer, key, peer === 'canopy' && !res.ok ? { status: res.status } : undefined);
				return res;
			} catch (e) {
				const error = e instanceof Error ? e : new Error(String(e));
				span.setAttribute('error.type', causeOf(error).name);
				span.setStatus({ code: SpanStatusCode.ERROR });
				// Aborted: the browser left. A timeout has a name of its own.
				if (error.name !== 'AbortError') record(peer, key, { error });
				throw e;
			} finally {
				span.end();
			}
		});
}

function traced(init: RequestInit): RequestInit {
	const span = trace.getActiveSpan()?.spanContext();
	if (!span || !isSpanContextValid(span)) return init;
	const headers = new Headers(init.headers);
	// Not exporting here says nothing about the API, which would drop a trace marked unsampled.
	const flags = exportsTraces() ? span.traceFlags : 1;
	headers.set('traceparent', `00-${span.traceId}-${span.spanId}-0${flags}`);
	return { ...init, headers };
}

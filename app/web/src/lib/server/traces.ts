import { context, SpanKind, trace, type Attributes } from '@opentelemetry/api';
import { AsyncLocalStorageContextManager } from '@opentelemetry/context-async-hooks';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-proto';
import {
	defaultResource,
	detectResources,
	resourceAttributesEnvDetector,
	resourceFromAttributes,
	serviceNameEnvDetector
} from '@opentelemetry/resources';
import {
	AlwaysOffSampler,
	AlwaysOnSampler,
	BatchSpanProcessor,
	ParentBasedSampler,
	TraceIdRatioBasedSampler,
	TracerProvider,
	type ReadableSpan
} from '@opentelemetry/sdk-trace';
import { exportsTraces, logger, outside } from './telemetry.ts';

/** Sends SvelteKit's spans, and those of `telemetry.ts`, to a collector over OTLP (052). */

const log = logger('flock-ui.traces');

/**
 * The attributes that are sent. SvelteKit also records each request's URL, where redirects go and
 * the text of errors, which can hold an invitation's token or an email.
 */
const SENT =
	/^(http\.(route|request\.method|response\..+)|peer\.service|error\.type|sveltekit\.(is_.+|load\.(node_id|node_type|environment)|form_action\.name|.+\.result\.(type|status)))$/;

/** `span` without anything a visitor or an error wrote. */
export function clean(span: ReadableSpan): ReadableSpan {
	const attributes: Attributes = Object.fromEntries(
		Object.entries(span.attributes).filter(([name]) => SENT.test(name))
	);
	// SvelteKit's only events are exceptions: their type is kept, and their text is in the logs.
	const type = span.events[0]?.attributes?.['exception.type'];
	if (type) attributes['error.type'] = type;
	const served = !span.parentSpanContext && span.kind === SpanKind.INTERNAL;
	return Object.create(span, {
		kind: { value: served ? SpanKind.SERVER : span.kind },
		attributes: { value: attributes },
		events: { value: [] },
		status: { value: { code: span.status.code } }
	});
}

class CleanExporter extends OTLPTraceExporter {
	#failing = false;

	override export(spans: ReadableSpan[], done: Parameters<OTLPTraceExporter['export']>[1]) {
		super.export(spans.map(clean), (result) => {
			const failed = result.code !== 0;
			outside(() => {
				if (failed && !this.#failing)
					log.warning("traces can't be exported, dropping them", { error: result.error });
				if (!failed && this.#failing) log.info('traces are exported again');
			});
			this.#failing = failed;
			done(result);
		});
	}
}

/** A number from the environment; undefined, for the default, when it isn't one. */
const number = (name: string) => Number(process.env[name]) || undefined;

/** The sampler of `OTEL_TRACES_SAMPLER`. Every request starts a trace, so its parent never decides. */
function sampler() {
	const name = process.env.OTEL_TRACES_SAMPLER ?? '';
	if (name.endsWith('always_off')) return new AlwaysOffSampler();
	const ratio = Number(process.env.OTEL_TRACES_SAMPLER_ARG ?? 1);
	return new ParentBasedSampler({
		root: name.endsWith('traceidratio')
			? new TraceIdRatioBasedSampler(ratio)
			: new AlwaysOnSampler()
	});
}

function createProvider() {
	// The SDK itself reads only the exporter's variables and those of the resource.
	if (!exportsTraces()) return new TracerProvider({ sampler: new AlwaysOffSampler() });
	const processor = new BatchSpanProcessor({
		exporter: new CleanExporter(),
		scheduledDelayMillis: number('OTEL_BSP_SCHEDULE_DELAY'),
		exportTimeoutMillis: number('OTEL_BSP_EXPORT_TIMEOUT'),
		maxQueueSize: number('OTEL_BSP_MAX_QUEUE_SIZE'),
		maxExportBatchSize: number('OTEL_BSP_MAX_EXPORT_BATCH_SIZE')
	});
	return new TracerProvider({
		sampler: sampler(),
		spanProcessors: [processor],
		resource: defaultResource()
			.merge(resourceFromAttributes({ 'service.name': 'flock-ui' }))
			.merge(
				detectResources({ detectors: [resourceAttributesEnvDetector, serviceNameEnvDetector] })
			)
	});
}

/** How long the last spans may hold up a shutdown. */
const FLUSH_MS = 5000;

/**
 * Starts tracing, before the rest of the server loads. Without a collector nothing is recorded,
 * but each request still has a trace id, for its lines and those of Flock's API. No propagator is
 * set, so a visitor can't choose the trace their request belongs to.
 */
export function configureTracing() {
	// Compose passes the ones that aren't set as ''.
	for (const [name, value] of Object.entries(process.env))
		if (name.startsWith('OTEL_') && !value) delete process.env[name];
	context.setGlobalContextManager(new AsyncLocalStorageContextManager());
	const provider = createProvider();
	trace.setGlobalTracerProvider(provider);

	// At once too: open event streams can delay the shutdown past the time a container has to stop.
	process.once('SIGTERM', () => void provider.forceFlush().catch(() => {}));
	// Emitted by adapter-node when every connection is closed.
	process.once('sveltekit:shutdown', async () => {
		// Only a collector that hangs is cut off: otherwise the last lines are written first.
		const late = setTimeout(() => process.exit(), FLUSH_MS);
		await provider.shutdown().catch(() => {});
		clearTimeout(late);
	});
}

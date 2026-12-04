import type { MetricStream } from '#lib/types.ts';

type Batch = (metrics: number[], rows: number[], stream: MetricStream) => Promise<void>;

/** Coverage belongs to a (metric, run) pair, including reads that returned no points. */
export class ProjectCurves {
	#failed = new Set<number>();
	#reading = new Set<number>();
	#foreground = new Set<number>();
	#background: readonly number[] = [];
	#rows: readonly number[] = [];
	#frame = 0;
	#warming = false;

	constructor(
		private count: number,
		private stream: (m: number) => MetricStream,
		private read: Batch,
		private settled: () => void,
		private signal: AbortSignal,
		private done = new Set<number>()
	) {}

	state(metrics: readonly number[], rows: readonly number[]) {
		let failed = false;
		for (const m of metrics)
			for (const row of rows) {
				const pair = m * this.count + row;
				if (this.done.has(pair)) continue;
				if (!this.#failed.has(pair)) return 'loading';
				failed = true;
			}
		return failed ? 'failed' : 'ready';
	}

	show(metrics: readonly number[], rows: readonly number[]) {
		this.#rows = rows;
		for (const m of metrics) {
			this.#foreground.add(m);
			for (const r of rows) this.#failed.delete(m * this.count + r);
		}
		this.#schedule();
	}

	warm(metrics: readonly number[], rows: readonly number[]) {
		this.#background = metrics;
		this.#rows = rows;
		this.#schedule();
	}

	#schedule() {
		if (this.#frame || this.signal.aborted) return;
		this.#frame = requestAnimationFrame(() => {
			this.#frame = 0;
			if (this.signal.aborted) return;
			if (this.#next(this.#foreground, false)) return;
			if (!this.#warming) this.#next(this.#background, true);
		});
	}

	#next(wanted: Iterable<number>, background: boolean) {
		const metrics: number[] = [];
		let rows: number[] = [];
		let stream: MetricStream = 'history';
		for (const m of wanted) {
			const missing = this.#rows.filter((r) => {
				const pair = m * this.count + r;
				return !this.done.has(pair) && !this.#reading.has(pair) && !this.#failed.has(pair);
			});
			if (!missing.length) {
				if (!background) this.#foreground.delete(m);
				continue;
			}
			if (
				metrics.length &&
				(this.stream(m) !== stream ||
					rows.length !== missing.length ||
					!rows.every((r, i) => r === missing[i]))
			)
				continue;
			stream = this.stream(m);
			rows = missing;
			metrics.push(m);
			if (!background) this.#foreground.delete(m);
			if (metrics.length === 8) break;
		}
		if (!metrics.length) return false;
		const pairs = metrics.flatMap((m) => rows.map((r) => m * this.count + r));
		for (const pair of pairs) this.#reading.add(pair);
		if (background) this.#warming = true;
		void this.read(metrics, rows, stream)
			.then(
				() => {
					if (!this.signal.aborted) for (const pair of pairs) this.done.add(pair);
				},
				() => {
					for (const pair of pairs) this.#failed.add(pair);
				}
			)
			.finally(() => {
				if (background) this.#warming = false;
				for (const pair of pairs) this.#reading.delete(pair);
				if (!this.signal.aborted) {
					this.settled();
					this.#schedule();
				}
			});
		return true;
	}
}

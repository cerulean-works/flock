/**
 * W&B-style charts for the system metrics wandb samples: one chart per measure, one line per
 * device (GPU, core, disk), titled as the W&B web app titles them.
 *
 * Keys are wandb's (`symon/src/*.rs`, `core/internal/leet/systemmetrics.go`, and the System
 * Metrics reference in wandb/docs); titles and legend labels follow the W&B workspace.
 */
import { t, type MessageKey } from '#lib/i18n/index.ts';
import type { MetricFormat } from '#lib/types.ts';

export interface SystemSeries {
	/** The full Flock key, e.g. `system.gpu.0.nvlinkTxBytes`. */
	key: string;
	/** Legend label, as W&B shows it, e.g. `GPU 0 NVLink Tx (bytes)`. */
	label: string;
}

export interface SystemChart {
	/** Stable id for the chart, independent of how many GPUs/disks there are, e.g. `gpu.nvlinkTxBytes`. */
	id: string;
	/** Human-readable chart title, as W&B shows it, e.g. `GPU NVLink Tx Bytes`. */
	title: string;
	/** Coarse group for ordering/nesting: `GPU`, `CPU`, `Memory`, `Disk`, `Network`, `Process`, or `Other`. */
	group: string;
	format: MetricFormat;
	/** Lines in the chart, ordered by device index (numerically: GPU 2 before GPU 10). */
	series: SystemSeries[];
}

/** Chart groups, in display order. `Process` is the run's own process tree (`cpu`, `proc.*`). */
export const SYSTEM_GROUPS = [
	'GPU',
	'CPU',
	'Memory',
	'Disk',
	'Network',
	'Process',
	'Other'
] as const;
export type SystemGroup = (typeof SYSTEM_GROUPS)[number];

interface ChartDef {
	id: string;
	/** Read as the charts are made, in the reader's language. */
	title: () => string;
	group: SystemGroup;
	format: MetricFormat;
}

interface Measure {
	chart: ChartDef;
	/** The legend label for a device (a GPU index, a disk path); `''` for single-series keys. */
	label: (device: string) => string;
	/** Orders the series of one device, as read before write. */
	sub: number;
}

/** Known charts, in W&B's display order within each group. */
const KNOWN: ChartDef[] = [];
/** Measures by key pattern: the key itself, `gpu.#.temp` for indexed keys, `disk.*.usageGB` for paths. */
const MEASURES = new Map<string, Measure>();

function define(
	id: string,
	title: () => string,
	group: SystemGroup,
	format: MetricFormat,
	series: [pattern: string, label: (device: string) => string][]
) {
	const chart = { id, title, group, format };
	KNOWN.push(chart);
	series.forEach(([pattern, label], sub) => MEASURES.set(pattern, { chart, label, sub }));
}

/** A single-series chart for one key. */
const single = (key: string, title: () => string, group: SystemGroup, format: MetricFormat) =>
	define(key, title, group, format, [[key, title]]);

type GpuMessage = Extract<MessageKey, `charts.gpu${string}`>;

/** Per-GPU measures: metric, chart title, format, and the legend label where it isn't the title. */
const GPU: [metric: string, title: GpuMessage, format: MetricFormat, label?: GpuMessage][] = [
	['gpu', 'charts.gpuUtilization', 'pct'],
	['temp', 'charts.gpuTemperature', 'num'],
	['powerWatts', 'charts.gpuPower', 'num'],
	['powerPercent', 'charts.gpuPowerPercent', 'pct'],
	['enforcedPowerLimitWatts', 'charts.gpuPowerLimit', 'num'],
	['smClock', 'charts.gpuSmClock', 'int', 'charts.gpuSmClockShort'],
	['memoryClock', 'charts.gpuMemoryClock', 'int'],
	['graphicsClock', 'charts.gpuGraphicsClock', 'int'],
	['freq', 'charts.gpuFrequency', 'int'],
	['memoryAllocatedBytes', 'charts.gpuMemoryAllocated', 'bytes'],
	['memoryAllocated', 'charts.gpuMemoryAllocatedPercent', 'pct'],
	['memoryUsed', 'charts.gpuMemoryUsed', 'bytes'],
	['memoryUsedBytes', 'charts.gpuMemoryUsed', 'bytes'],
	['memory', 'charts.gpuMemoryTime', 'pct'],
	['memoryReadWriteActivity', 'charts.gpuMemoryActivity', 'pct'],
	['memoryOverDrive', 'charts.gpuMemoryOverDrive', 'pct'],
	['correctedMemoryErrors', 'charts.gpuCorrectedErrors', 'int'],
	['uncorrectedMemoryErrors', 'charts.gpuUncorrectedErrors', 'int'],
	['encoderUtilization', 'charts.gpuEncoder', 'pct'],
	['fanSpeed', 'charts.gpuFan', 'pct'],
	['energyJoules', 'charts.gpuEnergy', 'si'],
	['recoveryCount', 'charts.gpuRecoveries', 'int'],
	['pcieLinkGen', 'charts.gpuPcieGen', 'int'],
	['maxPcieLinkGen', 'charts.gpuMaxPcieGen', 'int'],
	['pcieLinkSpeed', 'charts.gpuPcieSpeed', 'si'],
	['pcieLinkWidth', 'charts.gpuPcieWidth', 'int'],
	['maxPcieLinkWidth', 'charts.gpuMaxPcieWidth', 'int'],
	// NVML GPM / DCGM profiling metrics: titles from the key, as W&B derives them.
	['pcieTxBytes', 'charts.gpuPcieTx', 'bytes'],
	['pcieRxBytes', 'charts.gpuPcieRx', 'bytes'],
	['nvlinkTxBytes', 'charts.gpuNvlinkTx', 'bytes'],
	['nvlinkRxBytes', 'charts.gpuNvlinkRx', 'bytes'],
	['smActive', 'charts.gpuSm', 'pct', 'charts.gpuSmPercent'],
	['smOccupancy', 'charts.gpuSmOccupancy', 'pct', 'charts.gpuSmOccupancyPercent'],
	['dramActive', 'charts.gpuDram', 'pct', 'charts.gpuDramPercent'],
	['pipeTensorActive', 'charts.gpuTensor', 'pct', 'charts.gpuTensorPercent'],
	['pipeTensorHmmaActive', 'charts.gpuTensorHmma', 'pct', 'charts.gpuTensorHmmaPercent'],
	['pipeFp64Active', 'charts.gpuFp64', 'pct', 'charts.gpuFp64Percent'],
	['pipeFp32Active', 'charts.gpuFp32', 'pct', 'charts.gpuFp32Percent'],
	['pipeFp16Active', 'charts.gpuFp16', 'pct', 'charts.gpuFp16Percent']
];

/** Other spellings of GPU metrics (the reference docs spell this one so). */
const GPU_ALIASES: Record<string, string> = { unCorrectedMemoryErrors: 'uncorrectedMemoryErrors' };

/** Indexed key families (`{family}.{i}.{metric}`): legend name and group. */
const FAMILIES: Record<string, { name: string; group: SystemGroup }> = {
	gpu: { name: 'GPU', group: 'GPU' },
	'gpu.process': { name: 'Process GPU', group: 'GPU' },
	cpu: { name: 'CPU', group: 'CPU' },
	tpu: { name: 'TPU', group: 'Other' },
	trn: { name: 'NeuronCore', group: 'Other' }
};

// Charts sharing a title (`memoryUsed`, `memoryUsedBytes`) share a chart.
for (const family of ['gpu', 'gpu.process']) {
	const byTitle = new Map<GpuMessage, ChartDef>();
	const named = (gpu: string) => (family === 'gpu' ? gpu : t('charts.processGpu', { gpu }));
	for (const [metric, title, format, label = title] of GPU) {
		const pattern = `${family}.#.${metric}`;
		const legend = (d: string) => t(label, { gpu: named(`GPU ${d}`) });
		const shared = byTitle.get(title);
		if (shared) {
			MEASURES.set(pattern, { chart: shared, label: legend, sub: 0 });
			continue;
		}
		define(`${family}.${metric}`, () => t(title, { gpu: named('GPU') }), 'GPU', format, [
			[pattern, legend]
		]);
		byTitle.set(title, KNOWN[KNOWN.length - 1]);
	}
}

define('cpu.cpu_percent', () => t('charts.cpuCores'), 'CPU', 'pct', [
	['cpu.#.cpu_percent', (d) => t('charts.cpuCore', { core: d })]
]);
single('cpu.pcpu_percent', () => t('charts.pCores'), 'CPU', 'pct');
single('cpu.ecpu_percent', () => t('charts.eCores'), 'CPU', 'pct');
single('cpu.pcpu_freq', () => t('charts.pCoreFrequency'), 'CPU', 'int');
single('cpu.ecpu_freq', () => t('charts.eCoreFrequency'), 'CPU', 'int');
single('cpu.avg_temp', () => t('charts.cpuTemperature'), 'CPU', 'num');
single('cpu.powerWatts', () => t('charts.cpuPower'), 'CPU', 'num');

// `memory` is what wandb logged before `memory_percent`.
define('memory_percent', () => t('charts.memoryUtilization'), 'Memory', 'pct', [
	['memory_percent', () => t('charts.memoryUtilization')],
	['memory', () => t('charts.memoryUtilization')]
]);
single('memory.used', () => t('charts.memoryUsed'), 'Memory', 'bytes');
single('memory.used_percent', () => t('charts.memoryUsedPercent'), 'Memory', 'pct');
single('swap.used', () => t('charts.swapUsed'), 'Memory', 'bytes');
single('swap.used_percent', () => t('charts.swapUsedPercent'), 'Memory', 'pct');

// `disk` is what wandb logged before per-path usage.
define('disk.usagePercent', () => t('charts.diskUtilization'), 'Disk', 'pct', [
	['disk', () => t('charts.diskUtilization')],
	['disk.*.usagePercent', (d) => t('charts.diskUtilizationOf', { disk: d })]
]);
define('disk.usageGB', () => t('charts.diskSpace'), 'Disk', 'gb', [
	['disk.*.usageGB', (d) => t('charts.diskSpaceOf', { disk: d })]
]);
define('disk.io', () => t('charts.diskIo'), 'Disk', 'mb', [
	['disk.in', () => t('charts.diskRead')],
	['disk.out', () => t('charts.diskWrite')],
	['disk.*.in', (d) => t('charts.diskReadOf', { disk: d })],
	['disk.*.out', (d) => t('charts.diskWriteOf', { disk: d })]
]);
define('disk.ioRate', () => t('charts.diskIoRate'), 'Disk', 'bytes/s', [
	['disk.*.readBps', (d) => t('charts.diskReadOf', { disk: d })],
	['disk.*.writeBps', (d) => t('charts.diskWriteOf', { disk: d })]
]);

define('network.traffic', () => t('charts.networkTraffic'), 'Network', 'bytes', [
	['network.recv', () => t('charts.networkReceived')],
	['network.sent', () => t('charts.networkSent')]
]);
define('network.rate', () => t('charts.networkRate'), 'Network', 'bytes/s', [
	['network.recvBps', () => t('charts.networkReceived')],
	['network.sentBps', () => t('charts.networkSent')]
]);
single('network.tcpRetransmits', () => t('charts.tcpRetransmits'), 'Network', 'int');

single('cpu', () => t('charts.processCpu'), 'Process', 'pct');
single('proc.cpu.threads', () => t('charts.processThreads'), 'Process', 'int');
single('proc.cpu.throttledPercent', () => t('charts.processThrottled'), 'Process', 'pct');
single('proc.memory.rssMB', () => t('charts.processMemory'), 'Process', 'mb');
single('proc.memory.percent', () => t('charts.processMemoryPercent'), 'Process', 'pct');
single('proc.memory.availableMB', () => t('charts.processMemoryAvailable'), 'Process', 'mb');
single('proc.memory.oomKills', () => t('charts.processOomKills'), 'Process', 'int');
single('wandb.cpu', () => t('charts.wandbCpu'), 'Process', 'pct');
single('wandb.memory.rssMB', () => t('charts.wandbMemory'), 'Process', 'mb');

single('system.powerWatts', () => t('charts.systemPower'), 'Other', 'num');
single('ane.power', () => t('charts.anePower'), 'Other', 'num');
for (const [metric, title, format] of [
	['tensorcoreUtilization', 'charts.tpuTensorCore', 'pct'],
	['dutyCycle', 'charts.tpuDutyCycle', 'pct'],
	['hbmCapacityUsage', 'charts.tpuHbmUsage', 'bytes'],
	['hbmCapacityTotal', 'charts.tpuHbmCapacity', 'bytes']
] as const)
	define(`tpu.${metric}`, () => t(title, { tpu: 'TPU' }), 'Other', format, [
		[`tpu.#.${metric}`, (d) => t(title, { tpu: `TPU ${d}` })]
	]);
define('trn.neuroncore_utilization', () => t('charts.neuronCores'), 'Other', 'pct', [
	['trn.#.neuroncore_utilization', (d) => t('charts.neuronCore', { core: d })]
]);

const RANK = new Map(KNOWN.map((c, i) => [c.id, i]));

const WORDS: Record<string, string> = {
	ane: 'ANE',
	cpu: 'CPU',
	dcn: 'DCN',
	dram: 'DRAM',
	e2e: 'E2E',
	ecc: 'ECC',
	gb: 'GB',
	gib: 'GiB',
	gpu: 'GPU',
	grpc: 'gRPC',
	hbm: 'HBM',
	hlo: 'HLO',
	hmma: 'HMMA',
	ici: 'ICI',
	io: 'I/O',
	ipu: 'IPU',
	mb: 'MB',
	mhz: 'MHz',
	mib: 'MiB',
	nvlink: 'NVLink',
	oom: 'OOM',
	pcie: 'PCIe',
	rss: 'RSS',
	rtt: 'RTT',
	sm: 'SM',
	tcp: 'TCP',
	tpu: 'TPU',
	trn: 'TRN',
	wandb: 'W&B'
};

/** A key, or part of one, as words: `pipeFp16Active` → `Pipe FP16 Active`, `cpu_percent` → `CPU Percent`. */
export function humanize(s: string): string {
	return s
		.replace(/([a-z0-9])([A-Z])/g, '$1 $2')
		.replace(/([A-Z])([A-Z][a-z])/g, '$1 $2')
		.split(/[\s._/-]+/)
		.filter(Boolean)
		.map((w) => {
			const known = WORDS[w.toLowerCase()];
			if (known) return known;
			if (/^fp\d+$/i.test(w)) return w.toUpperCase();
			return w[0].toUpperCase() + w.slice(1);
		})
		.join(' ');
}

/** A format for a key nothing describes. */
function guessFormat(metric: string): MetricFormat {
	if (/percent|utili[sz]ation/i.test(metric)) return 'pct';
	if (/bytes$/i.test(metric)) return 'bytes';
	if (/Bps$/.test(metric)) return 'bytes/s';
	if (/MB$/.test(metric)) return 'mb';
	if (/GB$/.test(metric)) return 'gb';
	return 'num';
}

const GROUP_OF: Record<string, SystemGroup> = {
	gpu: 'GPU',
	cpu: 'CPU',
	memory: 'Memory',
	swap: 'Memory',
	disk: 'Disk',
	network: 'Network',
	proc: 'Process'
};

/**
 * A measure for a key nothing describes, still one chart per measure across devices. Its name is
 * the key's own words, so it reads the same in every language.
 */
function unknown(
	id: string,
	title: string,
	group: SystemGroup,
	metric: string,
	label: (device: string) => string
): Measure {
	// Never merge into a known chart that happens to have this id.
	if (RANK.has(id)) id = `key:${id}`;
	return { chart: { id, title: () => title, group, format: guessFormat(metric) }, label, sub: 0 };
}

interface Parsed {
	measure: Measure;
	device: string;
	/** The node of a shared-mode run (`gpu.0.gpu/l:node-1`), or `''`. */
	node: string;
}

/** What chart a key belongs to; keys may carry Flock's `system.` prefix or not. */
function parse(key: string): Parsed {
	let k = key.replace(/^system[./]/, '');
	let node = '';
	const l = k.indexOf('/l:');
	if (l > 0) {
		node = k.slice(l + 3);
		k = k.slice(0, l);
	}
	const known = MEASURES.get(k);
	if (known) return { measure: known, device: '', node };

	let m = /^gpu\.process\.(\d+)\.(.+)$/.exec(k);
	if (m) return indexed('gpu.process', m[1], m[2], node);

	m = /^disk\.(.+)\.([A-Za-z]+)$/.exec(k);
	if (m) {
		const [, path, metric] = m;
		const measure =
			MEASURES.get(`disk.*.${metric}`) ??
			unknown(
				`disk.${metric}`,
				`Disk ${humanize(metric)}`,
				'Disk',
				metric,
				(d) => `Disk ${d} ${humanize(metric)}`
			);
		return { measure, device: path, node };
	}

	m = /^([A-Za-z]+)\.(\d+)\.(.+)$/.exec(k);
	if (m) return indexed(m[1], m[2], m[3], node);

	// TPU distributions: `tpu.hloExecTiming.{label}.{stat}Us`, one chart per measure.
	m = /^tpu\.([^.]+)\.(.+)$/.exec(k);
	if (m) {
		const [, metric, rest] = m;
		const title = `TPU ${humanize(metric)}`;
		const label = rest.replaceAll('.', ' ');
		return {
			measure: unknown(`tpu.${metric}`, title, 'Other', metric, () => label),
			device: rest,
			node
		};
	}

	const title = humanize(k);
	const group = GROUP_OF[k.split('.')[0]] ?? 'Other';
	return { measure: unknown(k, title, group, k, () => title), device: '', node };
}

function indexed(family: string, device: string, metric: string, node: string): Parsed {
	if (family.startsWith('gpu')) metric = GPU_ALIASES[metric] ?? metric;
	const known = MEASURES.get(`${family}.#.${metric}`);
	if (known) return { measure: known, device, node };
	const name = FAMILIES[family]?.name ?? family.toUpperCase();
	const group = FAMILIES[family]?.group ?? 'Other';
	const words = humanize(metric);
	const measure = unknown(
		`${family}.${metric}`,
		`${name} ${words}`,
		group,
		metric,
		(d) => `${name} ${d} ${words}`
	);
	return { measure, device, node };
}

const collator = new Intl.Collator('en', { numeric: true });

/** Group a run/project's system metric keys into W&B-style charts, in W&B's display order. */
export function systemCharts(keys: readonly string[]): SystemChart[] {
	const charts = new Map<string, { def: ChartDef; series: (SystemSeries & Parsed)[] }>();
	for (const key of new Set(keys)) {
		const p = parse(key);
		const { chart } = p.measure;
		let entry = charts.get(chart.id);
		if (!entry) charts.set(chart.id, (entry = { def: chart, series: [] }));
		const label = p.measure.label(p.device);
		entry.series.push({ ...p, key, label: p.node ? `${label} (${p.node})` : label });
	}
	const group = (c: ChartDef) => SYSTEM_GROUPS.indexOf(c.group);
	const rank = (c: ChartDef) => RANK.get(c.id) ?? Infinity;
	return [...charts.values()]
		.sort(
			(a, b) =>
				group(a.def) - group(b.def) ||
				rank(a.def) - rank(b.def) ||
				collator.compare(a.def.title(), b.def.title()) ||
				(a.def.id < b.def.id ? -1 : a.def.id > b.def.id ? 1 : 0)
		)
		.map(({ def, series }) => ({
			...def,
			title: def.title(),
			series: series
				.sort(
					(a, b) =>
						collator.compare(a.node, b.node) ||
						collator.compare(a.device, b.device) ||
						a.measure.sub - b.measure.sub ||
						(a.key < b.key ? -1 : a.key > b.key ? 1 : 0)
				)
				.map(({ key, label }) => ({ key, label }))
		}));
}

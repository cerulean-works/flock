import { projectUrl } from '#lib/data/cache.ts';
import { pairCurveParams } from '#lib/data/run.ts';
import type { RunDetail } from '#lib/types.ts';
import { base64ToBytes } from '#lib/utils.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = ({ data, fetch }) => {
	const { curves: inline, ...detail } = data;
	if (!data.a || !data.b) return { ...detail, curves: null };
	const params = pairCurveParams(data.a, data.b);
	const read = async (run: RunDetail) => {
		const path = `${projectUrl(run.entity, run.project)}/runs/${encodeURIComponent(run.id)}`;
		const res = await fetch(`${path}/curves?${params}`);
		return res.ok ? res.arrayBuffer() : null;
	};
	const bodies = inline
		? inline.then((pair) => pair.map((b64) => (b64 === null ? null : base64ToBytes(b64).buffer)))
		: Promise.all([read(data.a).catch(() => null), read(data.b).catch(() => null)]);
	return { ...detail, curves: bodies.then(([a, b]) => ({ a: { history: a }, b: { history: b } })) };
};

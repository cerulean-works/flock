// PROTOTYPE (design gate): threads kept in this process. Replaced by the relay to the API.
import { json } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
const now = () => Date.now() / 1000;
const P = {
	me: { id: 1, name: 'Harry Chang', avatar_url: null },
	ak: { id: 2, name: 'Andrew Kuo', avatar_url: null },
	guest: { id: 3, name: 'mei-lin', avatar_url: null }
};
let next = 1;
const c = (author: object, body: string, ago: number) => ({ id: next++, author, body, created_at: now() - ago, can_delete: author === P.me });
const step = (run: string, metric: string, s: number) => ({ kind: 'step', run, metric, step: s });
const th = (page: string, element: string, point: object | null, run_name: string | null, comments: object[], more = {}) => ({
	id: next++, anchor: { page, element, point }, run_name, detached: false, resolved: false, can_resolve: true, comments, ...more
});
const threads: any[] = [
	th('runs', 'panel/train/loss', step('w2-synth', 'train/loss', 6200), 'canary-w2-synth', [
		c(P.guest, 'What happens here? The loss jumps and then recovers within a few hundred steps.', 9200),
		c(P.ak, 'A data shard boundary: the synthetic share goes from 10% to 30% at step 6,000.', 5400)
	]),
	th('runs', 'panel/eval/bpb', step('w2-web', 'eval/bpb', 8000), 'canary-w2-web', [c(P.guest, 'Is this scored on the same held-out set as the paper’s Table 2?', 3000)]),
	th('runs', 'runs', { kind: 'run', run: 'w1-base' }, 'canary-w1-base', [c(P.ak, 'Keep this one as the reference for week 2.', 86000)]),
	th('runs', 'panel/train/grad_norm', step('w1-old', 'train/grad_norm', 900), null, [c(P.guest, 'Why is the gradient norm clipped at 1.0 for this run only?', 260000)], { detached: true }),
	th('runs', 'panel/lr', null, null, [c(P.me, 'Cosine to zero, same for every run.', 400000)], { resolved: true })
];
export const GET: RequestHandler = ({ url }) =>
	json({ threads: threads.filter((x) => x.anchor.page === url.searchParams.get('page')), can_write: !url.searchParams.has('out'), issue_repo: 'cerulean-works/flock' });
export const POST: RequestHandler = async ({ params, request }) => {
	const b = await request.json();
	if (params.op) threads.find((x) => x.id === +params.op!).comments.push(c(P.me, b.body, 0));
	else threads.push({ ...th('', '', null, b.anchor.point?.run ?? null, [c(P.me, b.body, 0)]), anchor: b.anchor });
	return json({});
};
export const PATCH: RequestHandler = async ({ params, request }) => {
	Object.assign(threads.find((x) => x.id === +params.op!), await request.json());
	return json({});
};
export const DELETE: RequestHandler = ({ params }) => {
	const [a, b] = params.op!.split('/').map(Number);
	const x = threads.find((y) => y.id === a);
	x.comments = x.comments.filter((y: any) => y.id !== b);
	if (!x.comments.length) threads.splice(threads.indexOf(x), 1);
	return json({});
};

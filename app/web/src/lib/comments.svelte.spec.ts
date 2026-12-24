import { expect, it } from 'vitest';
import { Comments } from './comments.svelte.ts';

it('drops an unfinished comment when a thread is opened', () => {
	const comments = new Comments(() => ({ entity: 'lab', project: 'llm', key: 'runs' }));
	comments.compose('panel/loss', null);
	comments.typed = 'half a thought';
	expect(comments.draft).not.toBeNull();
	comments.show(3);
	expect(comments.draft).toBeNull();
	expect(comments.typed).toBe('');
	expect(comments.open).toBe(3);
});

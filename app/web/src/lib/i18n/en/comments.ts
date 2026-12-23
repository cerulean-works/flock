import { count } from '../plural.ts';

/** Comments on plots, tables and panels. */
export default {
	'comments.title': 'Comments',
	'comments.toggle': 'Comments',
	'comments.toggleHint': 'Comments  ⇧ C',
	'comments.open': 'Open',
	'comments.resolved': 'Resolved',
	'comments.close': 'Close comments',
	'comments.none': 'No open comments',
	'comments.noneHelp':
		'Click a curve, a row or a panel to start one, or Shift-drag over part of a plot.',
	'comments.noneResolved': 'Nothing resolved',
	'comments.add': 'Add a comment',
	'comments.reply': 'Reply',
	'comments.send': 'Comment',
	'comments.resolve': 'Resolve',
	'comments.reopen': 'Reopen',
	'comments.actions': 'Thread actions',
	'comments.copyLink': 'Copy link',
	'comments.copied': 'Link copied',
	'comments.openIssue': 'Open as GitHub issue',
	'comments.delete': 'Delete comment',
	'comments.deletedUser': 'Deleted account',
	'comments.replies': ({ n }: { n: number }) => count(n, 'reply', 'replies'),
	'comments.runsTable': 'Runs table',
	'comments.evalsTable': 'Evals table',
	'comments.suitesTable': 'Suites',
	'comments.tasksTable': 'Tasks',
	'comments.detached': 'No longer on this page',
	'comments.signIn': 'Sign in to comment',
	'comments.by': ({ name }: { name: string }) => `Comment by ${name}`
};

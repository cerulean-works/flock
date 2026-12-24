/**
 * Text in the code that isn't a message, by file: each entry is what `literals` prints for it, a
 * `{}` where a value goes. Add one only for what no reader sees, or what reads the same in every
 * language: a product's name, a code sample, a stored value, an error another file parses.
 */
export const NOT_WORDS: Record<string, string[]> = {
	'env.ts': [
		'Base URL of the Flock, as this server reaches it.',
		'Flock as the wandb SDK on your machines reaches it, shown in setup instructions (default: FLOCK_API_URL).',
		"Canopy (cerulean-works/canopy), as this server reaches it, e.g. on Dokploy's internal network: Home shows its cluster glance, and Home and the org's runs show its NCHC wallet in place of Flock's GPU budget. Unset, Home leaves the cluster out and they show Flock's budget.",
		'Canopy as people open it, for Home to link to its /slurm and /burn pages (default: FLOCK_CANOPY_URL).',
		'A Cloudflare Access service token id for Canopy, when this server reaches it through Access.',
		'The service token secret that goes with FLOCK_CANOPY_ACCESS_ID.',
		"The iService workspace id Canopy's Burn reads (default: Canopy's own default workspace, not its BURN_PROJECT; set it to the same id when the two must match).",
		"Canopy's BURN_API_TOKEN, when it sets one.",
		'What this server logs: debug, info, warning or error (default: info).',
		'How: json, text, or auto for text on a terminal and JSON elsewhere (the default).'
	],
	'hooks.server.ts': ['<link rel="modulepreload" href="/{}">', 'server started', 'server stopped'],
	'lib/components/EvalsTable.svelte': ['BOS'],
	'lib/components/Markdown.svelte': [
		'<div class="code-block"><pre><code class="hljs{}">{}</code></pre>',
		'<button type="button" class="code-copy" aria-label="{}">{}</button></div>\n',
		'<div class="table-scroll">{}</div>\n'
	],
	'lib/components/ResizeHandle.svelte': ['Arrow'],
	'lib/components/RunsTable.svelte': ['500 12px {}'],
	'lib/components/VersionPicker.svelte': ['version {} v{} {} {}'],
	'lib/components/WandbImportFields.svelte': ['https://api.wandb.ai'],
	'lib/components/datasets/CellView.svelte': ['null'],
	'lib/components/datasets/DatasetPicker.svelte': ['flock-datasets'],
	'lib/components/datasets/RowsTab.svelte': ['12px {}', '13px {}', '500 12px {}', '11px {}'],
	'lib/components/datasets/S3AccessDialog.svelte': [
		'import lance',
		'from flock.hub import datasets',
		'Python'
	],
	'lib/components/groups/propose.ts': ['color-mix(in oklab, {} {}%, transparent)'],
	'lib/components/home/CreditsTile.svelte': ['NTD'],
	'lib/components/run/RunResults.svelte': [
		'torch {}, transformers {}, tokenizers {}, datasets {}',
		'Python'
	],
	'lib/components/run/log-view.ts': [
		'Traceback (most recent call last)',
		'a an and are as at by for from in into is it of on or than that the then to was were with'
	],
	'lib/components/shell/Sidebar.svelte': ['Flock'],
	'lib/components/storage/ConnectPanel.svelte': ['Python', 'from flock.hub import s3'],
	'lib/components/storage/ObjectBrowser.svelte': ['Files'],
	'lib/components/storage/ObjectView.svelte': ['S3 URI', 'ETag'],
	'lib/data/snapshot.ts': ['exit code'],
	'lib/data/system-metrics.ts': [
		'Memory',
		'Disk',
		'Network',
		'Process',
		'Other',
		'Disk {}',
		'Disk {} {}'
	],
	'lib/datasets.ts': ['import lance'],
	'lib/groups.ts': ['{} on / off', '{}: {} values', '{} × {} + {} more', '{} run{}'],
	'lib/models.ts': [
		'from flock.hub import models',
		'flock models pull {}{}',
		'flock models push ./model {}/{}',
		'flock models push ./model {} --project {}'
	],
	'lib/palette/runs.svelte.ts': ['Control', 'Shift', 'Alt', 'Meta'],
	'lib/s3.ts': ['api key', 'import boto3', 'from botocore.config import Config'],
	'lib/server/credits.ts': ['Bearer {}'],
	'lib/server/session.ts': ['session refresh refused', 'could not refresh a session'],
	'lib/server/telemetry.ts': [
		'{}\nCaused by {}',
		'unexpected error',
		'a service answers again',
		"a service can't be reached"
	],
	'lib/server/traces.ts': ["traces can't be exported, dropping them", 'traces are exported again'],
	'lib/settings-toc.svelte.ts': ['Home', 'End'],
	'lib/snippets.ts': [
		'import math',
		'import wandb',
		'for step in range(run.config.steps):',
		'import lance',
		'import pyarrow as pa',
		'from flock.hub import datasets',
		'from flock.hub import models',
		'# Load the primary version back on any machine'
	],
	'lib/storage.ts': [
		'txt log md markdown py ipynb yaml yml toml csv tsv jsonl ndjson ini cfg conf sh bash zsh js ts mjs cjs html htm css xml rs go c h cpp hpp java rb sql tex r jl lua env diff patch rst out err',
		'Markdown',
		'Python',
		'Notebook',
		'Parquet',
		'Arrow',
		'Safetensors',
		'Checkpoint',
		'Gzip',
		'Tar',
		'Zip',
		'Zstandard'
	],
	'lib/traces.ts': ['Bitmap'],
	'lib/types.ts': ['Google'],
	'lib/workspace/layout.ts': ['Custom panels'],
	'routes/(app)/+error.svelte': ['· Flock'],
	'routes/(app)/+layout.svelte': ['Flock'],
	'routes/(app)/+page.svelte': ['Flock'],
	'routes/(app)/[entity]/[project]/groups/[group]/+page.ts': ['Not found'],
	'routes/(app)/[entity]/[project]/groups/[group]/edit/+page.ts': ['Not found'],
	'routes/(app)/[entity]/[project]/groups/new/+page.ts': ['Not found'],
	'routes/(app)/account/[section]/+page.server.ts': ['settings page {} not found'],
	'routes/(app)/admin/[section]/+page.server.ts': ['settings page {} not found'],
	'routes/(app)/evals/[org]/+page.server.ts': [
		'leaderboard {} not found',
		'organization {} not found'
	],
	'routes/(app)/evals/[org]/compare/+page.server.ts': ['run not found'],
	'routes/(app)/orgs/[org]/[section]/+page.server.ts': ['settings page {} not found'],
	'routes/(app)/storage/[org]/+page.svelte': ['Flock'],
	'routes/+error.svelte': ['· Flock'],
	'routes/api/projects/[entity]/[project]/groups/[...op]/+server.ts': ['Not found'],
	'routes/api/projects/[entity]/[project]/groups/[group]/workspace/+server.ts': ['Not found'],
	'routes/api/v1/avatars/[digest]/+server.ts': ['No such avatar', 'Flock is not reachable'],
	'routes/device/+page.svelte': ['WDJB-MJHT']
};

import { defineEnvVars } from '@sveltejs/kit/env';

export const variables = defineEnvVars({
	FLOCK_API_URL: {
		description: 'Base URL of the Flock, as this server reaches it.',
		schema: (value) => (value || 'http://127.0.0.1:8080').replace(/\/+$/, '')
	},
	FLOCK_API_PUBLIC_URL: {
		description:
			'Flock as the wandb SDK on your machines reaches it, shown in setup instructions (default: FLOCK_API_URL).',
		schema: (value) => value?.replace(/\/+$/, '') || undefined
	},
	FLOCK_CANOPY_URL: {
		description:
			"Canopy (cerulean-works/canopy), as this server reaches it, e.g. on Dokploy's internal network: Home shows its cluster glance, and Home and the org's runs show its NCHC wallet in place of Flock's GPU budget. Unset, Home leaves the cluster out and they show Flock's budget.",
		schema: (value) => value?.replace(/\/+$/, '') || undefined
	},
	FLOCK_CANOPY_PUBLIC_URL: {
		description:
			'Canopy as people open it, for Home to link to its /slurm and /burn pages (default: FLOCK_CANOPY_URL).',
		schema: (value) => value?.replace(/\/+$/, '') || undefined
	},
	FLOCK_CANOPY_ACCESS_ID: {
		description:
			'A Cloudflare Access service token id for Canopy, when this server reaches it through Access.',
		schema: (value) => value || undefined
	},
	FLOCK_CANOPY_ACCESS_SECRET: {
		description: 'The service token secret that goes with FLOCK_CANOPY_ACCESS_ID.',
		schema: (value) => value || undefined
	},
	FLOCK_CANOPY_BURN_PROJECT: {
		description:
			"The iService workspace id Canopy's Burn reads (default: Canopy's own default workspace, not its BURN_PROJECT; set it to the same id when the two must match).",
		schema: (value) => value || undefined
	},
	FLOCK_CANOPY_BURN_TOKEN: {
		description: "Canopy's BURN_API_TOKEN, when it sets one.",
		schema: (value) => value || undefined
	},
	FLOCK_LOG_LEVEL: {
		description: 'What this server logs: debug, info, warning or error (default: info).',
		schema: (value) => value?.toLowerCase() || 'info'
	},
	FLOCK_LOG_FORMAT: {
		description:
			'How: json, text, or auto for text on a terminal and JSON elsewhere (the default).',
		schema: (value) => value?.toLowerCase() || 'auto'
	}
});

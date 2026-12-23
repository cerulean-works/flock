import charts from './charts.ts';
import comments from './comments.ts';
import common from './common.ts';
import datasets from './datasets.ts';
import evals from './evals.ts';
import groups from './groups.ts';
import models from './models.ts';
import runs from './runs.ts';
import settings from './settings.ts';
import shell from './shell.ts';

/** The interface in English. Its keys and what they take are what every other language must have. */
const en = {
	...charts,
	...comments,
	...common,
	...datasets,
	...evals,
	...groups,
	...models,
	...runs,
	...settings,
	...shell
};

export type Messages = typeof en;
export default en;

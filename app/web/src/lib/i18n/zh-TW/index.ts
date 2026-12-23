import type { Messages } from '../en/index.ts';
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

/** The interface in Traditional Chinese, as written in Taiwan. */
const zhTW: Messages = {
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

export default zhTW;

import { count } from '../plural.ts';

/** The org's leaderboards and comparisons, a run's eval results and the project's Evals table. */
export default {
	// Names several places share.
	'evals.leaderboard': 'Leaderboard',
	'evals.compare': 'Compare',
	'evals.flockResponded': ({ status }: { status: number }) => `Flock responded ${status}`,
	'evals.notFound': 'Not found',
	'evals.select': ({ name }: { name: string }) => `Select ${name}`,
	'evals.otherSettings': 'Other settings',
	'evals.otherSettingsHint': ({ settings }: { settings: string }) =>
		`Scored with another ${settings} than most runs: not ranked`,
	'evals.suite': 'Suite',
	'evals.suites': 'Suites',
	'evals.task': 'Task',
	'evals.tasks': 'Tasks',
	'evals.items': 'Items',
	'evals.docs': 'Docs',
	'evals.score': 'Score',
	'evals.model': 'Model',
	// lib/evals.ts
	'evals.wrong': 'Wrong',
	'evals.right': 'Right',
	'evals.all': 'All',
	'evals.sourceUnavailable': 'Source unavailable',
	// EvalsTable
	'evals.instruct': 'Instruct',
	'evals.instructHint': 'Instruction-tuned: scored with the same raw prompts, no chat template',
	'evals.bosHint': 'Scored with a BOS token, as its model family asks',
	'evals.noSuiteScores':
		'No run on this page has a suite score. Eval runs logged with <code>flock eval log</code> show here, one row each.',
	'evals.suiteCount': ({ n }: { n: number }) => count(n, 'suite'),
	'evals.meanOfSuites': ({ suites, runs }: { suites: number; runs: number }) =>
		`A convenience order: the mean of a run's ranks over the ${suites} top suites shown, accuracy and bits per byte alike, among the ${runs} runs on this page scored alike; 1 is best. No result rests on it.`,
	// SuiteTable
	'evals.accuracy': 'accuracy',
	'evals.bitsPerByte': 'bits per byte',
	'evals.lossPerToken': 'loss per token',
	'evals.perplexity': 'perplexity',
	'evals.scaleUnknown': 'scale unknown',
	'evals.meanRank': 'Mean rank',
	'evals.openSuites': ({ suite }: { suite: string }) => `Open ${suite}'s suites`,
	'evals.closeSuites': ({ suite }: { suite: string }) => `Close ${suite}'s suites`,
	'evals.otherHash': ({ hash }: { hash: string }) =>
		`Scored under another hash (${hash || 'none'}), so not comparable`,
	// RunPicker
	'evals.changeRun': ({ side }: { side: string }) => `Change run ${side}  ${side}`,
	'evals.searchRunsFor': ({ side }: { side: string }) => `Search runs for ${side}`,
	'evals.searchRuns': 'Search runs…',
	'evals.searchProjectsLabel': 'Search projects',
	'evals.searchProjects': 'Search projects…',
	'evals.runsOfProject': ({ project }: { project: string }) =>
		`Runs of ${project}: click, or Backspace, to change project`,
	'evals.runsOfEveryProject': 'Runs of every project: click, or Backspace, to pick one',
	'evals.allProjects': 'All projects',
	'evals.backToRuns': 'Back to the runs',
	'evals.listRunsFailed': ({ project, status }: { project: string; status: number }) =>
		`Couldn’t list the runs of ${project} (${status})`,
	'evals.noRunsMatch': 'No runs match.',
	'evals.noRunsInProject': 'No runs in this project.',
	'evals.noRunsYet': 'No runs yet.',
	'evals.noProjectsMatch': 'No projects match.',
	'evals.noProjectsWithRuns': 'No projects have runs.',
	// EvalItems
	'evals.surprisal': 'Surprisal',
	'evals.surprisalHint': 'Darker: the run found the token less likely',
	'evals.rank': 'Rank',
	'evals.rankHint': 'Darker: more tokens the run found likelier',
	'evals.entropy': 'Entropy',
	'evals.entropyHint': 'Darker: the run was less sure what came next',
	'evals.versus': 'A vs B',
	'evals.versusHint':
		'Green: this run found the token likelier than the other; only where both cut the choice into the same tokens',
	'evals.margin': 'Margin',
	'evals.marginHintTwo': 'The biggest gap between the runs’ margins first',
	'evals.marginHintOne': 'The surest first, right or wrong',
	'evals.docOrder': 'Doc order',
	'evals.docOrderHint': 'The dataset’s order',
	'evals.itemsSummary': ({
		percent,
		right,
		all
	}: {
		percent: string;
		right: number;
		all: number;
	}) => `${percent}% · ${right} of ${all} right`,
	'evals.resizeColumn': ({ column }: { column: string }) => `Resize the ${column} column`,
	'evals.docsShown': 'Docs shown',
	'evals.searchTasks': 'Search tasks…',
	'evals.noTasksMatch': 'No tasks match.',
	'evals.taskIs': ({ task }: { task: string }) => `Task: ${task}`,
	'evals.tint': 'Tint',
	'evals.tintIs': ({ by }: { by: string }) => `Tint: ${by}`,
	'evals.tintBy': "Tint an opened doc's tokens by",
	'evals.order': 'Order',
	'evals.orderIs': ({ by }: { by: string }) => `Order: ${by}`,
	'evals.orderBy': 'Order the docs by',
	'evals.noItemText': ({ task, reason }: { task: string; reason: string }) =>
		`No item text for ${task}: ${reason}`,
	'evals.noDocsHere': ({ task }: { task: string }) => `No docs of ${task} here.`,
	'evals.doc': 'Doc',
	'evals.question': 'Question',
	'evals.gold': 'Gold',
	'evals.goldProbability': ({ percent }: { percent: string }) =>
		`Gold choice’s probability ${percent}%`,
	'evals.rightIs': 'right:',
	'evals.wrongIs': 'wrong:',
	'evals.noDocText': ({ reason }: { reason: string }) => `No text for this doc: ${reason}`,
	'evals.itemPages': 'Item pages',
	'evals.itemsPerPage': 'Items per page',
	// ItemChoiceRow
	'evals.goldMark': 'gold',
	'evals.choiceNumbers': ({ prob, logprob }: { prob: string; logprob: string }) =>
		`prob ${prob} · logprob ${logprob}`,
	'evals.choiceOf': ({
		side,
		picked,
		numbers
	}: {
		side: string;
		picked: boolean;
		numbers: string;
	}) => `${side}${picked ? ' (its pick)' : ''}: ${numbers}`,
	'evals.tokenNumbers': ({
		logprob,
		rank,
		entropy
	}: {
		logprob: string;
		rank: number;
		entropy: string;
	}) => `log p ${logprob} · rank ${rank} · entropy ${entropy}`,
	// RunResults
	'evals.modelDigest': 'Model digest',
	'evals.dtype': 'Dtype',
	'evals.batchTokens': 'Batch tokens',
	'evals.maxLength': 'Max length',
	'evals.addsBos': 'Adds BOS',
	'evals.attention': 'Attention',
	'evals.sdpaKernel': 'SDPA kernel',
	'evals.device': 'Device',
	'evals.flockCommit': 'Flock commit',
	'evals.libraries': 'Libraries',
	'evals.scoredAt': 'Scored at',
	'evals.command': 'Command',
	'evals.metric': 'Metric',
	'evals.primaryMetric': 'Primary metric',
	'evals.members': 'Members',
	'evals.dataset': 'Dataset',
	'evals.docsCut': 'Docs cut',
	'evals.nameAndHash': ({ name, hash }: { name: string; hash: string }) => `${name}\nHash ${hash}`,
	'evals.copyHash': 'Copy the hash',
	'evals.noSuiteScore': 'No score: it groups other suites, or its mean isn’t finite',
	'evals.memberMetrics': 'Each member task’s primary metric',
	'evals.primary': 'primary',
	'evals.notFinite': 'Not a finite number',
	'evals.docsLimited': ({ n, limit }: { n: number; limit: number }) => `${n} (limit ${limit})`,
	'evals.privateDataset': 'Private dataset',
	'evals.docsCutHint': 'Docs whose context lost tokens to fit the model',
	'evals.unreadSchema': ({ schema }: { schema: number }) =>
		`This run’s results file has schema ${schema}`,
	'evals.readSchemas': ({ schemas }: { schemas: string }) =>
		`The dashboard reads schemas ${schemas}.`,
	'evals.scored': 'Scored',
	'evals.itemsWithoutText': ({ schema }: { schema: number }) =>
		`This run’s predictions hold no text (results schema ${schema}). Score the model again with this flock to read its items.`,
	'evals.thisRun': 'This run',
	'evals.provenance': 'Provenance',
	'evals.provenanceHint': ({ schema, run }: { schema: number; run: string }) =>
		`Schema ${schema}, from results.json of ${run}.`,

	// lib/leaderboard.ts
	'leaderboard.docsPerTask': ({ n }: { n: number }) => `${n} docs per task`,
	'leaderboard.allDocs': 'all docs',
	'leaderboard.unverified': 'unverified',
	'leaderboard.inTraining': 'in training',
	'leaderboard.inLoop': 'in-loop',
	'leaderboard.scoredAtStep': ({ step }: { step: number | null }) =>
		`Scored during training at step ${step ?? '–'}`,
	// lib/leaderboard-pins.svelte.ts: `name` is the one run's; no `board` is the org's own.
	'leaderboard.noEvalScores': ({ name }: { name: string }) => `${name} has no eval scores`,
	'leaderboard.pinFailed': ({ name }: { name: string }) => `${name}: failed`,
	'leaderboard.added': ({ n, name, board }: { n: number; name: string; board: string | null }) =>
		`${n === 1 ? name : count(n, 'run')} added to ${board ?? 'the leaderboard'}`,
	'leaderboard.removed': ({ n, name, board }: { n: number; name: string; board: string | null }) =>
		`${n === 1 ? name : count(n, 'run')} removed from ${board ?? 'the leaderboard'}`,
	// BoardDialog
	'leaderboard.edit': 'Edit leaderboard',
	'leaderboard.new': 'New leaderboard',
	'leaderboard.create': 'Create leaderboard',
	'leaderboard.joins':
		'A run joins it by naming it in its config, as <code>leaderboards: [name]</code>, or when someone adds it here.',
	'leaderboard.example': ({ name }: { name: string }) => `e.g., ${name}`,
	'leaderboard.suiteHelp': 'Its columns: the suite, or what it holds.',
	'leaderboard.keyColumn': 'Key column',
	'leaderboard.keyColumnHelp': 'Orders the board: a suite, or a task’s metric as task/metric.',
	'leaderboard.nameTaken': ({ name }: { name: string }) =>
		`${name} already exists. Open it to change it.`,
	'leaderboard.nameRules':
		'A name is lowercase letters, digits, dots, dashes and underscores; a suite and a key column hold no spaces.',
	'leaderboard.saved': ({ name }: { name: string }) => `${name} saved`,
	'leaderboard.created': ({ name }: { name: string }) => `${name} created`,
	// BoardGrid
	'leaderboard.overall': 'Overall',
	'leaderboard.commonsense': 'Commonsense',
	'leaderboard.reading': 'Reading',
	'leaderboard.knowledge': 'Knowledge',
	'leaderboard.mathAndCode': 'Math and code',
	'leaderboard.bitsPerByte': 'Bits per byte',
	'leaderboard.openColumn': ({ column }: { column: string }) => `Open ${column}`,
	'leaderboard.closeColumn': ({ column }: { column: string }) => `Close ${column}`,
	'leaderboard.showUnder': ({ n, column }: { n: number; column: string }) =>
		`Show the ${n} under ${column}`,
	'leaderboard.hideUnder': ({ n, column }: { n: number; column: string }) =>
		`Hide the ${n} under ${column}`,
	// HeadlineMenu
	'leaderboard.columnsFailed': ({ reason }: { reason: string }) =>
		`Couldn’t change the columns: ${reason}`,
	'leaderboard.searchColumns': 'Search columns…',
	'leaderboard.searchColumnsLabel': 'Search columns',
	'leaderboard.noColumnsMatch': 'No columns match.',
	'leaderboard.sharedWith': ({ org }: { org: string }) => `Shared with everyone in ${org}`,
	'leaderboard.reset': 'Reset',
	// The page
	'leaderboard.selected': ({ n }: { n: number }) => `${n} selected`,
	'leaderboard.compareWith': 'Compare with…',
	'leaderboard.compareWithLeader': 'Compare with leader',
	'leaderboard.removeFrom': ({ n, board }: { n: number; board: string | null }) =>
		`Remove ${n > 1 ? `${n} ` : ''}from ${board ?? 'leaderboard'}`,
	'leaderboard.namedByConfig': 'Named by the run’s config',
	'leaderboard.showOlder': ({ n }: { n: number }) => `Show ${count(n, 'older run')}`,
	'leaderboard.hideOlder': ({ n }: { n: number }) => `Hide ${count(n, 'older run')}`,
	'leaderboard.addRuns': 'Add runs…',
	'leaderboard.searchRunsToAdd': 'Search runs to add',
	'leaderboard.noRunsOn': ({ board }: { board: string }) => `No runs on ${board}`,
	'leaderboard.noRunsPinned': 'No runs pinned',
	'leaderboard.howToJoin': ({ board }: { board: string }) =>
		`A run joins by naming it in its config, as leaderboards: [${board}].`,
	'leaderboard.allRuns': 'All runs',
	'leaderboard.newMore': 'New leaderboard…',
	'leaderboard.editMore': ({ name }: { name: string }) => `Edit ${name}…`,
	'leaderboard.delete': ({ name }: { name: string }) => `Delete ${name}`,
	'leaderboard.deleted': ({ name }: { name: string }) => `${name} deleted`,
	'leaderboard.deleteTitle': ({ name }: { name: string }) => `Delete ${name}?`,
	'leaderboard.deleteHelp':
		'Runs added to it by hand are forgotten. Runs that name it in their config show again if it is made again.',
	'leaderboard.allColumns': 'All columns',
	'leaderboard.allColumnsHint': 'Every run on every column, in one table',
	'leaderboard.showOther': ({ n }: { n: number }) => `Show ${n} on other settings`,
	'leaderboard.hideOther': ({ n }: { n: number }) => `Hide ${n} on other settings`,
	'leaderboard.otherHint': 'Eval runs scored with other settings than most: never ranked',
	'leaderboard.orderedBy': ({ suite, by }: { suite: string | null; by: string | null }) =>
		`${suite ? `${suite}, ` : ''}ordered by ${by ?? 'mean rank'}`,
	'leaderboard.columnCount': ({ n }: { n: number }) => count(n, 'column'),
	'leaderboard.meanOfColumns': ({ columns }: { columns: string }) =>
		`A reading order: the mean of a model's ranks over ${columns || 'no column'}, the columns eval runs are ranked in; 1 is best. In-loop rows from training runs rank beside them, scored on fewer docs. No result rests on it.`,

	// lib/eval-refusal.ts: `run` is empty for a run the page can't name.
	'compare.noResults': ({ run }: { run: string }) =>
		`${run || 'One of the runs'} has no eval results.`,
	'compare.damagedResults': ({ run }: { run: string }) =>
		`${run || 'One of the runs'} has eval results that don’t add up.`,
	'compare.otherSettings':
		'These runs were evaluated with different settings, so their items can’t be paired.',
	'compare.otherDocs': 'These runs list a task’s docs differently, so their items can’t be paired.',
	'compare.notComparable': 'These runs can’t be compared item by item.',
	// Why a task wasn't compared (lib/evals.ts)
	'compare.onlyAScored': 'Scored by A only',
	'compare.onlyBScored': 'Scored by B only',
	'compare.otherTaskHash': 'Scored differently: another task hash',
	'compare.notAccuracy': 'Its primary metric isn’t an accuracy, so its docs have no right or wrong',
	'compare.noPredictions': 'A run has no predictions file you can read for it',
	'compare.noOutcome':
		'A run’s predictions are older than schema 9, with no right or wrong per doc',
	// CompareFacts
	'compare.state': 'State',
	'compare.stateIs': ({ state }: { state: string }) => state,
	'compare.jobType': 'Job type',
	'compare.runtime': 'Runtime',
	'compare.gpus': 'GPUs',
	'compare.gpuHours': 'GPU hours',
	'compare.host': 'Host',
	'compare.program': 'Program',
	'compare.commit': 'Commit',
	'compare.owner': 'Owner',
	'compare.notLogged': 'Not logged',
	'compare.key': 'Key',
	'compare.mostDifferentFirst': 'Most different first',
	'compare.onlyScored': ({ side, metrics }: { side: string; metrics: readonly string[] }) =>
		`Only ${side} scored ${metrics.length === 1 ? metrics[0] : `${metrics.length} metrics`}`,
	'compare.noScoresMatch': 'No scores match.',
	'compare.noScoreInBoth': 'No score was logged by both runs.',
	'compare.noSummaryMatch': 'No summary keys match.',
	'compare.noSummary': 'Neither run has a summary.',
	'compare.noDifferences': 'No differences',
	'compare.theSame': ({ n }: { n: number }) => `${n} the same`,
	'compare.noConfigMatch': 'No config keys match.',
	'compare.noConfig': 'Neither run has a config.',
	// The page
	'compare.scores': 'Scores',
	'compare.summary': 'Summary',
	'compare.config': 'Config',
	'compare.system': 'System',
	'compare.noReason': 'Flock gave no reason',
	'compare.pointsLead': 'Δ points',
	'compare.bothRight': 'Both right',
	'compare.bothWrong': 'Both wrong',
	'compare.onlyARight': 'Only A right',
	'compare.onlyBRight': 'Only B right',
	'compare.versus': 'vs',
	'compare.pair': ({ a, b }: { a: string; b: string }) => `${a} vs ${b}`,
	'compare.pickRun': 'Pick a run',
	'compare.pickStep': ({ step }: { step: number }) =>
		`Scores at step ${step}: pick another eval step`,
	'compare.stepShown': 'shown',
	'compare.docIds': ({ n }: { n: number }) => `Doc ids (${n})`,
	'compare.copyIds': 'Copy ids',
	'compare.views': 'Comparison',
	'compare.searchScores': 'Search scores…',
	'compare.searchKeys': 'Search keys…',
	'compare.readingCurves': "Reading both runs' curves…",
	'compare.noMetricInBoth': 'No metric was logged by both runs',
	'compare.onlyLogged': ({ side, metrics }: { side: string; metrics: readonly string[] }) =>
		`Only ${side} logged ${metrics.length === 1 ? metrics[0] : `${metrics.length} metrics`}`,
	'compare.isTrainingRun': ({ run }: { run: string }) =>
		`${run} is a training run: it logged scores during training, no per-item answers.`,
	'compare.isNotEvalRun': ({ run }: { run: string }) =>
		`${run} is not an eval run: it has no per-item answers.`,
	'compare.itemsOf': ({ run }: { run: string }) => `Items of ${run}`,
	'compare.recent': 'Recent',
	'compare.pickTwoRuns': 'Pick two runs to compare',
	'compare.pickRunToCompare': 'Pick a run to compare',
	'compare.failed': ({ reason }: { reason: string }) => `The comparison failed: ${reason}`,
	'compare.comparing': 'Comparing every task of the two runs…',
	'compare.comparedHint':
		'A and B are each run’s accuracy on the docs compared, and Δ points is A’s lead. Click a task to read its items above. Doc ids are the dataset’s own ids, or a hash of the doc where it has none. Counts only: no test of significance.',
	'compare.tasksCompared': ({ n }: { n: number }) => `${n} tasks compared`,
	'compare.showItems': ({ metric, hash }: { metric: string; hash: string }) =>
		`Show its items\n${metric} · ${hash}`,
	'compare.allCompared': 'All compared tasks',
	'compare.tasksNotCompared': ({ n }: { n: number }) => `${n} tasks not compared`
};

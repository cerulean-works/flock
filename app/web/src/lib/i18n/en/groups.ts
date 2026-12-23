import { count } from '../plural.ts';

/** A config key as what its repeats are counted in: `seed` reads "3 seeds". */
const plural = (key: string) => (key.endsWith('s') ? key : `${key}s`);

export default {
	// Shared by the group pages.
	'groups.runs': ({ n }: { n: number }) => count(n, 'run'),
	'groups.newGroup': 'New group',
	'groups.groupName': 'Group name',
	'groups.nameTheGroup': 'Name the group',
	'groups.created': ({ name }: { name: string }) => `Created ${name}`,
	'groups.createRuns': ({ n }: { n: number }) => `Create · ${count(n, 'run')}`,
	'groups.editGroup': 'Edit group',
	'groups.deleteGroup': 'Delete group',
	'groups.deleteGroupMore': 'Delete group…',
	'groups.newMatches': ({ n }: { n: number }) => count(n, 'new match', 'new matches'),
	'groups.noGroupsYet': 'No groups yet',
	'groups.send': 'Send',
	'groups.none': 'none',
	'groups.bestBy': 'Best by',
	'groups.ownSetting': 'this group’s own setting',
	'groups.projectSetting': 'the project’s setting',
	'groups.projectSettingDefault': 'the project’s setting; a group can have its own',
	'groups.notPublic': ({ project }: { project: string }) => `${project} is no longer public`,
	'groups.projectDeleted': ({ project }: { project: string }) => `${project} was deleted`,
	'groups.projectRenamed': ({ name }: { name: string }) => `Project renamed to ${name}`,
	// Calls and labels (groups.ts, new-group.svelte.ts).
	'groups.nameTaken': 'A group with this name exists',
	'groups.flockAnswered': ({ status }: { status: number }) => `Flock answered ${status}`,
	'groups.notSet': 'Not set',
	'groups.metricLowest': ({ metric }: { metric: string }) => `${metric}, lowest`,
	'groups.metricHighest': ({ metric }: { metric: string }) => `${metric}, highest`,
	'groups.couldntReadConfigs': 'Could not read run configurations',
	// AddToGroup.
	'groups.addToGroup': 'Add to group',
	'groups.addRunToGroups': ({ run }: { run: string }) => `Add ${run} to groups`,
	'groups.addRunTo': ({ run }: { run: string }) => `Add ${run} to`,
	'groups.pickGroups': 'Pick any number of groups.',
	'groups.searchGroups': 'Search groups…',
	'groups.searchGroupsLabel': 'Search groups',
	'groups.noGroupsMatch': 'No groups match.',
	'groups.newGroupWithRun': 'New group with this run…',
	'groups.addedByHandStays':
		'Added by hand, so it stays even if it doesn’t match a group’s filters.',
	'groups.addTo': ({ n }: { n: number }) => (n ? `Add to ${n}` : 'Add to'),
	'groups.addedToGroup': ({ run, group }: { run: string; group: string }) =>
		`Added ${run} to ${group}`,
	'groups.addedToGroups': ({ run, n }: { run: string; n: number }) => `Added ${run} to ${n} groups`,
	// AssistantPanel, and what it offers to ask (editor.ts).
	'groups.assistant': 'Assistant',
	'groups.resizeAssistant': 'Resize the assistant',
	'groups.didFilter': 'Set filters',
	'groups.didAdd': 'Added by hand',
	'groups.didDrop': 'Dropped',
	'groups.didSetBest': 'Set best by',
	'groups.didNothing': 'Nothing changed',
	'groups.undone': 'undone',
	'groups.otherReadingsHint': 'Other readings of the request',
	'groups.otherReadings': 'Other readings',
	'groups.working': 'Working…',
	'groups.askAssistant': 'Ask the assistant',
	'groups.askExample': 'e.g. “only batch sizes up to 128”',
	'groups.onlyFinished': 'Only finished runs',
	'groups.onlyState': ({ state }: { state: string }) => `Only ${state} runs`,
	'groups.onlyBatchSizes': 'Only batch sizes up to 128',
	'groups.onlyUpTo': ({ key, max }: { key: string; max: number }) => `Only ${key} up to ${max}`,
	'groups.leaveOutCrashed': 'Leave out crashed runs',
	'groups.addRunToo': ({ run }: { run: string }) => `Add ${run} too`,
	// AssistantSettings.
	'groups.assistantAbout':
		'The assistant proposes groups on the Auto tab of New group, picks filters in Manual, and suggests a group’s columns. It sends requests, column names, values and run names to OpenAI.',
	'groups.noOpenAIKey':
		'This server has no OpenAI API key (<code>FLOCK_OPENAI_API_KEY</code>), so the assistant stays off until one is set.',
	'groups.turnOnAssistant': 'Turn on the assistant',
	'groups.proposalModel': 'Proposal model',
	'groups.speed': 'Speed',
	'groups.tierStandard': 'Standard',
	'groups.tierStandardHint': 'OpenAI’s standard speed and price',
	'groups.tierFast': 'Fast',
	'groups.tierFastHint': 'Faster, at a premium per token',
	'groups.tierUltrafast': 'Ultrafast',
	'groups.tierUltrafastHint': 'Fastest, for the models that offer it',
	'groups.modelHelp': ({ model }: { model: string }) =>
		`Leave the model empty to use the server’s default, ${model}. Fast and Ultrafast cost more per token, and Ultrafast runs on fewer models.`,
	// AutoGroups.
	'groups.groupYourRuns': 'Group your runs',
	'groups.aboutGroups':
		'A group compares runs that each change one thing, such as a learning-rate sweep.',
	'groups.assistantNotHere': 'The assistant that proposes groups isn’t available to you here.',
	'groups.assistantOff':
		'The assistant that proposes groups is off; an org admin can turn it on in settings.',
	'groups.noRunsToGroup': 'No runs to group yet',
	'groups.logRunsFirst': 'Log a few runs to this project, and Flock proposes groups for them.',
	'groups.autoAbout': 'Flock proposes groups that each compare one change.',
	'groups.stopped': 'Stopped.',
	'groups.noProposals': 'The assistant didn’t come back with groups this time.',
	'groups.somethingWrong': 'Something went wrong.',
	'groups.flockRefused': 'Flock refused it',
	'groups.createdGroups': ({ n }: { n: number }) => `Created ${count(n, 'group')}`,
	'groups.tryAgain': 'Try again',
	'groups.stayUngrouped': ({ n }: { n: number }) =>
		`${count(n, 'run')} ${n === 1 ? 'stays' : 'stay'} ungrouped, still on Compare and the Runs page.`,
	'groups.everyRunGrouped': 'Every run is in a group.',
	'groups.bringBackRemoved': 'Bring back removed groups',
	'groups.earlierProposal': 'Earlier proposal',
	'groups.creating': ({ at, n }: { at: number; n: number }) => `Creating ${at} of ${n}…`,
	'groups.createRest': 'Create the rest',
	'groups.createGroups': ({ n }: { n: number }) => `Create ${count(n, 'group')}`,
	'groups.editManually': 'Edit manually',
	'groups.someCreated': ({ n }: { n: number }) => `${n} created. <link>Go to Compare</link>`,
	'groups.nothingSavedYet': 'Nothing is saved until you create them.',
	'groups.seconds': ({ n }: { n: number }) => `${n}s`,
	'groups.askForChanges': 'Ask for changes',
	'groups.askForChangesExample': 'Ask for changes, e.g. “merge the two LR sweeps”',
	'groups.describeGrouping': 'Describe how to group your runs',
	'groups.stop': 'Stop',
	'groups.try': 'Try',
	'groups.enterToSend': 'Enter to send · Shift+Enter for a new line',
	// What the empty conversation offers to ask, and what it says while it thinks (propose.ts).
	'groups.splitBy': ({ key }: { key: string }) => `Split by ${key}`,
	'groups.onlyThisWeek': 'Only runs from this week',
	'groups.readingRequest': 'Reading your request…',
	'groups.regrouping': 'Regrouping the runs…',
	'groups.checkingBest': 'Checking each group’s best run…',
	'groups.readingRuns': ({ n }: { n: number }) => `Reading ${n} runs…`,
	'groups.comparingKeys': ({ n }: { n: number }) => `Comparing ${n} config keys that vary…`,
	'groups.comparingConfigs': 'Comparing configs…',
	'groups.drafting': 'Drafting groups that each compare one change…',
	// BestByPicker and BestMark.
	'groups.bestByHint': ({ best, source }: { best: string; source?: string }) =>
		`Best by ${best}${source ? ` (${source})` : ''}`,
	'groups.bestIsThe': 'Best is the',
	'groups.lowest': 'Lowest',
	'groups.highest': 'Highest',
	'groups.summaryColumn': 'Summary column',
	'groups.searchColumns': 'Search columns…',
	'groups.searchColumnsLabel': 'Search summary columns',
	'groups.noColumnsMatch': 'No columns match.',
	'groups.bestIsLowest': ({ source }: { source?: string }) =>
		`Best is the lowest${source ? ` (${source})` : ''}`,
	'groups.bestIsHighest': ({ source }: { source?: string }) =>
		`Best is the highest${source ? ` (${source})` : ''}`,
	// BestDots and CompareHistory.
	'groups.dotHint': ({
		group,
		best,
		spread,
		n
	}: {
		group: string;
		best: string;
		spread: string | null;
		n: number;
	}) => `${group}: best ${best}${spread === null ? '' : ` ± ${spread}`} · ${count(n, 'run')}`,
	'groups.offScale': ({ n }: { n: number }) =>
		`${count(n, 'run')} off the scale (past 1.5 interquartile ranges), drawn at its edge`,
	'groups.atStep': ({ step }: { step: string }) => `@ step ${step}`,
	'groups.unevenSteps':
		'These runs trained for different numbers of steps, so a curve that sits lower can still end worse. The values above are where each run ended, which is what the table ranks.',
	'groups.summaryOnly': ({ metric }: { metric: string }) =>
		`${metric} was logged as a summary only: it has no history to chart`,
	// DeleteGroupDialog, GroupMenu, LiveDot and NewGroupForm.
	'groups.couldntDelete': 'Couldn’t delete the group',
	'groups.deleteTitle': ({ name }: { name: string }) => `Delete ${name}?`,
	'groups.deleteAbout':
		'The group goes; its runs stay in the project, and in any other group they’re in.',
	'groups.actionsOf': ({ name }: { name: string }) => `${name} actions`,
	'groups.editGroupMore': 'Edit group…',
	'groups.live': 'Live',
	'groups.reconnecting': 'Reconnecting…',
	'groups.connecting': 'Connecting…',
	'groups.createdWithRuns': ({ name, n }: { name: string; n: number }) =>
		`Created ${name} · ${count(n, 'run')}`,
	'groups.couldntCreate': 'Couldn’t create the group',
	// GroupEditor.
	'groups.couldntMatch': 'Couldn’t match the filters',
	'groups.youAdded': ({ run }: { run: string }) => `You added ${run}`,
	'groups.youLeftOut': ({ run }: { run: string }) => `You left out ${run}`,
	'groups.assistantOffForOrg': 'The assistant is off for this organization.',
	'groups.assistantNoAnswer': 'The assistant didn’t answer. Try again.',
	'groups.runsMatch': ({ n }: { n: number }) => `${count(n, 'run')} match`,
	'groups.saved': ({ name }: { name: string }) => `Saved ${name}`,
	'groups.couldntSave': 'Couldn’t save the group',
	'groups.alreadyIn': ({ n }: { n: number }) => `${n} already in`,
	'groups.toAdd': ({ n }: { n: number }) => `${n} to add`,
	'groups.toDrop': ({ n }: { n: number }) => `${n} to drop`,
	'groups.droppedCount': ({ n }: { n: number }) => `${n} dropped`,
	'groups.notListed': ({ n }: { n: number }) => `${count(n, 'older member')} not listed`,
	'groups.matchFilters': ({ n }: { n: number }) => `${n} match filters`,
	'groups.byHand': ({ n }: { n: number }) => `${n} by hand`,
	'groups.leftOut': ({ n }: { n: number }) => `${n} left out`,
	'groups.addAll': 'Add all',
	'groups.deleteGroupHint': 'Delete group (its runs stay)',
	'groups.allRunsCount': ({ n }: { n: number }) => `All runs · ${n}`,
	'groups.inGroupCount': ({ n }: { n: number }) => `In group · ${n}`,
	'groups.groupRule': 'The group’s rule',
	'groups.rule': 'Rule',
	'groups.ruleHint': 'Runs matching this join the group; All runs still lists every run',
	'groups.rawFilterHint': 'This filter can’t be edited here; setting filters replaces it',
	'groups.leaveOutShown': 'Leave out every shown run',
	'groups.addShown': 'Add every shown run',
	'groups.inGroupRun': ({ run }: { run: string }) => `In group: ${run}`,
	'groups.showMoreOf': ({ n, of }: { n: number; of: number }) => `Show ${n} more of ${of}`,
	'groups.noRunInGroup': 'No run is in the group yet. Set filters, or tick runs in All runs.',
	'groups.noRunMatches': 'No run matches the search.',
	// ProposalCard.
	'groups.cellBest': ({ metric, value }: { metric: string; value: string }) =>
		`best ${metric} ${value}`,
	'groups.proposalCreated': 'Created',
	'groups.leaveGroupOut': 'Leave this group out',
	'groups.createThisGroup': 'Create this group',
	'groups.createNamed': ({ name }: { name: string }) => `Create ${name}`,
	'groups.dontGroup': ({ name }: { name: string }) => `Don’t group ${name}`,
	'groups.dontGroupRuns': 'Don’t group these runs',
	'groups.valuesHint': ({ n, log }: { n: number; log: boolean }) =>
		`${n} values${log ? ', log scale' : ''}`,
	'groups.values': ({ n, log }: { n: number; log: boolean }) => `${n} values${log ? ' · log' : ''}`,
	'groups.showFewer': 'Show fewer',
	'groups.moreKeysVary': ({ n }: { n: number }) => `+${n} more keys vary`,
	'groups.noRunsHere': 'No runs here',
	'groups.cellsAbout': 'Cells: runs per pair',
	'groups.combinationsRun': ({ covered, possible }: { covered: number; possible: number }) =>
		`${covered} of ${possible} combinations run`,
	// The two ends of a color scale, its bar between them.
	'groups.metricWorse': ({ metric }: { metric: string }) => `${metric}: worse`,
	'groups.better': 'better',
	'groups.best': 'Best',
	'groups.rankedByMean': 'Groups are ranked by the mean over each configuration’s repeats',
	'groups.meanOf': ({ n, mean, std }: { n: number; mean: string; std: string | null }) =>
		`· mean of ${n} <value>${mean}</value>${std === null ? '' : `\u00a0± ${std}`}`,
	'groups.averagedOver': ({ key }: { key: string }) => `averaged over ${plural(key)}`,
	'groups.repeatsEach': ({ lo, hi, key }: { lo: number; hi: number; key: string }) =>
		`${lo === hi ? lo : `${lo}–${hi}`} ${plural(key)} each`,
	'groups.repeatsAveraged': ({ repeats }: { repeats: string }) => `${repeats}, averaged`,
	'groups.notCreated': ({ why }: { why: string }) => `Not created: ${why}`,
	// Compare (the Groups page).
	'groups.couldntChangeBest': 'Couldn’t change Best by',
	'groups.points': ({ n }: { n: string }) => `${n} pts`,
	'groups.ungroupedRun': 'ungrouped run',
	'groups.rowBestBy': ({ metric }: { metric: string }) => `best by ${metric}`,
	'groups.rowNoValue': ({ metric }: { metric: string }) => `no run has ${metric}`,
	'groups.rowBest': ({ run }: { run: string }) => `best: <run>${run}</run>`,
	'groups.rowBestMean': ({ run, value, n }: { run: string; value: string | null; n: number }) =>
		`best: <run>${run}</run>${value === null ? '' : ` ${value}`}, mean of ${count(n, 'repeat')}`,
	'groups.meanHint': ({ n, value }: { n: number; value: string }) =>
		`Mean of ${n} repeats; the best run alone has ${value}`,
	'groups.rankedByOther': ({ metric, page }: { metric: string; page: string }) =>
		`Ranked by ${metric}, not ${page}`,
	'groups.bestGroupHint': 'The best group, which the changes are from',
	'groups.deltaBest': 'best',
	'groups.deltaSame': 'same',
	'groups.differencesOnly': 'Differences only',
	'groups.pickBest': 'Pick what best means',
	'groups.pickBestAbout':
		'Compare ranks each group’s best run by one summary column. This project has none of val/loss, eval/loss or loss, so pick one.',
	'groups.pickColumn': 'Pick a column',
	'groups.nobodyGrouped': ({ project }: { project: string }) =>
		`Nobody has grouped ${project}’s runs into experiments yet. Its runs are all on the Runs page.`,
	'groups.nothingToCompare': 'Nothing to compare yet',
	'groups.nothingToCompareAbout': ({ metric }: { metric: string }) =>
		`No run has ${metric}. Groups and ungrouped runs show up here once runs log it.`,
	'groups.compare': 'Compare',
	'groups.bandBestRun': 'best run',
	'groups.suggested': 'Suggested',
	'groups.suggestedHint':
		'What matters for comparing the groups: the settings and metrics their own tables suggest',
	'groups.configDiffers': 'config · differs between rows',
	'groups.sameHidden': ({ n }: { n: number }) => `${n} same, hidden`,
	'groups.configEvery': 'config · every key',
	'groups.rowCounts': ({ n, ungrouped }: { n: number; ungrouped: number }) =>
		`${count(n, 'group')} · ${ungrouped} ungrouped`,
	'groups.vsBest': 'vs best',
	'groups.spreadHeader': '± repeats',
	'groups.metricHint': ({ key }: { key: string }) => `${key} of each group’s best run`,
	'groups.ungroupedRuns': 'Ungrouped runs',
	'groups.inNoGroup': ({ n }: { n: number }) => `${n} · in no group`,
	'groups.inNoGroupAdd': ({ n }: { n: number }) => `${n} · in no group · add them to one`,
	'groups.showBest': ({ n }: { n: number }) => `Show the best ${n}`,
	'groups.showMoreUngrouped': ({ n }: { n: number }) => `Show ${n} more ungrouped runs`,
	'groups.allOwnColumns': ({ metric }: { metric: string }) =>
		`Each group ranks its runs by a column of its own, so none compare on ${metric}. Rank by one of theirs from the ${metric} column’s menu to chart them here.`,
	'groups.eachBestRun': '· each group’s best run',
	'groups.lowerBetter': 'Lower is better',
	'groups.higherBetter': 'Higher is better',
	'groups.noBestRunBy': ({ metric }: { metric: string }) =>
		`No group has a best run by ${metric} yet`,
	'groups.couldntReadHistories': 'Couldn’t read the runs’ histories',
	'groups.readingHistories': 'Reading histories…',
	'groups.everyRunByGroup': '· every run, by group',
	'groups.dotsLegend': 'Faint: each run · solid: the best',
	'groups.dotsLegendSpread': 'Faint: each run · solid: the best, ± std across repeats',
	'groups.noValueYet': 'No group has a value yet',
	// A group's page.
	'groups.couldntSaveOrder': 'Couldn’t save the column order',
	'groups.couldntSaveView': 'Couldn’t save the view',
	'groups.couldntSaveBest': 'Couldn’t save Best by',
	'groups.groupBy': 'Group by',
	'groups.groupByHint': 'Each value gets a color of its own',
	'groups.colorBy': 'Color by',
	'groups.colorByHint': 'Shades each group’s runs light to dark by this key',
	'groups.showAll': 'All runs',
	'groups.showBestPerGroup': 'Best per group',
	'groups.showHint': ({ metric }: { metric: string }) =>
		`Every run, or only the run with the best ${metric} of each group`,
	'groups.showHintBy': ({ metric, key }: { metric: string; key: string }) =>
		`Every run, or only the run with the best ${metric} of each ${key}`,
	'groups.repeats': 'Repeats',
	'groups.repeatsAverage': 'Average (± std)',
	'groups.repeatsEachRun': 'Each run',
	'groups.repeatsHint': ({ key }: { key: string }) =>
		`Runs with the same config except ${key} are drawn as one mean line with a shaded ± std band`,
	'groups.aboutFilter': ({ filter, n }: { filter: string; n: number }) =>
		`Runs where ${filter} · ${count(n, 'run')}`,
	'groups.aboutByHand': ({ n }: { n: number }) => `Picked by hand · ${count(n, 'run')}`,
	'groups.groupActions': 'Group actions',
	'groups.groupActionsNew': ({ n }: { n: number }) =>
		`Group actions, ${count(n, 'new match', 'new matches')}`,
	'groups.reviewNew': ({ n }: { n: number }) => `Review ${count(n, 'new match', 'new matches')}`,
	'groups.noRunsInGroup': 'No runs in this group',
	'groups.noRunsInGroupAbout': 'Its runs were deleted or moved away, or none were added yet.',
	// The create and edit pages.
	'groups.howToMake': 'How to make groups',
	'groups.auto': 'Auto',
	'groups.autoHint': 'The assistant proposes groups',
	'groups.manual': 'Manual',
	'groups.manualHint': 'Pick runs with filters and by hand',
	'groups.editTitle': ({ name }: { name: string }) => `Edit ${name}`
};

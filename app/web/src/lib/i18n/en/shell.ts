import { count } from '../plural.ts';

export default {
	// Shared by the shell's parts.
	'shell.flockUnreachable': 'Flock is not reachable',
	'shell.flockUnreachableAt': ({ url }: { url: string }) => `Flock at ${url} is not reachable`,
	'shell.flockResponded': ({ status }: { status: number }) => `Flock responded ${status}`,
	'shell.signIn': 'Sign in',
	'shell.signInToContinue': 'Sign in to continue',
	'shell.workspace': 'Workspace',
	'shell.accountAndKeys': 'Account and keys',
	'shell.superAdmin': 'Super admin',
	'shell.newProject': 'New project',
	'shell.publicProjects': 'Public projects',
	'shell.searchProjects': 'Search projects',
	'shell.searchProjectsMore': 'Search projects…',
	'shell.noProjectsMatch': 'No projects match.',
	'shell.pin': 'Pin',
	'shell.unpin': 'Unpin',
	'shell.dismiss': 'Dismiss',
	'shell.skipToContent': 'Skip to content',
	'shell.chooseOrganization': 'Choose an organization',
	// Pinning a project (project-pins).
	'shell.pinFailed': ({ name }: { name: string }) => `Couldn’t pin ${name}`,
	'shell.unpinFailed': ({ name }: { name: string }) => `Couldn’t unpin ${name}`,
	// Error pages.
	'shell.missing': ({ thing }: { thing: string }) => `No ${thing} at this address`,
	'shell.account': 'Account',
	'shell.notFound': 'Not found',
	'shell.noAccess': 'No access',
	'shell.error': 'Error',
	'shell.errorStatus': ({ status }: { status: number }) => `Error ${status}.`,
	'shell.maybeMoved': 'It may have moved, or it isn’t yours to see.',
	'shell.askAdminAccess': 'An admin can give you access.',
	'shell.startFlock':
		'Start Flock with <cmd>docker compose up -d --build</cmd> in <code>app</code>, or set <code>FLOCK_API_URL</code>.',
	'shell.openPlace': ({ place }: { place: string }) => `Open ${place}`,
	'shell.goHome': 'Go home',
	'shell.backToHome': 'Back to home',
	// Sidebar.
	'shell.projectNamed': ({ project }: { project: string }) => `Project ${project}`,
	'shell.newGroup': 'New group',
	'shell.newMatches': ({ n }: { n: number }) => `${n} new ${n === 1 ? 'match' : 'matches'}`,
	'shell.newAside': ({ n }: { n: number }) => `, ${n} new`,
	'shell.ungroupedRuns': 'Ungrouped runs',
	'shell.suggestedGroups': 'Suggested groups',
	'shell.suggestedGroupsCount': ({ n }: { n: number }) => `Suggested groups, ${n}`,
	'shell.fromWandbGroup': 'From a W&B group',
	'shell.fromConfigs': 'Runs whose configs differ in a few keys',
	'shell.dismissSuggestion': ({ name }: { name: string }) => `Dismiss suggestion ${name}`,
	'shell.dismissFailed': 'Couldn’t dismiss the suggestion',
	'shell.running': ({ n }: { n: number }) => `${n} running`,
	'shell.runningAside': ({ n }: { n: number }) => `, ${n} running`,
	'shell.pinNamed': ({ name }: { name: string }) => `Pin ${name}`,
	'shell.unpinNamed': ({ name }: { name: string }) => `Unpin ${name}`,
	'shell.pinToTop': 'Pin to top',
	'shell.noPublicProjects': 'No public projects',
	'shell.noProjects': 'No projects yet',
	'shell.showMore': ({ n }: { n: number }) => `Show ${n} more`,
	// Workspace switcher.
	'shell.signedInAs': ({ org, name }: { org: string | null; name: string }) =>
		`${org ?? 'No organization'}, signed in as ${name}`,
	'shell.noOrganization': 'No organization yet',
	'shell.signOut': 'Sign out',
	// Project menu.
	'shell.projectActions': ({ name }: { name: string }) => `${name} actions`,
	'shell.editProjectMore': 'Edit project…',
	'shell.deleteProjectMore': 'Delete project…',
	// Project dialog.
	'shell.editProject': 'Edit project',
	'shell.createProject': 'Create project',
	'shell.projectSaved': 'Project saved',
	'shell.projectCreated': 'Project created',
	'shell.projectNameExample': 'e.g., llama-finetune',
	'shell.projectAdminsOnly': ({ org }: { org: string }) =>
		`Only admins of ${org} can rename it or change its description.`,
	'shell.projectLocked': ({ n }: { n: number }) =>
		`Can’t be renamed while ${n} ${n === 1 ? 'run is' : 'runs are'} running.`,
	'shell.descriptionOptional': 'Description <optional>optional</optional>',
	'shell.projectDescriptionExample': 'e.g., Fine-tuning Llama on support transcripts',
	'shell.issueRepoOptional': 'GitHub repository <optional>optional</optional>',
	'shell.issueRepoExample': 'owner/name',
	'shell.issueRepoHint': 'Comments can be opened as issues there.',
	'shell.visibility': 'Visibility',
	'shell.private': 'Private',
	'shell.privateHint': ({ org }: { org: string }) => `Only members of ${org} can see it.`,
	'shell.public': 'Public',
	'shell.publicHint': 'Anyone with the link can see its runs.',
	'shell.makePublicTitle': ({ name }: { name: string }) => `Make ${name} public?`,
	'shell.makePublicBody':
		'Anyone with the link will be able to see every run in this project, including configs, files and logs, and every comment written so far. Check that none of them hold secrets.',
	'shell.makePublic': 'Make public',
	'shell.nowPublic': ({ name }: { name: string }) => `${name} is now public`,
	// Delete project dialog.
	'shell.dataset': 'dataset',
	'shell.model': 'model',
	'shell.goWith': ({ name }: { name: string }) => `These go with ${name}`,
	'shell.goWithBody': ({ n, size }: { n: number; size: string }) =>
		`Deleting the project deletes ${count(n, 'item')} (${size}) for good. Go back to move anything you want to keep.`,
	'shell.goWithList': 'Datasets and models deleted with the project',
	'shell.deleteNamed': ({ name }: { name: string }) => `Delete ${name}?`,
	'shell.deletesRuns': ({ n }: { n: number }) =>
		`Deletes its ${count(n, 'run')} and everything they logged. There is no undo.`,
	'shell.deletesNoRuns': 'It has no runs. There is no undo.',
	'shell.deletesStorage': ({
		datasets,
		models,
		size
	}: {
		datasets: number;
		models: number;
		size: string;
	}) => {
		const kept = [datasets && count(datasets, 'dataset'), models && count(models, 'model')];
		const tabs = [
			datasets && '<datasets>Datasets</datasets>',
			models && '<models>Models</models>'
		].filter(Boolean);
		return `${kept.filter(Boolean).join(' and ')} (${size}) ${datasets + models === 1 ? 'is' : 'are'} deleted with this project. Move anything you want to keep to Workspace first, from its ${tabs.join(' and ')} ${tabs.length > 1 ? 'tabs' : 'tab'}.`;
	},
	'shell.deleteRunning': ({ n }: { n: number }) =>
		n === 1
			? 'Also delete its 1 running run. <aside>Its script keeps going, but what it logs is dropped.</aside>'
			: `Also delete its ${n} running runs. <aside>Their scripts keep going, but what they log is dropped.</aside>`,
	'shell.continue': 'Continue',
	'shell.deleteProject': 'Delete project',
	'shell.deleteProjectAnd': ({ n }: { n: number }) => `Delete project and ${count(n, 'item')}`,
	// Moving out of a project.
	'shell.leavingOne': ({ path }: { path: string }) =>
		`It will be visible to the whole org at ${path}.`,
	'shell.leavingMany': ({ path }: { path: string }) =>
		`They will be visible to the whole org in ${path}.`,

	// Home.
	'home.askInvite': 'Ask an admin to invite you.',
	'home.you': 'You',
	'home.logs': 'Logs',
	'home.failed': 'Failed',
	'home.crashed': 'Crashed',
	'home.runFailed': ({ name, when }: { name: string; when: string }) => `${name} failed ${when}`,
	'home.runCrashed': ({ name, when }: { name: string; when: string }) => `${name} crashed ${when}`,
	'home.runFinished': ({ name, when }: { name: string; when: string }) =>
		`${name} finished ${when}`,
	'home.liveRuns': 'Live runs',
	'home.recentRuns': 'Recent runs',
	'home.gpusUnknown': 'GPUs not known',
	'home.showMetric': ({ metric }: { metric: string }) => `Show ${metric}`,
	'home.notLogged': 'Not logged',
	'home.cluster': 'Cluster',
	'home.clusterUse': ({ over, pending }: { over: number; pending: number }) =>
		`${over ? `${over} over capacity` : 'GPUs in use'} · ${pending} queued`,
	'home.clusterDown': 'Cluster not reachable',
	'home.clusterNone': 'No cluster connected',
	// Budget.
	'home.budget': 'Budget',
	'home.budgetOver': 'Over budget',
	'home.budgetLeft': 'Budget left',
	'home.spentThisMonth': 'spent this month',
	'home.budgetMonth': ({ month }: { month: string }) => `Budget, ${month}`,
	'home.budgetOf': ({ org }: { org: string }) => `Budget · ${org}`,
	'home.over': ({ amount }: { amount: string }) => `${amount} over`,
	'home.left': ({ amount }: { amount: string }) => `${amount} left`,
	'home.spent': ({ amount }: { amount: string }) => `${amount} spent`,
	'home.overOf': ({ amount, total }: { amount: string; total: string }) =>
		`<amount>${amount}</amount> <rest>over of ${total}</rest>`,
	'home.leftOf': ({ amount, total }: { amount: string; total: string }) =>
		`<amount>${amount}</amount> <rest>left of ${total}</rest>`,
	'home.spentAmount': ({ amount }: { amount: string }) =>
		`<amount>${amount}</amount> <rest>spent</rest>`,
	'home.budgetUsed': 'Budget used',
	'home.spentHours': ({ amount, hours }: { amount: string; hours: string }) =>
		`${amount} spent · ${hours} GPU hours`,
	'home.noBudget': ({ hours }: { hours: string }) => `${hours} GPU hours · No monthly budget`,
	'home.noBudgetSet': ({ hours }: { hours: string }) =>
		`${hours} GPU hours · No monthly budget. <link>Set one</link>`,
	'home.leavesOut': ({ amount, n }: { amount: string; n: number }) =>
		`Leaves out ${amount} of ${count(n, 'deleted project')}.`,
	'home.manage': 'Manage',
	'home.previousMonth': 'Previous month',
	'home.nextMonth': 'Next month',
	'home.byProject': 'By project',
	'home.projectUse': ({ hours, runs }: { hours: string; runs: number }) =>
		`${hours} GPU hours, ${count(runs, 'run')}`,
	'home.deletedProjects': 'Deleted projects',
	'home.noGpuTime': ({ month }: { month: string }) => `No GPU time in ${month}.`,
	'home.moreProjects': ({ n }: { n: number }) => `And ${count(n, 'more project')}`,
	'home.topRuns': 'Top runs',
	'home.runUse': ({
		project,
		owner,
		gpus,
		hours
	}: {
		project: string;
		owner?: string;
		gpus: string | null;
		hours: string;
	}) => [project, owner, gpus, `${hours} GPU hours`].filter(Boolean).join(', '),
	// Credits.
	'home.credits': 'Credits',
	'home.creditsLeft': 'Credits left',
	'home.creditsLeftAmount': ({ amount }: { amount: string }) => `${amount} NTD credits left`,
	'home.creditsDown': 'Credits not reachable',
	'home.spentIn': ({ month }: { month: string }) => `Spent in ${month}`,
	'home.nothingSpent': ({ month }: { month: string }) => `Nothing spent in ${month}.`,
	'home.openCanopy': 'Open in Canopy',
	'home.serviceHpc': 'HPC tasks',
	'home.serviceOther': 'Other',
	'home.serviceHfs': 'HFS storage',
	'home.serviceVds': 'Virtual disks',
	'home.serviceVcs': 'Virtual machines',
	// The org's runs.
	'home.latestRuns': 'Latest runs',
	'home.runPages': 'Run pages',
	'home.runsPerPage': 'Runs per page',
	'home.newestFirst': 'newest first',
	'home.owner': 'Owner',
	'home.state': 'State',
	'home.jobType': 'Job type',
	'home.gpus': 'GPUs',
	'home.runtime': 'Runtime',
	'home.me': 'Me',
	'home.someone': ({ id }: { id: string }) => `Someone (${id})`,
	'home.noRunsMatch': 'No runs match these filters.',
	'home.noRuns': 'No runs yet.',
	'home.runCount': ({ n }: { n: number }) => count(n, 'run'),
	'home.noPublicProjects': 'No public projects.',
	'home.firstRun': 'Log your first run',
	'home.firstRunBody': 'Runs from every project show up here once they’re logged.',
	'home.installSdk': 'Install the SDK',
	'home.logIn': ({ url }: { url: string }) => `Log in to <url>${url}</url> with this key`,
	'home.logRunTo': ({ org }: { org: string }) => `Log a run to ${org}`,
	'home.createEmptyProject': 'Create an empty project',

	// Home's welcome (greeting.ts): one line per row, picked by the day. `{name}` and the comma
	// before it go when there's no name. Every language keeps the same number of lines in each.
	'home.greetFirst': 'Welcome, {name}\nWelcome to the flock, {name}',
	'home.greetLongAway': 'Been a while, {name}\n{name} returns!',
	'home.greetAway': 'Welcome back, {name}\n{name} returns!',
	'home.greetLanded': ({ n }: { n: number }) =>
		`${n === 1 ? 'One run' : `${n} runs`} landed while you were away`,
	'home.greetNewYear': 'Happy New Year, {name}',
	'home.greetBirdDay': 'Happy Bird Day, {name}',
	'home.greetGroundhogDay': 'Happy Groundhog Day',
	'home.greetHippoDay': 'Happy World Hippo Day, {name}',
	'home.greetPiDay': 'Happy π day',
	'home.greetPenguinDay': 'Happy Penguin Day',
	'home.greetCatDay': 'Happy Cat Day, {name}',
	'home.greetPirateDay': 'Ahoy, {name}',
	'home.greetCoffeeDay': 'Happy Coffee Day',
	'home.greetHalloween': 'Happy Halloween, {name}',
	'home.greetChristmasEve': 'Happy holidays, {name}',
	'home.greetChristmas': 'Merry Christmas, {name}',
	'home.greetYearEnd': 'Last run of the year?',
	'home.greetLunarNewYear': '新年快樂, {name}\nHappy Lunar New Year, {name}',
	'home.greetLantern': 'Happy Lantern Festival',
	'home.greetDragonBoat': 'Happy Dragon Boat Festival, {name}',
	'home.greetMidAutumn': 'Happy Mid-Autumn, {name}\nMooncakes after this run?',
	'home.greetThreeAm': 'It’s 3 am, {name}',
	'home.greetHello': 'Hello, world',
	'home.greetFinal': 'Is this the final one?',
	'home.greetRetry': 'Second time’s the charm, {name}',
	'home.greetDebug': 'Just a quick sanity check',
	'home.greetBaseline': 'Setting the bar, {name}',
	'home.greetAblation': 'Seeing what actually matters?',
	'home.greetEarly': [
		'Good morning',
		'Good morning, {name}',
		'Early start, {name}',
		'Up with the birds, {name}',
		'Still in warmup?',
		'First one in, {name}',
		'Checking on the overnight?',
		'Beat the queue, {name}',
		'Before the cluster wakes up'
	].join('\n'),
	'home.greetMorning': [
		'Good morning',
		'Good morning, {name}',
		'Hey there, {name}',
		'What’s on your mind, {name}?',
		'Morning, {name}',
		'Fresh start',
		'Ready when you are, {name}',
		'Anything good overnight?',
		'See anything interesting, {name}?',
		'Take your time, {name}'
	].join('\n'),
	'home.greetAfternoon': [
		'Good afternoon',
		'Good afternoon, {name}',
		'Back at it, {name}',
		'How’s it going, {name}?',
		'What’s new?',
		'Afternoon, {name}',
		'Hope lunch was good',
		'How’s the curve looking?',
		'Holding steady, {name}?',
		'Still converging, {name}?',
		'Afternoon slump, {name}?'
	].join('\n'),
	'home.greetEvening': [
		'Good evening',
		'Good evening, {name}',
		'Evening, {name}',
		'How was your day, {name}?',
		'Winding down, {name}?',
		'One more run?',
		'One last peek, {name}?',
		'Setting up an overnight?',
		'Kicking one off before dinner?',
		'Good place to pause, {name}?'
	].join('\n'),
	'home.greetLate': [
		'Hello, night owl',
		'What’s on your mind tonight?',
		'Up late, {name}?',
		'The cluster’s all yours',
		'Still here, {name}?',
		'The night shift',
		'The GPUs don’t sleep either',
		'Promised yourself five more minutes?'
	].join('\n'),
	'home.greetLateLive': [
		'Babysitting a run, {name}?',
		'Just you and the loss curve',
		'It’ll still be there in the morning, {name}',
		'Leave it to run, {name}'
	].join('\n'),
	'home.greetNods': [
		'Loss looks down, {name}',
		'Another epoch, another day',
		'Gradients flowing?'
	].join('\n'),
	'home.greetSpring': 'Spring’s here, {name}',
	'home.greetPlumRain': 'Plum rain season',
	'home.greetSummer': 'Stay cool, {name}',
	'home.greetAutumn': 'Cooling off a little',
	'home.greetWinter': 'Warm drink weather',
	// Sunday first, one line a day.
	'home.greetWeekday': [
		'Happy Sunday, {name}',
		'Happy Monday, {name}',
		'Happy Tuesday, {name}',
		'Happy Wednesday, {name}',
		'Happy Thursday, {name}',
		'Happy Friday, {name}',
		'Happy Saturday, {name}'
	].join('\n'),
	'home.greetMondayMorning': 'Ease into Monday, {name}',
	'home.greetFriday': 'That Friday feeling',
	'home.greetFridayNight': 'Queuing a Friday overnight?',
	'home.greetSaturday': 'Welcome to the weekend, {name}',
	'home.greetSunday': 'Sunday session, {name}?',
	'home.greetQuiet': 'All quiet on the cluster\nClear skies on the cluster',
	'home.greetWeekLong': ({ day }: { day: number }) =>
		`Day ${day} — don’t touch anything\nOne run’s on day ${day}`,
	'home.greetDaysLong': ({ day }: { day: number }) => `One run’s on day ${day}`,
	'home.greetInFlight': ({ n }: { n: number }) => `${n === 1 ? 'One run' : `${n} runs`} in flight`,
	'home.greetBusy': ({ n }: { n: number }) => `The flock’s busy\n${n} runs in flight, {name}`,
	'home.greetVeryBusy': ({ n }: { n: number }) =>
		[
			'The flock’s busy',
			'Full flock today',
			'Big sweep today, {name}?',
			'Keeping the GPUs honest',
			`${n} runs in flight, {name}`
		].join('\n'),

	// The command palette: its sections.
	'palette.goTo': 'Go to',
	'palette.thisPage': 'This page',
	'palette.selected': 'Selected',
	'palette.next': 'Next',
	'palette.more': 'More',
	'palette.now': 'Now',
	'palette.pages': 'Pages',
	'palette.folders': 'Folders',
	'palette.datasetFolders': 'Dataset folders',
	'palette.modelFolders': 'Model folders',
	'palette.buckets': 'Buckets',
	'palette.metrics': 'Metrics',
	'palette.views': 'Views',
	// Its rows on every page.
	'palette.pinMetric': 'Pin a metric to Home',
	'palette.pinned': 'Pinned',
	'palette.pinProject': 'Pin project',
	'palette.unpinProject': 'Unpin project',
	'palette.newProject': 'New project…',
	'palette.allGroups': 'All groups',
	'palette.myRuns': 'My runs',
	'palette.myFailedRuns': 'My failed runs',
	'palette.failedRuns': 'Failed runs',
	// The pages of a run, a dataset or a model.
	'palette.results': 'Results',
	'palette.logs': 'Logs',
	'palette.compareWith': 'Compare with…',
	'palette.about': 'About',
	'palette.viewer': 'Viewer',
	'palette.schema': 'Schema',
	'palette.overview': 'Overview',
	'palette.primary': 'Primary',
	// Filter.
	'palette.filter': 'Filter',
	'palette.filterMore': 'Filter…',
	'palette.inUse': 'In use',
	'palette.filterBy': 'Filter by',
	'palette.match': 'Match',
	'palette.matchAny': 'Match any filter',
	'palette.matchAll': 'Match all filters',
	'palette.matchMixed': 'Match some with or',
	'palette.and': 'and',
	'palette.or': 'or',
	'palette.advanced': 'Advanced (and / or)…',
	'palette.clearFilters': 'Clear all filters',
	'palette.clearFilter': ({ column }: { column: string }) => `Clear ${column} filter`,
	'palette.from': 'from',
	'palette.to': 'to',
	'palette.contains': 'contains',
	'palette.containsText': ({ text }: { text: string }) => `contains ${text}`,
	'palette.dates': ({ from, to }: { from?: string; to?: string }) =>
		[from && `from ${from}`, to && `to ${to}`].filter(Boolean).join(', '),
	'palette.dateExample': '7d, yesterday, 2026-11-20…',
	'palette.aNumber': 'A number…',
	'palette.aText': 'Text…',
	// Sort.
	'palette.sort': 'Sort',
	'palette.sortMore': 'Sort…',
	'palette.sortBy': 'Sort by',
	'palette.resetSort': 'Reset sort',
	// A page of runs: its views, and the runs selected.
	'palette.viewMore': 'View…',
	'palette.tagRuns': 'Tag runs',
	'palette.tagRunsMore': 'Tag runs…',
	'palette.addToGroup': 'Add to group',
	'palette.addRunsToGroupMore': 'Add runs to group…',
	'palette.tickRunsFirst': 'Tick the runs first',
	'palette.tagSelected': ({ n }: { n: number }) => `Tag ${n === 1 ? 'run' : `${n} runs`}…`,
	'palette.groupSelected': ({ n }: { n: number }) =>
		`Add ${n === 1 ? 'run' : `${n} runs`} to group…`,
	'palette.compareSelected': ({ n }: { n: number }) => `Compare ${n === 1 ? 'run' : `${n} runs`}…`,
	'palette.boardAdd': ({ n }: { n: number }) =>
		`Add ${n === 1 ? 'run' : `${n} runs`} to leaderboard`,
	'palette.boardRemove': ({ n }: { n: number }) =>
		`Remove ${n === 1 ? 'run' : `${n} runs`} from leaderboard`,
	'palette.deleteTag': 'Delete tag',
	'palette.deleteTagAgain': ({ n }: { n: number }) =>
		`Delete from ${n === 1 ? '1 run' : `${n} runs`}? ⌃X again`,
	'palette.someOf': ({ n, total }: { n: number; total: number }) => `${n} of ${total}`,
	'palette.createTag': ({ name }: { name: string }) => `Create “${name}”`,
	'palette.createGroup': ({ name }: { name: string }) => `Create “${name}”…`,
	'palette.newGroup': 'New group…',
	// Compare.
	'palette.compare': 'Compare',
	'palette.compareMore': 'Compare…',
	'palette.runA': 'Run A',
	'palette.runB': 'Run B',
	'palette.versus': ({ a, b }: { a: string; b: string }) => `${a} vs ${b}`,
	'palette.versusNext': ({ a }: { a: string }) => `${a} vs`,
	'palette.allBenchmarks': 'All benchmarks',

	// The keyboard: places and the `?` sheet's shortcuts.
	'keys.home': 'Home',
	'keys.palette': 'Search and run commands',
	'keys.shortcuts': 'Keyboard shortcuts',
	'keys.properties': 'Hide or show the properties',
	'keys.runViews': 'Table, Visualize, Charts',
	'keys.runLayout': 'On Visualize: stacked or side by side',
	'keys.runPick': 'Pick a run',
	'keys.runTick': 'Tick the run',
	'keys.runOpen': 'Open the run',
	'keys.filter': 'Filter runs',
	'keys.sort': 'Sort runs'
};

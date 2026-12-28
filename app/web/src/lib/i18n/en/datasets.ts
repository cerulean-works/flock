import { count, num } from '../plural.ts';

/** Datasets, their Hugging Face and W&B imports, and traces. */
export default {
	// Shared by the pages and dialogs below.
	'datasets.andMore': ({ n }: { n: number }) => `and ${num(n)} more`,
	'datasets.blend': 'Blend',
	'datasets.dataset': 'Dataset',
	'datasets.example': ({ example }: { example: string }) => `e.g., ${example}`,
	'datasets.fork': 'Fork',
	'datasets.fragments': 'Fragments',
	'datasets.independentNow': ({ path }: { path: string }) => `${path} is now independent`,
	'datasets.inFolder': 'In folder',
	'datasets.latest': 'Latest',
	'datasets.nRows': ({ n }: { n: number }) => `${num(n)} rows`,
	'datasets.nullable': 'Nullable',
	'datasets.path': 'Path',
	'datasets.seed': 'Seed',
	'datasets.source': 'Source',
	'datasets.sources': 'Sources',
	'datasets.unknown': 'Unknown',
	// Paths, tags and cells (lib/datasets.ts), and the server's own answers.
	'datasets.answered': ({ status }: { status: number }) => `Flock answered ${status}`,
	'datasets.notFound': 'Not found',
	'datasets.pathEmpty': 'Enter a path',
	'datasets.pathLong': 'Use at most 512 characters',
	'datasets.pathCharacters':
		'Use letters, digits, dots, hyphens and underscores, with / between folders',
	'datasets.pathVersions': 'A folder can’t be named _versions',
	'datasets.tagEmpty': 'Enter a name',
	'datasets.tagLong': 'Use at most 100 characters',
	'datasets.tagCharacters':
		'Use letters, digits, dots, hyphens and underscores, starting with a letter or digit',
	'datasets.tagDigits': 'Add a letter, since numbers alone are versions',
	'datasets.imageCell': ({ format, size }: { format: string; size: string }) =>
		`${format} image, ${size}`,
	// Blends and datasets made independent, as jobs (lib/forks.ts).
	'datasets.jobs': 'Blends',
	'datasets.jobProgress': ({ dest }: { dest: string }) => `Progress of ${dest}`,
	'datasets.phaseStarting': 'starting',
	'datasets.phaseSampling': 'sampling',
	'datasets.phaseCopying': 'copying',
	'datasets.blendRunning': ({ dest, phase, pct }: { dest: string; phase: string; pct: number }) =>
		`Blend ${dest}: ${phase}, ${pct}%`,
	'datasets.blendFinished': ({ dest, rows }: { dest: string; rows: string }) =>
		`Blended ${rows} rows into ${dest}.`,
	'datasets.blendCancelled': ({ dest }: { dest: string }) => `Blend ${dest} was cancelled.`,
	'datasets.blendInterrupted': ({ dest }: { dest: string }) =>
		`Blend ${dest} stopped when the server restarted.`,
	'datasets.blendFailed': ({ dest }: { dest: string }) => `Blend ${dest} failed.`,
	'datasets.independentRunning': ({
		dest,
		phase,
		pct
	}: {
		dest: string;
		phase: string;
		pct: number;
	}) => `Making independent ${dest}: ${phase}, ${pct}%`,
	'datasets.independentFinished': ({ dest }: { dest: string }) => `${dest} is now independent.`,
	'datasets.independentCancelled': ({ dest }: { dest: string }) =>
		`Making independent ${dest} was cancelled.`,
	'datasets.independentInterrupted': ({ dest }: { dest: string }) =>
		`Making independent ${dest} stopped when the server restarted.`,
	'datasets.independentFailed': ({ dest }: { dest: string }) =>
		`Making independent ${dest} failed.`,
	// AboutTab
	'datasets.noReadme': 'No README. Add a README.md to its folder to describe it.',
	'datasets.readmeCut': 'Showing the first 1 MB of README.md.',
	// BlendColumns
	'datasets.markRenamed': 'renamed',
	'datasets.markCast': 'cast',
	'datasets.markValue': 'value',
	'datasets.choose': 'Choose…',
	'datasets.null': 'Null',
	'datasets.value': 'Value',
	'datasets.valueMore': 'Value…',
	'datasets.sourceShown': 'Source shown',
	'datasets.columnInBlend': 'Column in the blend',
	'datasets.orderAndRemove': 'Order and remove',
	'datasets.nameOfColumn': ({ n }: { n: number }) => `Name of column ${n}`,
	'datasets.typeOf': ({ column }: { column: string }) => `Type of ${column}`,
	'datasets.canBeNull': ({ column }: { column: string }) => `${column} can be null`,
	'datasets.columnFrom': ({ column, source }: { column: string; source: string }) =>
		`${column} from ${source}`,
	'datasets.cannotBecome': ({ from, to }: { from: string; to: string }) =>
		`${from}, can’t become ${to}`,
	'datasets.valueEveryRow': 'Value for every row',
	'datasets.valueOf': ({ column, source }: { column: string; source: string }) =>
		`Value of ${column} for ${source}`,
	'datasets.moveUp': ({ name }: { name: string }) => `Move ${name} up`,
	'datasets.moveDown': ({ name }: { name: string }) => `Move ${name} down`,
	'datasets.removeColumn': ({ name }: { name: string }) => `Remove ${name}`,
	'datasets.addSourceColumn': 'Add a column naming each row’s source',
	'datasets.notInBlend': 'Not in the blend',
	'datasets.columnsNotInBlend': 'Source columns not in the blend',
	'datasets.addColumnFrom': ({ column, source }: { column: string; source: string }) =>
		`Add ${column} from ${source}, null for the other sources`,
	// BlendDialog
	'datasets.newBlend': 'New blend',
	'datasets.newBlendHint': 'No rows are copied; the same seed always picks the same rows.',
	'datasets.steps': 'Steps',
	'datasets.confirm': 'Confirm',
	'datasets.amountsAs': 'Amounts as',
	'datasets.rowCounts': 'Row counts',
	'datasets.percentages': 'Percentages of a total',
	'datasets.sourceN': ({ n }: { n: number }) => `Source ${n}`,
	'datasets.versionOfSource': ({ n }: { n: number }) => `Version of source ${n}`,
	'datasets.rowsFromSource': ({ n }: { n: number }) => `Rows from source ${n}`,
	'datasets.percentageFromSource': ({ n }: { n: number }) => `Percentage from source ${n}`,
	'datasets.removeSource': ({ n }: { n: number }) => `Remove source ${n}`,
	'datasets.addSource': 'Add a source',
	'datasets.totalRows': 'Total rows',
	'datasets.seedWhole': 'The seed is a whole number.',
	'datasets.nameBlend': 'Name the blend.',
	'datasets.nameProblem': ({ problem }: { problem: string }) => `Name: ${problem}`,
	'datasets.amountsNumbers': 'Amounts are numbers, such as 100000, 100k or 66%.',
	'datasets.seedWhat': 'What the seed does',
	'datasets.seedHelp':
		'The seed decides which rows are taken from each source. The same sources, amounts and seed always give the same blend, so it can be made again exactly; another seed gives another sample of the same mix.',
	'datasets.randomSeed': 'Use a random seed',
	'datasets.oversample': 'Allow taking a source more than once, when it has fewer rows than asked',
	'datasets.columnsMatch': ({ total }: { total: number }) => `${num(total)}, all sources match`,
	'datasets.columnsUndecided': ({ total, n }: { total: number; n: number }) =>
		`${num(total)} · ${num(n)} need${n === 1 ? 's' : ''} a decision`,
	'datasets.columnsChanged': ({ total }: { total: number }) =>
		`${num(total)} · some renamed, cast or filled`,
	'datasets.blendSummary': ({
		rows,
		to,
		seed,
		oversampled
	}: {
		rows: number;
		to: string;
		seed: number | null;
		oversampled: boolean;
	}) =>
		`Blend <num>${num(rows)}</num> rows into <code>${to}</code> with seed <num>${seed}</num>${oversampled ? ', oversampled' : ''}.`,
	'datasets.rowsTaken': 'Rows taken',
	'datasets.ofItsRows': 'Of its rows',
	'datasets.sourceVersionLatest': ({ version }: { version: number }) => `v${version} · latest`,
	'datasets.shareOf': ({ share, total }: { share: string; total: number }) =>
		`${share} of ${num(total)}`,
	'datasets.columnsNamed': ({ n, names }: { n: number; names: string }) =>
		`${count(n, 'column')}: <code>${names}</code>.`,
	'datasets.writesColumns': ({ n, names }: { n: number; names: string }) =>
		`Writes only the ${names} column${n === 1 ? '' : 's'} for the sources that fill or cast ${n === 1 ? 'it' : 'them'}; every other value is read from the sources in place.`,
	'datasets.writesNothing':
		'No row data is written: every value is read from the sources in place.',
	'datasets.next': 'Next',
	'datasets.createBlend': 'Create blend',
	'datasets.blendStarted': ({ dest }: { dest: string }) => `Blending into ${dest}`,
	// CellView, RowsTab and ImageDialog
	'datasets.characters': ({ n }: { n: number }) => `${num(n)} characters`,
	'datasets.pickColumn': 'Pick a column to show.',
	'datasets.noRowsOnPage': 'No rows on this page.',
	'datasets.noRows': 'This version has no rows.',
	'datasets.openRow': ({ n }: { n: number }) => `Open row ${n}`,
	'datasets.closeRow': ({ n }: { n: number }) => `Close row ${n}`,
	'datasets.openTrace': 'Open trace',
	'datasets.rowPages': 'Row pages',
	'datasets.rowN': ({ n }: { n: number }) => `Row ${num(n)}`,
	'datasets.imageAlt': ({ column, row }: { column: string; row: number }) =>
		`${column}, row ${row}`,
	'datasets.image': 'Image',
	'datasets.dimensions': 'Dimensions',
	'datasets.pixels': ({ w, h }: { w: number; h: number }) => `${w} × ${h} pixels`,
	'datasets.format': 'Format',
	// ColumnsPicker
	'datasets.showAll': 'Show all',
	// DatasetPicker
	'datasets.chooseDataset': 'Choose a dataset',
	'datasets.folder': 'Folder',
	'datasets.upFolder': 'Up a folder',
	'datasets.foldersNoun': 'folders',
	'datasets.datasetsNoun': 'datasets',
	'datasets.searchFolders': 'Search folders',
	'datasets.searchDatasets': 'Search datasets',
	'datasets.searchFoldersMore': 'Search folders…',
	'datasets.searchDatasetsMore': 'Search datasets…',
	'datasets.forkMark': 'fork',
	'datasets.blendMark': 'blend',
	'datasets.putItIn': ({ folder }: { folder: string }) => `Put it in <code>${folder}</code>`,
	// DatasetProperties
	'datasets.versionN': ({ version }: { version: number }) => `Version ${version}`,
	'datasets.rows': 'Rows',
	'datasets.dataSize': 'Data size',
	'datasets.written': 'Written',
	'datasets.tag': 'Tag',
	'datasets.timesItsRows': ({ times }: { times: string }) => `${times}× its rows`,
	'datasets.percentOfItsRows': ({ percent }: { percent: string }) => `${percent}% of its rows`,
	'datasets.forkedFrom': 'Forked from',
	'datasets.split': 'Split',
	'datasets.byPercentage': ({ total }: { total: number }) => `By percentage of ${num(total)}`,
	'datasets.byRowCount': 'By row count',
	'datasets.oversampled': 'Oversampled',
	'datasets.yes': 'Yes',
	'datasets.ownCopy': 'It has its own copy of the rows now.',
	'datasets.blendAgain': 'Blend again…',
	'datasets.makeIndependentMore': 'Make independent…',
	'datasets.dependents': 'Datasets reading this one',
	'datasets.readBy': 'Read by',
	'datasets.inTrash': ({ n }: { n: number }) => `${num(n)} in the trash`,
	'datasets.heldInPlace': 'It can’t be renamed, moved or deleted while they read it.',
	// DatasetView
	'datasets.about': 'About',
	'datasets.viewer': 'Viewer',
	'datasets.trace': 'Trace',
	'datasets.schema': 'Schema',
	'datasets.held': ({ n }: { n: number }) =>
		`Read by ${count(n, 'dataset')}, so it can’t be renamed or deleted. See About.`,
	'datasets.nowPrivate': ({ name }: { name: string }) => `${name} is now private`,
	'datasets.nowPublic': ({ name }: { name: string }) => `${name} is now public`,
	'datasets.public': 'Public',
	'datasets.publicHint': 'Anyone with the link can see every version of it',
	'datasets.newerAvailable': ({ version }: { version: number }) => `v${version} available`,
	'datasets.newerHint': 'A newer version was written',
	'datasets.tracesNoun': 'traces',
	'datasets.tracePlaceholder': 'Trace id, or run / seed',
	'datasets.moreActions': 'More dataset actions',
	'datasets.accessInS3': 'Access in S3',
	'datasets.browseFiles': 'Browse files',
	'datasets.makePrivate': 'Make private',
	'datasets.makePublic': 'Make public',
	'datasets.makePublicMore': 'Make public…',
	'datasets.makePublicAsk': ({ name }: { name: string }) => `Make ${name} public?`,
	'datasets.makePublicHint':
		'Anyone with the link will be able to see every version of this dataset. Check that none of them hold secrets.',
	'datasets.unreadable': 'This dataset couldn’t be read.',
	// DeleteDatasetDialog and DeleteDatasetsDialog
	'datasets.deleteAsk': ({ n, name }: { n: number; name?: string }) =>
		`Delete ${name ?? count(n, 'item')}?`,
	'datasets.restorable': ({ n, days }: { n: number; days: number }) =>
		`Org admins can restore ${n === 1 ? 'it' : 'them'} for ${days} days.`,
	'datasets.foldersWhole': 'Folders are deleted with everything in them.',
	'datasets.deleteDataset': 'Delete dataset',
	'datasets.deleteFolder': 'Delete folder',
	'datasets.deleteItems': ({ n }: { n: number }) => `Delete ${count(n, 'item')}`,
	'datasets.deletedItems': ({ n, name }: { n: number; name?: string }) =>
		`Deleted ${name ?? count(n, 'item')}`,
	'datasets.notDeleted': ({ n }: { n: number }) =>
		`${count(n, 'item')} ${n === 1 ? 'wasn’t' : 'weren’t'} deleted.`,
	// DeletedDatasets
	'datasets.daysLeft': ({ days }: { days: number }) => `${count(days, 'day')} left`,
	'datasets.lastDay': 'Removed within a day',
	'datasets.trashHint': ({ days }: { days: number }) =>
		`Datasets and folders deleted from the Datasets tab stay here for ${days} days, then they’re removed for good.`,
	'datasets.actions': 'Actions',
	'datasets.deletedAt': 'Deleted',
	'datasets.deletedBy': ({ time, name }: { time: string; name: string }) => `${time} by ${name}`,
	'datasets.beingMoved': 'Still being moved',
	'datasets.purgeMore': 'Delete for good…',
	'datasets.noneDeleted': 'No deleted datasets.',
	// FolderView
	'datasets.none': 'No datasets yet',
	'datasets.noneInProject': ({ project }: { project: string }) => `No datasets in ${project} yet`,
	'datasets.writeInto': ({ bucket }: { bucket: string }) =>
		`Write a Lance dataset into <code>${bucket}</code> and it shows up here.`,
	'datasets.writeWhere': 'Write a Lance dataset where <code>location</code> says.',
	'datasets.longLivedKey':
		'Tools that can’t run <code>flock</code> can use a long-lived key from your <link>account page</link>.',
	'datasets.folderEmpty': 'This folder is empty.',
	'datasets.nDatasets': ({ n }: { n: number }) => count(n, 'dataset'),
	'datasets.nFolders': ({ n }: { n: number }) => count(n, 'folder'),
	'datasets.nItems': ({ n }: { n: number }) => count(n, 'item'),
	// ForkDialog
	'datasets.nameFork': 'Name the fork',
	'datasets.forkElsewhere': 'Choose a new name or folder for the fork',
	'datasets.forkedTo': ({ path }: { path: string }) => `Forked to ${path}`,
	'datasets.forkPath': ({ path }: { path: string }) => `Fork ${path}`,
	'datasets.forkHint': ({ path }: { path: string }) => `Edits to the fork leave ${path} as it is.`,
	// IndependentDialog
	'datasets.independentAsk': ({ path }: { path: string }) => `Make ${path} independent?`,
	'datasets.independentHint': ({ size }: { size: string | null }) =>
		`Its rows are copied into its own files${size === null ? '' : ` (about ${size})`}, so it stops reading its sources and they can be moved or deleted again. Its earlier versions and their tags are removed.`,
	'datasets.independentEnded': ({ state }: { state: string }) => `It ${state}.`,
	'datasets.copying': ({ pct }: { pct: number }) => `Copying… ${pct}%`,
	'datasets.makeIndependent': 'Make independent',
	// MoveDatasetsDialog
	'datasets.alreadyHere': ({ n }: { n: number }): string =>
		n === 1 ? 'It’s already in this folder' : 'They’re already in this folder',
	'datasets.moveItems': ({ n, name }: { n: number; name?: string }) =>
		`Move ${name ?? count(n, 'item')}`,
	'datasets.moveAcross': 'To another folder, here or in another project.',
	'datasets.moveWithin': ({ bucket }: { bucket: string }) => `To another folder in ${bucket}.`,
	'datasets.moved': ({
		n,
		name,
		folder,
		scope
	}: {
		n: number;
		name?: string;
		folder: string;
		scope?: string;
	}) => `Moved ${name ?? count(n, 'item')} to ${folder}${scope ? ` in ${scope}` : ''}`,
	'datasets.notMoved': ({ n }: { n: number }) => `${count(n, 'item')} didn’t move.`,
	// NewFolderButton
	'datasets.newFolder': 'New folder',
	// PurgeDatasetDialog
	'datasets.purged': ({ path }: { path: string }) => `Deleted ${path} for good`,
	'datasets.purgeAsk': ({ path }: { path: string }) => `Delete ${path} for good?`,
	'datasets.purgeHint': ({ folder }: { folder: boolean }) =>
		`It’s removed from the trash with ${folder ? 'everything in it' : 'all its versions'}. There is no undo.`,
	'datasets.purge': 'Delete for good',
	// RemoveTagDialog and TagDialog
	'datasets.tagRemoved': ({ tag }: { tag: string }) => `Removed ${tag}`,
	'datasets.removeTagAsk': ({ tag }: { tag: string }) => `Remove the tag ${tag}?`,
	'datasets.removeTagHint': ({ tag, version }: { tag: string; version: number }) =>
		`Scripts and jobs that load this dataset by ${tag} will stop working. Version ${version} stays, and only the tag is removed.`,
	'datasets.removeTag': 'Remove tag',
	'datasets.tagMoved': ({ tag, version }: { tag: string; version: number }) =>
		`Moved ${tag} to version ${version}`,
	'datasets.tagged': ({ version }: { version: number }) => `Tagged version ${version}`,
	'datasets.tagVersion': ({ version }: { version: number }) => `Tag version ${version}`,
	'datasets.moveTag': 'Move tag',
	'datasets.addTag': 'Add tag',
	'datasets.tagTaken': ({ tag, on, version }: { tag: string; on: number; version: number }) =>
		`${tag} is on version ${on}. Move it to version ${version}?`,
	'datasets.tagHint': 'Lance keeps tagged versions when it cleans up old ones.',
	// RenameDialog
	'datasets.renamedTo': ({ path }: { path: string }) => `Renamed to ${path}`,
	'datasets.renamePath': ({ path }: { path: string }) => `Rename ${path}`,
	'datasets.newPath': 'New path',
	'datasets.renameFolderHint': 'Everything in it moves with it.',
	'datasets.renameHint': 'Anything still writing to the old path will create a new dataset there.',
	// RestoreDatasetDialog
	'datasets.restored': ({ path }: { path: string }) => `Restored ${path}`,
	'datasets.restoreAsk': ({ path }: { path: string }) => `Restore ${path}?`,
	'datasets.restoreTaken': ({ path }: { path: string }) =>
		`Something already exists at ${path}. Restore it to another path.`,
	'datasets.restoreHint': ({
		path,
		project,
		folder
	}: {
		path: string;
		project?: string | null;
		folder: boolean;
	}) =>
		`It goes back to ${path}${project ? ` in ${project}` : ''} ${folder ? 'with everything in it' : 'with all its versions'}.`,
	// S3AccessDialog
	'datasets.s3Uri': 'S3 URI',
	'datasets.copyS3Uri': 'Copy S3 URI',
	'datasets.endpoint': 'Endpoint',
	'datasets.copyEndpoint': 'Copy endpoint',
	'datasets.createS3Keys': 'You can create S3 keys on your <link>account page</link>.',
	// SchemaField and SchemaTab
	'datasets.showFields': ({ name }: { name: string }) => `Show the fields of ${name}`,
	'datasets.hideFields': ({ name }: { name: string }) => `Hide the fields of ${name}`,
	'datasets.metadataOf': ({ name }: { name: string }) => `Metadata of ${name}`,
	'datasets.fieldNullable': 'nullable',
	'datasets.fieldRequired': 'required',
	'datasets.column': 'Column',
	'datasets.nulls': 'Nulls',
	'datasets.details': 'Details',
	'datasets.storageVersion': 'Data storage version',
	'datasets.stableRowIds': 'Stable row IDs',
	'datasets.on': 'On',
	'datasets.off': 'Off',
	'datasets.indices': 'Indices',
	'datasets.noIndices': 'This version has no indices.',
	'datasets.schemaMetadata': 'Schema metadata',
	'datasets.noMetadata': 'This schema has no metadata.',
	// VersionSelect and VersionsTab
	'datasets.olderVersions': 'Show older versions',
	'datasets.change': 'Change',
	'datasets.rowsChange': ({ delta }: { delta: number }) =>
		`${delta > 0 ? '+' : '−'}${count(Math.abs(delta), 'row')}`,
	'datasets.viewVersion': ({ version }: { version: number }) => `View version ${version}`,
	'datasets.tagsOf': ({ version }: { version: number }) => `Tags of version ${version}`,
	'datasets.keptHint': "Forks or blends read this version, so it's never cleaned up (D173).",
	'datasets.keptFor': ({ n }: { n: number }) => `kept for ${count(n, 'dataset')}`,
	'datasets.addTagMore': 'Add tag…',
	'datasets.removeTagMore': ({ tag }: { tag: string }) => `Remove tag ${tag}…`,

	// Hugging Face imports: lib/hf.ts
	'imports.repoEmpty': 'Enter a repository',
	'imports.repoShape': 'Enter the repository as owner/name',
	'imports.downloading': ({ done, total }: { done: string; total: string }) =>
		`Downloading. ${done} of ${total}`,
	'imports.converting': ({ done, total }: { done: number; total: number }) =>
		`Converting to Lance. ${done} of ${total} files`,
	'imports.uploading': ({ done, total }: { done: string; total: string }) =>
		`Uploading. ${done} of ${total}`,
	'imports.checking': 'Checking the files',
	'imports.starting': 'Starting',
	'imports.existing': ({ repo, version }: { repo: string; version?: number }) =>
		`${repo} was already imported as version ${version}.`,
	'imports.imported': ({ repo }: { repo: string }) => `Imported ${repo}.`,
	'imports.importFailed': ({ repo }: { repo: string }) => `The import of ${repo} failed.`,
	'imports.importCancelled': ({ repo }: { repo: string }) => `The import of ${repo} was cancelled.`,
	'imports.importInterrupted': ({ repo }: { repo: string }) =>
		`The import of ${repo} stopped when the server restarted. Start it again.`,
	'imports.importing': ({ repo }: { repo: string }) => `Importing ${repo}`,
	// HFImportButton and HFImportRows
	'imports.fromHF': 'Import from HF',
	'imports.fromHuggingFace': 'Import from Hugging Face',
	'imports.rows': 'Imports from Hugging Face',
	'imports.importingInto': ({ repo, dest }: { repo: string; dest: string }) =>
		`Importing <code>${repo}</code> into <code>${dest}</code>`,
	'imports.progressOf': ({ repo }: { repo: string }) => `Progress of the import of ${repo}`,
	// HFDatasetDialog and HFModelDialog
	'imports.dataset': 'Import a dataset from Hugging Face',
	'imports.model': 'Import a model from Hugging Face',
	'imports.repository': 'Repository',
	'imports.change': 'Change',
	'imports.accessToken': 'Access token',
	'imports.datasetTokenHint': 'Only for gated and private datasets. Flock doesn’t keep it.',
	'imports.modelTokenHint': 'Only for gated and private models. Flock doesn’t keep it.',
	'imports.configsAndSplits': 'Configs and splits',
	'imports.splits': 'Splits',
	'imports.splitOf': ({ split, config }: { split: string; config: string }) =>
		`${split} of ${config}`,
	'imports.tooLarge': ({ size, max }: { size: string; max: string }) =>
		`This is ${size}, more than the ${max} this server imports. Run it with flock instead.`,
	'imports.import': 'Import',
	'imports.continue': 'Continue',
	'imports.modelNameEmpty': 'Enter a model name',
	'imports.revision': 'Revision',
	'imports.modelName': 'Model name',
	'imports.makePrimary': 'Make it the primary version',
	// OrgImport (W&B)
	'imports.stateRunning': 'Importing',
	'imports.stateFinished': 'Finished',
	'imports.stateFailed': 'Failed',
	'imports.stateCancelled': 'Cancelled',
	'imports.stateInterrupted': 'Interrupted',
	'imports.runsImportedFrom': ({ n, entity }: { n: number; entity: string }) =>
		`Imported ${count(n, 'run')} from ${entity}`,
	'imports.started': 'Import started',
	'imports.cancelled': 'Import cancelled',
	'imports.alreadyEnded': 'The import had already ended',
	'imports.from': ({ entity }: { entity: string }) => `From <name>${entity}</name>`,
	'imports.fromServer': ({ entity, server }: { entity: string; server: string }) =>
		`From <name>${entity}</name> <server>on ${server}</server>`,
	'imports.endedAt': ({ time }: { time: string }) => `Ended ${time}`,
	'imports.startedAt': ({ time }: { time: string }) => `Started ${time}`,
	'imports.runsImported': 'Runs imported',
	'imports.runsDone': ({ done, total }: { done: number; total: number }) =>
		`${num(done)} of ${count(total, 'run')}`,
	'imports.projectsDone': ({ done, total }: { done: number; total: number }) =>
		`${num(done)} of ${count(total, 'project')}`,
	'imports.copying': ({ project }: { project: string }) => `Copying <name>${project}</name>`,
	'imports.alreadyHere': ({ n }: { n: number }) => `${num(n)} already here`,
	'imports.nFailed': ({ n }: { n: number }) => `${num(n)} failed`,
	'imports.stoppedByError': 'Stopped by an error.',
	'imports.lastError': 'Last error.',
	'imports.interruptedHint':
		'Flock restarted during the import and doesn’t keep the API key. Resume it with the key and the runs already copied are skipped.',
	'imports.cancel': 'Cancel import',
	'imports.resume': 'Resume import',
	'imports.start': 'Start import',
	'imports.copyEverything': ({ org }: { org: string }) =>
		`Copy every project and run from a W&B team or user into ${org}.`,
	'imports.fromWandb': 'Import from W&B',
	'imports.runsSkipped': ({ org }: { org: string }) => `Runs already in ${org} are skipped.`,
	// WandbImportFields
	'imports.wandbRuns': 'Import runs from W&B',
	'imports.wandbRunsHint':
		'Copies every project and run from a W&B team or user, in the background.',
	'imports.wandbEntity': 'W&B entity',
	'imports.wandbEntityHint': 'The team or user in <code>wandb.ai/<entity></code>.',
	'imports.wandbEntityBlank': ({ org }: { org: string }) => `Leave blank for “${org}”.`,
	'imports.wandbKey': 'W&B API key',
	'imports.wandbKeyHint':
		'From <link>wandb.ai/authorize</link>. It’s used for this import only and never stored.',
	'imports.wandbServer': 'W&B server <note>(optional)</note>',
	'imports.wandbServerHint': 'Only for W&B Dedicated Cloud or a self-managed server.',

	// Traces: lib/traces.ts
	'traces.held': 'Held text',
	'traces.exam': 'Exam text',
	'traces.unknownLicence': 'Text of unknown licence',
	'traces.unchecked': 'Text not checked for exam items',
	'traces.admitted': 'Admitted',
	'traces.refused': 'Refused',
	'traces.refusedFor': ({ reason }: { reason: string }) => `Refused: ${reason}`,
	'traces.passed': 'Passed',
	'traces.notPassed': 'Not passed',
	'traces.notPassedFor': ({ reason }: { reason: string }) => `Not passed: ${reason}`,
	'traces.recorded': 'Recorded',
	// TraceProperties
	'traces.writer': 'Writer',
	'traces.domain': 'Domain',
	'traces.kind': 'Kind',
	'traces.licence': 'Licence',
	'traces.tokens': 'Tokens',
	'traces.tokensInOut': ({ input, output }: { input: string; output: string }) =>
		`${input} in, ${output} out`,
	'traces.started': 'Started',
	// TraceTab
	'traces.whole': 'Whole trace',
	'traces.callNotShown': 'On a call not shown',
	'traces.searchHint': 'Search for a trace by its id, or by its run and seed.',
	'traces.notFound': ({ search }: { search: string }) => `No trace for ${search} in this version.`,
	'traces.needsRun': 'To find one by its seed, type its run too: run / seed.',
	'traces.noAdmission': 'No admission recorded',
	'traces.verdictsNotRead': 'Verdicts not read',
	'traces.noVerdict': 'No verdict recorded',
	'traces.reasons': ({ reasons }: { reasons: string[] }) => reasons.join('. '),
	'traces.readingNewest': 'Reading the newest rows…',
	'traces.newestUnread': 'The newest rows couldn’t be read.',
	'traces.newestVerdictsUnread': 'The newest verdicts couldn’t be read.',
	'traces.moreRows': 'This trace has more rows than are shown.',
	'traces.tokensFinish': ({
		input,
		output,
		finish
	}: {
		input: string;
		output: string;
		finish: string;
	}) => `${input} in, ${output} out, finish ${finish}`,
	'traces.prompt': 'Prompt',
	'traces.answer': 'Answer',
	'traces.checks': 'Checks'
};

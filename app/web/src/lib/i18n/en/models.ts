import { count, num } from '../plural.ts';

/** The Models and Storage tabs, and S3 keys. */
export default {
	// Shared by the Models tab's pages and dialogs.
	'models.model': 'Model',
	'models.count': ({ n }: { n: number }) => count(n, 'model'),
	'models.versionNumber': ({ version }: { version: number | string }) => `Version ${version}`,
	'models.primary': 'Primary',
	'models.latestTag': 'latest',
	'models.newName': 'New name',
	'models.newFolder': 'New folder',
	'models.createFolder': 'Create folder',
	'models.renameNamed': ({ name }: { name: string }) => `Rename ${name}`,
	'models.deleteForGood': 'Delete for good',
	'models.deleteVersion': 'Delete version',
	'models.makePrimary': 'Make primary',
	'models.notFound': 'Not found',
	'models.flockAnswered': ({ status }: { status: number }) => `Flock answered ${status}`,
	// Names and tags (models.ts).
	'models.enterName': 'Enter a name',
	'models.nameTooLong': ({ limit }: { limit: number }) => `Use at most ${limit} characters`,
	'models.namePartTooLong': 'Use at most 100 characters between slashes',
	'models.nameLetters':
		'Use lowercase letters, digits, dots, hyphens and underscores, each part starting with a letter or digit, with / between folders',
	'models.tagIsPrimary': 'That name is for the primary version, so it can’t be a tag',
	'models.oneFolderName': 'Enter one folder name, without slashes',
	// FolderPicker
	'models.folder': 'Folder',
	'models.foldersNoun': 'folders',
	'models.searchFolders': 'Search folders',
	'models.searchFoldersPlaceholder': 'Search folders…',
	'models.newFolderName': 'New folder name',
	'models.folderExample': 'e.g., archive',
	'models.oneFolder': 'One folder at a time',
	// VersionPicker
	'models.versionPicked': ({ version, mark }: { version: number; mark: string | null }) =>
		`Version ${version}${mark ? `, ${mark}` : ''}`,
	'models.versionsNoun': 'versions',
	'models.searchVersions': 'Search versions',
	'models.searchVersionsPlaceholder': 'Search versions…',
	// DeleteModelDialog, DeleteModelsDialog
	'models.deleteTitle': ({ name }: { name: string }) => `Delete ${name}?`,
	'models.deleteBody': ({ versions, days }: { versions: number; days: number }) =>
		`${
			!versions
				? ''
				: `This deletes ${versions === 1 ? 'its only version' : `all ${count(versions, 'version')}`}. `
		}Org admins can restore it for ${days} days.`,
	'models.deleteModel': 'Delete model',
	'models.deleteManyTitle': ({ n }: { n: number }) => `Delete ${count(n, 'model')}?`,
	'models.deleteManyBody': ({ days }: { days: number }) =>
		`All their versions are deleted. Org admins can restore them for ${days} days.`,
	'models.deleteMany': ({ n }: { n: number }) => `Delete ${count(n, 'model')}`,
	'models.deletedMany': ({ n }: { n: number }) => `Deleted ${count(n, 'model')}`,
	'models.notDeleted': ({ n }: { n: number }) =>
		`${count(n, 'model')} ${n === 1 ? 'wasn’t' : 'weren’t'} deleted.`,
	'models.andMore': ({ n }: { n: number }) => `and ${num(n)} more`,
	// DeleteVersionDialog
	'models.deleteVersionTitle': ({ version }: { version: number | string }) =>
		`Delete version ${version}?`,
	'models.deleteVersionBody': ({ days }: { days: number }) =>
		`Org admins can restore it for ${days} days.`,
	'models.versionIsPrimary': ({ version }: { version: number }) =>
		`Version ${version} is the primary version. Make another version primary first.`,
	'models.versionIsTagged': ({ version, tags }: { version: number; tags: string }) =>
		`Version ${version} is tagged ${tags}. Move or remove the tags first.`,
	'models.versionScored': ({ n }: { n: number }) =>
		`${count(n, 'eval run')} scored this version. Their results stay, but the version they name can’t be loaded after it’s deleted.`,
	// DeletedModels
	'models.trashIntro': ({ days }: { days: number }) =>
		`Models and versions deleted from the Models tab stay here for ${days} days, then they’re removed for good.`,
	'models.trashEmpty': 'No deleted models.',
	'models.actions': 'Actions',
	'models.modelWithVersions': ({ n }: { n: number }) => `Model with ${count(n, 'version')}`,
	'models.daysLeft': ({ n }: { n: number }) => `${count(n, 'day')} left`,
	'models.lastDay': 'Removed within a day',
	'models.deletedTime': 'Deleted',
	'models.deletedAtBy': ({ when, who }: { when: string; who: string | null }) =>
		`${when}${who ? ` by ${who}` : ''}`,
	'models.stillMoving': 'Still being moved',
	'models.deleteForGoodMore': 'Delete for good…',
	// PurgeModelDialog, RestoreModelDialog
	'models.purgeTitle': ({ name }: { name: string }) => `Delete ${name} for good?`,
	'models.purgeModelBody': 'It’s removed from the trash with all its versions. There is no undo.',
	'models.purgeVersionBody':
		'It’s removed from the trash. Its number is never used again. There is no undo.',
	'models.purged': ({ name }: { name: string }) => `Deleted ${name} for good`,
	'models.restoreTitle': ({ name }: { name: string }) => `Restore ${name}?`,
	'models.restoreModelBody': ({ n }: { n: number }) =>
		`It comes back with the ${count(n, 'version')} deleted with it, and its tags.`,
	'models.restoreVersionBody': ({ version, tags }: { version: number; tags: string }) =>
		`It comes back as version ${version}${tags ? `, with ${tags}` : ''}.`,
	'models.restored': ({ name }: { name: string }) => `Restored ${name}`,
	// EvalsTab
	'models.noEvals': 'No eval runs have scored this version yet. Score it with:',
	'models.copyCommand': 'Copy command',
	'models.evalsUnreadable': 'The eval runs of this version can’t be read.',
	'models.compareItems': 'Compare items',
	'models.checkTwo': 'Check two runs to compare them doc by doc.',
	'models.score': 'Score',
	'models.compareRun': ({ name }: { name: string }) => `Compare ${name}`,
	'models.suite': 'suite',
	'models.noScores':
		'No results file of these runs scores this version, so there are no scores to show.',
	// FilesTab, OverviewTab
	'models.path': 'Path',
	'models.notJsonObject': 'This file isn’t a JSON object.',
	'models.noReadme': 'No README. Add a README.md to the folder you push to describe it.',
	// FolderDialog, NewFolderButton
	'models.moveFolder': ({ name }: { name: string }) => `Move ${name}`,
	'models.deleteFolder': ({ name }: { name: string }) => `Delete ${name}`,
	'models.folderNotEmpty':
		'Only an empty folder can be deleted. Move or delete the models in it first.',
	'models.folderEmpty': 'The folder has no models, so nothing else is deleted.',
	'models.folderMoves':
		'Its models go with it. Code that loads them by their old names stops working.',
	'models.enterNewName': 'Enter a new name',
	'models.alreadyHere': 'It’s already here',
	'models.renamedTo': ({ name }: { name: string }) => `Renamed to ${name}`,
	'models.folderMoved': ({ to, project }: { to: string; project: string | null }) =>
		`Moved to ${to}${project === null ? '' : ` in ${project}`}`,
	'models.intoFolder': 'Into folder',
	// LoadDialog
	'models.loadTitle': ({ version }: { version: number }) => `Load version ${version}`,
	'models.primaryVersion': 'The primary version',
	'models.inPython': 'In Python',
	'models.fromShell': 'From the shell',
	// MakePrimaryDialog
	'models.makePrimaryTitle': ({ version }: { version: number }) =>
		`Make version ${version} primary?`,
	'models.makePrimaryBody': ({
		model,
		version,
		current
	}: {
		model: string;
		version: number;
		current: number | null;
	}) =>
		`Loading ${model} without a version will give version ${version}${
			current === null ? '' : ` instead of ${current}`
		}.`,
	'models.isPrimary': ({ version }: { version: number }) => `Version ${version} is primary`,
	// ModelList
	'models.latest': 'Latest',
	'models.emptyFolder': 'This folder is empty',
	'models.emptyFolderBody': ({ path }: { path: string }) =>
		`Move a model here, or save one under ${path}/.`,
	'models.none': 'No models yet',
	'models.noneInProject': ({ project }: { project: string }) => `No models in ${project} yet`,
	'models.noneBody': 'Save a model from Python and it shows up here.',
	'models.pushFolder': ({ command }: { command: string }) =>
		`You can also push a folder with <code>${command}</code>.`,
	// ModelProperties
	'models.step': 'Step',
	'models.pushed': 'Pushed',
	'models.pushedBy': 'Pushed by',
	'models.tag': 'Tag',
	'models.digest': 'Digest',
	'models.lineage': 'Lineage',
	'models.madePrimary': 'Made primary',
	'models.madePrimaryBy': 'By',
	// ModelRetention
	'models.retention': 'Model retention',
	'models.retentionIntro': ({ days }: { days: number }) =>
		`When this is on, Flock deletes older versions that aren’t primary, have no tag other than a checkpoint tag and have no eval runs. They wait in Deleted models for ${days} days.`,
	'models.on': 'On',
	'models.off': 'Off',
	'models.keepNewest':
		'<label>Keep the newest</label> <field></field> <unit>untagged versions of each model</unit>',
	'models.versionsToKeep': 'Untagged versions to keep',
	'models.enterVersions': 'Enter a whole number of versions, from 1 up',
	'models.retentionOn': 'Retention turned on',
	'models.turnOnRetention': 'Turn on model retention',
	'models.turnOn': 'Turn on',
	// ModelView
	'models.overview': 'Overview',
	'models.load': 'Load',
	'models.moreActions': 'More model actions',
	'models.browseFiles': 'Browse files',
	'models.noVersion': 'No versions yet. A version appears once its upload finishes.',
	// MoveModelsDialog
	'models.moveTitle': ({ n, name }: { n: number; name: string }) =>
		`Move ${n === 1 ? name : count(n, 'model')}`,
	'models.moveBody': ({ n }: { n: number }) =>
		`To another folder, here or in another project. Code that loads ${n === 1 ? 'it' : 'them'} by the old name stops working.`,
	'models.alreadyInFolder': ({ n }: { n: number }): string =>
		n === 1 ? 'It’s already in this folder' : 'They’re already in this folder',
	'models.notMoved': ({ n }: { n: number }) => `${count(n, 'model')} didn’t move.`,
	'models.moved': ({
		n,
		name,
		to,
		project
	}: {
		n: number;
		/** The model's name when only one was to move. */
		name: string | null;
		to: string;
		/** The project moved to, when it isn't the one `to` names or the models were in. */
		project: string | null;
	}) => `Moved ${name ?? count(n, 'model')} to ${to}${project === null ? '' : ` in ${project}`}`,
	// RemoveTagDialog, RenameModelDialog, TagDialog
	'models.removeTagTitle': ({ tag }: { tag: string }) => `Remove the tag ${tag}?`,
	'models.removeTagBody': ({ ref, version }: { ref: string; version: number }) =>
		`Code that loads ${ref} will stop working. Version ${version} stays, and only the tag is removed.`,
	'models.removeTag': 'Remove tag',
	'models.tagRemoved': ({ tag }: { tag: string }) => `Removed ${tag}`,
	'models.nameExample': 'e.g., olmo2-1b-sft',
	'models.renameNote':
		'Code that loads it by its old name stops working. Its files stay where they are.',
	'models.tagTitle': ({ version }: { version: number }) => `Tag version ${version}`,
	'models.moveTag': 'Move tag',
	'models.addTag': 'Add tag',
	'models.tagMoved': ({ tag, version }: { tag: string; version: number }) =>
		`Moved ${tag} to version ${version}`,
	'models.tagged': ({ version }: { version: number }) => `Tagged version ${version}`,
	'models.tagExample': 'e.g., release',
	'models.tagTaken': ({ tag, taken, version }: { tag: string; taken: number; version: number }) =>
		`${tag} is on version ${taken}. Move it to version ${version}?`,
	'models.tagFixed': ({ tag, version }: { tag: string; version: number }) =>
		`${tag} is on version ${version}. Checkpoint tags don’t move.`,
	'models.tagNote': ({ ref }: { ref: string }) => `Load it as <ref>${ref}</ref> once it’s tagged.`,
	// VersionsTab
	'models.tagsOfVersion': ({ version }: { version: number }) => `Tags of version ${version}`,
	'models.atStep': ({ step }: { step: number }) => `step ${num(step)}`,
	'models.updatedBy': ({ when, who }: { when: string; who: string | null }) =>
		`${who ? `${who}, ` : ''}${when}`,
	'models.addTagMore': 'Add tag…',
	'models.removeTagMore': ({ tag }: { tag: string }) => `Remove tag ${tag}…`,
	'models.noVersions': 'No versions yet.',

	// Folder names, crumbs and types (storage.ts).
	'storage.unnamed': '(empty)',
	'storage.folderSlash': 'Folder names can’t contain /. Create one folder at a time.',
	'storage.controlCharacters': 'Remove the control characters',
	'storage.shorterName': 'Use a shorter name',
	'storage.typeFolder': 'Folder',
	'storage.typeFile': 'File',
	'storage.typeText': 'Text',
	'storage.typeLog': 'Log',
	'storage.typeShell': 'Shell script',
	'storage.typeBinary': 'Binary',
	'storage.typeImage': ({ format }: { format: string }) => `${format} image`,
	'storage.typeVideo': ({ format }: { format: string }) => `${format} video`,
	'storage.typeAudio': ({ format }: { format: string }) => `${format} audio`,
	// Uploads and the S3 proxy (uploads.svelte.ts).
	'storage.tooLarge': ({ limit }: { limit: string }) =>
		`Files over ${limit} have to be uploaded with aws s3 cp.`,
	'storage.noEtag': 'The S3 proxy didn’t return the part’s ETag',
	'storage.proxyAnswered': ({ status }: { status: number }) => `The S3 proxy answered ${status}`,
	'storage.proxyUnreachable': ({ origin }: { origin: string }) =>
		`Couldn’t reach the S3 proxy at ${origin}.`,
	// The bucket overview
	'storage.createdBy': 'Created by',
	'storage.removedUser': 'A removed user',
	'storage.buckets': 'Buckets',
	'storage.beingEmptied':
		'This bucket is being emptied and removed. Its name can be used again once that’s done.',
	'storage.beingDeleted': 'being deleted',
	'storage.managed': 'managed',
	'storage.managedModels': 'Flock created this bucket for the Models tab',
	'storage.managedRuns': 'Flock created this bucket for the files runs upload',
	'storage.managedDatasets': 'Flock created this bucket for the Datasets tab',
	'storage.noBuckets': 'No buckets yet. Create one to start uploading.',
	'storage.openInDatasets': 'Open in Datasets',
	'storage.openInModels': 'Open in Models',
	'storage.history': 'History',
	'storage.deleteBucketMore': 'Delete bucket…',
	'storage.noSuchBucket': 'No such bucket',
	// BucketHistory
	'storage.historyBody': 'Who created and deleted the bucket, and how.',
	'storage.upstreamName': ({ name }: { name: string }) => `On the S3 server: <name>${name}</name>`,
	'storage.eventCreated': ({ user }: { user: string | null }) =>
		`Created${user ? ` by ${user}` : ''}`,
	'storage.eventDeleted': ({ user }: { user: string | null }) =>
		`Deleted${user ? ` by ${user}` : ''}`,
	'storage.eventPurged': ({ user }: { user: string | null }) =>
		`Emptied and removed${user ? ` by ${user}` : ''}`,
	// ConnectDialog, ConnectPanel
	'storage.connect': 'Connect',
	'storage.connectBody':
		'Any S3 client can connect to this endpoint with path-style addressing. The commands below sign in with your Flock account and renew their keys automatically.',
	'storage.awsCli': 'AWS CLI, with keys that renew themselves',
	'storage.shellVariables': 'Environment variables for this shell',
	'storage.endpoint': 'Endpoint',
	'storage.copyEndpoint': 'Copy endpoint',
	'storage.region': 'Region',
	'storage.needsKey':
		'Tools that can’t run <code>flock</code> need a long-lived key. You can create one on your <account>account page</account>.',
	// CreateBucket, DeleteBucketDialog
	'storage.createBucket': 'Create bucket',
	'storage.bucketCreated': ({ bucket }: { bucket: string }) => `Created bucket ${bucket}`,
	'storage.bucketExample': 'e.g., checkpoints',
	'storage.bucketNote': ({ limit }: { limit: number }) =>
		`Lowercase letters, digits, hyphens and dots, up to ${limit} characters. Names can’t be changed later.`,
	'storage.deleteBucketBody':
		'Deletes the bucket and every object in it, for everyone in the organization. There is no undo. The name can be used again once the S3 server has emptied it.',
	'storage.deleteBucket': 'Delete bucket',
	// CreateFolderDialog
	'storage.folderNote': ({ uri }: { uri: string }) =>
		`In <uri>${uri}</uri>. It stays empty until you upload into it.`,
	// DeleteObjectsDialog
	'storage.deleteManyTitle': ({ objects, folders }: { objects: number; folders: number }) =>
		`Delete ${[objects && count(objects, 'object'), folders && count(folders, 'folder')]
			.filter(Boolean)
			.join(' and ')}?`,
	'storage.deleteObjectsBody':
		'Deleted objects are gone for everyone in the organization. There is no undo.',
	'storage.deleteFoldersBody':
		'Folders are deleted with everything in them, up to 10,000 objects in all. There is no undo.',
	'storage.objectsDeleted': ({ n }: { n: number }) => `Deleted ${count(n, 'object')}`,
	// ObjectBrowser
	'storage.fileCount': ({ n }: { n: number }) => count(n, 'file'),
	'storage.folderCount': ({ n }: { n: number }) => count(n, 'folder'),
	'storage.itemCount': ({ n }: { n: number }) => count(n, 'item'),
	'storage.newFolderMore': 'New folder…',
	'storage.uploadFiles': 'Upload files…',
	'storage.upload': 'Upload',
	'storage.copyText': ({ text }: { text: string }) => `Copy ${text}`,
	'storage.searchPrefix': 'Search by prefix…',
	'storage.objects': 'Objects',
	'storage.objectsIn': ({ uri }: { uri: string }) => `Objects in ${uri}`,
	'storage.runsReadOnly':
		'<code>flock-runs</code> is read-only here. Its files change only through the runs they belong to.',
	'storage.modelsReadOnly':
		'Versions are added with <code>flock models push</code> and deleted in <models>Models</models>.',
	'storage.modelsOf': ({ project }: { project: string }) => `${project} in Models`,
	'storage.datasetsOf': ({ project }: { project: string }) => `${project} in Datasets`,
	'storage.nothingStartsWith': ({ prefix }: { prefix: string }) =>
		`Nothing here starts with “${prefix}”.`,
	'storage.emptyFolder': 'This folder is empty.',
	'storage.emptyFolderUpload': 'This folder is empty. Drop files here, or upload them.',
	'storage.entriesSoFar': ({ n }: { n: number }) => `${count(n, 'entry', 'entries')} so far`,
	// ObjectPreview, ObjectView
	'storage.noPreview': 'This file type can’t be previewed.',
	'storage.previewCut': ({ shown, size }: { shown: string; size: string }) =>
		`Showing the first ${shown} of ${size}.`,
	'storage.downloadWhole': 'Download the whole file',
	'storage.download': 'Download',
	'storage.copyLink': 'Copy link',
	'storage.copyLinkHint': 'Copy a link that works for 1 hour',
	'storage.linkCopied': 'Copied a link that expires in one hour.',
	'storage.moreActions': 'More object actions',
	'storage.object': 'Object',
	'storage.copyUri': 'Copy S3 URI',
	'storage.bytes': ({ n }: { n: number }) => `${num(n)} bytes`,
	'storage.modified': 'Modified',
	'storage.metadata': 'Metadata',
	// UploadList
	'storage.uploads': 'Uploads',
	'storage.uploadingFiles': ({ n }: { n: number }) => `Uploading ${count(n, 'file')}`,
	'storage.clearFinished': 'Clear finished',
	'storage.queued': 'Waiting',
	'storage.done': 'Done',
	'storage.failed': 'Failed',
	'storage.cancelled': 'Cancelled',
	'storage.sent': ({ sent, size }: { sent: string; size: string }) => `${sent} of ${size}`,
	'storage.inParts': 'in parts',
	'storage.uploading': ({ name }: { name: string }) => `Uploading ${name}`,
	'storage.cancelUpload': ({ name }: { name: string }) => `Cancel uploading ${name}`,

	// Lifetimes (s3.ts).
	's3.days': ({ n }: { n: number }) => `${n} ${n === 1 ? 'day' : 'days'}`,
	's3.hours': ({ n }: { n: number }) => `${n} ${n === 1 ? 'hour' : 'hours'}`,
	's3.minutes': ({ n }: { n: number }) => `${n} minutes`,
	's3.never': 'never',
	's3.neverChoice': 'Never',
	's3.overMaximum': ({ max }: { max: string }) => `This organization’s keys last at most ${max}`,
	// Where ephemeral keys come from, and ways to use a key.
	's3.fromBrowser': 'a browser',
	's3.fromApiKey': 'an API key',
	's3.cliProfile': 'AWS CLI profile (~/.aws/config)',
	's3.environment': 'Environment variables',
	// Bucket names and events.
	's3.bucketLetters':
		'Use lowercase letters, digits, hyphens and dots, starting and ending with a letter or digit',
	's3.bucketDots': 'Don’t use two dots in a row',
	's3.viaUi': 'from the dashboard',
	's3.viaCli': ({ machine }: { machine: string | undefined }) =>
		machine ? `from the command line on ${machine}` : 'from the command line',
	's3.viaApi': ({ key }: { key: string | undefined }) =>
		key ? `with the API key ${key}` : 'through the API',
	's3.viaOrg': 'with its organization',
	's3.viaFlock': 'by Flock',
	's3.viaPurge': ({ objects }: { objects: number | undefined }) =>
		objects === undefined
			? 'emptied and removed'
			: `emptied (${count(objects, 'object')}) and removed`,
	// S3KeyCreator
	's3.nameKey': 'Name the key',
	's3.keyCreated': ({ name }: { name: string }) => `Created S3 key “${name}”`,
	's3.keyCreatedBody': ({
		name,
		org,
		readOnly,
		expires
	}: {
		name: string;
		org: string;
		readOnly: boolean;
		expires: string | null;
	}) =>
		`Created <name>${name}</name> for ${org}. ${readOnly ? 'It’s read-only and' : 'It'} ${
			expires === null ? 'never expires' : `expires ${expires}`
		}.`,
	's3.readWrite': 'Read & write',
	's3.readOnly': 'Read only',
	's3.accessKeyId': 'Access key ID',
	's3.secretAccessKey': 'Secret access key',
	's3.copySecret': 'Copy the secret now. It won’t be shown again.',
	's3.createAnother': 'Create another',
	's3.newKey': 'New S3 key',
	's3.createKey': 'Create key',
	's3.createS3Key': 'Create S3 key',
	's3.keyExample': 'e.g., notebook',
	's3.expiresAfter': 'Expires after',
	's3.choose': 'Choose',
	's3.permissions': 'Permissions',
	// S3Lifetimes
	's3.lifetimesIntro':
		'Keys from <code>flock s3 credentials</code> and the Python client renew themselves, so they can be short-lived. Keys made on the account page last up to the maximum, and lowering it also expires older keys that outlive it.',
	's3.ephemeralLast': 'Ephemeral keys last',
	's3.maximum': 'No key lasts more than',
	's3.noLimit': 'No limit'
};

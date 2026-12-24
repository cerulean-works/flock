# Explore and organize experiments

Compare logged runs in Cerulean's dashboard, inspect the evidence behind a curve, and organize experiments without losing their identity.

## What the dashboard shows

Open a project in [the dashboard](https://flock.cerulean.works). **Table** shows one row per run, including attributes, configuration and summary values. A column such as `config.lr` comes from the run's config, while `summary.loss` comes from its latest summarized loss.

**Charts** plots measurements over time. The project's panels and layout form its **workspace**. Opening a run gives its own overview, charts, logs and files. These are different views of the same logged experiment.

## Filter and compare runs

1. In **Table**, add filters for a meaningful comparison, such as experiment tags, state or learning rate. Sort a column to put related experiments together.
2. Use the eye control beside each run to choose which curves are plotted, then switch to **Charts**. Table checkboxes instead select runs for bulk edits.
3. Open a metric panel and check that its run names, colors and x-axis match your intended comparison. Use consistent step definitions across training scripts.
4. Open an individual run when a point or curve needs closer investigation.

A hidden curve remains logged. Filters choose what you see, and editing a layout does not rewrite measurements. [Dashboard display rules](run-management#dashboard-display) covers live updates and workspace behavior; [step metrics](logging-behavior#step-metrics) explains custom x-axes.

## Inspect logs and files

On a run's page, open **Logs** to inspect its console output and **Files** to browse uploaded files. Download a configuration or machine-metadata file when you need to check what produced a result.

An expected file appears only if the client uploaded it. Imported W&B runs include a [limited set of files](import-behavior#what-is-copied). For scripts, the [Projects API](api/projects) exposes the same logs and file routes.

## Eval results[[eval-results]]

An eval run that `flock eval run --wandb-project` logged carries its `results.json` and one predictions file per task. Every eval run's page has a **Results** tab and opens on it; a run without the file says so there:

- **Suites:** each suite's score, its metric, how many members it has and its suite hash.
- **Tasks:** each task's primary metric and score, its number of docs, its task hash, its dataset (with a lock on a private one) and, when any task lost tokens, how many docs had their context cut to fit the model.
- **Items:** each doc of a task whose primary metric is an accuracy, with its question and choices and the run's pick, its wrong ones by default. See [read the items](#read-eval-items).
- **Provenance:** the model and its digest, the instrument (dtype, batch tokens, attention, SDPA kernel), the libraries, the flock commit and the command.

Scores show four decimals; hover one for its exact value. Hashes show their first 12 characters. Hover one for the whole value, or copy it. Two scores are comparable only when their hashes are equal, as [comparing results](../evals/comparison) explains.

### Rank eval runs by suite[[evals-preset]]

In **Table**, click **Evals** to see a project's eval runs side by side. The button appears once a run has a suite score, which `flock eval log` writes as `suites/<suite>`. The table then has one row per eval run on the page and one column per suite:

- **Columns** are the suites no other scored suite holds, accuracy first within each group. Click the arrow beside a suite to show the suites it holds beside it. Columns of one group sit together under a band naming it, as the full table groups Config and Summary: **base easy** holds its accuracy and bits-per-byte columns. A column shows the rest of its suite's name, with `_` read as a space and without a trailing `bpb` that the scale below already says (`base_easy:math_bpb` is **math** over **bits per byte**); hover it for the suite's id. Each column names its scale, read from the scores of the suite's members: accuracy, bits per byte, loss per token or perplexity.
- **Cells** show the score and its rank in the column. Rank 1 is the best score, the highest accuracy or the lowest bits per byte, and equal scores share a rank. Darker cells are better within their column.
- **Mean rank** averages a run's ranks over the top suites ranked in, accuracy and bits per byte alike. It is a convenient order for reading the table, not a result: compare runs on the suites themselves. A run that lacks one of those suites has no mean rank.
- **Sorting:** the table opens sorted by mean rank, best first, so the best model is the top row. Click a header to sort by it, best first, and again for the other order. Scores without a rank go last. Ranks and sorting cover the runs on the current page.
- **Columns** in the toolbar lists the suites: check or clear one to show or hide it, and drag its grip to move it, as in the full table. These are the same column settings, kept in this browser, and a hidden suite leaves the mean rank. Held-out suites (`heldout:bbh`, `heldout:mmlu_pro`, `heldout:deepmind_math`, `heldout:lbpp`, `heldout:cap` and `heldout:gsat`) start hidden here and in the full table, with their tasks' columns. Check one to show it. It is ranked in its own column but never counts in the mean rank, since held-out results are reported and never used to pick a run. Suite columns start at one width; drag a column's edge to resize it, and hover a name cut to two lines to read it whole.

Scores are ranked only when they come from the same instrument. Runs scored with another dtype, attention, SDPA kernel or batch size in tokens than most runs are hidden. Click **Show N on other settings** in the toolbar to list them, marked **Other settings** and not ranked. A suite scored under another suite hash than most runs' shows a dash. A run on another GPU shows its device, a model scored with a BOS token shows **BOS**, and a model whose name says Instruct or Chat shows **Instruct**. All three are still ranked.

Check two runs and click **Compare items** to read them doc by doc. Click **Evals** again to return to the full table.

### Compare two eval runs[[compare-two-eval-runs]]

1. In **Table**, check exactly two eval runs and click **Compare items**. From a model version, open **Evals**, check two runs and click the same button. From an eval run, click **Compare with…** on its **Results** tab or in its **⋯** menu, then pick the other run.
2. **Items** shows one task's docs side by side, with what each run picked. Choose the task (type in its list to narrow it, as in the other pickers), then one of four groups: docs only A got right, only B got right, both got wrong or both got right. Each shows its count.
3. Below, every task both runs scored under the same task hash is listed with each run's accuracy on the docs compared, A's lead in points and the four counts. Click a task to read its items above. On two large runs the counts take a few seconds to arrive after the page. A link that names a task shows its items meanwhile.
4. To compare another pair, click either run, or press <kbd>A</kbd> or <kbd>B</kbd>. Type to search the project's eval runs, use the arrow keys and press <kbd>Enter</kbd>. Press <kbd>Backspace</kbd> in the empty search box to pick another project.

Tasks that can't be compared are listed below with the reason, such as another task hash or a primary metric that isn't an accuracy. Runs scored with another instrument aren't compared at all, and the page says why. The counts are those of `flock eval diff`, and the items those of [`flock eval items`](../evals/commands#flock-eval-items), computed by Flock from the runs' files. A task on a private dataset is compared, and its text shown, for your organization's members only: anyone else sees it among the tasks not compared, with no predictions.

### Read the items[[read-eval-items]]

With two runs, a row of small squares sits above the table, one for each suite of accuracy tasks both runs scored. Each square is a scatter plot of the suite's docs: a dot at A's margin across and B's margin up. The zero lines split it into the four groups (only B right top left, both right top right, both wrong bottom left, only A right bottom right), and the dashed diagonal is where both runs were equally sure, so a dot far from it is a doc they disagree on. The docs only one run got right are blue. Each square is scaled to its own suite, so compare shapes, not distances. The square holding the task shown (the one you clicked last, when several do) has a ring. Point at a quadrant to see its group and count, and to light up that group's button; point at a button to light up its quadrant. Click a quadrant to show that group in the table. Point at a dot to see its task, doc id and margins, and click it to open that doc in the table, on its page. The first visit to a pair of runs computes every suite, which takes a while on large runs; later visits are immediate.

Each doc is one row: its id, the part of its question that varies (the lines every question of the list shares, such as `Answer:`, are left out), the gold choice, and for each run its pick with a check or a cross, and its margin. With two runs, the last column is the gap between their margins.

A run's margin is its gold choice's score minus its best wrong choice's, in the task's primary metric: per character for `acc_per_char`, the log-probability for `acc_raw`. Above zero the run got the doc right, and the further from zero, the surer it was. A margin that rounds to zero can show either sign: the scorer picked in FP32, and Flock computes the margin in double precision. The tint follows the sign and grows with the margin. A task scored by `acc_greedy` ranks no choices, so its rows have no margin.

By default the rows that tell most come first: with two runs, the biggest gap between their margins, and with one run, its surest docs, right or wrong. **Dataset order** switches back. Above the table, the task's score for each run, the difference in points and how many docs only one run got right show whether a net gain hides churn.

Open a row and it grows in place, one row at a time: the whole question as scored, then a line per choice in the same columns, the gold one marked, with each run's share (a softmax of the metric's scores, a probability only for `acc_raw`), probability and log-probability. A run's pick has a solid bar and darker numbers.

Runs scored with results schema 12 also show, under each run's numbers for a choice, the choice's tokens as that run's tokenizer cut them. Each is tinted by how unlikely the run found it (its surprisal, minus its log-probability), or, clicking the flame button above the table (**Surprisal** until clicked) to step through the others, by its rank among the run's guesses, the run's entropy there, or **A vs B**: green where this run found the token likelier than the other, red where less, shown only where both runs cut the choice into the same whole tokens. Hover a token for its log-probability, rank and entropy. A run scored without per-token values has an info icon in its column instead, which says why. If Flock can't fetch a run's tokenizer, or it doesn't decode the tokens back to the choice, its tokens show as dots with their numbers.

Drag a column's edge to resize it, or double-click the edge to reset it; your browser remembers the widths. On the compare page, a table wider than the text grows toward the window's edge and then scrolls sideways.

Move with the keys named under the list:

| Key | Does |
|---|---|
| <kbd>J</kbd>, <kbd>K</kbd> | The next or previous doc, turning the page at its ends. With a doc open, open the next or previous one instead. |
| <kbd>Enter</kbd> or <kbd>O</kbd> | Open the doc whose row has the focus. |
| <kbd>Esc</kbd> | Close the open doc. |

The page's address follows the list: the task, the group, the order, the page and the open doc. Copy it to send someone straight to that doc. A doc of a task on a private dataset opens for your organization's members only.

Items are 20 to a page. Runs scored before predictions held text (results schema 10 and older) have no items: the Results tab says so, and the compare page keeps the doc ids of the docs only one run got right. Score the model again to read them.

## Comment on plots and tables[[comments]]

A comment is attached to what it's about, so the next person sees it in place. Anyone who can read the project sees its comments. To write one, sign in: people outside your organization can comment on a public project with their GitHub account, if the server has [GitHub sign-in](authentication#github-sign-in).

| To comment on | Do this |
|---|---|
| One run at one step | Click its curve. |
| A range of steps | Hold Shift and drag over the plot. |
| A whole plot, or a table row | Point at it and use its comment button. |

Panels you added with **Add panel** can't be commented on, since only your browser has them. The comment stays with its run and step when you filter, zoom or reorder the page. Open the page's list of comments with its button in the toolbar, or press Shift+C. A comment whose run was deleted stays in the list, marked as no longer on the page.

A thread's author and organization admins can resolve or reopen it. **Copy link** in its menu gives an address that opens the page at that thread.

To follow up on GitHub, choose **Open as GitHub issue** in the thread's menu. It opens GitHub's new issue page with the comments and a link back filled in, and you decide whether to submit it. Flock sends nothing to GitHub itself. An organization admin sets the repository in the project's settings, under **GitHub repository**.

> [!NOTE]
> Comments are plain text and public on a public project. Don't quote private text in one.

## Organize projects and runs

Members can change their own runs; organization admins can also change other people's runs and manage projects.

1. Select runs with the table checkboxes. Use **Tags** to label related runs, or open a single run to edit its details. To compare whole experiments, such as a sweep against an ablation, save them as [groups](compare-groups).
2. Use **Move** for finished runs that belong in another project of the same organization. Review the destination, then check the runs there. Their run IDs and logged data are retained.
3. To rename a project, finish its active runs first and use the project menu. Check its new entry in the organization afterwards.
4. If deleting runs or a project, review the affected resources before confirming.

> [!CAUTION]
> Run and project deletes permanently remove their history, logs and files. They have no trash; recovery requires a backup.

[Run mutation rules](run-management) explains active-run conflicts, bulk dry runs, forced deletion and clients that resume at old paths. [Permissions](permissions) lists who can change each resource. Developers building another frontend can use [Build a dashboard client](build-dashboard-client).

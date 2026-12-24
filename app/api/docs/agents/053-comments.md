# 053: comments on plots and tables

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-23 |
| Builds on | [003](003-organizations-and-auth.md) (accounts and Google sign-in), D111 and D112 (what an outsider reads on a public project) |
| Changes | Google sign-in's routes and account lookup now serve GitHub too. An account can exist in no organization without having been removed from one. An outsider can write one thing on a public project: a comment |

## 1. Goal

People look at a curve in Flock and talk about it somewhere else, where the curve isn't. This stage lets a reader comment on a plot or a table in place, and carry a thread over to a GitHub issue when it needs work.

**Models.** Figma's comment mode for the pin, the thread beside it and the list of the page. GitHub's own `issues/new?title=&body=` address for the issue.

**Out of scope:** free pins, creating issues from the server, notifications, comments on datasets and on eval items.

---

## 2. Design decisions

### D333. A comment is anchored to data, never to a place on the screen

Figma pins a comment at x and y, because a canvas doesn't move. A Flock page does: panels are reordered, curves are zoomed and filtered, and a run's row changes page as others finish. So an anchor names a page, an element of it by id, and a point in the data: a run's metric at a step, a range of the x axis, a run's row, or a row by its key. The pin is drawn where that data is now. Pins that would cover each other are drawn as one, with their number. When the data isn't drawn, the thread is still in the page's list.

The point is checked by shape alone. The server doesn't check that a step or a metric exists, since the page that drew it is the only one that knows.

A row's key is a suite's or a task's name. A panel a viewer added isn't commentable: it exists in their browser alone, so nobody else could see what the comment is about. Eval items and dataset rows aren't commentable: their ids and text can be private, and an anchor there would copy them into a table with other access rules.

### D334. Reading follows the project, and writing needs only an account

Whoever reads the project reads its comments, authors by name and picture and never by email. Whoever reads it and is signed in can write. Resolving is for the thread's author and org admins, deleting for the comment's author and org admins. `can_resolve` and `can_delete` come with the answer, so the page has no rule of its own.

Every statement names the project, so a thread's id is worth nothing under another project's address. A project made private takes its comments with it.

### D335. GitHub sign-in is open, and gives an account in no organization

A public project's readers have no invitation, so a sign-in that asks for one would leave them out. The account sees what a signed-out visitor sees. It can't be the first account, which would run the server.

GitHub is asked for the account's id, name and verified primary email, and its token is then forgotten. The id is the link, since a login can be given up and taken by someone else. A verified email links to an existing account, as Google's does.

Since anyone can now get a one-time code, a code works only in the browser it was sent to: the callback leaves it in a cookie too, and the dashboard compares. Otherwise a link with someone else's code would sign its reader in as them.

### D336. An issue is a link

"Open as GitHub issue" opens GitHub's form with the text filled in, in the repository an org admin set on the project. The reader sees what they send and sends it as themselves. The server holds no GitHub token for this, so there is none to leak or to run out. The address is cut at 7,500 characters, since GitHub refuses long ones; the link back leads to the rest.

### D337. Bodies are plain text

They are shown as text, with no Markdown and no links made from them. An outsider can write one on a public project, and a renderer is where such text turns into script.

### D338. Limits are per account, and tighter outside the org

20 a minute and 300 a day for a member, 5 and 50 for anyone else, 200 comments in a thread, 500 threads in an answer with open ones first. Writes are counted in a table of their own under a lock per author. So several API processes share the count, two requests at once can't both pass, and deleting a comment gives nothing back.

---

## 3. How it is built

- `core/oauth.py` holds what differs between Google and GitHub, `api/oauth.py` the flow they share.
- `core/comments.py` has the two tables' statements, `api/comments.py` the shapes and the routes.
- A table row becomes commentable with one `<CommentAnchor>` in it, and its table's name with one message.
- The page asks for its threads after it is drawn, in a request of its own.

## 4. Known gaps

- Many accounts together can still fill a public project's list. An admin then deletes comments one by one, or makes the project private. There is no paging and no blocking of an account.
- Nobody is told of a reply.
- Threads aren't live: a page reads them when it opens, and again after each change made on it.
- An account in no organization has an empty home page. It reaches public projects by their links.
- A run moved to another project leaves its threads behind, shown as no longer on the page.

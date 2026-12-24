-- Comments on a project's plots and tables, and signing in with GitHub (053).

-- GitHub's own id of the account, which stays when its login changes.
ALTER TABLE users ADD COLUMN github_id text;
CREATE UNIQUE INDEX users_github_id ON users (github_id);

-- `owner/name` on GitHub, where "Open as GitHub issue" goes. Null: not offered.
ALTER TABLE projects ADD COLUMN issue_repo text;

-- A thread is about an element of a page (`element`, an id the dashboard keeps) and a point on it
-- (`point`; null: the element as a whole). Its run isn't referenced: a thread
-- outlives its run, whose name when it was written is kept.
CREATE TABLE comment_threads (
    pk bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_pk bigint NOT NULL REFERENCES projects ON DELETE CASCADE,
    page text NOT NULL,  -- `runs`, `run/<id>` or `group/<id>`
    element text NOT NULL,
    point jsonb,
    run_pk bigint,  -- the run it is about, if one: a later run may take its id
    run_name text,
    created_by bigint REFERENCES users ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    resolved_by bigint REFERENCES users ON DELETE SET NULL
);
CREATE INDEX comment_threads_project ON comment_threads (project_pk, pk);

-- Comments are text as typed, never markup.
CREATE TABLE comments (
    pk bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    thread_pk bigint NOT NULL REFERENCES comment_threads ON DELETE CASCADE,
    author_pk bigint REFERENCES users ON DELETE SET NULL,
    body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX comments_thread ON comments (thread_pk, pk);
CREATE INDEX comments_author ON comments (author_pk);

-- When an account wrote in the last day, for its rate limit; deleted comments count too.
CREATE TABLE comment_writes (
    user_pk bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX comment_writes_user ON comment_writes (user_pk, at);

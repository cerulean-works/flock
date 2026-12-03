-- The org leaderboard's runs (035, D252): pinned by any member, each at a step of its in-loop
-- evals (null: its last) or as an eval run. Deleting the run or the org drops the pin.
CREATE TABLE leaderboard_pins (
    org_pk bigint NOT NULL REFERENCES orgs ON DELETE CASCADE,
    run_pk bigint NOT NULL REFERENCES runs ON DELETE CASCADE,
    step bigint,
    added_by bigint REFERENCES users ON DELETE SET NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_pk, run_pk)
);
-- Its columns in order (035, D255): suite names, or `<task>/<metric>` for a task's metric. Null
-- until someone sets them: the top suites are shown.
ALTER TABLE orgs ADD COLUMN leaderboard_columns text[];

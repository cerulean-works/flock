-- The org's named leaderboards (041, D278): each shows its runs on one suite's columns, ordered
-- by one key column. Deleting the org drops its boards.
CREATE TABLE leaderboard_boards (
    pk bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_pk bigint NOT NULL REFERENCES orgs ON DELETE CASCADE,
    name text NOT NULL,
    suite text NOT NULL,
    key_column text NOT NULL,
    created_by bigint REFERENCES users ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_pk, name)
);
-- The runs a member added to a board by hand (041, D279), as `leaderboard_pins` holds the org
-- board's: a run that names the board in its config needs no row here.
CREATE TABLE leaderboard_board_runs (
    board_pk bigint NOT NULL REFERENCES leaderboard_boards ON DELETE CASCADE,
    run_pk bigint NOT NULL REFERENCES runs ON DELETE CASCADE,
    step bigint,
    added_by bigint REFERENCES users ON DELETE SET NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (board_pk, run_pk)
);

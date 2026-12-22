-- Run pks an import reserved before it writes the run's files (045, D298). The sweep for files of
-- runs that don't exist leaves a reserved pk's files alone, until the run is inserted (which
-- deletes the row) or the reservation is a day old (the import died).
CREATE TABLE run_pk_reservations (
    pk bigint PRIMARY KEY,
    reserved_at timestamptz NOT NULL DEFAULT now()
);

-- Rewinding a run (wandb's resume_from): the client numbers its system metric and console lines
-- from 0 again, so they go after those stored, from these lines on. Reset to 0 when a client
-- resumes the run, since it goes on from the stored line counts.
ALTER TABLE runs ADD COLUMN events_base integer NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN log_base integer NOT NULL DEFAULT 0;

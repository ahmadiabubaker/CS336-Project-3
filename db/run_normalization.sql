-- iLab's server cancels any statement that runs longer than 1 minute;
-- loading 349,563 rows with foreign-key checks takes longer, so turn the limit off.
SET statement_timeout = 0;

-- run_normalization.sql
-- Run from psql while the current working directory contains these SQL files.
-- Preliminary must already exist; otherwise run 01_load_preliminary.sql first.

\set ON_ERROR_STOP on
\i 02_normalize_names.sql
\i 03_normalize_full.sql

-- When the transcript was last (re)fetched; used to rotate auto-retries of FAILED transcripts.
ALTER TABLE candidates ADD COLUMN transcript_checked_at timestamptz;
CREATE INDEX candidates_failed_transcripts_idx ON candidates (transcript_checked_at NULLS FIRST, created_at)
    WHERE status = 'DRAFT' AND transcript_status = 'FAILED';

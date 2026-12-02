-- eeeyse 0015：Evidence → 热点信号的可追溯引用。
ALTER TABLE signal ADD COLUMN evidence_id TEXT;
ALTER TABLE signal ADD COLUMN evidence_sha256 TEXT;
CREATE INDEX ix_signal_evidence ON signal(evidence_id);

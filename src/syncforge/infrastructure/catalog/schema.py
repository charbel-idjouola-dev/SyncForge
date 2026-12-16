"""Catalog schema migrations, applied in order (D10.11).

``MIGRATIONS[n - 1]`` upgrades a catalog from version ``n - 1`` to ``n``. A
published migration is never edited: a change always adds a new migration.

Conventions: tables are STRICT; identifiers are UUID text; times are UTC
microseconds since 1970; SHA-256 values are lowercase hexadecimal.
"""

_SHA256_CHECK = "length({column}) = 64 AND {column} NOT GLOB '*[^0-9a-f]*'"

SCHEMA_V1 = f"""
CREATE TABLE catalog_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

CREATE TABLE volumes (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    label TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'online', 'offline', 'identification_pending', 'identity_ambiguous',
        'degraded', 'read_only', 'replaced', 'retired')),
    recorded_serial TEXT CHECK (recorded_serial IS NULL OR recorded_serial <> ''),
    recorded_file_system TEXT CHECK (recorded_file_system IS NULL OR recorded_file_system <> ''),
    recorded_capacity_bytes INTEGER
        CHECK (recorded_capacity_bytes IS NULL OR recorded_capacity_bytes >= 0),
    enrolled_at INTEGER NOT NULL,
    last_seen_at INTEGER,
    last_mount_point TEXT
) STRICT;

CREATE INDEX volumes_by_serial ON volumes (recorded_serial);

CREATE TABLE volume_events (
    id INTEGER PRIMARY KEY,
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    occurred_at INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'enrolled', 'seen', 'label_changed', 'identity_restored', 'state_changed')),
    details TEXT NOT NULL DEFAULT '{{}}' CHECK (json_valid(details))
) STRICT;

CREATE INDEX volume_events_by_volume ON volume_events (volume_id, occurred_at);

CREATE TRIGGER volume_events_no_update BEFORE UPDATE ON volume_events
BEGIN SELECT RAISE(ABORT, 'volume_events is append-only'); END;

CREATE TRIGGER volume_events_no_delete BEFORE DELETE ON volume_events
BEGIN SELECT RAISE(ABORT, 'volume_events is append-only'); END;

CREATE TABLE file_identities (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    created_at INTEGER NOT NULL,
    origin_volume_id TEXT REFERENCES volumes (id)
) STRICT;

CREATE TABLE file_versions (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    file_id TEXT NOT NULL REFERENCES file_identities (id),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    modified_time_ns INTEGER,
    sha256 TEXT NOT NULL CHECK ({_SHA256_CHECK.format(column="sha256")}),
    created_at INTEGER NOT NULL
) STRICT;

CREATE INDEX file_versions_by_content ON file_versions (sha256, size_bytes);
CREATE INDEX file_versions_by_file ON file_versions (file_id, created_at);

CREATE TABLE stored_copies (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    version_id TEXT NOT NULL REFERENCES file_versions (id),
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('available', 'missing', 'suspect')),
    last_verified_at INTEGER,
    UNIQUE (volume_id, path)
) STRICT;

CREATE INDEX stored_copies_by_version ON stored_copies (version_id, status);

CREATE TABLE scans (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    root_path TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'interrupted', 'failed')),
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

CREATE INDEX scans_by_volume ON scans (volume_id, root_path, started_at);

CREATE TABLE file_observations (
    id INTEGER PRIMARY KEY,
    scan_id TEXT NOT NULL REFERENCES scans (id),
    path TEXT NOT NULL,
    size_bytes INTEGER CHECK (size_bytes IS NULL OR size_bytes >= 0),
    modified_time_ns INTEGER,
    sha256 TEXT CHECK (sha256 IS NULL OR ({_SHA256_CHECK.format(column="sha256")})),
    hash_source TEXT CHECK (hash_source IS NULL OR hash_source IN ('computed', 'reused')),
    verdict TEXT NOT NULL CHECK (verdict IN (
        'new', 'unchanged', 'modified', 'missing', 'moved', 'unreadable')),
    file_id TEXT REFERENCES file_identities (id),
    version_id TEXT REFERENCES file_versions (id),
    moved_from TEXT,
    note TEXT,
    UNIQUE (scan_id, path)
) STRICT;

CREATE INDEX file_observations_by_file ON file_observations (file_id);
"""

SCHEMA_V2 = """
CREATE TABLE backup_sets (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    name TEXT NOT NULL CHECK (name <> ''),
    source_root TEXT NOT NULL CHECK (source_root <> ''),
    destination_volume_id TEXT NOT NULL REFERENCES volumes (id),
    destination_root TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (destination_volume_id, destination_root)
) STRICT;

CREATE TABLE backup_files (
    set_id TEXT NOT NULL REFERENCES backup_sets (id),
    source_path TEXT NOT NULL,
    file_id TEXT NOT NULL REFERENCES file_identities (id),
    source_size_bytes INTEGER NOT NULL CHECK (source_size_bytes >= 0),
    source_modified_time_ns INTEGER,
    PRIMARY KEY (set_id, source_path)
) STRICT;

CREATE TABLE operations (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    kind TEXT NOT NULL CHECK (kind IN ('backup')),
    set_id TEXT REFERENCES backup_sets (id),
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL CHECK (status IN (
        'running', 'completed', 'partial', 'failed', 'cancelled')),
    note TEXT,
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

CREATE INDEX operations_by_status ON operations (status, started_at);

CREATE TABLE operation_items (
    id INTEGER PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations (id),
    path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'copied', 'unchanged', 'unstable', 'error', 'kept')),
    bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (bytes_copied >= 0),
    reason TEXT
) STRICT;

CREATE INDEX operation_items_by_operation ON operation_items (operation_id, status);
"""

SCHEMA_V3 = """
CREATE TABLE protected_versions (
    version_id TEXT PRIMARY KEY REFERENCES file_versions (id),
    protected_at INTEGER NOT NULL,
    note TEXT
) STRICT;

CREATE TABLE copy_deletions (
    id INTEGER PRIMARY KEY,
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    version_id TEXT NOT NULL REFERENCES file_versions (id),
    path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    deleted_at INTEGER NOT NULL,
    reason TEXT NOT NULL CHECK (reason <> '')
) STRICT;

CREATE TRIGGER copy_deletions_no_update BEFORE UPDATE ON copy_deletions
BEGIN SELECT RAISE(ABORT, 'copy_deletions is append-only'); END;

CREATE TRIGGER copy_deletions_no_delete BEFORE DELETE ON copy_deletions
BEGIN SELECT RAISE(ABORT, 'copy_deletions is append-only'); END;
"""

SCHEMA_V4 = """
ALTER TABLE backup_sets ADD COLUMN policy TEXT NOT NULL DEFAULT 'versioned'
    CHECK (policy IN ('versioned', 'mirror'));

ALTER TABLE stored_copies ADD COLUMN retired_at INTEGER;

CREATE TABLE operation_items_v4 (
    id INTEGER PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations (id),
    path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'copied', 'unchanged', 'unstable', 'error', 'kept', 'moved', 'trashed')),
    bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (bytes_copied >= 0),
    reason TEXT
) STRICT;

INSERT INTO operation_items_v4 (id, operation_id, path, status, bytes_copied, reason)
SELECT id, operation_id, path, status, bytes_copied, reason FROM operation_items;

DROP TABLE operation_items;
ALTER TABLE operation_items_v4 RENAME TO operation_items;
CREATE INDEX operation_items_by_operation ON operation_items (operation_id, status);
"""

SCHEMA_V5 = """
PRAGMA defer_foreign_keys = ON;

CREATE TABLE operations_v5 (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    kind TEXT NOT NULL CHECK (kind IN ('backup', 'restore')),
    set_id TEXT REFERENCES backup_sets (id),
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL CHECK (status IN (
        'running', 'completed', 'partial', 'failed', 'cancelled')),
    note TEXT,
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

INSERT INTO operations_v5 (id, kind, set_id, started_at, finished_at, status, note)
SELECT id, kind, set_id, started_at, finished_at, status, note FROM operations;

CREATE TABLE operation_items_v5 (
    id INTEGER PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations_v5 (id),
    path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'copied', 'unchanged', 'unstable', 'error', 'kept', 'moved', 'trashed',
        'restored', 'identical', 'blocked')),
    bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (bytes_copied >= 0),
    reason TEXT
) STRICT;

INSERT INTO operation_items_v5 (id, operation_id, path, status, bytes_copied, reason)
SELECT id, operation_id, path, status, bytes_copied, reason FROM operation_items;

DROP TABLE operation_items;
DROP TABLE operations;
ALTER TABLE operations_v5 RENAME TO operations;
ALTER TABLE operation_items_v5 RENAME TO operation_items;
CREATE INDEX operations_by_status ON operations (status, started_at);
CREATE INDEX operation_items_by_operation ON operation_items (operation_id, status);
"""

SCHEMA_V6 = """
CREATE TABLE schedules (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('backup', 'verify')),
    set_id TEXT REFERENCES backup_sets (id),
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    period_seconds INTEGER NOT NULL CHECK (period_seconds >= 3600),
    created_at INTEGER NOT NULL,
    last_run_at INTEGER,
    last_status TEXT,
    CHECK ((kind = 'backup') = (set_id IS NOT NULL))
) STRICT;

CREATE TABLE verifications (
    id INTEGER PRIMARY KEY,
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    started_at INTEGER NOT NULL,
    finished_at INTEGER NOT NULL,
    verified INTEGER NOT NULL CHECK (verified >= 0),
    damaged INTEGER NOT NULL CHECK (damaged >= 0),
    missing INTEGER NOT NULL CHECK (missing >= 0)
) STRICT;
"""

SCHEMA_V7 = """
CREATE TABLE sync_pairs (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    name TEXT NOT NULL UNIQUE CHECK (name <> ''),
    pc_root TEXT NOT NULL CHECK (pc_root <> ''),
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    key_root TEXT NOT NULL CHECK (key_root <> ''),
    created_at INTEGER NOT NULL
) STRICT;

CREATE TABLE sync_base (
    pair_id TEXT NOT NULL REFERENCES sync_pairs (id),
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    pc_size_bytes INTEGER NOT NULL CHECK (pc_size_bytes >= 0),
    pc_modified_time_ns INTEGER,
    key_size_bytes INTEGER NOT NULL CHECK (key_size_bytes >= 0),
    key_modified_time_ns INTEGER,
    synced_at INTEGER NOT NULL,
    PRIMARY KEY (pair_id, path)
) STRICT;

CREATE TABLE sync_conflicts (
    id INTEGER PRIMARY KEY,
    pair_id TEXT NOT NULL REFERENCES sync_pairs (id),
    path TEXT NOT NULL,
    pc_sha256 TEXT NOT NULL,
    key_sha256 TEXT NOT NULL,
    detected_at INTEGER NOT NULL,
    resolution TEXT CHECK (resolution IN ('pc', 'key', 'both', 'superseded')),
    resolved_at INTEGER,
    CHECK ((resolution IS NULL) = (resolved_at IS NULL))
) STRICT;

CREATE UNIQUE INDEX sync_conflicts_open ON sync_conflicts (pair_id, path)
    WHERE resolution IS NULL;

PRAGMA defer_foreign_keys = ON;

CREATE TABLE schedules_v7 (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('backup', 'verify', 'sync')),
    set_id TEXT REFERENCES backup_sets (id),
    pair_id TEXT REFERENCES sync_pairs (id),
    volume_id TEXT NOT NULL REFERENCES volumes (id),
    period_seconds INTEGER NOT NULL CHECK (period_seconds >= 3600),
    created_at INTEGER NOT NULL,
    last_run_at INTEGER,
    last_status TEXT,
    CHECK ((kind = 'backup') = (set_id IS NOT NULL)),
    CHECK ((kind = 'sync') = (pair_id IS NOT NULL))
) STRICT;

INSERT INTO schedules_v7
    (id, kind, set_id, pair_id, volume_id, period_seconds, created_at, last_run_at, last_status)
SELECT id, kind, set_id, NULL, volume_id, period_seconds, created_at, last_run_at, last_status
FROM schedules;

DROP TABLE schedules;

ALTER TABLE schedules_v7 RENAME TO schedules;
"""

SCHEMA_V8 = """
ALTER TABLE sync_base ADD COLUMN key_suspect INTEGER NOT NULL DEFAULT 0
    CHECK (key_suspect IN (0, 1));

CREATE TABLE sync_kept (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    pair_id TEXT NOT NULL REFERENCES sync_pairs (id),
    path TEXT NOT NULL,
    copy_path TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    kind TEXT NOT NULL CHECK (kind IN ('version', 'trash')),
    kept_at INTEGER NOT NULL,
    deleted_at INTEGER
) STRICT;

CREATE INDEX sync_kept_pair ON sync_kept (pair_id, deleted_at);
"""

SCHEMA_V9 = """
CREATE TABLE sync_runs (
    id TEXT PRIMARY KEY CHECK (length(id) = 36),
    pair_id TEXT NOT NULL REFERENCES sync_pairs (id),
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL CHECK (status IN (
        'running', 'completed', 'partial', 'failed', 'cancelled')),
    bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (bytes_copied >= 0),
    note TEXT,
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

CREATE INDEX sync_runs_by_time ON sync_runs (started_at);

CREATE TABLE sync_run_items (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES sync_runs (id),
    path TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action <> ''),
    done INTEGER NOT NULL CHECK (done IN (0, 1)),
    note TEXT
) STRICT;

CREATE INDEX sync_run_items_by_run ON sync_run_items (run_id);
"""

SCHEMA_V10 = """
CREATE TABLE stopped_protections (
    protection_id TEXT PRIMARY KEY CHECK (length(protection_id) = 36),
    kind TEXT NOT NULL CHECK (kind IN ('set', 'pair')),
    stopped_at INTEGER NOT NULL
) STRICT;
"""

SCHEMA_V11 = """
CREATE TABLE exclusion_rules (
    set_id TEXT NOT NULL REFERENCES backup_sets (id),
    pattern TEXT NOT NULL CHECK (length(pattern) BETWEEN 1 AND 260),
    created_at INTEGER NOT NULL,
    PRIMARY KEY (set_id, pattern)
) STRICT;
"""

SCHEMA_V12 = """
CREATE TABLE drive_names (
    volume_id TEXT PRIMARY KEY REFERENCES volumes (id),
    name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
    named_at INTEGER NOT NULL
) STRICT;
"""

SCHEMA_V13 = """
CREATE TABLE retention_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    keep_all_days INTEGER NOT NULL CHECK (keep_all_days >= 0),
    daily_days INTEGER NOT NULL CHECK (daily_days >= keep_all_days),
    weekly_days INTEGER CHECK (weekly_days IS NULL OR weekly_days >= daily_days),
    changed_at INTEGER NOT NULL
) STRICT;
"""

SCHEMA_V14 = """
CREATE TABLE decision_log (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind <> ''),
    subject TEXT NOT NULL,
    detail TEXT,
    about_at INTEGER
) STRICT;

CREATE INDEX decision_log_by_time ON decision_log (at);

CREATE TRIGGER decision_log_no_update BEFORE UPDATE ON decision_log
BEGIN SELECT RAISE(ABORT, 'decision_log is append-only'); END;

CREATE TRIGGER decision_log_no_delete BEFORE DELETE ON decision_log
BEGIN SELECT RAISE(ABORT, 'decision_log is append-only'); END;

INSERT INTO decision_log (at, kind, subject, detail)
SELECT c.resolved_at, 'conflict', p.name, c.path || char(9) || c.resolution
FROM sync_conflicts c JOIN sync_pairs p ON p.id = c.pair_id
WHERE c.resolution IN ('pc', 'key', 'both');

INSERT INTO decision_log (at, kind, subject, detail, about_at)
SELECT pv.protected_at, 'protect', s.name, bf.source_path, v.created_at
FROM protected_versions pv
JOIN file_versions v ON v.id = pv.version_id
JOIN backup_files bf ON bf.file_id = v.file_id
JOIN backup_sets s ON s.id = bf.set_id;

INSERT INTO decision_log (at, kind, subject, detail)
SELECT r.created_at, 'rule_added', s.name, r.pattern
FROM exclusion_rules r JOIN backup_sets s ON s.id = r.set_id;

INSERT INTO decision_log (at, kind, subject)
SELECT f.stopped_at, 'stopped', COALESCE(s.name, p.name, '?')
FROM stopped_protections f
LEFT JOIN backup_sets s ON s.id = f.protection_id
LEFT JOIN sync_pairs p ON p.id = f.protection_id;

INSERT INTO decision_log (at, kind, subject, detail)
SELECT n.named_at, 'drive_renamed', v.label, n.name
FROM drive_names n JOIN volumes v ON v.id = n.volume_id;
"""
"""Catalog v14 (milestone 09 p, D09.6): the person's decisions, apart from the technical
journal. What was already known is copied in once; deletions confirmed before v14 and
settings changed before it were not recorded."""

MIGRATIONS: tuple[str, ...] = (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_V6,
    SCHEMA_V7,
    SCHEMA_V8,
    SCHEMA_V9,
    SCHEMA_V10,
    SCHEMA_V11,
    SCHEMA_V12,
    SCHEMA_V13,
    SCHEMA_V14,
)
LATEST_SCHEMA_VERSION = len(MIGRATIONS)

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER NOT NULL UNIQUE,
    username        TEXT,
    full_name       TEXT NOT NULL,
    registered_at   TEXT NOT NULL,
    is_participant  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tournaments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft',
    size            INTEGER NOT NULL DEFAULT 0,
    rounds          INTEGER NOT NULL DEFAULT 0,
    current_round   INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT,
    description     TEXT,
    prize           TEXT,
    prize_image_file_id   TEXT,
    prize_image_local_path TEXT,
    prize_image_is_document INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS images (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id     INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    title             TEXT NOT NULL,
    file_id           TEXT NOT NULL,
    local_path        TEXT NOT NULL,
    is_document       INTEGER NOT NULL DEFAULT 0,
    seed              INTEGER,
    eliminated_round  INTEGER,
    final_place       INTEGER,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matches (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id     INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    user_id           INTEGER REFERENCES users(id) ON DELETE CASCADE,
    round             INTEGER NOT NULL,
    slot              INTEGER NOT NULL,
    image1_id         INTEGER REFERENCES images(id),
    image2_id         INTEGER REFERENCES images(id),
    is_bye            INTEGER NOT NULL DEFAULT 0,
    is_tiebreak       INTEGER NOT NULL DEFAULT 0,
    parent_match_id   INTEGER REFERENCES matches(id) ON DELETE CASCADE,
    status            TEXT NOT NULL DEFAULT 'pending',
    winner_id         INTEGER REFERENCES images(id),
    is_tie           INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL,
    closed_at         TEXT,
    UNIQUE (tournament_id, user_id, round, slot, is_tiebreak)
);

CREATE TABLE IF NOT EXISTS participations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id   INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    started_at      TEXT NOT NULL,
    completed_at    TEXT,
    current_round   INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tournament_id, user_id)
);

CREATE TABLE IF NOT EXISTS votes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id     INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    match_id          INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    image1_id         INTEGER NOT NULL REFERENCES images(id),
    image2_id         INTEGER NOT NULL REFERENCES images(id),
    chosen_image_id   INTEGER NOT NULL REFERENCES images(id),
    created_at        TEXT NOT NULL,
    UNIQUE (user_id, match_id)
);

CREATE TABLE IF NOT EXISTS ui_messages (
    chat_id           INTEGER PRIMARY KEY,
    message_ids       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_state (
    tg_id             INTEGER PRIMARY KEY,
    tournament_id     INTEGER REFERENCES tournaments(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_images_tournament ON images(tournament_id);
CREATE INDEX IF NOT EXISTS idx_matches_tournament ON matches(tournament_id, round, slot);
CREATE INDEX IF NOT EXISTS idx_matches_status ON matches(tournament_id, status);
CREATE INDEX IF NOT EXISTS idx_participations_tournament ON participations(tournament_id, completed_at);
CREATE INDEX IF NOT EXISTS idx_votes_tournament ON votes(tournament_id);
CREATE INDEX IF NOT EXISTS idx_votes_match ON votes(match_id);

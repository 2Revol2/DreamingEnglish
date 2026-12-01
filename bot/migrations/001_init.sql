-- Bot database (dreaming_bot). Levels use the prod "VideoLevel" enum values.

CREATE TABLE channels (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    youtube_channel_id  text NOT NULL UNIQUE,
    uploads_playlist_id text NOT NULL,
    title               text NOT NULL,
    handle              text,
    thumbnail           text,
    default_level       text CHECK (default_level IN ('SUPER_BEGINNER', 'BEGINNER', 'INTERMEDIATE', 'ADVANCED')),
    is_active           boolean NOT NULL DEFAULT true,
    last_synced_at      timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE candidates (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    youtube_id          text NOT NULL UNIQUE,
    channel_id          uuid REFERENCES channels (id) ON DELETE SET NULL,
    channel_title       text NOT NULL,
    title               text NOT NULL,
    thumbnail           text NOT NULL,
    duration            integer NOT NULL,
    published_at        timestamptz,
    suggested_level     text CHECK (suggested_level IN ('SUPER_BEGINNER', 'BEGINNER', 'INTERMEDIATE', 'ADVANCED')),
    selected_level      text CHECK (selected_level IN ('SUPER_BEGINNER', 'BEGINNER', 'INTERMEDIATE', 'ADVANCED')),
    transcript          text,
    transcript_status   text NOT NULL CHECK (transcript_status IN ('OK', 'FAILED', 'NONE')),
    status              text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED', 'REJECTED')),
    telegram_message_id bigint,
    prod_video_id       text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    reviewed_at         timestamptz
);

CREATE INDEX candidates_status_idx ON candidates (status, created_at);
CREATE INDEX candidates_telegram_message_id_idx ON candidates (telegram_message_id);

CREATE TABLE bot_state (
    key   text PRIMARY KEY,
    value text NOT NULL
);

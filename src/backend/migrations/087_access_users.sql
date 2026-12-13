-- Who may use the app besides the administrator (plan 2026-12-13, D1). The access code itself is
-- never stored: code_nonce lets the administrator's table compute it again with OWNER_KEY, and
-- code_hash (SHA-256) is what a visitor's code is compared with. Deleting a user deletes the row.
CREATE TABLE access_users (
    access_user_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (btrim(name) <> '' AND char_length(name) <= 80),
    code_nonce text NOT NULL CHECK (code_nonce ~ '^[A-Za-z0-9_-]{22,64}$'),
    code_hash text NOT NULL UNIQUE CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);

COMMENT ON TABLE access_users IS
    'Named users with an access code; personal data, so a removed user leaves no row.';
COMMENT ON COLUMN access_users.code_nonce IS
    'Random input of the code (HMAC-SHA256 with OWNER_KEY); useless without the key.';

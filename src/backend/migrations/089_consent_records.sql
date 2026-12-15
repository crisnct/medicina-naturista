-- Proof of each consent given on the consent screen (plan 2026-12-13, G3; GDPR art. 7(1)). A row
-- holds what was accepted and when, nothing else: no address, no access user, no link to messages.
-- The random identifier is shown to the person, who can quote it. Rows older than 3 years are
-- deleted when a new one is written, as the privacy policy says.
CREATE TABLE consent_records (
    consent_id text PRIMARY KEY CHECK (consent_id ~ '^[0-9a-f]{16}$'),
    consent_version text NOT NULL CHECK (btrim(consent_version) <> '' AND char_length(consent_version) <= 32),
    language text NOT NULL CHECK (language IN ('ro', 'en')),
    terms_accepted boolean NOT NULL CHECK (terms_accepted),
    health_data_accepted boolean NOT NULL CHECK (health_data_accepted),
    adult_confirmed boolean NOT NULL CHECK (adult_confirmed),
    accepted_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX consent_records_accepted_at ON consent_records (accepted_at);

COMMENT ON TABLE consent_records IS
    'One row per consent given on the consent screen; kept 3 years, without any identifying data.';

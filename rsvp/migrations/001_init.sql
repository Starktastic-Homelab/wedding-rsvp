-- Households get one personal link each. Only the token's SHA-256 is stored.
CREATE TABLE household (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    display_name  text        NOT NULL UNIQUE CHECK (length(display_name) BETWEEN 1 AND 200),
    language      text        NOT NULL CHECK (language IN ('he', 'ru', 'en')),
    token_sha256  bytea       NOT NULL UNIQUE CHECK (length(token_sha256) = 32),
    message       text        CHECK (length(message) <= 500),
    answered_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- One row per person, keyed by the planner's row number (No. in her guest sheet).
CREATE TABLE guest (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    household_id  bigint  NOT NULL REFERENCES household (id) ON DELETE CASCADE,
    sheet_row     integer NOT NULL UNIQUE CHECK (sheet_row > 0),
    name          text    NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    attending     boolean,
    meal          text    CHECK (length(meal) <= 64),
    -- Health details for the caterer only; blanked after the wedding (purge-health).
    dietary_note  text    CHECK (length(dietary_note) <= 200)
);
CREATE INDEX guest_household_idx ON guest (household_id);

-- Unnamed plus-one places a household may fill (the planner's "Plus N").
CREATE TABLE plus_one (
    household_id  bigint   NOT NULL REFERENCES household (id) ON DELETE CASCADE,
    slot          smallint NOT NULL CHECK (slot BETWEEN 1 AND 10),
    attending     boolean,
    meal          text     CHECK (length(meal) <= 64),
    dietary_note  text     CHECK (length(dietary_note) <= 200),
    PRIMARY KEY (household_id, slot)
);

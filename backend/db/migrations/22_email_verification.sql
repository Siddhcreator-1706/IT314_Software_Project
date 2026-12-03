-- =====================================================================
-- DRCH - Migration 22: Citizen Email Verification Tokens
--
-- Enables single-use, expiring SHA-256 verification tokens for NORMAL_USER
-- email/password sign-ups (reusing the existing PENDING_VERIFICATION value
-- in account_status):
--   1. Adds email_verification_token_hash CHAR(64) to user_auth
--   2. Adds email_verification_expires_at TIMESTAMPTZ to user_auth
--   3. Adds a partial B-Tree index for fast token hash lookups
-- =====================================================================

ALTER TABLE user_auth
    ADD COLUMN IF NOT EXISTS email_verification_token_hash CHAR(64),
    ADD COLUMN IF NOT EXISTS email_verification_expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_user_auth_email_verification_hash
    ON user_auth(email_verification_token_hash)
    WHERE email_verification_token_hash IS NOT NULL;


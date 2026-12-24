-- Masked form of the saved key (first and last characters only), shown in Settings.
ALTER TABLE ai_connections ADD COLUMN key_hint TEXT;

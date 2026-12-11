-- Seed the branded regex (SPEC §5, F-4.AC-3, F-7.AC-6). Run by the SEO/SEM owner.
-- Copy the regex verbatim from the project doc "Branded Terms – Genetec".
-- The views pick the highest version. Insert a new version to change it; never update in place.
INSERT INTO `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.branded_regex` (version, pattern, source_doc, valid_from)
VALUES (1, r'__PLACEHOLDER_BRANDED_REGEX_FROM_PROJECT_DOC__', 'Branded Terms – Genetec', CURRENT_TIMESTAMP());

-- gsc-ai-ingest reporting views (F-3.AC-3, F-4.AC-3/4, F-6.AC-7, F-7). Dataset seo_ai.
-- DRAFT: written without access to BigQuery; dry-run every statement before use (see HANDOFF.md).
-- Applied by the GCP admin. Replace __PLACEHOLDER_GCP_PROJECT_ID__ and, if the bulk export
-- dataset is not `searchconsole`, the dataset name in v_branded_daily.
-- Views that read the bulk export (v_branded_daily) need to be authorized views on the
-- export dataset for analysts who only hold Data Viewer on seo_ai.

-- ---------------------------------------------------------------- helpers
-- Latest status per slice (source excluded so a source switch, F-3.AC-5, replaces the status).
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_slice_status` AS
SELECT target_table, data_date, site_url, search_type, scope, source, level, status, error_code, run_id, logged_at
FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_export_log`
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY target_table, data_date, site_url, search_type, scope, level
  ORDER BY logged_at DESC) = 1;

-- One category per URL, highest priority wins, ties broken by category name (F-7.AC-4).
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_url_category` AS
WITH urls AS (
  SELECT DISTINCT url FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_url_impression`
  UNION DISTINCT
  SELECT DISTINCT url FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_url`
),
matched AS (
  SELECT u.url, ARRAY_AGG(m.category ORDER BY m.priority DESC, m.category LIMIT 1)[OFFSET(0)] AS category
  FROM urls u
  CROSS JOIN `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.url_category_map` m
  WHERE REGEXP_CONTAINS(u.url, m.pattern)
  GROUP BY u.url
)
SELECT u.url, COALESCE(mt.category, 'unmapped') AS category
FROM urls u LEFT JOIN matched mt USING (url);

-- ---------------------------------------------------------------- F-7.AC-1
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_share_daily` AS
WITH st AS (
  SELECT data_date, site_url, search_type, scope, status
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_slice_status`
  WHERE target_table = 'searchdata_ai_daily'
),
ai AS (
  SELECT data_date, site_url, search_type, clicks, impressions, response_aggregation_type AS agg
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_daily`
  WHERE scope = 'generativeAi'
),
overall AS (
  -- Bulk export site tables are aggregated by property; treat as byProperty for the comparison.
  SELECT data_date, site_url, search_type, clicks, impressions,
         COALESCE(response_aggregation_type, IF(source = 'bulk_export', 'byProperty', NULL)) AS agg
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_daily`
  WHERE scope = 'overall'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY data_date, site_url, search_type
                             ORDER BY IF(source = 'bulk_export', 0, 1), imported_at DESC) = 1
),
keys AS (SELECT DISTINCT data_date, site_url, search_type FROM st),
j AS (
  SELECT k.data_date, k.site_url, k.search_type,
         sa.status AS ai_status, so.status AS overall_status,
         IF(sa.status = 'EMPTY_CONFIRMED', 0, a.clicks) AS ai_clicks,
         IF(sa.status = 'EMPTY_CONFIRMED', 0, a.impressions) AS ai_impressions,
         IF(so.status = 'EMPTY_CONFIRMED', 0, o.clicks) AS overall_clicks,
         IF(so.status = 'EMPTY_CONFIRMED', 0, o.impressions) AS overall_impressions,
         a.agg AS ai_aggregation_type, o.agg AS overall_aggregation_type
  FROM keys k
  LEFT JOIN st sa ON sa.data_date = k.data_date AND sa.site_url = k.site_url
                 AND sa.search_type = k.search_type AND sa.scope = 'generativeAi'
  LEFT JOIN st so ON so.data_date = k.data_date AND so.site_url = k.site_url
                 AND so.search_type = k.search_type AND so.scope = 'overall'
  LEFT JOIN ai a ON a.data_date = k.data_date AND a.site_url = k.site_url AND a.search_type = k.search_type
  LEFT JOIN overall o ON o.data_date = k.data_date AND o.site_url = k.site_url AND o.search_type = k.search_type
),
f AS (
  SELECT j.*,
         (ai_status IN ('SUCCESS', 'EMPTY_CONFIRMED') AND overall_status IN ('SUCCESS', 'EMPTY_CONFIRMED')) AS resolved,
         (ai_aggregation_type IS NOT NULL AND overall_aggregation_type IS NOT NULL
          AND ai_aggregation_type != overall_aggregation_type) AS agg_mismatch
  FROM j
)
SELECT data_date, site_url, search_type, ai_status, overall_status,
       ai_clicks, ai_impressions, overall_clicks, overall_impressions,
       ai_aggregation_type, overall_aggregation_type,
       IF(resolved AND NOT agg_mismatch AND ai_impressions > 0, SAFE_DIVIDE(ai_clicks, ai_impressions), NULL) AS ai_ctr,
       IF(resolved AND NOT agg_mismatch AND overall_clicks > 0, SAFE_DIVIDE(ai_clicks, overall_clicks), NULL) AS ai_click_share,
       IF(resolved AND NOT agg_mismatch AND overall_impressions > 0,
          SAFE_DIVIDE(ai_impressions, overall_impressions), NULL) AS ai_impression_share,
       CASE
         WHEN agg_mismatch THEN 'check aggregation'
         WHEN ai_clicks > overall_clicks OR ai_impressions > overall_impressions THEN 'check counts'
         ELSE 'ok'
       END AS quality,
       resolved
FROM f;

-- ---------------------------------------------------------------- F-7.AC-2
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_share_monthly` AS
WITH m AS (
  SELECT DATE_TRUNC(data_date, MONTH) AS month, site_url, search_type,
         COUNTIF(resolved) AS resolved_days,
         COUNTIF(quality = 'check aggregation') AS aggregation_issue_days,
         SUM(ai_clicks) AS ai_clicks, SUM(ai_impressions) AS ai_impressions,
         SUM(overall_clicks) AS overall_clicks, SUM(overall_impressions) AS overall_impressions
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_share_daily`
  GROUP BY month, site_url, search_type
),
complete AS (
  SELECT * FROM m
  WHERE resolved_days = DATE_DIFF(DATE_ADD(month, INTERVAL 1 MONTH), month, DAY)
    AND aggregation_issue_days = 0
),
r AS (
  SELECT *,
         SAFE_DIVIDE(ai_clicks, ai_impressions) AS ai_ctr,
         IF(overall_clicks > 0, SAFE_DIVIDE(ai_clicks, overall_clicks), NULL) AS ai_click_share,
         IF(overall_impressions > 0, SAFE_DIVIDE(ai_impressions, overall_impressions), NULL) AS ai_impression_share
  FROM complete
)
SELECT r.*,
       IF(prev_month = DATE_SUB(month, INTERVAL 1 MONTH), SAFE_DIVIDE(ai_clicks - prev_ai_clicks, prev_ai_clicks), NULL)
         AS ai_clicks_mom_change,
       IF(prev_month = DATE_SUB(month, INTERVAL 1 MONTH),
          SAFE_DIVIDE(ai_impressions - prev_ai_impressions, prev_ai_impressions), NULL) AS ai_impressions_mom_change,
       IF(prev_month = DATE_SUB(month, INTERVAL 1 MONTH), ai_impression_share - prev_ai_impression_share, NULL)
         AS ai_impression_share_mom_change_pts
FROM (
  SELECT r.*,
         LAG(month) OVER w AS prev_month,
         LAG(ai_clicks) OVER w AS prev_ai_clicks,
         LAG(ai_impressions) OVER w AS prev_ai_impressions,
         LAG(ai_impression_share) OVER w AS prev_ai_impression_share
  FROM r
  WINDOW w AS (PARTITION BY site_url, search_type ORDER BY month)
) r;

-- ---------------------------------------------------------------- F-7.AC-3
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_url` AS
WITH t AS (
  SELECT * FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_url_impression`
  -- one source per date, type and scope (bulk export preferred), so nothing is counted twice
  QUALIFY source = FIRST_VALUE(source) OVER (
    PARTITION BY data_date, site_url, search_type, scope ORDER BY IF(source = 'bulk_export', 0, 1))
)
SELECT DATE_TRUNC(t.data_date, MONTH) AS month, t.site_url, t.search_type, t.url, c.category,
       SUM(IF(t.scope = 'generativeAi', t.clicks, 0)) AS ai_clicks,
       SUM(IF(t.scope = 'generativeAi', t.impressions, 0)) AS ai_impressions,
       SUM(IF(t.scope = 'overall', t.clicks, 0)) AS overall_clicks,
       SUM(IF(t.scope = 'overall', t.impressions, 0)) AS overall_impressions,
       SAFE_DIVIDE(SUM(IF(t.scope = 'generativeAi', t.clicks, 0)), SUM(IF(t.scope = 'overall', t.clicks, 0)))
         AS ai_click_share,
       SAFE_DIVIDE(SUM(IF(t.scope = 'generativeAi', t.impressions, 0)), SUM(IF(t.scope = 'overall', t.impressions, 0)))
         AS ai_impression_share
FROM t JOIN `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_url_category` c USING (url)
GROUP BY month, site_url, search_type, url, category;

-- ---------------------------------------------------------------- F-7.AC-5
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_page_coverage` AS
SELECT month, site_url, search_type, category,
       COUNTIF(ai_impressions > 0) AS pages_with_ai_impressions,
       COUNTIF(overall_impressions > 0) AS pages_with_overall_impressions,
       SAFE_DIVIDE(COUNTIF(ai_impressions > 0), COUNTIF(overall_impressions > 0)) AS ai_page_coverage
FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_ai_url`
GROUP BY month, site_url, search_type, category;

-- ---------------------------------------------------------------- F-3.AC-3
-- Bulk export side comes from the job's own export aggregation, so this view stays inside seo_ai.
-- Tolerance 0.5% = thresholds.recon_tolerance_pct in config.toml; keep the two in step.
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_reconciliation` AS
WITH r AS (
  SELECT * FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.recon_overall_daily`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY data_date, site_url, search_type ORDER BY imported_at DESC) = 1
),
e AS (
  SELECT data_date, site_url, search_type, clicks, impressions
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_daily`
  WHERE scope = 'overall' AND source = 'bulk_export'
)
SELECT r.data_date, r.site_url, r.search_type,
       e.clicks AS export_clicks, r.clicks AS api_clicks,
       e.impressions AS export_impressions, r.impressions AS api_impressions,
       100 * SAFE_DIVIDE(ABS(e.clicks - r.clicks), r.clicks) AS clicks_diff_pct,
       100 * SAFE_DIVIDE(ABS(e.impressions - r.impressions), r.impressions) AS impressions_diff_pct,
       e.clicks IS NULL AS export_missing,
       (e.clicks IS NOT NULL AND (
          100 * SAFE_DIVIDE(ABS(e.clicks - r.clicks), r.clicks) > 0.5
          OR 100 * SAFE_DIVIDE(ABS(e.impressions - r.impressions), r.impressions) > 0.5)) AS flagged
FROM r LEFT JOIN e USING (data_date, site_url, search_type);

-- ---------------------------------------------------------------- F-4.AC-4, F-7.AC-6
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_branded_daily` AS
WITH b AS (
  SELECT data_date, site_url,
         SUM(IF(branded_classification = 'BRANDED', clicks, 0)) AS branded_clicks,
         SUM(IF(branded_classification = 'BRANDED', impressions, 0)) AS branded_impressions,
         SUM(IF(branded_classification = 'NON_BRANDED', clicks, 0)) AS non_branded_clicks,
         SUM(IF(branded_classification = 'NON_BRANDED', impressions, 0)) AS non_branded_impressions
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_daily`
  GROUP BY data_date, site_url
),
o AS (
  SELECT data_date, site_url, clicks AS overall_clicks, impressions AS overall_impressions
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_daily`
  WHERE scope = 'overall' AND search_type = 'web'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY data_date, site_url ORDER BY IF(source = 'bulk_export', 0, 1)) = 1
),
rx AS (
  SELECT pattern FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.branded_regex` ORDER BY version DESC LIMIT 1
),
e AS (
  SELECT x.data_date, x.site_url,
         SUM(IF(NOT x.is_anonymized_query AND REGEXP_CONTAINS(x.query, rx.pattern), x.clicks, 0)) AS regex_branded_clicks,
         SUM(IF(NOT x.is_anonymized_query AND REGEXP_CONTAINS(x.query, rx.pattern), x.impressions, 0))
           AS regex_branded_impressions,
         SUM(IF(NOT x.is_anonymized_query AND NOT REGEXP_CONTAINS(x.query, rx.pattern), x.clicks, 0))
           AS regex_non_branded_clicks,
         SUM(IF(NOT x.is_anonymized_query AND NOT REGEXP_CONTAINS(x.query, rx.pattern), x.impressions, 0))
           AS regex_non_branded_impressions,
         SUM(IF(x.is_anonymized_query, x.clicks, 0)) AS anonymized_clicks,
         SUM(IF(x.is_anonymized_query, x.impressions, 0)) AS anonymized_impressions
  FROM `__PLACEHOLDER_GCP_PROJECT_ID__.searchconsole.searchdata_site_impression` x CROSS JOIN rx
  WHERE x.search_type = 'WEB' AND x.data_date >= DATE '2026-02-21'
  GROUP BY x.data_date, x.site_url
)
SELECT b.data_date, b.site_url,
       b.branded_clicks, b.branded_impressions, b.non_branded_clicks, b.non_branded_impressions,
       b.branded_clicks + b.non_branded_clicks AS labelled_clicks,
       b.branded_impressions + b.non_branded_impressions AS labelled_impressions,
       o.overall_clicks, o.overall_impressions,
       o.overall_clicks - (b.branded_clicks + b.non_branded_clicks) AS clicks_difference,          -- reported, never forced to 0
       o.overall_impressions - (b.branded_impressions + b.non_branded_impressions) AS impressions_difference,
       e.regex_branded_clicks, e.regex_branded_impressions,
       e.regex_non_branded_clicks, e.regex_non_branded_impressions,
       e.anonymized_clicks, e.anonymized_impressions
FROM b
LEFT JOIN o USING (data_date, site_url)
LEFT JOIN e USING (data_date, site_url);

-- ---------------------------------------------------------------- F-4.AC-3
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_branded_regex_diff` AS
WITH latest AS (
  SELECT * FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_query`
  WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_query`)
),
rx AS (
  SELECT pattern FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.branded_regex` ORDER BY version DESC LIMIT 1
)
SELECT l.snapshot_date, l.window_start, l.window_end, l.site_url, l.query,
       l.branded_classification AS google_label,
       IF(REGEXP_CONTAINS(l.query, rx.pattern), 'BRANDED', 'NON_BRANDED') AS regex_label,
       l.clicks, l.impressions,
       RANK() OVER (PARTITION BY l.site_url ORDER BY l.impressions DESC) AS impressions_rank
FROM latest l CROSS JOIN rx
WHERE l.branded_classification != IF(REGEXP_CONTAINS(l.query, rx.pattern), 'BRANDED', 'NON_BRANDED');

-- ---------------------------------------------------------------- F-6.AC-7
-- Last final date is approximated by the newest recon date (the recon pull runs every run up to it).
CREATE OR REPLACE VIEW `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_extract_coverage` AS
WITH lfd AS (
  SELECT MAX(data_date) AS d FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.recon_overall_daily`
),
sites AS (
  SELECT DISTINCT site_url FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_export_log`
),
ai_types AS (
  SELECT 'web' AS search_type
  UNION DISTINCT
  SELECT DISTINCT search_type FROM `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_export_log`
  WHERE target_table LIKE 'searchdata_ai_%' AND target_table != 'searchdata_ai_export_log'
),
candidates AS (
  SELECT s.site_url, d AS data_date, t.search_type, sc AS scope, lv.level, lv.target_table
  FROM sites s, lfd,
       UNNEST(GENERATE_DATE_ARRAY(DATE '2026-05-18', lfd.d)) AS d,
       ai_types t,
       UNNEST(['generativeAi', 'overall']) AS sc,
       UNNEST([STRUCT('daily' AS level, 'searchdata_ai_daily' AS target_table),
               STRUCT('site', 'searchdata_ai_site_impression'),
               STRUCT('url', 'searchdata_ai_url_impression')]) AS lv
  UNION ALL
  SELECT s.site_url, d, 'web', 'overall', lv.level, lv.target_table
  FROM sites s, lfd,
       UNNEST(GENERATE_DATE_ARRAY(DATE '2026-02-21', lfd.d)) AS d,
       UNNEST([STRUCT('daily' AS level, 'searchdata_branded_daily' AS target_table),
               STRUCT('url', 'searchdata_branded_url')]) AS lv
  UNION ALL
  SELECT s.site_url, d, 'web', 'overall', 'daily', 'recon_overall_daily'
  FROM sites s, lfd, UNNEST(GENERATE_DATE_ARRAY(DATE '2026-05-18', lfd.d)) AS d
)
SELECT c.target_table, c.data_date, c.site_url, c.search_type, c.scope, c.level,
       COALESCE(s.status, 'NOT_ATTEMPTED') AS status, s.source, s.error_code, s.logged_at
FROM candidates c
LEFT JOIN `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.v_slice_status` s
  ON s.target_table = c.target_table AND s.data_date = c.data_date AND s.site_url = c.site_url
 AND s.search_type = c.search_type AND s.scope = c.scope AND s.level = c.level;

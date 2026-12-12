-- EMBEDDING-UPDATE-014: did a run finish since the bookworm image (1.0.18, 2026-12-11)?
-- embedding-update writes strembeddingupdate* server variables as it goes; the pv8 refresh
-- needs a run started after the tmdb-movie-preprocess end and finished with status 0.
-- Read-only.
SELECT VAR_NAME, LEFT(VAR_VALUE, 200) AS VAR_VALUE, TIM_UPDATED
FROM T_WC_SERVER_VARIABLE
WHERE DELETED = 0
  AND (VAR_NAME LIKE 'strembeddingupdate%' OR VAR_NAME LIKE 'strtmdbmoviepreprocess%datetime%'
       OR VAR_NAME LIKE 'strtmdbmoviepreprocesspagedetailserror%')
ORDER BY TIM_UPDATED DESC
LIMIT 60;

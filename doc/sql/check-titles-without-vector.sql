-- Movies and series that embedding-update leaves without a vector, and what including them would
-- cost. The job wants a Wikidata id (ID_WIKIDATA) and a French row in T_WC_TMDB_<entity>_LANG.
-- DOCS counts the documents a title would get: English title, French title when it differs, original
-- title when its language is neither English nor French and it differs from the English one.
-- One vector takes 12 kB in memory (3,072 floats), 3 kB in the Gemini copy, plus the index links.
-- Read-only. DB_ROWS counts the rows of the read-model that are not deleted.
SELECT 'movie' AS KIND, HAS_WIKIDATA, HAS_FR_ROW, COUNT(*) AS DB_ROWS, SUM(DOCS) AS DOCS,
       SUM(RELEASE_YEAR >= 2026) AS FROM_2026, SUM(RELEASE_YEAR = 2025) AS YEAR_2025,
       SUM(VOTES >= 10) AS VOTES_10_OR_MORE
FROM (
  SELECT m.ID_MOVIE, COALESCE(m.ID_WIKIDATA, '') <> '' AS HAS_WIKIDATA, l.ID_MOVIE IS NOT NULL AS HAS_FR_ROW,
         m.RELEASE_YEAR, t.VOTE_COUNT AS VOTES,
         (COALESCE(m.MOVIE_TITLE, '') <> '') + (COALESCE(l.TITLE, '') NOT IN ('', m.MOVIE_TITLE))
         + (m.ORIGINAL_LANGUAGE NOT IN ('en', 'fr') AND COALESCE(m.ORIGINAL_TITLE, '') NOT IN ('', m.MOVIE_TITLE)) AS DOCS
  FROM T_WC_T2S_MOVIE m
  LEFT JOIN (SELECT ID_MOVIE, MAX(TITLE) AS TITLE FROM T_WC_TMDB_MOVIE_LANG WHERE LANG = 'fr' GROUP BY ID_MOVIE) l USING (ID_MOVIE)
  LEFT JOIN T_WC_TMDB_MOVIE t USING (ID_MOVIE)
  WHERE COALESCE(m.DELETED, 0) = 0
) x GROUP BY HAS_WIKIDATA, HAS_FR_ROW;

SELECT 'serie' AS KIND, HAS_WIKIDATA, HAS_FR_ROW, COUNT(*) AS DB_ROWS, SUM(DOCS) AS DOCS,
       SUM(VOTES >= 10) AS VOTES_10_OR_MORE
FROM (
  SELECT s.ID_SERIE, COALESCE(s.ID_WIKIDATA, '') <> '' AS HAS_WIKIDATA, l.ID_SERIE IS NOT NULL AS HAS_FR_ROW,
         t.VOTE_COUNT AS VOTES,
         (COALESCE(s.SERIE_TITLE, '') <> '') + (COALESCE(l.TITLE, '') NOT IN ('', s.SERIE_TITLE))
         + (s.ORIGINAL_LANGUAGE NOT IN ('en', 'fr') AND COALESCE(s.ORIGINAL_TITLE, '') NOT IN ('', s.SERIE_TITLE)) AS DOCS
  FROM T_WC_T2S_SERIE s
  LEFT JOIN (SELECT ID_SERIE, MAX(TITLE) AS TITLE FROM T_WC_TMDB_SERIE_LANG WHERE LANG = 'fr' GROUP BY ID_SERIE) l USING (ID_SERIE)
  LEFT JOIN T_WC_TMDB_SERIE t USING (ID_SERIE)
  WHERE COALESCE(s.DELETED, 0) = 0
) x GROUP BY HAS_WIKIDATA, HAS_FR_ROW;

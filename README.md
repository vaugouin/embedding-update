# Embedding Update

This repository contains a Python script, `embedding-update.py`, used to maintain vector embeddings in a ChromaDB instance from data stored in a MySQL database. It focuses on media-related entities such as topics, movies, series, places and source works, and keeps their embeddings in sync with the source tables.

## Overview

`embedding-update.py`:

- **Loads configuration** from environment variables using `python-dotenv`.
- **Uses OpenAI embeddings** (`text-embedding-3-large`) via the OpenAI API.
- **Connects to ChromaDB** (HTTP client on `localhost:8100`) with a custom embedding function.
- **Connects to a MySQL database** via helper functions defined in the local `citizenphil` module.
- **Creates/loads ChromaDB collections**:
  - `topics`
  - `movies`
  - `series`
  - `characters` (collection exists but processing is currently disabled — see Processes)
  - `groups`
  - `anonymizedqueries` (opened at startup, created if missing; no process of this script writes to it)
  - `awards`
  - `nominations` (bilingual EN/FR; overview appended to text)
  - `lists`
  - `collections`
  - `deaths` (bilingual EN/FR; overview appended to text)
  - `movements`
  - `t2slocations` (bilingual EN/FR; the locations read-model `T_WC_T2S_LOCATION`, keyed on `ID_LOCATION`; created here with an explicit HNSW configuration, see Process 216)
  - `t2ssourceworks` (bilingual EN/FR; the source-works read-model `T_WC_T2S_SOURCE_WORK`, keyed on `ID_SOURCE_WORK`; created like `t2slocations`, process 217)
  - `t2scharacters` (bilingual EN/FR; the characters read-model `T_WC_T2S_CHARACTER`, keyed on `ID_CHARACTER`; only the characters flagged `IS_RESOLVABLE = 1`; created like `t2slocations`, process 218)
- **Iterates over entities** in the database and for each entity type:
  - Builds a stable document ID like `topicid_<ID>_<LANG>` or `movieid_<ID>_<LANG>`.
  - Creates or updates the corresponding document in ChromaDB.
  - Deletes documents whose source rows have been deleted or no longer meet criteria.
- **Persists progress and runtime metadata** via `citizenphil.f_setservervariable` so the process can resume from the last processed IDs.

The script is designed to be run periodically (e.g. by a scheduler or cron-like system) to keep the vector store synchronized with the relational database.

## Requirements

- Python 3.10 (the Docker image is built on `python:3.10-slim-bookworm`, Debian 12, whose SQLite 3.40.1 satisfies ChromaDB)
- Access to:
  - An OpenAI API key
  - A running ChromaDB HTTP server (default: `localhost:8100`)
  - A MySQL-compatible database with the required tables
- The Python packages of `requirements.txt`:
  - `pandas`
  - `numpy`
  - `openai`
  - `python-dotenv`
  - `chromadb` (pinned to 1.x)
  - `psutil`
  - `pymysql`
  - `pytz`
  - `requests`
  - Local module: `citizenphil` (project-specific, not provided on PyPI)

Install the dependencies:

```bash
pip install -r requirements.txt
```

The `citizenphil` module is `citizenphil.py`, at the root of this repository.

## Configuration

### Environment variables

The script expects an `.env` file (or equivalent environment variables) providing at least:

- `OPENAI_API_KEY` – your OpenAI API key
- `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_NAMESPACE` (database access, read by `citizenphil.py`)
- `USER_TIMEZONE` (default `Europe/Paris`)

`python-dotenv` loads this automatically at startup. `.env.example` lists them.

### ChromaDB

The script connects to ChromaDB via:

- Host: `localhost`
- Port: `8100`

Make sure a ChromaDB HTTP server is running and accessible at this address before starting the script.

### Database and `citizenphil`

Database access, timezone (`paris_tz`), and server-variable storage are handled by the `citizenphil` module via objects/functions like:

- `cp.connectioncp`
- `cp.f_getservervariable`
- `cp.f_setservervariable`
- `cp.paris_tz`

These are project-specific and must be configured in `citizenphil` (not in this file).

## How `embedding-update.py` works

At a high level, the script:

1. **Initializes services**
   - Loads `.env` and validates `OPENAI_API_KEY`.
   - Instantiates `OpenAIEmbeddingFunction` (wrapper around `openai.embeddings.create`).
   - Creates a `chromadb.HttpClient` and collections for each entity type.
   - Logs memory usage via `psutil`.

2. **Loads previous state** from `cp.f_getservervariable`, such as:
   - Last processed IDs per entity type
   - Currently processed entity kind (`strembeddingupdatecurrentcontent`)
   - Execution metadata and reports

3. **Processes each entity type** (topics, movies, series, groups, awards, lists, collections, movements, deaths, nominations, t2slocations, t2ssourceworks, t2scharacters):
   - Queries the corresponding table(s) via SQL.
   - Builds the document text (e.g. topic name + overview, or movie/series titles in different languages), truncated to stay inside OpenAI embedding limits (~32 000 characters).
   - Uses consistent ID patterns to identify documents in ChromaDB.
   - For **deleted or invalid records**, removes corresponding documents from ChromaDB.
   - For **existing records**, compares content and updates the document if it changed.
   - For **new records**, adds documents so ChromaDB can generate embeddings.
   - **Places and source works** are read from the read-models `T_WC_T2S_LOCATION` and `T_WC_T2S_SOURCE_WORK` by one dedicated function (`f_process_t2slocation_embeddings`), keyed on `ID_LOCATION` / `ID_SOURCE_WORK`; see Process 216. (The former QID-keyed `locations` process 209 is retired.)
   - **Topics** include an extra deletion criterion: topics associated with only one movie or series have their embeddings removed.

4. **Cleans up orphaned embeddings**
   - Iterates over IDs in each collection.
   - Parses the ID back to the underlying primary key and language.
   - Checks if the row still exists in the source table.
   - Deletes any ChromaDB documents whose rows are missing.

5. **Stores runtime information**
   - Duration, reports, and last processed IDs are saved via `cp.f_setservervariable` so that the next run can resume intelligently.

## Running the script

From the project root:

```bash
python embedding-update.py
```

Before running, ensure that:

- **Environment**
  - `.env` exists and contains a valid `OPENAI_API_KEY`.
- **ChromaDB**
  - The Chroma HTTP server is running on `localhost:8100`.
- **Database**
  - The `citizenphil` module can connect to the database and the expected tables exist.

The script prints progress information (entity counts, added/updated/deleted documents) to stdout. It is intended to be run as a backend maintenance task rather than a user-facing application.

## Running with Docker

Do not include local `.env` files in the Docker build context or copy them into the image. The project `.dockerignore` excludes `.env` files so they cannot be baked into image layers, build cache, or registries.

Keep runtime environment files outside the app source tree and pass them to the container with Docker's `--env-file` option:

```bash
docker build -t embedding-update-python-app .
docker run -d --rm --network="host" --env-file /home/debian/docker/embedding-update/.env --name embedding-update embedding-update-python-app
```

On the VPS, cron runs `embedding-update.sh`, which first checks ChromaDB with `~/docker/chromadb/chromadb-ensure.sh`, then builds and starts the container above unless it is already running. `off.sh` switches the scheduled run off (it writes a `CRON_OFF` flag file that the launcher reads) and `on.sh` switches it back on.

A one-off script (e.g. a backfill) reuses the same image by overriding `CMD` after the image name; give it a distinct `--name` so it never collides with the scheduled job's container, and run it in the foreground (`-it`) to watch progress. Example, the movie-year metadata backfill:

```bash
cd /home/debian/docker/embedding-update
docker build -t embedding-update-python-app .
# dry-run first (reports only, writes nothing):
docker run -it --rm --network host   --env-file /home/debian/docker/embedding-update/.env   --name embedding-update-backfill   embedding-update-python-app python backfill-movie-year.py --dry-run
# then the real run:
docker run -it --rm --network host   --env-file /home/debian/docker/embedding-update/.env   --name embedding-update-backfill   embedding-update-python-app python backfill-movie-year.py
```

## Gemini mirror (`embedding-mirror-gemini.py`)

Since 2026-12-13, `movies`, `series` and `topics` also exist as `movies_gemini768`, `series_gemini768` and `topics_gemini768`, and since 2026-12-14 every other collection too (`awards_gemini768`, `t2slocations_gemini768`, `anonymizedqueries_gemini768`, ...), `t2scharacters` included since 2026-12-15 (the API resolves character names in it, and a request that chose Gemini embeddings no longer falls back to OpenAI). The list is `ARRSOURCES` in the script; a source collection that no longer exists is skipped. Each copy holds the same ids, documents and metadata, embedded by Google's `gemini-embedding-2` at 768 dimensions, so the API can resolve names without OpenAI. On the bench of 2026-12-13 (repo `embedding-query`, `bench/embedding-model-bench-20261213.md`) Gemini at 768 dimensions found the right title in the top 10 as often as OpenAI at 3 072.

- **Source of truth: the OpenAI collections.** Each run reads every id, document and metadata of a source collection, compares them with its copy, embeds only what is new or changed, copies changed metadata and deletes what the source no longer has. No watermark and no database access; the first run is the full backfill (about 618,000 titles, a few hours, under 2 USD), and an interrupted run resumes on the next one.
- **Chained by `embedding-update.sh`:** when `.env` holds a `GOOGLE_API_KEY`, the launcher queues a container `embedding-mirror-gemini` that starts once `embedding-update` has exited. Run log: `shared_data/logs/embedding-mirror-gemini/latest.log`.
- **Created here only, with no embedding function** and an explicit l2 HNSW configuration. Vectors are always given: a reader embeds its query itself, prefixed `task: search result | query: `, and queries with `query_embeddings` (documents were embedded as `title: none | text: <document>`; Gemini Embedding 2 ignores `task_type`). The collection metadata records the model, the dimension and both prefixes, and the script refuses a copy whose metadata names another model or dimension.
- **Limit:** the copy follows the OpenAI collections, so it stops growing if OpenAI stops answering. Writing it straight from the database is the next step of PROVIDER-INDEP-004.

By hand, in the job image:

```bash
cd /home/debian/docker/embedding-update
docker build -t embedding-update-python-app .
docker run -it --rm --network host --env-file /home/debian/docker/embedding-update/.env --name embedding-mirror-gemini embedding-update-python-app python embedding-mirror-gemini.py --dry-run
docker run -it --rm --network host --env-file /home/debian/docker/embedding-update/.env --name embedding-mirror-gemini embedding-update-python-app python embedding-mirror-gemini.py --collections topics
```

## Collections and ID conventions

Each collection uses a consistent document ID pattern:

- Topics: `topicid_<ID_TOPIC>_<LANG>` (bilingual EN/FR; overview appended to text)
- Movies: `movieid_<ID_MOVIE>_<LANG>` (EN, FR, and original language)
- Series: `serieid_<ID_SERIE>_<LANG>` (EN, FR, and original language)
- Persons: `personid_<ID_PERSON>_<LANG>` (single-language, English; collection deleted with process 204, retired)
- Companies: `companyid_<ID_COMPANY>_<LANG>` (single-language, English; collection deleted with process 205, retired)
- Networks: `networkid_<ID_NETWORK>_<LANG>` (single-language, English; collection deleted with process 206, retired)
- Groups: `groupid_<ID_GROUP>_<LANG>` (bilingual EN/FR; non-numeric Wikidata-based ID)
- Locations: `locationid_<ID_ITEM>_<LANG>` (bilingual EN/FR; `ID_ITEM` is a Wikidata string ID, e.g. `Q84`; collection deleted with process 209, retired)
- Awards: `awardid_<ID_AWARD>_<LANG>` (bilingual EN/FR)
- Lists: `listid_<ID_T2S_LIST>_<LANG>` (bilingual EN/FR)
- Collections: `collectionid_<ID_T2S_COLLECTION>_<LANG>` (bilingual EN/FR)
- Movements: `movementid_<ID_MOVEMENT>_<LANG>` (bilingual EN/FR)
- Deaths: `deathid_<ID_DEATH>_<LANG>` (bilingual EN/FR; overview appended to text)
- Nominations: `nominationid_<ID_NOMINATION>_<LANG>` (bilingual EN/FR; overview appended to text)
- T2S locations: `t2slocationid_<ID_LOCATION>_<LANG>` (bilingual EN/FR; document `<name>: <type word>, <Wikidata description>`; Wikidata id in metadata, see Process 216)
- T2S source works: `t2ssourceworkid_<ID_SOURCE_WORK>_<LANG>` (bilingual EN/FR; process 217)
- T2S characters: `t2scharacterid_<ID_CHARACTER>_<LANG>` (bilingual EN/FR; document `<name>: <kind word>, <Wikidata description>`; process 218)

This convention allows the script to:

- Detect changes in content
- Delete documents when the DB row is deleted
- Resume processing from the last known ID

## Processes

The script runs one or more entity-specific processes selected via internal routing (stored in server variables) and executed as an ordered `process_id -> entity_name` mapping.

Current process IDs include:

| ID | Entity | Notes |
|----|--------|-------|
| 201 | topics | Bilingual EN/FR; deleted if movie+serie count ≤ 1 |
| 202 | movies | EN, FR, and original language via lang table |
| 203 | series | EN, FR, and original language via lang table |
| 204 | ~~persons~~ | **Retired 2026-10-09**: the collection was never queried by `fastapi-text2sql`, which resolves person names with rapidfuzz on `T_WC_T2S_PERSON` / `T_WC_T2S_PERSON_ALSO_KNOWN_AS`; the collection was deleted. Do not bring it back without a reader: it would re-embed every person |
| 205 | ~~companies~~ | **Retired 2026-11-07** (FASTAPI-TEXT2SQL-360): `fastapi-text2sql` resolves company names with its in-memory lexicon on `T_WC_T2S_COMPANY`, and ChromaDB never won in the campaign of 2026-11-06; the collection is deleted. A resume point inside it resumes at 208 |
| 206 | ~~networks~~ | **Retired 2026-11-07**, same reason, lexicon on `T_WC_T2S_NETWORK`; collection deleted, resume at 208 |
| 207 | ~~characters~~ | **Currently disabled** (mapped to 1207 in routing) |
| 208 | groups | Bilingual EN/FR; non-numeric Wikidata ID |
| 209 | ~~locations~~ | **Retired 2026-10-09** (EMBEDDING-UPDATE-010): the QID-keyed collection served API 1.1.18 only and was deleted with it; places are in `t2slocations` (process 216) |
| 210 | awards | Bilingual EN/FR |
| 211 | lists | Bilingual EN/FR |
| 212 | collections | Bilingual EN/FR |
| 213 | movements | Bilingual EN/FR |
| 214 | deaths | Bilingual EN/FR; overview appended to text; Wikidata ID stored in metadata |
| 215 | nominations | Bilingual EN/FR; overview appended to text; Wikidata ID stored in metadata |
| 216 | t2slocations | Bilingual EN/FR; read-model `T_WC_T2S_LOCATION`; keyed on `ID_LOCATION`; Wikidata id in metadata; type word and Wikidata description appended; metadata reconciled without re-embedding; set-difference orphan sweep (EMBEDDING-UPDATE-005) |
| 217 | t2ssourceworks | Bilingual EN/FR; read-model `T_WC_T2S_SOURCE_WORK` (the works movies and series are based on, Wikidata P144, tmdb-movie-preprocess process 73); keyed on `ID_SOURCE_WORK`; document `<name>: <form or type word>, <year>, <Wikidata description>`; same function as 216 with other columns; read by fastapi-text2sql to resolve `Source_work_name` (EMBEDDING-UPDATE-011) |
| 218 | t2scharacters | Bilingual EN/FR; read-model `T_WC_T2S_CHARACTER` (the characters of movies and series, tmdb-movie-preprocess process 82); keyed on `ID_CHARACTER`; document `<name>: <fictional character or real person portrayed>, <Wikidata description>`, the French one with the French description when there is one; same function as 216 with other columns; **only the rows with `IS_RESOLVABLE = 1` have a document** (a character whose names are borne by hundreds of unrelated credits must not be found by a vector search); skipped until `migration-079-t2s-character.sql` of tmdb-movie-preprocess is applied; read by fastapi-text2sql to resolve `Character_name` (EMBEDDING-UPDATE-004) |

### Process 216: `t2slocations`

The locations read-model gets its own collection, which replaced the old QID-keyed `locations` one
(deleted on 2026-10-09 with API 1.1.18, EMBEDDING-UPDATE-010). Four things are different from the
other bilingual processes, and each has a reason written next to the code.

- **The collection is created here, with an explicit HNSW configuration**
  (`T2SLOCATIONS_HNSW_CONFIGURATION`): `space = l2` like the fifteen others (the OpenAI vectors are
  unit-length, so `l2`, `cosine` and `ip` rank identically), `ef_search = 100` so that an exact match
  is always in the top ten the resolver reads, `ef_construction = 100` and `max_neighbors = 16` (the
  hnswlib defaults, written down so they cannot drift with the server image). `space` cannot be
  changed after creation. The configuration is read back and printed at every start; a `space` other
  than `l2` means another program created the collection first, and the fix is to drop and rebuild it.
  **`fastapi-text2sql` and `embedding-query` must open it with `get_collection`, never
  `get_or_create_collection`**: whoever creates first decides the configuration for ever.
- **Documents are keyed on `ID_LOCATION`**, like the other T2S entities, with the Wikidata id in the
  metadata (`id_wikidata`). This relies on process 72 of `tmdb-movie-preprocess` keeping `ID_LOCATION`
  stable across its nightly rebuild, which it does since the fix of 2026-09-13 (a known place keeps its
  id, a place that left the perimeter stays as a `DELETED = 1` row, a new place gets an id above the
  served maximum). **Build this collection only after that fix is deployed**: on a table that
  renumbers, every night would re-key and re-embed everything. `DELETED = 1` rows are read and their
  documents removed.
- **The document is `<name>: <type word>, <Wikidata description>`**, for example
  `Paris: city, capital and largest city of France` and `Paris: ville, capital and largest city of
  France`. The bare label made Paris (France) and Paris (Texas) two identical documents; the
  description is the only thing that separates them in the vector space. The `: ` separator is what
  the API declares as `document_name_separator`, so only the name enters the lexical ratio. The
  description is English only (`OVERVIEW` has no French twin in the read-model); the type word is
  translated (`ARR_T2SLOCATION_TYPE_LABEL`). The French document is skipped when the French **label**
  equals the English one (the type word would otherwise defeat the identical-document rule).
- **Metadata**: `id` (the `ID_LOCATION` as a string, same value as in the document id), `language`,
  `name` (the bare label, so nothing ever needs to be cut out of the document again), `id_wikidata`,
  `location_type` (absent when the place has no type). A change in metadata alone is written with
  `update(metadatas=...)`, without touching the vector.
- **Reconciliation is batched** (500 rows per `get`, one `add` / `update` / `delete` per batch) and the
  orphan sweep is one set difference between the collection ids and the living `ID_WIKIDATA` values,
  instead of one `SELECT` per document. Orphans are collected during the scan and deleted after it,
  because deleting while paging by offset skips documents.

Because the read-model is rebuilt nightly with a fresh `TIM_UPDATED`, the first pass after 01:00 reads
the whole table (about 12 000 rows), compares every document and re-embeds nothing that did not
change; the later passes of the day read nothing.

**First run, on the VPS.** Setting the resume marker to `t2slocation` runs only processes 216, 217 and 218 (218, `t2scharacters`, has been the last of the scope since 2026-12-12; the three share the same function, and the run clears the marker when 218 ends). Setting it to `t2scharacter` runs 218 alone, for the first build of the characters:

```sql
UPDATE T_WC_SERVER_VARIABLE SET VAR_VALUE = 't2slocation'
WHERE  DELETED = 0 AND VAR_NAME = 'strembeddingupdatecurrentcontent';
```

then run the job once in the foreground (`docker run -it --rm ...`, see above). Expected on stdout:
the `t2slocations configuration:` line with `space: l2` and `ef_search: 100`; `N lines` equal to the
row count of `T_WC_T2S_LOCATION` (`DELETED = 1` rows included); the added count equal to the living EN
rows plus the living FR rows whose label differs; zero orphans. A second run right after must report everything unchanged and add nothing.

## Notes

- The script is optimized to avoid re-embedding unchanged content.
- There are commented blocks for special maintenance operations (e.g. batch deletes); those are not executed in normal runs.
- Companion scripts, run in the same image: `backfill-movie-year.py` (one-off: adds a `year` metadata to the `movies` documents without re-embedding), `check-t2slocations-coverage.py` (read-only coverage check of `t2slocations`, command in its docstring), `deduplicate-embeddings.py` (one-off cleanup of identical EN/FR documents, see `deduplicate-embeddings.md`).
 - If you modify the schema, collection names, or ID patterns, ensure you update `embedding-update.py` accordingly.

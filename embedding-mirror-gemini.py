"""Mirror every ChromaDB collection into a Gemini Embedding 2 copy.

Why a mirror (PROVIDER-INDEP-004, decided 2026-12-13): the T2S stack keeps its OpenAI
text-embedding-3-large collections in service and adds, next to them, the same documents
embedded by Google's gemini-embedding-2, so the API can resolve names without OpenAI. On the
bench of 2026-12-13 (embedding-query, bench/embedding-model-bench-20261213.md), Gemini at 768
dimensions found the right title in the top 10 as often as OpenAI at 3 072 (0.985 against 0.984
on films, 0.986 against 0.983 on topics), with a store four times smaller.

How: the OpenAI collections written by embedding-update.py are the source of truth. Each run
reads every id, document and metadata of a source collection, compares them with the Gemini
copy, then embeds only what is new or changed, copies changed metadata, and deletes what the
source no longer has. No watermark and no database access: the business rules (which titles,
which languages, which rows get deleted) stay in embedding-update.py alone, an interrupted run
simply resumes on the next one, and the first run is the full backfill.

Limit to know: the copy follows the OpenAI collections. If OpenAI stops answering, the main job
stops adding titles, and so does this mirror. Writing the Gemini set straight from the database
is the next step of the plan, once the API reads it.

Target collections: <source>_gemini<dim> (movies_gemini768, ...), created HERE only, with no
embedding function (vectors are always given, by this script on write and by the reader on
query, with query_embeddings) and an explicit l2 HNSW configuration. Their metadata records the
model, the dimension and the prefix, and a run refuses a target whose metadata names another
model or dimension: one collection never mixes two models.

Gemini Embedding 2 ignores task_type: the instruction goes in the text. Documents are embedded
as "title: none | text: <document>"; a reader must embed its query as
"task: search result | query: <query>". The stored document is the bare text, as in the source.
Below 3 072 dimensions the vectors come back unnormalised: they are scaled to norm 1 here.

Usage, on the VPS, in the job image (see README, section Gemini mirror):
    python embedding-mirror-gemini.py --dry-run          # counts only, no embedding, no write
    python embedding-mirror-gemini.py                    # every collection in ARRSOURCES
    python embedding-mirror-gemini.py --collections topics --max-embed 5000
Needs GOOGLE_API_KEY in the environment (the job's --env-file).
"""
import argparse
import os
import sys
import time

import chromadb
import numpy as np
from dotenv import load_dotenv

STRMODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-2")
LNGDIM = int(os.getenv("GEMINI_EMBEDDING_DIM", "768"))
STRDOCPREFIX = "title: none | text: "
STRQUERYPREFIX = "task: search result | query: "
# Every collection in ChromaDB. movies, series and topics first: they are the ones the API reads
# most. anonymizedqueries is written by the API, not by this job: its copy follows it every run
# like the others. characters is empty (retired, never filled).
# t2scharacters joins on 2026-12-15 (Philippe's decision): it was left out as "never read by the
# API", but the API does search it to resolve character names, and since 2026-12-15 a request that
# chose Gemini embeddings never falls back to the OpenAI collection, so without this copy a
# Google-key visitor could not resolve any character.
ARRSOURCES = ["movies", "series", "topics",
              "awards", "nominations", "collections", "lists", "movements", "groups", "deaths",
              "t2slocations", "t2ssourceworks", "t2scharacters", "anonymizedqueries", "characters"]
# Same HNSW settings as t2slocations in embedding-update.py: l2 like every other collection
# (unit vectors, so l2 and cosine rank alike), ef_search 100 so the exact match is not missed.
ARRHNSW = {"space": "l2", "ef_construction": 100, "ef_search": 100, "max_neighbors": 16}
LNGEMBEDBATCH = 100     # texts per Gemini call (the API limit is 100 per batch request)
LNGREADPAGE = 2000      # ids per ChromaDB get page
LNGWRITEBATCH = 500     # rows per ChromaDB upsert


def f_targetname(strsource):
    return f"{strsource}_gemini{LNGDIM}"


class GeminiDocumentEmbedder:
    def __init__(self):
        from google import genai
        from google.genai import types
        strkey = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
        if not strkey:
            raise SystemExit("GOOGLE_API_KEY not found in the environment: nothing to do.")
        self.types = types
        self.client = genai.Client(api_key=strkey)
        self.lngchars = 0
        self.lngcalls = 0

    def f_embed(self, arrtexts):
        """One vector per text, scaled to norm 1, as float32 rows."""
        arrchunk = [STRDOCPREFIX + t for t in arrtexts]
        self.lngchars += sum(len(t) for t in arrchunk)
        # One Content per text: with a plain list of strings the SDK merges the whole list into
        # ONE Content, and gemini-embedding-2 then returns a single embedding for all of it.
        arrcontents = [self.types.Content(parts=[self.types.Part(text=t)]) for t in arrchunk]
        for lngtry in range(8):
            try:
                resp = self.client.models.embed_content(
                    model=STRMODEL, contents=arrcontents,
                    config=self.types.EmbedContentConfig(output_dimensionality=LNGDIM))
                break
            except Exception as exc:  # 429 and transient errors: back off, up to about 4 minutes
                if lngtry == 7:
                    raise
                print(f"  gemini retry {lngtry + 1}: {str(exc)[:200]}", flush=True)
                time.sleep(min(60, 2 ** (lngtry + 1)))
        self.lngcalls += 1
        if len(resp.embeddings) != len(arrchunk):
            raise RuntimeError(f"gemini returned {len(resp.embeddings)} embeddings for {len(arrchunk)} texts")
        arrvec = np.array([e.values for e in resp.embeddings], dtype=np.float32)
        if arrvec.shape[1] != LNGDIM:
            raise RuntimeError(f"gemini returned {arrvec.shape[1]} dimensions, expected {LNGDIM}")
        arrnorm = np.linalg.norm(arrvec, axis=1, keepdims=True)
        arrnorm[arrnorm == 0] = 1.0
        return arrvec / arrnorm


def f_readall(collection, arrinclude):
    """Every id of a collection with the requested fields, page by page."""
    dictout = {}
    lngoffset = 0
    while True:
        page = collection.get(include=arrinclude, limit=LNGREADPAGE, offset=lngoffset)
        arrids = page["ids"]
        if not arrids:
            break
        arrdocs = page.get("documents") or [None] * len(arrids)
        arrmetas = page.get("metadatas") or [None] * len(arrids)
        for strid, strdoc, dictmeta in zip(arrids, arrdocs, arrmetas):
            dictout[strid] = (strdoc, dictmeta or None)
        lngoffset += len(arrids)
    return dictout


def f_gettarget(client, strsource):
    strname = f_targetname(strsource)
    dictmeta = {"embedding_model": STRMODEL, "embedding_dim": LNGDIM, "source_collection": strsource,
                "document_prefix": STRDOCPREFIX, "query_prefix": STRQUERYPREFIX}
    collection = client.get_or_create_collection(
        name=strname, embedding_function=None, metadata=dictmeta,
        configuration={"hnsw": dict(ARRHNSW)})
    dictfound = collection.metadata or {}
    if dictfound.get("embedding_model") != STRMODEL or int(dictfound.get("embedding_dim") or 0) != LNGDIM:
        raise SystemExit(f"{strname}: metadata {dictfound} names another model or dimension than "
                         f"{STRMODEL}@{LNGDIM}; refusing to mix two models in one collection.")
    return collection


def f_upsert(collection, arrids, arrvecs, arrdocs, arrmetas):
    # Series carry no metadata at all; Chroma wants either a metadata for every row or none.
    arrwith = [i for i, m in enumerate(arrmetas) if m]
    arrwithout = [i for i, m in enumerate(arrmetas) if not m]
    if arrwith:
        collection.upsert(ids=[arrids[i] for i in arrwith], embeddings=arrvecs[arrwith],
                          documents=[arrdocs[i] for i in arrwith], metadatas=[arrmetas[i] for i in arrwith])
    if arrwithout:
        collection.upsert(ids=[arrids[i] for i in arrwithout], embeddings=arrvecs[arrwithout],
                          documents=[arrdocs[i] for i in arrwithout])


def f_mirror(client, embedder, strsource, intdryrun, lngmaxembed):
    lngstart = time.time()
    try:
        source = client.get_collection(name=strsource)
    except Exception:
        # A retired collection (characters, say) must not fail the run once it is deleted.
        print(f"{strsource}: no such source collection, skipped", flush=True)
        return
    dictsource = f_readall(source, ["documents", "metadatas"])
    if intdryrun:
        try:
            target = client.get_collection(name=f_targetname(strsource))
            dicttarget = f_readall(target, ["documents", "metadatas"])
        except Exception:
            dicttarget = {}
    else:
        target = f_gettarget(client, strsource)
        dicttarget = f_readall(target, ["documents", "metadatas"])

    arrtoembed = [i for i, (d, _) in dictsource.items() if d and (i not in dicttarget or dicttarget[i][0] != d)]
    arrmetaonly = [i for i, (d, m) in dictsource.items()
                   if i in dicttarget and dicttarget[i][0] == d and m and dicttarget[i][1] != m]
    arrtodelete = [i for i in dicttarget if i not in dictsource]
    lngnodoc = sum(1 for d, _ in dictsource.values() if not d)
    print(f"{strsource} -> {f_targetname(strsource)}: source {len(dictsource)}, copy {len(dicttarget)}, "
          f"to embed {len(arrtoembed)}, metadata only {len(arrmetaonly)}, to delete {len(arrtodelete)}"
          + (f", source rows without a document skipped {lngnodoc}" if lngnodoc else ""), flush=True)
    if intdryrun:
        return

    if arrtodelete:
        for i in range(0, len(arrtodelete), LNGWRITEBATCH):
            target.delete(ids=arrtodelete[i:i + LNGWRITEBATCH])
    for i in range(0, len(arrmetaonly), LNGWRITEBATCH):
        arrchunk = arrmetaonly[i:i + LNGWRITEBATCH]
        target.update(ids=arrchunk, metadatas=[dictsource[x][1] for x in arrchunk])

    if lngmaxembed is not None and len(arrtoembed) > lngmaxembed:
        print(f"  capped at {lngmaxembed} this run (--max-embed); the rest goes on the next run", flush=True)
        arrtoembed = arrtoembed[:lngmaxembed]
    lngdone = 0
    lnglastlog = time.time()
    for i in range(0, len(arrtoembed), LNGWRITEBATCH):
        arrchunk = arrtoembed[i:i + LNGWRITEBATCH]
        arrdocs = [dictsource[x][0] for x in arrchunk]
        arrvecs = np.vstack([embedder.f_embed(arrdocs[j:j + LNGEMBEDBATCH])
                             for j in range(0, len(arrdocs), LNGEMBEDBATCH)])
        f_upsert(target, arrchunk, arrvecs, arrdocs, [dictsource[x][1] for x in arrchunk])
        lngdone += len(arrchunk)
        if time.time() - lnglastlog > 60 or lngdone == len(arrtoembed):
            lngelapsed = time.time() - lngstart
            print(f"  {strsource}: {lngdone}/{len(arrtoembed)} embedded, {lngdone / max(lngelapsed, 1):.1f}/s", flush=True)
            lnglastlog = time.time()
    print(f"{strsource}: done in {time.time() - lngstart:.0f} s, copy now {target.count()} rows", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--collections", default=",".join(ARRSOURCES),
                        help="comma-separated source collections, among " + ", ".join(ARRSOURCES))
    parser.add_argument("--dry-run", action="store_true", help="count what would change, embed and write nothing")
    parser.add_argument("--max-embed", type=int, default=None, help="cap the documents embedded per collection this run")
    args = parser.parse_args()
    load_dotenv()
    arrsources = [s.strip() for s in args.collections.split(",") if s.strip()]
    for strsource in arrsources:
        if strsource not in ARRSOURCES:
            raise SystemExit(f"unknown collection {strsource}; allowed: {', '.join(ARRSOURCES)}")
    client = chromadb.HttpClient(host=os.getenv("CHROMADB_HOST", "localhost"), port=int(os.getenv("CHROMADB_PORT", "8100")))
    embedder = None if args.dry_run else GeminiDocumentEmbedder()
    print(f"Gemini mirror: {STRMODEL}@{LNGDIM}, collections {', '.join(arrsources)}"
          + (" (dry run)" if args.dry_run else ""), flush=True)
    lngfailed = 0
    for strsource in arrsources:
        try:
            f_mirror(client, embedder, strsource, args.dry_run, args.max_embed)
        except SystemExit:
            raise
        except Exception as exc:  # one collection failing must not stop the others
            lngfailed += 1
            print(f"⚠ {strsource}: mirror failed: {exc}", flush=True)
    if embedder:
        print(f"Gemini usage this run: {embedder.lngcalls} calls, {embedder.lngchars} characters", flush=True)
    sys.exit(1 if lngfailed else 0)


if __name__ == "__main__":
    main()

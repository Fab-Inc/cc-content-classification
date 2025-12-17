import os
from pathlib import Path

import jsonlines
from bson import ObjectId, json_util
from dotenv import load_dotenv
from pymongo import MongoClient
from tqdm import tqdm

load_dotenv("mongodb.env")


def write_one_line_per_database(
    db_json: dict, db_list: list, out_file, collection_name: str = "contents"
):
    """
    Writes ONE .jsonl file.
    Each line = one database, labeled and containing the entire collection as an array.

    Line shape:
      {
        "database": "<DB_NAME>",
        "collection": "<collection_name>",
        "doc_count": <int>,
        "documents": [ {...}, {...}, ... ]
      }
    """
    out_path = Path(out_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with out_path.open("w", encoding="utf-8") as f:
        for ddb in db_list:
            dbdict = db_json.get(ddb, {}) or {}
            docs = dbdict.get(collection_name, []) or []
            line_obj = {
                ddb: list(docs),
            }
            f.write(json.dumps(line_obj, default=json_util.default, ensure_ascii=False))
            f.write("\n")


def sanitize_mongo(obj):
    """Recursively convert BSON-only types (e.g., ObjectId) to JSON-safe values."""
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()  # or .isoformat(timespec="seconds")
    if isinstance(obj, Decimal):
        return float(obj)  # or str(obj) if you need exact precision
    if isinstance(obj, dict):
        return {k: sanitize_mongo(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_mongo(x) for x in obj]
    return obj


user = os.getenv("MONGODB_USER")
password = os.getenv("MONGODB_PASSWORD")
port = os.getenv("MONGODB_PORT")
# %%
url = f"mongodb://{user}:{password}@shire.fabinc.dev:{port}"

client = MongoClient(url)

db_list = client.list_database_names()

# %%
# Load all documents from all collections in all databases
# Separate contents documents from the rest
# key_list, db_json, contents_dict, track_repeats = process_docs(db_list, client)

# db_json_ref = copy.deepcopy(db_json)

# %%
db_list

# %%
import glob

db_downloaded_files = [
    f.split("/")[-1][:-6] for f in glob.glob("../data/databases/*.jsonl")
]

# %%
import copy
import json
import os
from collections import deque
from datetime import datetime
from decimal import Decimal

from pymongo import MongoClient

from cc_content_classification.functions import (
    process_docs_by_storage,
    resolve_refs_inplace_iter,
)

# %%
# %%
# Load all documents from all collections in all databases
# Identify documents with storage URLs (not just "contents" collection)
key_list, db_json, content_with_storage, track_repeats = process_docs_by_storage(
    db_list, client
)

# %%
# Replace objectIDs inside content_with_storage >> mutates db_json since they share references
# Includes cycle detection to prevent infinite embedding
total_replaced = 0
all_missing = set()
total_cycles = 0
for db_name, docs in content_with_storage.items():
    for doc in tqdm(docs, desc=f"Resolving refs in {db_name}"):
        r, m, c = resolve_refs_inplace_iter(doc, key_list, skip_keys=("_id", "id"))
        total_replaced += r
        all_missing |= m
        total_cycles += c

print(f"Replaced references: {total_replaced}")
if all_missing:
    print(f"Missing in key_list: {len(all_missing)} (e.g. {next(iter(all_missing))})")
if total_cycles:
    print(f"Cycles detected (converted to string IDs): {total_cycles}")


# %%
# %%
new_path = Path("..") / "data" / "databases"
new_path.mkdir(parents=True, exist_ok=True)

for ddb in db_list:
    # Use content_with_storage instead of looking for "contents" collection
    docs = content_with_storage.get(ddb, [])

    out_path = new_path / f"{ddb}.jsonl"
    with jsonlines.open(out_path, mode="w") as writer:
        # Sanitize the entire list of dicts
        safe_docs = [sanitize_mongo(copy.deepcopy(doc)) for doc in docs]
        writer.write(safe_docs)  # <-- one line = one list of docs

    print(f"{ddb}: {len(docs)} documents with storage URLs")

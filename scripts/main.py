# %%
import copy
import json
import os
from collections import deque
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import jsonlines
from bson import ObjectId, json_util
from pymongo import MongoClient
from tqdm import tqdm

from cc_content_classification.functions import process_docs, resolve_refs_inplace_iter

dropbox_path = Path(r"D:\Dropbox")
file_path = (
    dropbox_path
    / r"\Fab Inc Dropbox\Fab Inc BMGF AI"
    / r"\12. Content Curation\Resources Downloaded\geekybones_scrape_database_jsons"
)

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
key_list, db_json, contents_dict, track_repeats = process_docs(db_list, client)

# db_json_ref = copy.deepcopy(db_json)

# %%
# Replace objectIDs inside contents dict >> mutates db_json since they share references
total_replaced = 0
all_missing = set()
for doc in tqdm(contents_dict, desc="Resolving refs"):
    r, m = resolve_refs_inplace_iter(doc, key_list, skip_keys=("_id", "id"))
    total_replaced += r
    all_missing |= m

print(f"Replaced references: {total_replaced}")
if all_missing:
    print(f"Missing in key_list: {len(all_missing)} (e.g. {next(iter(all_missing))})")


# %%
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


# %%
# --- usage ---
write_one_line_per_database(
    db_json,
    db_list,
    Path(file_path) / "all_databases.jsonl",
    collection_name="contents",
)
write_one_line_per_database(
    db_json,
    db_list,
    Path(file_path) / "all_databases_simple.jsonl",
    collection_name="contents",
)


# %%
new_path = Path(file_path) / "All databases"
new_path.mkdir(parents=True, exist_ok=True)

# Write one file per database
for ddb in db_list:
    dbdict = db_json.get(ddb, {}) or {}
    docs = dbdict.get("contents", []) or []

    for doc in docs:
        if "_id" in doc and isinstance(doc["_id"], ObjectId):
            doc["_id"] = str(doc["_id"])
        for k, v in doc.items():
            if isinstance(v, ObjectId):
                doc[k] = str(v)
            elif isinstance(v, list):
                for vv in v:
                    for g, h in vv.items():
                        if isinstance(h, ObjectId):
                            doc[k] = str(h)

    with jsonlines.open(f"{ddb}.jsonl", mode="w") as writer:
        writer.write(docs)

# %%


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


# %%
new_path = Path(file_path) / "All databases"
new_path.mkdir(parents=True, exist_ok=True)

for ddb in db_list:
    dbdict = db_json.get(ddb, {}) or {}
    docs = dbdict.get("contents", []) or []

    out_path = new_path / f"{ddb}.jsonl"
    with jsonlines.open(out_path, mode="w") as writer:
        # Sanitize the entire list of dicts
        safe_docs = [sanitize_mongo(copy.deepcopy(doc)) for doc in docs]
        writer.write(safe_docs)  # <-- one line = one list of docs


# %%

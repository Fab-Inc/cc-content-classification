from collections import deque

from bson import ObjectId


def process_docs(db_list, client):
    track_repeats = {}  # track if there are any repeated ids across the collections
    key_list = {}  # key:id of non-contents documents
    db_json = {}  # final json structure
    contents_dict = []  # list of contents documents
    for db in db_list:
        db_json[db] = {}
        database = client[db]
        for collection in database.list_collection_names():
            db_collection = database[collection]
            docs = list(db_collection.find())

            for i, doc in enumerate(docs):
                if collection != "contents":
                    id = str(doc["_id"])
                    if id in key_list:
                        track_repeats[
                            db + "." + collection + "." + str(i) + "." + id
                        ] = (key_list[id], doc)
                    doc["path"] = db + "." + collection + "." + id
                    key_list[id] = doc
                elif collection == "contents":
                    contents_dict.append(doc)

            db_json[db][collection] = docs
    return key_list, db_json, contents_dict, track_repeats


def resolve_refs_inplace_iter(root_obj, key_lookup, skip_keys=("_id",)):
    """
    Iteratively walk dicts/lists in root_obj and replace any ObjectId
    with key_lookup[str(oid)] if present.
    Mutates root_obj in place. Returns (replaced_count, missing_ids_set).
    """
    stack = deque()
    stack.append((None, None, root_obj))  # (parent, key/index in parent, current_value)

    # bind hot paths locally for speed
    get = key_lookup.get
    oid = ObjectId
    to_str = str
    replaced_count = 0
    missing_ids = set()
    skip = set(skip_keys)

    while stack:
        parent, slot, cur = stack.pop()

        # Replace ObjectId
        if isinstance(cur, oid):
            repl = get(to_str(cur))
            if repl is not None:
                # write replacement back to parent
                if isinstance(parent, list):
                    parent[slot] = repl
                elif isinstance(parent, dict):
                    parent[slot] = repl
                replaced_count += 1
            else:
                # leave as-is, but record miss
                missing_ids.add(to_str(cur))
            continue

        # Descend into dict
        if isinstance(cur, dict):
            for k, v in list(cur.items()):
                if k in skip:
                    continue
                stack.append((cur, k, v))
            continue

        # Descend into list/tuple
        if isinstance(cur, list):
            for i in range(len(cur)):
                stack.append((cur, i, cur[i]))
            continue

        # For other scalars: nothing to do
        # (int/float/str/None/bool/etc.)
        # pass

    return replaced_count, missing_ids

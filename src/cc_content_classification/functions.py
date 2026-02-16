from collections import deque

from bson import ObjectId


def _value_has_url(value) -> bool:
    """Check if a value contains a URL.

    Args:
        value: Can be a string, dict with "url"/"resourceUrl", or list of such items

    Returns:
        True if value contains a URL
    """
    url_keys = ("url", "resourceUrl")
    if isinstance(value, str) and value:
        return True
    if isinstance(value, dict):
        for key in url_keys:
            if value.get(key):
                return True
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                for key in url_keys:
                    if item.get(key):
                        return True
    return False


def has_storage_url(doc: dict) -> bool:
    """Check if a document has storage resource URLs.

    Uses pattern matching to find URL fields:
    - Any key starting with "storage" or "resource" where value contains URLs
      (as string, dict with "url", or list of dicts with "url")
    - resources array with resourceUrl fields

    Args:
        doc: Document dictionary to check

    Returns:
        True if document has storage URLs, False otherwise
    """
    if not isinstance(doc, dict):
        return False

    # Check for failed storage (explicitly marked as failed)
    if doc.get("storageResourceFileFailed"):
        return False

    # Pattern-based check: any key starting with "storage" or "resource"
    # where value is a dict/list containing a "url" key
    for key, value in doc.items():
        key_lower = key.lower()
        if key_lower.startswith(("storage", "resource")):
            # Skip "Failed" flag fields
            if key_lower.endswith("failed"):
                continue
            if _value_has_url(value):
                return True

    # Check resources array (nested structure)
    if "resources" in doc and isinstance(doc["resources"], list):
        for resource in doc["resources"]:
            if isinstance(resource, dict) and "content" in resource:
                content = resource["content"]
                if isinstance(content, list):
                    for entry in content:
                        if isinstance(entry, dict) and entry.get("resourceUrl"):
                            return True

    return False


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


def process_docs_by_storage(db_list, client):
    """Process MongoDB documents, identifying content by storage URLs.

    Unlike process_docs() which only looks at the "contents" collection,
    this function scans ALL collections and identifies documents that have
    storage resource URLs (storageResourceFile or resources fields).

    Args:
        db_list: List of database names to process
        client: MongoDB client instance

    Returns:
        Tuple of (key_list, db_json, content_with_storage, track_repeats)
        - key_list: dict mapping document IDs to documents (for reference resolution)
        - db_json: dict of all documents organized by database and collection
        - content_with_storage: dict mapping database names to lists of documents
          that have storage URLs
        - track_repeats: dict tracking duplicate IDs across collections
    """
    track_repeats = {}
    key_list = {}
    db_json = {}
    content_with_storage = {}

    for db in db_list:
        db_json[db] = {}
        content_with_storage[db] = []
        database = client[db]
        for collection in database.list_collection_names():
            db_collection = database[collection]
            docs = list(db_collection.find())

            for i, doc in enumerate(docs):
                doc_id = str(doc["_id"])
                doc["path"] = db + "." + collection + "." + doc_id

                # Track all documents in key_list for reference resolution
                if doc_id in key_list:
                    track_repeats[
                        db + "." + collection + "." + str(i) + "." + doc_id
                    ] = (key_list[doc_id], doc)
                key_list[doc_id] = doc

                # Check if document has storage URLs
                if has_storage_url(doc):
                    content_with_storage[db].append(doc)

            db_json[db][collection] = docs

    return key_list, db_json, content_with_storage, track_repeats


def resolve_refs_inplace_iter(root_obj, key_lookup, skip_keys=("_id",)):
    """
    Iteratively walk dicts/lists in root_obj and replace any ObjectId
    with key_lookup[str(oid)] if present.

    Includes cycle detection: if replacing an ObjectId would create a cycle
    (embedding a document we're already traversing), the ObjectId is converted
    to a string instead of embedding the full document.

    Mutates root_obj in place. Returns (replaced_count, missing_ids_set, cycle_count).
    """
    stack = deque()
    stack.append((None, None, root_obj))  # (parent, key/index in parent, current_value)

    # bind hot paths locally for speed
    get = key_lookup.get
    oid = ObjectId
    to_str = str
    replaced_count = 0
    missing_ids = set()
    cycle_count = 0
    skip = set(skip_keys)

    # Track seen object ids to detect cycles
    seen = {id(root_obj)}

    while stack:
        parent, slot, cur = stack.pop()

        # Replace ObjectId
        if isinstance(cur, oid):
            repl = get(to_str(cur))
            if repl is not None:
                repl_id = id(repl)
                if repl_id in seen:
                    # Cycle detected - convert to string ID instead of embedding
                    str_id = to_str(cur)
                    if isinstance(parent, list):
                        parent[slot] = str_id
                    elif isinstance(parent, dict):
                        parent[slot] = str_id
                    cycle_count += 1
                else:
                    # Safe to embed - write replacement back to parent
                    if isinstance(parent, list):
                        parent[slot] = repl
                    elif isinstance(parent, dict):
                        parent[slot] = repl
                    seen.add(repl_id)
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
                # Skip already-seen containers to avoid reprocessing
                if isinstance(v, (dict, list)):
                    v_id = id(v)
                    if v_id in seen:
                        continue
                    seen.add(v_id)
                stack.append((cur, k, v))
            continue

        # Descend into list/tuple
        if isinstance(cur, list):
            for i in range(len(cur)):
                v = cur[i]
                # Skip already-seen containers to avoid reprocessing
                if isinstance(v, (dict, list)):
                    v_id = id(v)
                    if v_id in seen:
                        continue
                    seen.add(v_id)
                stack.append((cur, i, v))
            continue

        # For other scalars: nothing to do
        # (int/float/str/None/bool/etc.)
        # pass

    return replaced_count, missing_ids, cycle_count

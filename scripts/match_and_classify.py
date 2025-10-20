# %%
import copy
import json
import os
import random
import re
from collections import deque
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from cloudpathlib import AzureBlobClient, CloudPath
from rapidfuzz import fuzz

data_path = Path("../data").resolve()
client = AzureBlobClient(
    "https://fabcontentcurationextsa.blob.core.windows.net",
    credential=os.getenv("AZURE_STORAGE_KEY"),
)

container = CloudPath("az://geeky-content/", client=client)

# %%
for file in container.iterdir():
    print(file)

# %%
# load json file
with open(data_path / "final_output_.json", encoding="utf-8") as f:
    data = json.load(f)

resource_urls = list(data.keys())

# %%
copy_data = copy.deepcopy(data)

# %%
base_str = "lesson plan"
test_str = "Lesson Plans"
ratio_threshold = 90

# %%
# Pre-bind for speed
partial_ratio = fuzz.partial_ratio
isna = pd.isna


def clean_path(path: str) -> str:
    """Remove list indices like [0] from a path string."""
    return re.sub(r"\[\d+\]", "", path)


# %%
verify_class = {}
verify_class["Unclassed"] = {}
for base_str in ["lesson plan", "textbooks", "storybooks"]:
    results = []  # [(resource, _id, path, value, ratio)]
    verify_class[base_str] = {}
    for resource in resource_urls:
        resource_dict = copy_data.get(resource, {})

        # Skip if missing "contents"
        if "contents" not in resource_dict:
            continue

        contents = resource_dict["contents"]
        if not isinstance(contents, list):
            continue

        for content in contents:
            _id = content.get("_id")[next(iter(content.get("_id")))]

            if (
                "storageResourceFileFailed" in content
                and content["storageResourceFileFailed"]
            ):
                url = None

            elif "storageResourceFile" in content:
                url_dict = content["storageResourceFile"]
                if isinstance(url_dict, list):
                    url_dict = [v for v in url_dict if v and v is not None]
                    url = [dd["url"] for dd in url_dict]
                else:
                    if "url" in url_dict:
                        url = url_dict["url"]
                    else:
                        url = None

            else:
                if "resource" in content:
                    url = [
                        entry["resourceUrl"]
                        for resource in content["resources"]
                        for entry in resource["content"]
                    ]
                else:
                    url = None

            # Use a stack for fast, non-recursive traversal
            stack = deque([(content, "")])  # (current_obj, current_path)

            while stack:
                cur_obj, cur_path = stack.pop()

                if isinstance(cur_obj, dict):
                    for k, v in cur_obj.items():
                        new_path = f"{cur_path}.{k}" if cur_path else k
                        stack.append((v, new_path))

                elif isinstance(cur_obj, list):
                    # Do not include index in path
                    for item in cur_obj:
                        stack.append((item, cur_path))  # retain parent path only

                else:
                    # Terminal value (str, int, None/NaN)
                    val = cur_obj
                    clean_cur_path = clean_path(cur_path)

                    if val is None or (isinstance(val, float) and np.isnan(val)):
                        ratio = 0
                    elif isinstance(val, str):
                        ratio = partial_ratio(base_str, val.lower())
                    elif isinstance(val, int):
                        ratio = partial_ratio(base_str, str(val))
                    else:
                        continue  # skip other types (e.g., bool, float, etc.)

                    results.append((resource, _id, clean_cur_path, val, ratio))
                    if ratio > 95:
                        if "content_category" in content:
                            if (
                                "duplicate" in content
                                and base_str not in content["duplicate"]
                            ):
                                content["duplicate"] += "," + base_str
                            else:
                                content["duplicate"] = base_str
                        else:
                            content["content_category"] = base_str
                            # url = content["storageResourceFile"]["url"]
                            # r_id = content["_id"]["$oid"]
                            verify_class[base_str].update({_id: url})


# %%
### validation dataset : randomly sampled 20 in each category
def download_resource(url, resource_folder):
    full_path = url.split(".net/")[1]
    cloud_path = CloudPath(
        f"az://{full_path}",
        client=client,
    )
    # download
    cloud_path.download_to(resource_folder / cloud_path.name)


test_group = list(verify_class.keys())
for resource_type in test_group:
    resource_folder = data_path / resource_type.replace(" ", "_").lower()
    resource_folder.mkdir(parents=True, exist_ok=True)
    clean_urls = {i: k for i, k in verify_class[resource_type].items() if k is not None}
    if not clean_urls:
        continue
    resource_ids = list(clean_urls.keys())
    if not resource_ids:
        continue
    resources = random.sample(resource_ids, 20)
    for resource in resources:
        # create folder
        # resource_folder_ = resource_folder / verify_class[resource]
        # resource_folder_.mkdir(parents=True, exist_ok=True)
        url = verify_class[resource_type][resource]
        if isinstance(url, list):
            for u in url:
                download_resource(u, resource_folder)
        else:
            download_resource(url, resource_folder)

# %%

# %%
import json
import os
import random
import re
from pathlib import Path

import numpy as np
import pandas as pd
from cloudpathlib import AzureBlobClient, CloudPath
from rapidfuzz import fuzz

HERE = Path(__file__).resolve().parent
data_path = HERE.parent / "data/databases"


client = AzureBlobClient(
    "https://fabcontentcurationextsa.blob.core.windows.net",
    credential=os.getenv("AZURE_STORAGE_KEY"),
)

container = CloudPath("az://geeky-content/", client=client)

# %%
## save a list of all the jsonl files
collection_files = list(data_path.glob("*.jsonl"))

# %%
base_str = "lesson plan"
test_str = "Lesson Plans"
ratio_threshold = 95

# %%
# Pre-bind for speed
partial_ratio = fuzz.partial_ratio


def clean_path(path: str) -> str:
    """Remove list indices like [0] from a path string."""
    return re.sub(r"\[\d+\]", "", path)


def get_storage_url(content):
    ## find the resource url that will be used to download the resource and
    # compare against the classification
    # sometimes "storageResourceFileFailed = False" but there isn't any
    # storageResourceFile
    if "storageResourceFileFailed" in content and content["storageResourceFileFailed"]:
        url = None

    ## the way "storageResourceFile" has been stored is not consistent
    # across the resources: most store it as just a string but others
    # have it as a list
    elif "storageResourceFile" in content:
        url_dict = content["storageResourceFile"]
        if isinstance(url_dict, list):
            # a list could have None and list of dictionaries:
            # target is to get the dict["url"] in each list item
            # so filter out None because that would fail at this stage
            url_dict = [v for v in url_dict if v]
            url = [dd["url"] for dd in url_dict]
        else:
            if "url" in url_dict:
                url = url_dict["url"]
            else:
                url = None

    ## sometimes the downloaded content path can be elsewhere
    ## not "storageResourceFile", the other alternative could
    ## be resources[index]["resourceUrl"]
    else:
        if "resources" in content:
            url = [
                entry["resourceUrl"]
                for resource in content["resources"]
                for entry in resource["content"]
            ]
        else:
            url = None

    return url


def unpack_dict_and_match(key, cur_obj):
    if isinstance(cur_obj, dict):
        for k, v in cur_obj.items():
            unpack_dict_and_match(k, v)

    elif isinstance(cur_obj, list):
        # Do not include index in path
        for item in cur_obj:
            unpack_dict_and_match(key, item)  # retain parent path only

    else:
        # Terminal value (str, int, None/NaN)
        val = cur_obj

        if val is None or (isinstance(val, float) and np.isnan(val)):
            ratio = 0
        elif isinstance(val, str):
            ratio = partial_ratio(base_str, val.lower())
        elif isinstance(val, int):
            ratio = 0  # we cannot directly compare a str and int data types
        else:
            ratio = 0  # skip other types (e.g., bool, float, etc.)

        return ratio


# %%
## this will be used to verify the classifications:
## finding which ones were not classified, which ones were classified
## more than once, etc.
verify_class = {}
verify_class["Unclassed"] = {}  ## create this and add all objects by default

## save all content into a single dict for easy verification:
## when determining which objects have been classified and which ones have not
all_content_dict = {}


def get_all_content(contents, collection):
    all_content_dict[collection] = contents
    for content in contents:
        _id = next(iter(content.get("_id", {None: None}).values()))
        verify_class["Unclassed"][_id] = content


for collection in collection_files:
    with open(collection, encoding="utf-8") as file:
        resource_content = json.load(file)
    get_all_content(resource_content, collection.name)

# %%
for base_str in ["lesson plan", "textbooks", "storybooks"]:
    verify_class[base_str] = {}
    for collection in collection_files:
        resource_content = all_content_dict[collection.name]

        for content in resource_content:
            _id = next(iter(content.get("_id", {None: None}).values()))

            ## a valid content dict has _id
            ## and if it doesn't have, i.e. _id=None
            ## then we skip this and go to the next valid
            if _id is None:
                continue

            url = get_storage_url(content)

            for key, val in content.items():
                ratio = unpack_dict_and_match(key, val)

                if ratio and ratio > 95:
                    if "content_category" in content:
                        if (
                            "duplicate" in content
                            and base_str not in content["duplicate"]
                        ):
                            content["duplicate"].append(base_str)
                        else:
                            content["duplicate"] = [base_str]
                        verify_class[base_str].update({_id: url})
                    else:
                        content["content_category"] = base_str
                        # url = content["storageResourceFile"]["url"]
                        # r_id = content["_id"]["$oid"]
                        verify_class[base_str].update({_id: url})
                    ## pop it from verify["unclassed"] and break the loop as we now have
                    # a match and move to the next content dict
                    if _id in verify_class["Unclassed"]:
                        ## when a duplicate is detected there is nothing to pop
                        verify_class["Unclassed"].pop(_id)
                    break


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

# %%
import json
import os
import random
import re
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from cloudpathlib import AzureBlobClient, CloudPath
from rapidfuzz.fuzz import partial_ratio, partial_token_set_ratio, token_set_ratio


def clean_path(path: str) -> str:
    """Remove list indices like [0] from a path string."""
    return re.sub(r"\[\d+\]", "", path)


def get_storage_url(content):
    ## find the resource url that will be used to download the resource and
    # compare against the classification
    # sometimes "storageResourceFileFailed = False" but there isn't any
    # storageResourceFile
    if "storageResourceFileFailed" in content and content["storageResourceFileFailed"]:
        url = [None]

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
                url = [url_dict["url"]]
            else:
                url = [None]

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
            url = [None]

    return url


def unpack_dict_and_match(
    cur_obj, base_str, ratio_threshold=95, match_func=token_set_ratio
) -> tuple[int, str | None]:
    """Recursively search for first string value matching base_str."""
    if isinstance(cur_obj, dict):
        for v in cur_obj.values():
            ratio, obj = unpack_dict_and_match(v, base_str, ratio_threshold)
            if ratio > ratio_threshold:
                return ratio, obj

    elif isinstance(cur_obj, list):
        for item in cur_obj:
            ratio, obj = unpack_dict_and_match(item, base_str, ratio_threshold)
            if ratio > ratio_threshold:
                return ratio, obj

    else:  # Terminal value
        if isinstance(cur_obj, str):
            return match_func(base_str, cur_obj.lower()), cur_obj
        else:
            return 0, None

    return 0, None


def download_resource(
    url: str, resource_folder: Path, client: AzureBlobClient, skip_existing: bool = True
):
    full_path = url.split(".net/")[1]
    cloud_path = CloudPath(
        f"az://{full_path}",
        client=client,
    )
    resource_path = resource_folder / cloud_path.name
    if not (skip_existing and resource_path.exists()):
        cloud_path.download_to(resource_path)


# %%

data_path = Path("../data/databases")


client = AzureBlobClient(
    "https://fabcontentcurationextsa.blob.core.windows.net", credential="FILL IN"
)

container = CloudPath("az://geeky-content/", client=client)

## save a list of all the jsonl files
collection_files = list(data_path.glob("*.jsonl"))

base_str_list = ["lesson plan", "storybook", "textbook"]
ratio_threshold = 95

# %%

## this will be used to verify the classifications:
## finding which ones were not classified, which ones were classified
## more than once, etc.
verify_class = {}
verify_class["Unclassed"] = {}  ## create this and add all objects by default

## save all content into a single dict for easy verification:
## when determining which objects have been classified and which ones have not
all_content_dict = {}

for collection in collection_files:
    with open(collection, encoding="utf-8") as file:
        resource_content = json.load(file)
    all_content_dict[collection.name] = resource_content
    for content in resource_content:
        _id = content.get("_id")
        verify_class["Unclassed"][_id] = content


flat_content_dict = {}

for base_str in base_str_list:
    verify_class[base_str] = {}
    for collection in collection_files:
        resource_content = all_content_dict[collection.name]

        for content in resource_content:
            _id = content.get("_id")
            flat_content_dict[_id] = content
            ## a valid content dict has _id
            ## and if it doesn't have, i.e. _id=None
            ## then we skip this and go to the next valid
            if _id is None:
                continue

            url = get_storage_url(content)
            ratio, obj = unpack_dict_and_match(content, base_str)
            if ratio > 95:
                if "content_category" in content:
                    if "duplicate" in content and base_str not in content["duplicate"]:
                        content["duplicate"].append(base_str)
                    else:
                        content["duplicate"] = [base_str]
                    verify_class[base_str].update({_id: (url, obj)})
                else:
                    content["content_category"] = base_str
                    # url = content["storageResourceFile"]["url"]
                    # r_id = content["_id"]["$oid"]
                    verify_class[base_str].update({_id: (url, obj)})
                ## pop it from verify["unclassed"] and break the loop as we now have
                # a match and move to the next content dict
                if _id in verify_class["Unclassed"]:
                    ## when a duplicate is detected there is nothing to pop
                    verify_class["Unclassed"].pop(_id)


# %%
len(verify_class["Unclassed"])

# %%
len(verify_class["lesson plan"])

# %%
len(verify_class["textbook"])

# %%
len(verify_class["storybook"])

# %%
resource_folder = Path("../data/resources")

# %%

resource_list = []
urls_list = []
for category in base_str_list:
    for id, (urls, match) in verify_class[category].items():
        resource_list.append({"id": id, "category": category, "match": match})
        if urls:
            for url in urls:
                urls_list.append({"id": id, "url": url})

urls_df = pd.DataFrame(urls_list)
urls_df = urls_df[~urls_df["url"].isna()]
resource_df = pd.DataFrame(resource_list)

# %%
# how many resources without an url
for category in base_str_list:
    unique_ids = resource_df.query(f"category == '{category}'")["id"].unique()
    have_urls = sum(~urls_df[urls_df["id"].isin(unique_ids)]["url"].isna())
    print(
        f"For {category} found {len(unique_ids)} where {have_urls} have URLs {100 * have_urls / len(unique_ids):.0f}%"
    )

# %%
# how many are duplicates
for category in base_str_list:
    unique_ids = resource_df.query(f"category == '{category}'")["id"].unique()
    duplicate = sum(
        np.isin(unique_ids, resource_df.query(f"category != '{category}'")["id"])
    )
    print(
        f"For {category} found {len(unique_ids)} where {duplicate} are duplicates {100 * duplicate / len(unique_ids):.0f}%"
    )

# %%
resource_df = resource_df.assign(has_url=resource_df["id"].isin(urls_df["id"]))
resource_df = resource_df.merge(
    (resource_df.groupby("id")["category"].nunique() > 1)
    .reset_index()
    .rename(columns={"category": "is_duplicate"}),
    on="id",
)

# %%
100 * resource_df.groupby("category")["is_duplicate"].mean()

# %%
100 * resource_df.groupby("category")["has_url"].mean()

# %%
resource_df.groupby("category")["has_url"].sum()

# %%
resource_df = resource_df.assign(match_len=resource_df["match"].str.len())

# %%
# Currently we match plan to lesson plan or lesson to lesson plan and include that.
# We also have much fewer storybook matches than before.
# To do use story instead of storybook for matching.

# %%
cat = "textbook"
print(
    resource_df.query(f"category == '{cat}' & has_url == True")
    .sort_values("match_len")
    .iloc[-5:, 1:]
)
print(
    resource_df.query(f"category == '{cat}' & has_url == True")
    .sort_values("match_len")
    .iloc[:5, 1:]
)

# %%
# do IDs that have an url differ in match_len?

mean_len_cat = (
    resource_df.groupby(["category", "has_url"])["match_len"].mean().reset_index()
)


# %%
sns.catplot(data=mean_len_cat, x="match_len", y="category", hue="has_url", kind="bar")

# %%
resource_df.query("category == 'textbook' & has_url == True").sort_values(
    "match_len"
).iloc[-10:]

# %%
# check number of URLs per ID
id_n_urls = (
    urls_df.groupby("id")["url"]
    .nunique()
    .reset_index()
    .rename(columns={"url": "url_count"})
)
100 * (id_n_urls["url_count"] > 1).mean()

# just 2% have >1 pdf, ignore for now

# %%
samples = 20

subset_df = resource_df[
    resource_df["id"].isin(id_n_urls.query("url_count == 1")["id"])
].query("has_url == True")
subset_df = pd.concat(
    [sub.sample(samples) for _, sub in subset_df.groupby("category")], ignore_index=True
)
subset_df

# %%
subset_df = subset_df.merge(urls_df, on="id")

# %%
downloaded_resources_paths = []
for url in subset_df["url"]:
    download_resource(url, resource_folder, client)
    resname = url.split(".net/")[1]
    downloaded_resources_paths.append(str(resource_folder / Path(resname).name))

# %%
subset_df = subset_df.assign(resource_path=downloaded_resources_paths)

# %%
subset_df[subset_df["resource_path"].str.endswith("pdf")].to_csv("example_csv.csv")

# %%
subset_df[subset_df["resource_path"].str.endswith("pdf")].sample(5).to_csv(
    "example_small_csv.csv"
)

# %%
if urls:
    for url in urls:
        if url:
            download_resource(url, resource_folder, client)

# %%
resource_with_single_url = resource_df[
    resource_df["id"].isin(id_n_urls.query("url_count == 1")["id"])
].query("has_url == True")
resource_with_single_url = resource_with_single_url.merge(urls_df, on="id")

# %%
import tqdm

# %%
downloaded_resources_paths = []
for url in tqdm.tqdm(resource_with_single_url["url"]):
    download_resource(url, resource_folder, client)
    resname = url.split(".net/")[1]
    downloaded_resources_paths.append(str(resource_folder / Path(resname).name))

# %%
resource_with_single_url = resource_with_single_url.assign(
    file_path=downloaded_resources_paths
)
resource_with_single_url.head()

# %%
resource_with_single_url.groupby("category").size()

# %%
resource_with_single_url.to_csv("resource_single_url.csv")

# %%
# how many apdf duplicates
problematic_chunks = []

for category in ["lesson_plan", "storybook", "textbook"]:
    cat_path = Path(f"../data/resources/{category}")
    for chunk_path in cat_path.glob("chunk_*"):
        meta_data_path = chunk_path / "metadata.csv"
        meta_data = pd.read_csv(meta_data_path)
        chunk_pdfs = list(chunk_path.glob("*pdf"))
        duplicate_resources = len(chunk_pdfs) < meta_data.shape[0]
        resources_missing = np.logical_not(
            meta_data["resource_path"].isin([c.name for c in chunk_pdfs])
        ).any()
        if duplicate_resources or resources_missing:
            problematic_chunks.append(
                {
                    "chunk_path": chunk_path,
                    "duplicates": duplicate_resources,
                    "missing_resources": resources_missing,
                }
            )


# %%
# lesson plans have some duplicates, text books and story books not
# that's probably due to the layout for lesson plans,
# TODO: fix in chunk_resources.py to only save meta_data with unique resource (meaning no two rows in meta-data that point to the same resource)

# %%

downloaded_resources_paths = []
for url in resource_with_single_url["url"]:
    download_resource(url, resource_folder, client)
    resname = url.split(".net/")[1]
    downloaded_resources_paths.append(str(resource_folder / Path(resname).name))

# %%
resource_with_single_url.head()

# %%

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

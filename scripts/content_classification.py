# %%
import copy
import json
import os
from pathlib import Path

import pandas as pd
from cloudpathlib import AzureBlobClient, CloudPath

data_path = Path("./data").resolve()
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
def classify_lesson_plans(content):
    lesson = False
    for cc in [
        content.get("contentId", "N/A"),
        content.get("title", "N/A"),
        content.get("keywords", []),
        content.get("description", []),
    ]:
        if isinstance(cc, list):
            for c in cc:
                if isinstance(c, str) and "lesson" in c.lower() and "plan" in c.lower():
                    lesson = True
                    break
        elif isinstance(cc, str) and "lesson" in cc.lower() and "plan" in cc.lower():
            lesson = True
            break
    return lesson


# %%
for resource in resource_urls:
    if "contents" not in copy_data[resource]:
        continue
    content_data = copy_data[resource]["contents"]

    for content in content_data:
        material_type = content.get("materialType", "")

        if material_type:
            if "materialType" in material_type:
                material_type = material_type.get("materialType", "")

            if material_type:
                content["classification"] = material_type
                continue
            continue

        if classify_lesson_plans(content):
            content["classification"] = "Lesson Plan"
            continue

        # the rest
        type_cl = content.get("type", "")
        subtype_cl = content.get("subtype", "")
        # category = content.get("category", "N/A")
        # subject = content.get("subject", "N/A")
        # topics = content.get("topics", "N/A")
        # language = content.get("language", "N/A")
        # description = content.get("description", "N/A")

        if isinstance(type_cl, list):
            type_cl_list = []
            for tt in type_cl:
                if "name" in tt:
                    type_cl_list.append(tt["name"])
                else:
                    type_cl_list.append(str(tt))
            type_cl = ", ".join(type_cl_list)
        if type_cl is not None:
            cl_type = type_cl
        if subtype_cl is not None:
            cl_subtype = subtype_cl
        content["classification"] = cl_type + ": " + cl_subtype


# %%
### verification
### Lesson Plan / Lesson Plans
test_list = [
    "Lesson Plan",
    "Lesson Plans",
    "Study guide",
    "Revision Booklet",
    "Story",
    "Teacher Guide",
    "Workbook",
    "Poem",
    "Anthology",
    "Digital document",
    "Digital image",
    "eBook",
    "Online Course",
    "Case study",
    "Reading book",
    "Textbook",
]

## track downloaded resources
progress_file = data_path / "downloaded_files.json"

if progress_file.exists():
    with open(progress_file) as f:
        downloaded_files = set(json.load(f))
else:
    downloaded_files = set()

for resource_type in test_list:
    resource_folder = data_path / resource_type.replace(" ", "_").lower()
    resource_folder.mkdir(parents=True, exist_ok=True)
    resource_dict = {}
    resource_list = []
    for resource in resource_urls:
        # create folder
        resource_folder_ = resource_folder / resource
        resource_folder_.mkdir(parents=True, exist_ok=True)
        if "contents" not in copy_data[resource]:
            continue
        content_data = copy_data[resource]["contents"]
        for content in content_data:
            if content["storageResourceFile"]["path"] in downloaded_files:
                continue  # Skip files already downloaded
            if len(resource_dict) >= 20:
                break
            if content["classification"].lower() == resource_type.lower():
                key = content["_id"][next(iter(content["_id"]))]
                if not content["storageResourceFile"]:
                    continue
                if isinstance(content["storageResourceFile"], list):
                    content["storageResourceFile"] = content["storageResourceFile"][0]
                if (
                    pd.isna(content["storageResourceFile"]["path"])
                    or content["storageResourceFile"]["path"] is None
                ):
                    continue

                resource = content["storageResourceFile"]["path"].split("/")[0]
                resource_list.append(resource)
                if resource_list.count(resource) > 3:
                    break
                resource_dict.update({key: content["storageResourceFile"]["path"]})

                ## create sub-folder inside the resource folder
                resource_folder_sub = resource_folder_ / key
                resource_folder_sub.mkdir(parents=True, exist_ok=True)
                # download file
                cloud_path = CloudPath(
                    f"az://geeky-content/{content['storageResourceFile']['path']}",
                    client=client,
                )
                # download to the sub-folder
                cloud_path.download_to(resource_folder_sub / cloud_path.name)
                # save content json to same folder
                with open(
                    resource_folder_sub / f"{key}.json", "w", encoding="utf-8"
                ) as f:
                    json.dump(content, f, ensure_ascii=False, indent=4)

                downloaded_files.add(content["storageResourceFile"]["path"])
                with open(progress_file, "w") as f:
                    json.dump(list(downloaded_files), f)
        if len(resource_dict) >= 20:
            break
# %%

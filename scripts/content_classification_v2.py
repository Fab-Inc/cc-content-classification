# %%
import copy
import json
import os
import re
from collections import deque
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from cloudpathlib import AzureBlobClient, CloudPath
from rapidfuzz import fuzz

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
### get string
## compare and save
## filter later on

base_str = "lesson plan"
test_str = "Lesson Plans"
ratio_threshold = 75
# %%
# Pre-bind for speed
partial_ratio = fuzz.partial_ratio
isna = pd.isna


def clean_path(path: str) -> str:
    """Remove list indices like [0] from a path string."""
    return re.sub(r"\[\d+\]", "", path)


for base_str in ["lesson plan", "textbooks", "storybooks"]:
    results = []  # [(resource, _id, path, value, ratio)]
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

    # Convert to DataFrame
    df_results = pd.DataFrame(
        results, columns=["resource", "_id", "path", "value", "ratio"]
    )

    # Filter top matches >= 75
    df_filtered = df_results[df_results["ratio"] > 75].sort_values(
        by="ratio", ascending=False
    )

    df_filtered.to_csv(data_path / "{base_str}_fuzzy_match_results.csv", index=False)

    ## 1️⃣ Distribution of paths for exact matches (ratio == 100)
    df_100 = df_results[df_results["ratio"] == 100]
    if not df_100.empty:
        top_paths_100 = df_100["path"].value_counts().head(10)

        plt.figure(figsize=(10, 5))
        top_paths_100.plot(kind="bar", color="skyblue", edgecolor="black")
        plt.title("Top Paths with Exact Match (ratio = 100)")
        plt.xlabel("Path")
        plt.ylabel("Count")
        plt.xticks(rotation=45, ha="right")
        plt.tight_layout()
        plt.savefig(data_path / f"{base_str}_plot.png", dpi=300, bbox_inches="tight")
        plt.show()
    else:
        print("No exact matches (ratio = 100) found.")

    ## 2️⃣ Top 10 most frequent paths with ratio > threshold
    df_high = df_results[df_results["ratio"] > ratio_threshold]
    if not df_high.empty:
        top_paths = df_high["path"].value_counts().head(10)

        plt.figure(figsize=(10, 5))
        top_paths.plot(kind="barh", color="lightgreen", edgecolor="black")
        plt.title(f"Top 10 Paths with Ratio > {ratio_threshold}")
        plt.xlabel("Count")
        plt.ylabel("Path")
        plt.gca().invert_yaxis()
        plt.tight_layout()
        plt.savefig(data_path / f"{base_str}_plot.png", dpi=300, bbox_inches="tight")
        plt.show()
    else:
        print(f"No matches found above threshold ({ratio_threshold}).")
# %%

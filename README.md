# Content Classification

Classify educational content from MongoDB JSONL exports, extract metadata and URLs, and optionally download and extract resources from Azure Blob Storage. Outputs are written as parquet files for downstream processing.

## What it does

- Ingests MongoDB JSONL exports (one JSON document per line)
- Classifies content into categories using fuzzy string matching (rapidfuzz)
- Produces two outputs per input file:
  - **Metadata parquet**: normalized fields for analysis
  - **URLs parquet**: all resource URLs with file types, ZIP indicators, and (optionally) local paths to extracted files
- Optionally downloads ZIPs from Azure Blob Storage and extracts members, recording their relative paths

## Workflow

```
MongoDB JSONL → Classification (fuzzy matching) → Parquet outputs (metadata + URLs)
                                                 ↓
Optional: Download ZIPs from Azure → Extract members → Record local paths
```

## Installation

Requirements: Python 3.12+

Via [uv](https://docs.astral.sh/uv/) (recommended):

```console
$ pipx install uv
$ uv sync
```

Or via pip:

```console
$ pip install -e .
```

## CLI Overview

- **Command**: `cc-content-classification process-content`
- **Inputs**: a single JSONL file, or all JSONL files in a directory
- **Outputs per input file**:
  - `<stem>.metadata.parquet`
  - `<stem>.urls.parquet`
  - Optional extracted files under `output_dir/resources/<jsonl_stem>/<doc_id>/<zip_stem>/`

## Usage

Process a single file:

```console
$ cc-content-classification process-content data/databases/contents.jsonl
```

Process all JSONL files in a directory:

```console
$ cc-content-classification process-content --all --data-dir data/databases
```

Customize categories and fuzzy threshold:

```console
$ cc-content-classification process-content data/databases/contents.jsonl \
  --categories "lesson plan" storybook textbook --threshold 93
```

Download and extract resources from Azure Blob Storage:

```console
$ export AZURE_STORAGE_KEY="<account key or SAS token>"
$ cc-content-classification process-content --all --download
```

## CLI Options

**Positional:**

- `jsonl_file`: Path to a JSONL file to process. Omit when using `--all`

**Flags:**

- `--all`: Process all `*.jsonl` files in `--data-dir`
- `--data-dir`: Directory containing JSONL files (default: `data/databases`)
- `--output-dir`: Output directory (default: `data/processed`)
- `--categories`: Categories to match (default: `"lesson plan" "storybook" "textbook"`)
- `--threshold`: Fuzzy matching threshold 0–100 (default: 95)
- `--download`: Download ZIPs from Azure and extract their contents

## Environment Variables

- **AZURE_STORAGE_KEY** (optional; required only when using `--download`):
  - Azure Storage account key or SAS token granting read access to:
    `https://fabcontentcurationextsa.blob.core.windows.net`
  - If not set, the CLI will skip downloads and still produce parquet outputs

## Expected Inputs

- **JSONL**: one JSON document per line (MongoDB export)
- Each document should include at least:
  - `_id` (MongoDB ObjectId or string)
  - `title` or other text fields used for fuzzy matching
  - Fields containing resource URLs
- The classifier uses rapidfuzz-based matching over document text fields to assign `content_category` values (e.g., `lesson plan`, `storybook`, `textbook`). Unmatched documents are labeled `Unclassed` in the summary

## Outputs

For each input JSONL file `<name>.jsonl`, the CLI writes to `--output-dir`:

### `<name>.metadata.parquet`

- Columns are derived with these common keys prioritized:
  - `website`, `status`, `__v`, `_id`, `title`, `contentId`, `url`, `updatedAt`, `createdAt`
- Also includes classification and other fields emitted by the processing pipeline, depending on input structure

### `<name>.urls.parquet`

- One row per discovered URL (and, if ZIPs are downloaded, one row per extracted member)
- **Columns**:
  - `_id`: Source document id
  - `url`: Original resource URL
  - `is_zip`: True if the URL points to a ZIP
  - `file_ext`: File extension (e.g., `pdf`, `png`, `zip`, `unknown`)
  - `content_category`: Assigned category for the document
  - `duplicates`: Comma-separated duplicate ids (if present)
  - `local_path`: Relative path under `--output-dir` for extracted files (if `--download` and ZIP extraction succeeded); otherwise null

### Extracted Files (when `--download` is used)

If `--download` is used and a URL is a ZIP:

- ZIP is downloaded to `--output-dir/resources/<jsonl_stem>/`
- Members are extracted to `--output-dir/resources/<jsonl_stem>/<doc_id>/<zip_stem>/`
- Each extracted member produces a row in `<name>.urls.parquet` with `local_path` set to a path relative to `--output-dir`

## Feature Details

### Fuzzy Matching

- Uses rapidfuzz; configurable categories and threshold
- Lower threshold increases recall but can increase misclassification; higher threshold is stricter

### Azure Blob Storage Integration

- Targets `fabcontentcurationextsa` account endpoint (hard-coded)
- Requires `AZURE_STORAGE_KEY` for authenticated access when using `--download`
- Non-Azure or other hosts are not downloaded by this CLI

### ZIP Handling

- ZIP URLs are identified and, if `--download` is specified, downloaded and extracted
- Every member is recorded; unknown extensions are labeled `unknown`
- If extraction fails, the ZIP is still recorded with `local_path = null` so downstream steps can detect gaps

## Examples

Classify and export without downloading:

```console
$ cc-content-classification process-content --all \
  --data-dir data/databases \
  --output-dir data/processed
```

Restrict to a single file and enable downloads:

```console
$ export AZURE_STORAGE_KEY="..."
$ cc-content-classification process-content data/databases/contents.jsonl --download
```

Tune classification to favor recall:

```console
$ cc-content-classification process-content --all --threshold 90
```

## Notes and Limitations

- The Azure endpoint is fixed to `fabcontentcurationextsa`; change requires code edits
- Large ZIPs may consume disk space under `--output-dir/resources`; monitor storage if using `--download`
- Outputs overwrite existing parquet files with the same names
- If no JSONL files are found with `--all`, the command exits with code 1

## Open questions/next steps

- Should unpacked zip files be saved somewhere on Azure?
- Handle google cloud storage upload of meta-data and URL parquets?
- Integrate into annotation workflow
- Integrate mongodb parsing
- Allow other options than mongodb to create JSONL
- Handle lesson plan splitting
- (Potentially) Allow different content classification strategies

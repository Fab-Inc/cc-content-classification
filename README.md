# Content Classification

Classify educational content from MongoDB JSONL exports, extract metadata and URLs, and optionally download and extract resources from Azure Blob Storage. Outputs are written as parquet files for downstream processing.

## What it does

- Ingests MongoDB JSONL exports (one JSON document per line)
- Classifies content into categories using fuzzy string matching (rapidfuzz)
- Produces two outputs per input file:
  - **Metadata parquet**: normalized fields for analysis
  - **URLs parquet**: all resource URLs with file types, ZIP indicators, and (optionally) local paths to extracted files
- Optionally downloads all resources from Azure Blob Storage and extracts ZIP members, recording their relative paths

## Workflow

```
MongoDB JSONL → Classification (fuzzy matching) → Parquet outputs (metadata + URLs)
                                                 ↓
Optional: Download resources from Azure → Extract ZIP members → Record local paths
```

## Installation

Requirements: Python 3.12+

Via [uv](https://docs.astral.sh/uv/) (recommended):

```console
$ pipx install uv
$ uv sync
```

## CLI Overview

The CLI provides two commands that can be chained together:

- **`process-content`**: Classify content and extract metadata from JSONL files
- **`upload-gcs`**: Upload files to Google Cloud Storage

**Inputs** (for `process-content`): a single JSONL file, or all JSONL files in a directory

**Outputs per input file**:
  - `<stem>.metadata.parquet`
  - `<stem>.urls.parquet`
  - Optional extracted files under `output_dir/resources/<jsonl_stem>/<doc_id>/<zip_stem>/`

## Usage

### Process Content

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

### Upload to Google Cloud Storage

Upload a directory to GCS:

```console
$ cc-content-classification upload-gcs \
    --project my-gcp-project \
    data/processed \
    my-bucket
```

Upload with a prefix (folder path in bucket):

```console
$ cc-content-classification upload-gcs \
    --project my-gcp-project \
    --prefix processed/2024 \
    data/processed \
    my-bucket
```

Overwrite existing files:

```console
$ cc-content-classification upload-gcs \
    --project my-gcp-project \
    --overwrite \
    data/processed \
    my-bucket
```

### Chaining Commands

Commands can be chained in a single invocation. Process content and then upload results to GCS:

```console
$ cc-content-classification \
    process-content --output-dir data/processed --all \
    upload-gcs --project my-gcp-project --prefix results data/processed my-bucket
```

**Note:** When chaining commands, options must come before arguments for each command.

## CLI Options

### process-content

**Positional:**

- `jsonl_file`: Path to a JSONL file to process. Omit when using `--all`

**Flags:**

- `--all`: Process all `*.jsonl` files in `--data-dir`
- `--data-dir`: Directory containing JSONL files (default: `data/databases`)
- `--output-dir`: Output directory (default: `data/processed`)
- `--categories`: Categories to match (default: `"lesson plan" "storybook" "textbook"`)
- `--threshold`: Fuzzy matching threshold 0–100 (default: 95)
- `--download`: Download all resources from Azure; extracts ZIP contents automatically

### upload-gcs

**Positional:**

- `local_path`: Local directory or file to upload
- `bucket`: GCS bucket name

**Options:**

- `--prefix`: Prefix (folder path) in the bucket (default: none)
- `--overwrite`: Overwrite existing files in GCS (default: skip existing)
- `--project`: GCP project ID (uses `GOOGLE_CLOUD_PROJECT` env var if not set)

## Environment Variables

- **AZURE_STORAGE_KEY** (optional; required only when using `--download`):
  - Azure Storage account key or SAS token granting read access to:
    `https://fabcontentcurationextsa.blob.core.windows.net`
  - If not set, the CLI will skip downloads and still produce parquet outputs

- **GOOGLE_CLOUD_PROJECT** (optional; for `upload-gcs`):
  - GCP project ID for Google Cloud Storage uploads
  - Can also be specified via `--project` option

- **GOOGLE_APPLICATION_CREDENTIALS** (optional; for `upload-gcs`):
  - Path to GCP service account JSON key file
  - If not set, uses application default credentials (e.g., from `gcloud auth application-default login`)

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
  - `local_path`: Relative path under `--output-dir` for downloaded files (if `--download` succeeded); otherwise null

### Downloaded Files (when `--download` is used)

If `--download` is used:

- All resources are downloaded to `--output-dir/resources/<jsonl_stem>/`
- ZIP files are automatically extracted to `--output-dir/resources/<jsonl_stem>/<doc_id>/<zip_stem>/`
- Non-ZIP files are stored as-is in `--output-dir/resources/<jsonl_stem>/`
- Each downloaded file (or extracted ZIP member) produces a row in `<name>.urls.parquet` with `local_path` set to a path relative to `--output-dir`

## Feature Details

### Fuzzy Matching

- Uses rapidfuzz; configurable categories and threshold
- Lower threshold increases recall but can increase misclassification; higher threshold is stricter

### Azure Blob Storage Integration

- Targets `fabcontentcurationextsa` account endpoint (hard-coded)
- Requires `AZURE_STORAGE_KEY` for authenticated access when using `--download`
- Non-Azure or other hosts are not downloaded by this CLI

### Resource Download and ZIP Handling

- When `--download` is specified, all resources (ZIP and non-ZIP) are downloaded from Azure Blob Storage
- ZIP files are automatically extracted after download; every member is recorded with its own row in the URLs parquet
- Non-ZIP files are stored as-is and recorded with a single row
- Unknown file extensions are labeled `unknown`
- If download or extraction fails, the resource is still recorded with `local_path = null` so downstream steps can detect gaps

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

- Integrate mongodb parsing
- Allow other options than mongodb to create JSONL
- Include files other than pdf/doc/zip
- Handle lesson plan splitting
- (Potentially) Make data pipeline idempotent
- (Potentially) Allow different content classification strategies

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

The CLI provides three main commands:

- **`process-content`**: Classify content and extract metadata from JSONL files
- **`transfer`**: Generate STS manifests and upload extracted files to GCS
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

Download and extract archives from Azure Blob Storage (default behavior when AZURE_STORAGE_KEY is set):

```console
$ export AZURE_STORAGE_KEY="<account key or SAS token>"
$ cc-content-classification process-content --all
```

Download ALL files (not just archives) from Azure:

```console
$ cc-content-classification process-content --all --download-all
```

### Transfer to Google Cloud Storage

The `transfer` command provides a two-track approach for moving files to GCS:

1. **Extracted files** (with `local_path` in the URLs parquet) → batch uploaded directly to GCS
2. **Azure-only files** (no `local_path`) → generates STS manifest CSVs for Google Storage Transfer Service

Process all parquets in a directory (creates aggregated manifest per Azure container):

```console
$ cc-content-classification transfer \
    -d data/processed/urls \
    -b my-gcs-bucket \
    -o data/processed \
    --manifest-only
```

Process specific files:

```console
$ cc-content-classification transfer \
    data/processed/urls/db1.urls.parquet \
    data/processed/urls/db2.urls.parquet \
    -b my-gcs-bucket \
    -o data/processed \
    --manifest-only
```

Filter by extension (default: pdf, docx, txt):

```console
$ cc-content-classification transfer \
    -d data/processed/urls \
    -b my-gcs-bucket \
    -o data/processed \
    -e pdf -e jpg -e png \
    --manifest-only
```

Upload extracted files and generate manifests:

```console
$ cc-content-classification transfer \
    -d data/processed/urls \
    -b my-gcs-bucket \
    -o data/processed
```

#### Using STS Manifests with Google Cloud Storage Transfer Service

After generating manifests, use the `gcloud` CLI to create transfer jobs. With account-level SAS tokens:

```console
# 1. Upload the manifest to GCS
gcloud storage cp manifests/mydb_geeky-content_manifest.csv \
    gs://my-bucket/manifests/mydb_geeky-content_manifest.csv

# 2. Create the transfer job with SAS token
gcloud transfer jobs create \
    https://fabcontentcurationextsa.blob.core.windows.net/geeky-content \
    gs://my-bucket/geeky-content \
    --manifest=gs://my-bucket/manifests/mydb_geeky-content_manifest.csv \
    --source-agent-pool=projects/my-project/locations/us-central1/agentPools/default \
    --source-creds-file=azure-sas-creds.json
```

The `azure-sas-creds.json` file for account-level SAS tokens should contain:

```json
{
  "sas_token": "?sv=2021-06-08&ss=b&srt=co&sp=rl&se=2025-01-01T00:00:00Z&st=..."
}
```

See [Google Cloud Storage Transfer Service documentation](https://cloud.google.com/storage-transfer/docs/source-microsoft-azure) for more details on Azure authentication options.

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
- `--download-all`: Download all filtered files (not just archives) from Azure
- `--extensions`: File extensions to download/extract (default: `pdf docx txt`)
- `--archive-extensions`: Archive extensions to unpack (default: `zip`)
- `--no-unpack-archives`: Disable archive extraction

### transfer

**Positional:**

- `parquet_files`: One or more `.urls.parquet` files to process (optional if using `-d`)

**Required Options:**

- `-b, --gcs-bucket`: Target GCS bucket name
- `-o, --output-dir`: Base directory for resolving `local_path` values

**Options:**

- `-d, --parquet-dir`: Directory containing `.urls.parquet` files to process
- `-e, --ext`: File extensions to include (default: `pdf docx txt`)
- `--gcs-project`: GCP project ID
- `--gcs-prefix`: Prefix for uploaded files in GCS
- `--manifest-only`: Only generate manifests, skip upload
- `--manifest-dir`: Directory for manifest files (default: `./manifests`)
- `--overwrite`: Overwrite existing files in GCS
- `-w, --workers`: Number of parallel upload workers (default: 4)

**Manifest aggregation:** When processing multiple parquets, URLs are aggregated and a single manifest is generated per Azure container (e.g., `aggregated_geeky-content_manifest.csv`).

### upload-gcs

**Positional:**

- `local_path`: Local directory or file to upload
- `bucket`: GCS bucket name

**Options:**

- `--prefix`: Prefix (folder path) in the bucket (default: none)
- `--overwrite`: Overwrite existing files in GCS (default: skip existing)
- `--project`: GCP project ID (uses `GOOGLE_CLOUD_PROJECT` env var if not set)

### upload-gcs

**Positional:**

- `local_path`: Local directory or file to upload
- `bucket`: GCS bucket name

**Options:**

- `--prefix`: Prefix (folder path) in the bucket (default: none)
- `--overwrite`: Overwrite existing files in GCS (default: skip existing)
- `--project`: GCP project ID (uses `GOOGLE_CLOUD_PROJECT` env var if not set)

## Environment Variables

- **AZURE_STORAGE_KEY** (optional; for downloading resources):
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
  - `is_archive`: True if the URL points to an archive (e.g., ZIP)
  - `file_ext`: File extension (e.g., `pdf`, `png`, `zip`, `unknown`)
  - `content_category`: Assigned category for the document
  - `duplicates`: Comma-separated duplicate ids (if present)
  - `local_path`: Relative path under `--output-dir` for downloaded files; null if not downloaded

### Downloaded Files

By default (when `AZURE_STORAGE_KEY` is set), archives are downloaded and extracted automatically. Use `--download-all` to also download non-archive files.

- Archives are downloaded and extracted to `--output-dir/resources/<jsonl_stem>/<doc_id>/<archive_stem>/`
- Non-archive files (when using `--download-all`) are stored as-is in `--output-dir/resources/<jsonl_stem>/`
- Each downloaded file (or extracted archive member) produces a row in `<name>.urls.parquet` with `local_path` set to a path relative to `--output-dir`

## Feature Details

### Fuzzy Matching

- Uses rapidfuzz; configurable categories and threshold
- Lower threshold increases recall but can increase misclassification; higher threshold is stricter

### Azure Blob Storage Integration

- Targets `fabcontentcurationextsa` account endpoint (hard-coded)
- Requires `AZURE_STORAGE_KEY` for authenticated access when downloading resources
- Non-Azure or other hosts are not downloaded by this CLI

### Resource Download and ZIP Handling

- By default, archives are downloaded and extracted from Azure Blob Storage; use `--download-all` to also download non-archive files
- Archive files are automatically extracted after download; every member is recorded with its own row in the URLs parquet
- Non-archive files (when using `--download-all`) are stored as-is and recorded with a single row
- Unknown file extensions are labeled `unknown`
- If download or extraction fails, the resource is still recorded with `local_path = null` so downstream steps can detect gaps

## Examples

Classify and export without downloading:

```console
$ cc-content-classification process-content --all \
  --data-dir data/databases \
  --output-dir data/processed
```

Restrict to a single file and download all files (not just archives):

```console
$ export AZURE_STORAGE_KEY="..."
$ cc-content-classification process-content data/databases/contents.jsonl --download-all
```

Tune classification to favor recall:

```console
$ cc-content-classification process-content --all --threshold 90
```

## Notes and Limitations

- The Azure endpoint is fixed to `fabcontentcurationextsa`; change requires code edits
- Large archives may consume disk space under `--output-dir/resources`; monitor storage when downloading
- Outputs overwrite existing parquet files with the same names
- If no JSONL files are found with `--all`, the command exits with code 1

## Open questions/next steps

- Integrate mongodb parsing
- Allow other options than mongodb to create JSONL
- Include files other than pdf/doc/zip
- Handle lesson plan splitting
- (Potentially) Make data pipeline idempotent
- (Potentially) Allow different content classification strategies

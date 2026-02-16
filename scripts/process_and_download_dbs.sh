#!/bin/bash
# Process all JSONL files in data/databases, download PDFs, and upload to GCS

set -e

DATA_DIR="data/databases"
OUTPUT_DIR="data/processed"
GCS_BUCKET="${GCS_BUCKET:-your-bucket-name}"
GCS_PREFIX="${GCS_PREFIX:-content-classification}"

# Find all .jsonl files in the data directory
shopt -s nullglob
FILES=("$DATA_DIR"/*.jsonl)
shopt -u nullglob

if [ ${#FILES[@]} -eq 0 ]; then
    echo "No JSONL files found in $DATA_DIR"
    exit 1
fi

echo "Processing ${#FILES[@]} database files..."
echo "Output directory: $OUTPUT_DIR"
echo "GCS destination: gs://$GCS_BUCKET/$GCS_PREFIX"
echo

for filepath in "${FILES[@]}"; do
    filename=$(basename "$filepath")
    dbname="${filename%.jsonl}"
    echo "=== Processing: $filename ==="

    # Process content and download only PDFs (from all content, not just classified)
    uv run cc-content-classification \
        process-content --output-dir "$OUTPUT_DIR" --download-all --extensions pdf "$filepath"

    # Upload metadata parquet to raw_cc_meta_data
    uv run cc-content-classification \
        upload-gcs --prefix "raw_cc_meta_data" --overwrite "$OUTPUT_DIR/$dbname.metadata.parquet" "$GCS_BUCKET"

    # Upload urls parquet to raw_cc_urls
    uv run cc-content-classification \
        upload-gcs --prefix "raw_cc_urls" --overwrite "$OUTPUT_DIR/$dbname.urls.parquet" "$GCS_BUCKET"

    # Upload downloaded resources (if any exist) using gcloud storage for parallel uploads
    if [ -d "$OUTPUT_DIR/resources/$dbname" ]; then
        echo "  Deleting local zip files before upload..."
        find "$OUTPUT_DIR/resources/$dbname" -type f -name "*.zip" -delete

        # Check if any files remain after deleting zips
        file_count=$(find "$OUTPUT_DIR/resources/$dbname" -type f | wc -l)
        if [ "$file_count" -gt 0 ]; then
            echo "  Uploading $file_count resources with gcloud storage (parallel)..."
            gcloud storage cp -n -r "$OUTPUT_DIR/resources/$dbname" "gs://$GCS_BUCKET/$GCS_PREFIX/"
        else
            echo "  No files to upload for $dbname (only zip files were present)"
        fi
    else
        echo "  No resources to upload for $dbname (no PDFs found)"
    fi

    echo
done

echo "Done processing and uploading all files."

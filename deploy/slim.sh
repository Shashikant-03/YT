#!/bin/sh
# Remove ~110 MB of Google API descriptions we never use (keeps YouTube, YouTube Analytics, Drive, Gmail).
# Re-run after every `pip install` (setup.sh does), because installs bring them back.
cd "$(dirname "$0")/.." || exit 1
d=$(.venv/bin/python -c "import googleapiclient, os; print(os.path.join(os.path.dirname(googleapiclient.__file__), 'discovery_cache', 'documents'))")
find "$d" -name '*.json' ! -name 'youtube.v3.json' ! -name 'youtubeAnalytics.v2.json' ! -name 'drive.v3.json' ! -name 'gmail.v1.json' -delete

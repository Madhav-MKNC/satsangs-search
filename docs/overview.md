# Satsang Finder

## 1. Objective

Build an offline, local-first application that identifies the original full-length satsang recording from a short audio or video clip.

The collection contains approximately 5,000 hours of original recordings across 1,000+ files.

The user uploads a short clip (ideally 5–30 seconds), and the application returns:

- Original episode filename.
- Complete relative file path.
- Exact matching timestamp.
- Match confidence.
- Option to play the original recording from that timestamp.

The matching mechanism should work similarly to Shazam.

## 2. Technology Stack

| Component | Technology |
|---|---|
| Backend | Python + Flask |
| Frontend | React |
| Audio extraction | FFmpeg |
| Fingerprinting | Chromaprint initially; custom landmark fingerprinting if needed |
| Database | SQLite |
| Audio processing | NumPy, SciPy |
| Storage | Local filesystem |

Everything must run locally.

No cloud services, external APIs or hosted AI models.

## 3. Source Directory

The user will configure one master directory containing all recordings.

Example:

    master_dir/
    ├── satsangs/
    │   ├── 2005/
    │   │   └── rohtak/
    │   │       └── satsang3.mp3
    │   └── 2009/
    │       └── hisar/
    │           └── ep8.mp3
    └── sandesh/
        └── ep35.mp3

The directory hierarchy is meaningful and must be preserved.

Requirements:

- Recursively scan all nested directories.
- Never move, rename or modify original files.
- Store complete relative paths as recording identifiers.
- Preserve directory names and filenames exactly.
- Support incremental scanning.

## 4. Supported Formats

Audio:
- MP3
- WAV
- FLAC
- M4A
- AAC
- OGG
- WMA

Video:
- MP4
- MKV
- AVI
- MOV
- WEBM

Use FFmpeg to extract audio from video files.

Convert extracted audio into the format required by the fingerprinting algorithm.

Original files must remain untouched.

## 5. Indexing System

The application must preprocess all recordings once and build a searchable fingerprint database.

For every recording:

1. Identify its relative path.
2. Extract audio if the source is a video.
3. Generate audio fingerprints.
4. Associate fingerprints with their original timestamps.
5. Store the recording metadata and fingerprints in SQLite.

Requirements:

- Recursively scan all folders.
- Display total files, completed files, failed files and remaining files.
- Display indexing progress.
- Skip already indexed, unchanged files.
- Detect modified files.
- Resume interrupted indexing.
- Record individual file errors without stopping the entire process.
- Process recordings individually to avoid excessive memory usage.

No decoded audio should be retained unnecessarily.

## 6. Fingerprinting Engine

Use content-based audio fingerprinting, not filenames, speech transcription or semantic AI search.

Start by evaluating Chromaprint.

If it cannot provide reliable short-clip matching and timestamp recovery, implement Shazam-style spectral landmark fingerprinting.

The landmark approach should:

1. Generate a spectrogram.
2. Detect distinctive frequency peaks.
3. Pair peaks across time.
4. Generate compact fingerprints.
5. Store fingerprints with original timestamps.
6. Search for matching fingerprints.
7. Determine the strongest consistent timestamp offset.

The system should tolerate:

- Different audio encoding formats.
- Volume differences.
- Moderate background noise.
- Clips extracted from longer recordings.

Prioritize matching accuracy and timestamp precision.

## 7. Search System

The user must be able to upload either an audio or video clip.

Workflow:

1. Receive uploaded clip.
2. Extract audio if necessary.
3. Generate query fingerprints.
4. Search the existing fingerprint database.
5. Rank candidate recordings.
6. Calculate match confidence.
7. Return matching episodes and timestamps.

Never reprocess the original collection during an individual search.

Support multiple matching results when the same audio appears in multiple recordings.

If no reliable match exists, report no confident match rather than returning an arbitrary result.

## 8. Search Results

Display:

- Episode filename.
- Complete relative path.
- Matching timestamp.
- Match confidence.
- Play original recording from matching timestamp.

Example:

    Match found

    satsangs/2005/rohtak/satsang3.mp3

    Matching timestamp: 01:24:36
    Confidence: 98.7% (illustrative)

For videos, provide playback at the matching timestamp.

The timestamp must refer to the original file, not an extracted or converted audio file.

## 9. Database

Use SQLite.

Suggested tables:

**recordings**
- id
- relative_path (unique)
- filename
- extension
- file_size
- modified_time
- duration
- indexed_at
- fingerprint_status
- content_hash

**fingerprints**
- id
- recording_id
- fingerprint_hash
- timestamp

Add appropriate indexes for fast fingerprint lookup.

Adjust the schema if required by the selected fingerprinting algorithm.

## 10. Incremental Indexing

The application must support rescanning the master directory.

On rescanning:

- Index new recordings.
- Skip unchanged recordings.
- Replace fingerprints for modified recordings.
- Remove stale fingerprints for deleted recordings.
- Preserve all valid existing index data.

Use file size and modification time for change detection, with content hashing where appropriate.

## 11. Application Interface

Keep the UI minimal, clean and functional.

**Dashboard**
- Total recordings.
- Indexed recordings.
- Total indexed duration.
- Indexing progress.

**Indexing**
- Configure master directory.
- Start initial indexing.
- Rescan directory.
- View progress and errors.

**Search**
- Upload audio/video clip.
- Start search.
- View ranked matching results.
- Play original recording at matching timestamp.

## 12. Project Structure

Keep the structure straightforward.

    satsang-finder/
    ├── backend/
    │   ├── app.py
    │   ├── scanner.py
    │   ├── audio_processor.py
    │   ├── fingerprint_engine.py
    │   ├── indexer.py
    │   ├── matcher.py
    │   └── database.py
    ├── frontend/
    ├── database/
    │   └── fingerprints.db
    ├── temp/
    ├── config/
    └── README.md

Use direct, understandable implementations. Avoid unnecessary abstractions.

## 13. Performance

The collection contains approximately 5,000 hours of recordings.

Priorities:

- Efficient one-time preprocessing.
- Low memory usage.
- Fast fingerprint lookup.
- Indexed database queries.
- No full-dataset scanning during searches.
- Parallel processing only where beneficial.

Target search response: ideally under 2 seconds for short clips, depending on hardware and indexing strategy.

## 14. Constraints

- Entire application runs locally.
- No cloud infrastructure.
- No external APIs.
- No hosted AI models.
- No virtual environment.
- No Docker.
- No Redis.
- No Celery.
- No background worker infrastructure.
- No database server.
- No test suites or test infrastructure.
- No unnecessary abstractions or overengineering.
- No modification of original recordings.
- Preserve the complete original folder hierarchy.

Use the existing system Python installation and straightforward installation instructions.

## 15. Implementation Order

1. Recursive directory scanner.
2. Audio/video processing.
3. Fingerprinting engine.
4. SQLite database.
5. Matching engine with timestamp detection.
6. Flask API.
7. Minimal React interface.
8. Incremental indexing.

Before indexing all 5,000 hours, validate the matching algorithm on a small representative subset using manually extracted clips.

Verify:
- Identification accuracy.
- Minimum reliable clip duration.
- Timestamp accuracy.
- Search speed.

Do not proceed with full indexing until the matching engine is reliable.

## Final Goal

The user should be able to upload a 10–30 second clip from any indexed satsang recording and quickly receive:

1. The original episode.
2. Its complete folder path.
3. The exact timestamp.
4. A way to play the original recording from that point.

Build a simple, reliable, fast, offline application. Prioritize the matching engine over frontend polish.

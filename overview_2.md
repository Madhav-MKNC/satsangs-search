\# Critical Update: Satsang Matching Requirements



Update the existing Satsang Finder implementation/specification to satisfy the requirements below. \*\*Do not rebuild the project or unnecessarily change the existing architecture.\*\* Treat this as an extension to the overview already provided.



\## 1. Core requirement



The application must work like Shazam.



A user uploads a short audio or video clip, and the application identifies which original recording in the local master collection it came from.



It must return:

\- Original recording filename.

\- Exact original file path, preserving the complete folder hierarchy.

\- Timestamp where the clip occurs in the original recording.

\- Match confidence.

\- Ability to play the original recording from that timestamp.



\## 2. Matching must be content-based



Do NOT rely on:

\- File names.

\- Metadata.

\- File size.

\- Matching codecs or formats.

\- Exact waveform comparison.

\- Identical audio quality.



The query may be downloaded from YouTube or another external source. It may have:

\- Different bitrate, codec, sample rate or compression.

\- Different volume.

\- Background noise or audio processing.

\- Intro/outro music or unrelated content.

\- Minor speed changes.

\- A clip extracted from somewhere in the middle of the original recording.



The system must identify the underlying recording despite these differences, as far as technically achievable.



\## 3. Matching algorithm



Use a Shazam-style acoustic fingerprinting system as the primary matching mechanism.



Expected approach:

1\. Extract audio from uploaded audio/video using FFmpeg.

2\. Generate spectrograms.

3\. Detect distinctive spectral peaks.

4\. Create landmark fingerprints by pairing peaks across time.

5\. Store fingerprints with their original recording IDs and timestamps.

6\. Search query fingerprints against the indexed database.

7\. Use timestamp-offset voting to identify consistent matches.

8\. Verify and rank the strongest candidates before returning results.



Do not use simple waveform correlation or exact audio matching as the primary algorithm.



Choose the fingerprinting implementation based on actual suitability for short clips, timestamp accuracy, and robustness to compression and noise. Do not blindly select Chromaprint just because it is popular.



\## 4. Different types of matches



The system should distinguish between:



\*\*A. Same underlying recording\*\*

\- Same satsang recording, but downloaded, compressed, converted, edited, or processed differently.

\- This is the primary requirement and should be handled by acoustic fingerprinting.



\*\*B. Same spoken content, different recording\*\*

\- The same speech or satsang section exists in a separately recorded version.

\- Acoustic fingerprints alone may not identify this.

\- If practical, support a secondary local speech-recognition/transcript-based matching mechanism for these cases.

\- Do not let this complicate or slow down the primary matching pipeline unnecessarily.



\## 5. Search behavior



\- Support short query clips, including clips extracted from longer videos.

\- Find matches even when the query starts at an arbitrary point in the original recording.

\- Return the timestamp in the original file, not the query clip.

\- Handle multiple matching recordings when duplicates exist.

\- Return multiple ranked results when appropriate.

\- Return a clear "No reliable match found" result instead of inventing a match.

\- Do not present weak matches as confirmed results.



\## 6. Indexing



\- Preserve the existing recursive folder scanning and folder hierarchy.

\- Index original files without modifying, moving, or renaming them.

\- Store fingerprints and metadata persistently in SQLite.

\- Support audio and video files.

\- Avoid loading entire recordings into memory.

\- Index recordings individually and handle large files efficiently.

\- Allow incremental indexing when files are added, modified, or removed.



\## 7. Performance and reliability



The collection is approximately 5,000 hours across 1,000+ files.



\- Search should be fast, ideally within a few seconds.

\- Do not scan all original media files during every search.

\- Search the precomputed fingerprint database.

\- Keep indexing and searching separate.

\- Make indexing resumable if interrupted.

\- Do not sacrifice match accuracy just to achieve a speed target.



\## 8. Important implementation constraints



\- Fully local and offline.

\- No cloud services or external APIs.

\- No hosted AI models.

\- Use local processing only.

\- Keep the existing Flask + React architecture.

\- Keep SQLite and the local filesystem.

\- No Docker, Redis, Celery, virtual environment, formal test infrastructure, or unnecessary services.

\- Do not introduce unnecessary abstractions, features, or infrastructure.



\## 9. Implementation priority



Prioritize in this order:



1\. Accurate Shazam-style fingerprint generation.

2\. Reliable timestamp-based matching.

3\. Robustness against YouTube compression and audio-quality differences.

4\. Fast database lookup.

5\. Clear match results and original-file playback.

6\. Optional transcript-based fallback for different recordings.



\*\*Important:\*\* Do not claim that the system supports every transformation automatically. Be technically realistic about limitations. Choose the algorithm and parameters based on the actual matching requirements, and validate it on representative recordings and externally sourced clips before indexing the entire collection.



The goal is not merely to find similar audio. The goal is to reliably identify the exact original satsang recording and the location within it.


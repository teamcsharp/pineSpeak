# Return processing and Firefox update

Deployed 2026-12-25 to the Spark PineSpeak service, PineStack source, and live PineBox files.

## Behavior

- Device downloads run independently of local transcription, with fresh inventory on return.
- Interrupted downloads resume from verified chunks. Stale device sync counters and same-size damaged chunks cannot bypass repair.
- A download reports completion only after the requested chunks arrive; disconnect releases the transfer promptly and preserves received data.
- Verified recordings missing a transcription job are recovered after service restart.
- Spoken session openings are shown as editable labels and suggest exact matching destinations. Sending remains an explicit action.
- The popup shows automatic processing and stays usable at narrow widths with the active PineBox styles.
- Windows focus detection accepts generic editable controls when their text pattern explicitly reports writable. The activity widget shows a specific hint if detection fails.

## Validation

- Python suite: 122 passed.
- Node Live link/library suite: 39 passed.
- Windows native helper compiled successfully; all 15 focus-policy self-checks passed. No user field was probed or typed into by the check.
- Simulated SDK checks cover explicit repair, equal-size content repair, disconnect retention, requested-segment completion, and existing RTC ownership.
- Popup workflows/layout checked with 54 real stylesheets at 320, 490, and 900 pixels.
- Activity widget checked across seven states and five focus hints without overflow or focus changes.
- Guarded PineBox installer final dry run: no remaining changes.
- Schema upgraded from 3 to 4. All existing fields for all 14 recording rows compare equal to the database backup.
- ReSpeaker reconnected and automatic discovery completed after restart.

No recording, device deletion, session delivery, clipboard replacement, or text insertion was initiated by validation. A physical leave-and-return recording and the actual Firefox editor on the second PC remain end-to-end checks for the user. Run **Update and rebuild Pine** on that PC to load the new Windows helper and widget.

## Backups

- Database: `/home/ehm_eckx/pineSpeak/runtime/backups/return-db-20261225T080334531173Z/pinespeak.sqlite3`
- Clip SDK: `/home/ehm_eckx/pineSpeak/runtime/backups/rtc-20261225T080337002761Z`
- PineStack/PineBox: `/home/ehm_eckx/pineSpeak/runtime/backups/pinepip-20261225T080212597900Z`

Read-only live reports: `return-processing-live-results.json` and `pinepip-management-live-results.json`.

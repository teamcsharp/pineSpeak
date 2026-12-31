# What your pendant can do

Your pendant is a reSpeaker Clip with its own firmware. This page describes what it does now, with PineSpeak. The rest of this documentation is the maker's manual. Where the two differ, this page is right.

## The button

| Press | While nothing is recorded | While it records |
|---|---|---|
| **Once** | Opens PineNote and shows the status | Sets a mark. PineNote can take a screenshot at each mark, or begin a new request there |
| **Twice** | Opens Clipboard History | Pauses the recording. Twice again goes on |
| **Three times** | Starts watch mode, and ends it | Nothing of its own |
| **Hold one second, then let go** | Starts a recording, from the moment the button went down | Ends the recording |
| **Hold three seconds** | Shows the power-off screen; let go to switch off | Ends the recording, then shows the power-off screen |

What one and three presses do is chosen in **Pendant > Button presses**: PineNote, watch mode, a voice command, Nabu dictation, fetching recordings, or nothing. Presses reach the computer while the pendant is in Bluetooth range.

## Recording

- **From the first syllable.** The microphone starts as the button goes down. Speak at once, and hold until it vibrates.
- **Sent while you speak.** The sound goes to Spark in pieces of 3 seconds, so your words appear soon after you stop.
- **Away from home** it records by itself and keeps everything in its own storage. When you are back, the recordings are fetched and written down. The car in PineNote lists them.
- **No accidental recordings.** A hold within 1.3 seconds after a recording ended counts as the stop, not as a new start.

## Watch mode

The pendant listens, and keeps only what follows one of your words: "idea", a product's name, a voice command, or words you chose in **Pendant > Watch mode**. Everything else is forgotten at once. The results scroll over its screen when it ends. It needs Spark in Bluetooth range.

## The screen

- **Glyphy** follows your voice while you speak, shows an emotion when you stop, and says how far your words are: Sending, Reading, Typed, History.
- **It records without any connection**, onto its own memory card, and sends the recording when Spark is in reach again. Away from Spark it saves every 15 seconds.
- **On the idle screen he is the battery**, and fills up with the charge. He winks from the side while recordings are being sent.
- **Every 15 minutes** the Pine Link animation runs through, unless you choose another interval.
- **Your own animations:** a GIF, a film or a picture for each of ten moments, in **Pendant > Animations**. At most 120 frames and 15 seconds each.

## Commands added to the firmware

Programs talk to the pendant with short text commands over Bluetooth, Wi-Fi or USB. The maker's are all listed in [AT Command Reference](../protocol/at-commands.md). These were added for PineSpeak:

| Command | What it does |
|---|---|
| `AT+GLYPHY` | Tells Glyphy what the computer is doing: `reading`, `typed`, `watch`, `heard` |
| `AT+ANIM` | Receives an animation in small pieces, checks it, and sets the idle interval and the running text |
| `AT+WSTA=diag` | Reports free memory; now also how much room the main thread has left |

## What it cannot do

- **It does not write words down itself.** That happens on Spark or your computer.
- **Little room is left for new features.** Program and working memory are almost full; the exact numbers are with each version under **Pendant > Versions**.

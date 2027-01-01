# PineNote and voice commands

Everything said through the pendant, Nabu or PineSpeak is kept in one searchable notebook on Spark.
Press the pendant's button once, or triple-press Nabu, and it opens on the PC you used last. You can also open it from the PineLink tray icon (**PineNote...**), or at `http://10.89.1.246:8179/notebook` with a PineSpeak token.

One press also shows the pendant's status, as always. Two presses open Clipboard History. Three presses start and end watch mode. **Pendant > Button presses** changes what one and three presses do: open PineNote, watch mode, a voice command, Nabu dictation, fetch recordings, or nothing. The pendant needs firmware 1.0.5, and reports presses only while idle (or in watch mode) and in Bluetooth range. History, which two presses open, closes again at the third. Double-pressing Nabu switches dictation mode on and off. The PineVoice speaker cannot do this: its firmware reports only the first press.

## Installing and opening a session on this PC

The PineLink install/update button in Pine Box installs the service, the tray icon
and PineNote's desktop window, then explicitly links this computer and opens its
PineNote session. Existing pairing, notebook and backup settings are retained.
If pairing cannot finish, the message explains what is missing; sign in to Pine Box
on that computer and retry **Link this PC to PineNote** from the PineLink tray icon.

The tray action becomes **Use PineNote and pendant on this PC** when already linked,
or **PineNote linked here - open session** while this is the active computer.
Opening it selects this PC for the pendant and brings PineNote forward. With the
pendant's idle single-press action set to **Open PineNote**, pressing the button
opens/restores PineNote on the active PC. Existing custom button mappings stay in
place. Background update/status checks do not select a different PC or open a window.

Clicking the PineLink tree icon opens or restores PineNote by default. Right-click
the icon and choose **Left-click opens** to switch between **PineNote** and
**Clipboard history**; the choice is saved for future starts. Clipboard history
also remains available from the right-click menu. Its recent entries show the
captured text: click a card or its Copy button to put the full text on this PC's
clipboard immediately. **Insert into text field** is a separate, explicit action.

## Copying and sharing the visible desktop

PineNote's **Copy Picture** uses the native clipboard in its desktop window and
inside Pine Box. A picture already displayed can be copied without downloading it
again. **Copy formatted** preserves rich text; **Copy as file** still uses the file
clipboard for Explorer and compatible applications. Browser-only copying continues
to use the browser's clipboard permissions, including its plain-HTTP limitations.

Pine Box's native right-click menu offers **Copy image**, **Copy link address**,
and the usual text editing commands in both its main window and embedded panels.
Its floating view lets image and selected-text clicks reach that menu. The copying
action operates on the clicked panel rather than whichever window later has focus.

PineCam and StageFright's visible camera, status and entrance graphics are eligible
for screen capture. Their normal topmost behavior no longer continually raises
them over screenshot or annotation tools. To include these separate windows in
Discord, share the display containing them; sharing a single application window
does not necessarily include other windows. These desktop changes take effect when
the updated applications are next opened.

## Using the window

Right-click selected text and choose **Add to New Notebook** to copy it into a
new page in a notebook you name. The selection keeps its formatting and attached
media. With no selection, the same action adds the clicked page and its subpages;
existing notebook memberships are retained.

The bottom of the text context menu shows when the selected or clicked paragraph
was last edited and by whom. Click that timestamp to open the corresponding page
version. Page and entry menus also show the document's last edit and last activity.
Opening or using a visible, focused page updates activity without changing its edit
time. Background refreshes and searches do not count as activity.

Search with `edited:"2027-01-01"` or `active:"last 24 hours"`, optionally alongside
ordinary words. Sort by last edited or last active to find recently worked-on pages.
Retained versions supply earlier edit information; PineNote does not invent exact
activity times from before activity tracking was added.

**Notebooks**, first in the left sidebar by default, opens maintained documents.
Create a notebook and use the disclosure triangles to expand or collapse its
subnotebooks. The notebook menu creates subnotebooks, renames or moves notebooks,
and exports a notebook with its contents. Select a notebook to list its pages in
the middle column, without time groups. Click the **Requests** heading to open
dictated requests directly. Both headings expand or collapse their sections; the
expanded state is remembered. There is no separate back button.

The page list has one toolbar row. Its plus button adds a page; **Ideas only**
and the notebook's three-dot menu sit beside the sort and filter controls.

Drag a section's heading handle to change the sidebar order. The order is remembered
when you reopen PineNote and when you switch between notebooks and requests. You can
also focus a handle and press **Alt+Up** or **Alt+Down**, or open its move menu.
The sections are **Notebooks**, **Requests**, **Ideas**, **External tools**, and
**Days**. Requests groups All requests, Reminders, By project, Timeline, Recently
updated, General requests, and Commands. Idea board is separate and includes ideas
from notebooks and requests; StageFright belongs to External tools. **Removed** is
a trash item fixed at the bottom, outside the draggable sections.

The notebook tree remains available while browsing requests. Selecting a notebook
opens its pages; choosing a Requests view or a day returns to requests.

Drag a request or a page onto a notebook to move it there as a maintained page.
Its subpages travel with it. Pause over a notebook while dragging to expand its
subnotebooks and open its page list. A line above or below a page shows where the
drop will place it; the middle of a page offers **Make subpage**. Hover over a
collapsed page to reveal its subpages. Press **Escape** to cancel a drag.

You can also drag an open page using the handle beside its title. Notebook page
order is saved independently of dictation dates. Moving a page retains its ID,
original recording information, edits, thumbnail and attachments. Its portable
Markdown, `media/` and `assets/` are rebuilt together under the destination
notebook; previous managed notebook copies are cleaned up after that succeeds.
Stable internal page folders and original capture history remain available for
links, backups and recovery. Files changed or added outside PineNote are preserved.

Use **Add page** to write a document. Page menus create subpages, rename or remove
pages, and choose a thumbnail to identify a page. Subpages expand and collapse in
the page list. Writing and media use the same editor as other PineNote pages.
Deleting a notebook keeps its pages and moves its child notebooks up a level.
Pages can belong to more than one notebook; pages with no remaining notebook appear
in Requests. Existing notebooks, the last notebook and the last page are retained.

**Ideas only** filters the selected notebook (or **All notebook pages**) to pages
marked with the light bulb or containing a dictated idea. Search combines with that
filter and searches the unified page text, title and tags.

With a notebook page open and PineNote in the foreground, pendant dictations append
paragraphs to that page automatically. The editor does not need the text cursor.
The green message above the page list confirms the destination. These paragraphs do
not become separate request-list entries, including during searches. Their original
recordings and provenance are retained. Spoken commands are treated as page text in
this mode. Leaving Notebooks, minimizing PineNote or moving focus to another app
releases the destination for new recordings. Speech already started stays assigned
to its original page even if transcription finishes after a page switch. If that page
has been removed, the words remain available as a request.

This routing does not start the microphone: use the pendant normally or press
**Dictate**. It is separate from the background **Casual speak** setting and the
optional **Speak into the open document** paste behavior in Requests. Normal request
and application delivery continues when no notebook page owns the recording.

- **Left:** search, the special lists (Idea board, By project, General requests, Commands, Removed, StageFright) and the days. Open a day to see its requests.
- **Middle:** the requests of the chosen day or list, with product icons. In a narrow window the ribbon scrolls with the mouse wheel or the arrows at its ends. The three icons beside its title add a page, sort by time or product, and show a single product: that one opens a grid of product icons, and then wears the icon you chose. **The car** at the front of that grid lists what you said to the pendant on the go, while no computer took your words, newest first.
- **Right:** the page. Click and type to edit; it saves by itself. Who changed what, and every earlier state, is under the clock (**Versions**).
- The button beside the search box collapses the sidebar to a column of icons, with small calendar sheets for the days, and opens it again. Dragging the sidebar's edge to the left does the same. The window remembers it.
- Hover over the outer edge of the page's widget sidebar to reveal two monochrome arrows. The chevron collapses or expands the clock, word count, icons and media together; the other arrow moves them to the opposite side. The controls follow the sidebar and stay out of sight until hovered or reached with the keyboard. The chosen side and collapsed state are remembered.
- **Shift-click** selects a run of requests and **Ctrl-click** adds one. They open together, oldest first. They show as one run of text without headings, each single-spaced with one blank line between them; **View > Titles** brings the headings, players and tags back. A selection can be dragged across all of them, and the copy button in the top left corner of the page copies everything as shown. Click in the text and press **Ctrl+A**, **Ctrl+C** to copy it all, or use **Copy text** or **Copy formatted** (**Copy Markdown** keeps the blank lines Markdown needs); **File > Save as page** makes one new page and leaves the originals alone.

**Titles** are written for you, a few seconds after a request arrives, by a small model on Spark's own Ollama (`title_model` in `runtime/config.json`; empty turns it off). If Ollama does not answer within 25 seconds, because the graphics card is busy, another model takes over at once: first a vLLM in the house, if its address is in `vllm_url` in `runtime/config.json`, then a small model (Qwen3 1.7B) that runs on Spark's processor and is started only when it is needed. Ollama is tried again every three minutes. Nothing leaves the house. Type your own title and it stays; clear it to get the written one back. When you change a page's words, its title follows once you stop editing. Notes of under four words keep their own words as title.

A request is an idea when it contains the word "idea" or follows an "add to idea board" command. Products are recognised by name. Both can be changed on the page, and a correction made by hand is kept.

**The player** slides down over the page when a recording is played. It shows the icons of what the recording is about in turn, its type and title (click the title to open the page), and when it was said, on which device, at which PC and which computer transcribed it. The place is the PC that was in use; no room or map location is recorded. Previous and next go through the recordings in the list. The X, or Esc while the player has the focus, stops it.

**Play and folder buttons** are on every entry in the list and under the title of an open page. **Play** plays the original pendant recording. **Folder** opens Explorer on `Pages/<page-id>/page.md` in `\\10.89.1.125\QuickSwap\PineSpeak`, once PineLink's library backup has mirrored the page. The folder includes its media and model assets. Until that copy is available, the existing plain-word/recording location or a copy in `Downloads\PineSpeak` is used. Nabu and Live Link keep only words, so their Play button is greyed out. The folder button needs the notebook opened from PineLink.

## 3D models and portable page folders

Paste or drop model files onto a page, or choose **Insert > 3D model**. OBJ, GLB,
glTF, FBX, STL, PLY, DAE and 3DS have an interactive Three.js preview. Drag to orbit,
right-drag to pan, and scroll or pinch to zoom. **Orientation** rotates the object;
**Save default view** keeps its orientation and camera for the next visit. **Fit**
frames the model and **Reset** returns to its saved view. Animated models also have
a play/pause control.

Add an OBJ's MTL and textures, or a glTF's buffers and textures, in the same paste or
folder drop. Their relative paths and original bytes are preserved. Model documents
cannot fetch external URLs or files from the PC. Unsupported formats remain saved
and downloadable; format-specific materials may render differently from the source
application. Inline previews allow 256 MB per file and 512 MB for a resource group.

Each page is mirrored under the server's `data/pages/<page-id>/`:

```text
page.md
page.json
history.json
media/       # pictures, videos, audio and other attachments, when present
assets/      # models, their textures/buffers and Blender originals, when present
```

Markdown uses relative links. `page.json` preserves the rich editor content, ink,
tags, notebook membership and model views for **File > Export page folder** and
**Import page folder**. Export produces a ZIP; import creates a new page. The live
editor remains database-backed: changing the mirrored Markdown on disk does not
automatically change PineNote. Available original recordings, including dictations
inside a page, are included; unavailable old audio is recorded as unavailable.
PineLink mirrors these folders under `Pages/` alongside its existing library backup.

`history.json` keeps every retained version, its author/time, section edit times,
and deduplicated content. History travels with page/notebook exports and is restored
on import. Referenced media already kept in the page folder stays available to old
versions after removal from the current page. Historical attachments restored by
an import are also listed among that page's files. Files deleted before a portable
copy existed cannot be recovered from text history alone.

Maintained notebooks also have a folder tree under `data/notebooks/`. Folder names
combine a readable title and a stable ID, so duplicate titles do not collide:

```text
notebooks/
  my notebook--<id>/
    index.md
    notebook.json
    pages/
      overview--<id>/
        page.md
        page.json
        media/
        assets/
        subpages/
    notebooks/
      research--<id>/
        index.md
        pages/
```

**Export notebook** downloads this notebook, its subnotebooks and pages as one ZIP.
The Markdown indexes link to the included pages using relative paths. Each page
keeps its own media and model resources, so its folder can also be copied into a
different documentation project. Page thumbnails travel with the page. These are
materialized exports of the saved editor content; editing an exported Markdown
file outside PineNote does not change the live page.

In **Blender Object Mode**, select objects and press Ctrl+C. In PineNote opened
through PineLink, use **Insert > Paste from Blender**. PineNote retains the original
object buffer and generates a separate GLB preview using the installed Blender.
The model's **Copy / export > Copy to Blender** restores the object buffer; return
to Blender's 3D Viewport in Object Mode and press Ctrl+V. Imported ordinary model
files can also be converted to a Blender object buffer. This does not inject a paste
into another application's open document.

Blender's object clipboard is a temporary `copybuffer.blend` file, rather than a
mesh payload in the Windows clipboard. Plain Ctrl+V recognizes a newly observed
Blender copy while no newer Windows copy has occurred; **Paste from Blender** is
the explicit option when the source is ambiguous. The original buffer is kept
byte-for-byte. A buffer that references missing external Blender libraries or
textures cannot recreate those files; the GLB preview embeds what Blender resolves.
See [Blender's copy/paste implementation](https://github.com/blender/blender/blob/main/source/blender/editors/space_view3d/view3d_ops.cc).

**Copy as file** puts the original file, or the whole model resource folder, on the
Windows file clipboard for Explorer and compatible applications. **Send to PineShare**
queues those files through the existing share flow. MCP tools `pinenote_list_models`,
`pinenote_import_blender_clipboard` and `pinenote_copy_model` expose the same actions;
the latter also accepts an absolute destination folder. Native commands run on the
active PC. A custom Blender instance can be targeted with its absolute
`copybuffer.blend` path. PineLink's `blender_executable` and `blender_clipboard_dir`
configuration override executable and clipboard-directory discovery.

**Tags** go in the box under the title, separated by commas. To give a tag its own icon, type it and press **Ctrl+V** in that box with a picture, GIF or MP4 on the clipboard (or click the tag's button beside it). You can also drop a file on the box or button. A small window opens to move and zoom the square that becomes the icon. GIFs and videos stay animated: drag the ends of the bar to set the in and out points, up to 6 seconds apart, and choose **Loop** (start again) or **Bounce** (forwards, then backwards). Copying a GIF from a web page keeps only its first frame, so save it and copy the file instead.

A tag with an icon becomes a product: anything said that contains its name is marked with it, in the notebook, in Clipboard History and on the dictation pill, including what was said before. Click the tag's button to change or remove its icon later. A tag named like a built-in product replaces that product's icon. Desktops pick up changes within about 20 seconds.

**Right-click a page**, or several selected pages, for everything that can be done to it:

- **Add to New Notebook** makes a named notebook, listed on the left. Its pages also stay under their days. Add more with **Move or Copy...**; deleting a notebook keeps its pages.
- **Rename, Delete, Cut, Copy, Paste, Copy Link to Page.** Cut and paste moves pages to another place or day; copy and paste makes new pages and also puts the words on the clipboard. Pasting words from another program makes a page. Links open on any PC with PineLink.
- **Move or Copy...** to a day, notebook, the idea board or a product.
- **Make, Promote or Collapse Subpages** (two levels), and **Move Up / Down** within a day. Moving a page never changes the recorded time it was said.
- **Mark as Unread**, navigation pane width, and **Show Page Versions and Changes**.

**The ribbon:** **Home** has the clipboard, Format Painter, text formatting, styles, tags, Send Page and Dictate. The other tabs hold tables, pictures, links, drawings, page versions, spelling, word count, zoom, titles, printing and voice commands. The small arrow hides it; click a tab to bring it back.

- **Tags** mark a line: Ctrl+1 To Do, Ctrl+2 Important, up to Ctrl+6. Click a To Do box to tick it. **Find Tags** lists every tagged line.
- **Send Page** opens your email program with the page in it; nothing is sent until you send it.
- **Dictate** uses the pendant, Nabu and PineVoice, whichever is connected: press the pendant's button and speak, or talk to a speaker. In Notebooks, device speech appends to the open page. In Requests, the existing cursor-based dictation and command behavior applies. The arrow beside Dictate limits it to the pendant, the speakers, or this PC's microphone, which is also used when no device is connected. While page dictation is active, the speakers do not answer what they hear. PineVoice's words are listed as Nabu's: Home Assistant does not say which speaker heard them.
- **Reminders:** start with "reminder", "remind me", "tell me later" or "for later". A time in the words ("at 5", "in 20 minutes", "tomorrow at noon") sets when it is due; the **Remind me** button on a page sets or changes it. When it is due, a note appears in the corner of the PC in use, with Done, 10 min, 1 hour, Tomorrow and Open. It waits while nobody is at a PC, and comes back after an hour if it was never answered. A reminder opens as a to-do list with a box for each thing that was said to do; the small model on Spark sorts it, and its list is only used when it holds the words that were said. The Reminders icon pulses from the moment one is added until Reminders is opened on that PC.
- **"To the DJs, play ..."** puts the station on air, plays that song and pages the DJs about it from upstairs. "Next" or "queue up" lets the current song finish. "Skip", "pause" and the like go to the station; anything else becomes the DJs' next topic as a message from upstairs. **"Command, ..."** runs whichever command the rest starts, or else goes to Pine Box.
- **The microphone in the middle of the top bar** starts the pendant recording and writes the words where the cursor is, also in a title, the tags or the search box. Right-click it to choose the device.
- **Beside the cursor** are a microphone, a screen, a camera and a pencil. What they add stands in the page only: words dictated into a page are no entry in the list. They are still kept, found by searching, and counted in the Timeline; an idea or a reminder is also in its own list. Should the page be deleted, the words are listed again.
- **Muting while you dictate.** Right-click the microphone at the top, the bubble on the screen, or the desktop widget. **Mute While Recording** switches off every sound output of this computer (headphones, the audio jack, a mixer, the monitor) while the pendant or Nabu records. **Mute Microphone While Recording** (on unless you switch it off) mutes every microphone of this computer, so Discord and calls do not hear you. Both are kept per computer and are the same in every menu. A microphone you had muted yourself stays muted.
- **The robot.** Move the mouse to the top right corner of a page and click the faint robot. The model on Spark writes the page again after the template you used last; with words selected, only those. The arrow beside it lists the templates (Professional, Competent, Technical, Explanatory, Expansive, Presentation, Funding proposal) and opens the table in which you change, add, order and delete them. Each has a name, instructions for the model, and a model. Every template works from the words as spoken. They and all results stay: the clock button on the page switches between them, and what you type goes into the one that is shown. A vLLM server is used as well when `vllm_url` is set in Spark's `runtime/config.json`; its models are then in the list.
- **Versions of a page.** Once the robot has written a page again, the small arrow beside it lists its versions at the top: **Original, as spoken**, and every rewritten one with its time. Click one to show it; the list stays open, so you can go back and forth. What you type goes into the version that is shown.
- **Copy what is selected.** Choose a picture (Ctrl+Click or Shift+Click adds more), select words, words with pictures, or ink, and move the mouse to the top left corner of the selection: a faint copy icon appears there. Ctrl+C copies chosen pictures too. Several pictures of one page are copied as files.
- **The eye.** At the right end of the ribbon, on every tab. It hides the row of details, the place the words went to, and the references, on every page. Click it again to bring them back.
- **Play from the clock.** Click the number above **Words**: the player comes down and plays the recording, and the clock moves with the sound. Click it again to close the player.
- **A StageFright recording in a page.** Under the title of an entry from StageFright is the name of its recording. Drag it to where the video should be, or right-click it. PineLink on the computer that recorded it joins the picture and the microphones, writes an MP4 of at most 20 MB, and Spark keeps that. VidBox's own files are only read. It needs ffmpeg on that computer.
- **Running a command in the MCP tab.** The icon of a command opens a terminal below it. If the command only looks something up and needs nothing, it runs at once; otherwise fill in its values and press **Run**. Spark decides this by what the system says about the command, or else by its name. Pictures are shown for as long as they are among the last twelve; a picture that a program only names by its path is fetched from the computer it ran on.
- **Computer report.** Say **"bTok, show me a report"**, **"show me a report of my computer"** or **"computer report"**, or run `computer_report` of PineLink in the MCP tab. The window opens on the computer that was used last. PineLink there measures every two seconds while the window is seen (`GET /notebook/api/local/report`). **Close** is the same as a program's own X, so it can still ask to save; **Let others go first** lowers its priority until it is started again. Windows' own parts and PineSpeak are never offered.
- **Short takes.** A StageFright recording with fewer than six words is kept, but not listed. With the StageFright list open, the dot at its top shows these recordings by their number of words. Delete them all, or one group with its trash can. The tick puts one into the list. A search finds them in any case.
- **The volume for others.** A sound that others hear instead of your voice is as loud as your voice usually is: PineLink measures both. The slider (widget, right-click, **Others hear instead**, **Volume**; or in the window below) sets it to a part of that.
- **What others hear instead.** Right-click the microphone at the top and choose **What Others Hear Instead...** (or right-click the desktop widget, **Others hear instead**). While the pendant or Nabu records, people in a call hear a muted trombone or a purr that follows your voice, your voice as a broken robot, a gentle melody, an ambient lo-fi chorus of slow chords, synthesizer chords like the HiChord's that change with every phrase, a random part of a song from a folder, a sound file, or silence. The music keeps playing through your pauses until the recording ends and the words are being written down. **Try it** plays it on your own speakers for eight seconds. While it sounds, the bubble on the screen says **Playing: "name"**, every time in another font of your library. **In every program** makes the virtual microphone the one Windows gives out, for as long as a sound is chosen, so Stagefright, Camtasia, a browser and anything else that uses the default microphone gets it too. The microphone you had before comes back when you switch the sound off or PineLink ends. A program in which you chose a certain microphone keeps that one; the list in the same window names it. Small bars beside it show the sound that goes into the virtual microphone, from low to high tones. The rest of the time they hear you as usual. PineSpeak keeps the virtual microphone at 0 dB and gives both of its sides the same format; Windows' own settings for Steam's distort it and make it slow and deep. The microphone your voice comes from stays open while others hear the stand-in, unless a call listens to that microphone directly. Windows cannot put sound into a real microphone, so this needs a virtual one, such as Steam Streaming Microphone or VB-Cable: switch it on in the same window, choose it as the input device in Discord, and turn off Discord's noise suppression, which takes music for noise. A program that listens to your real microphone hears silence while you dictate, if **Mute Microphone While Recording** is on. The choices belong to this computer. While it sounds, the notification shows its loudness as moving bars in the middle and keeps its usual size. **Show the Name of the Sound** (right-click the notification or the microphone at the top, or the desktop widget under Options) adds a line that says which sound it is.
- **Media.** Below a page's clock is a strip with every picture, film and sound of that page and then of its sub pages, under their titles, all the same size. Turn the wheel over it to scroll; it stays beside the text while you read on. Click a picture to go to it on the page. Films and sounds play right there: play, start over, a bar to move along, the volume, and **Slow motion** (a quarter of the speed), 0.5×, 1×, 1.5× and 2×. Move the mouse to the top left corner of an item for its copy button. A film is copied as a file; in a browser on another device it is saved to Downloads instead, because browsers cannot copy films, and of a web video the link is copied. Double-click the strip to fold it into a line; click the line to open it again. In a narrow window and on a phone it is a row above the text.
- **Versions and merging.** The clock on a page opens its history: every state it had, who made it (computer, device, casual speak, Spark's writer or an agent), when, and which states were merged into it. Choose one to see it beside the page as it is now; **Compare with** also takes the version before it or any other.
  - **Bring back** a whole version, a section, a line (**Take this back**), or single words: click a marked word to leave it as it is. **Both** keeps both lines, **Edit** lets you write your own. Your choices are made with **Apply**. The state before stays in the history.
  - **Two at once.** Changes made at the same time are merged by paragraph, list line and word. Where both changed the same words, the page shows the newest, and a yellow bar below the title opens the conflict with both wordings and the one before. **Let Spark combine them** writes one out of both for you to check; nothing changes until you press **Use this**.
  - **Suggestions.** An agent reads a page with `pinespeak_read_page` and suggests a new state with `pinespeak_propose_page_change`, under its own name. The page stays as it is until you accept, reject or edit. If the page changed meanwhile, only the agent's own changes are shown. What you do not decide stays open.
  - The history begins with what was first heard and the earlier wordings kept so far. Deleting a page for good deletes its history.
- **Everything is on every computer at once.** A change made anywhere shows within a second in every open PineNote. Files added to a page are listed below it in the list; five at first, then all. **Recently updated** in the navigation pane has every page by its last change, with the number that are new to you. A note at the bottom right names what was just added; click it to go there.
- **Drop files outside a page** (title bar, ribbon, navigation pane, list, or the empty part beside the page) and they become a new entry in PineShare. On a page they go where you let go.
- **The anxiety sound is always heard.** If the speakers are muted, the other programs are muted one by one, and the speakers come on for this sound only. PineSpeak's volume in Windows' mixer is lifted to 50 % for that time if it is lower. Then all of it goes back.
- **The anxiety sound plays once in a silence.** A noise that breaks the silence off does not start it again; only going on to talk for a second and a half does. If the pendant's link drops out, the countdown stands still and then goes on where it was. While the music may be playing, something that hums or drives past is told from a voice by staying level.
- **The countdown goes on under the anxiety sound.** The music begins after two seconds of real silence and fades in (**Silence before it begins**, **Fades in over**). In a longer pause it waits for half of it. From then on the pendant ignores what it hears from the speakers: only speech at normal loudness opens the recording again, a whisper does not.
- **The anxiety sound is timed from its end.** It begins as many seconds before its end as are left of the silence, plus what writing the words down usually takes: the middle of your last recordings of about the same length, from when they stopped to when the words were typed. So its last notes come with your words. If they take longer, it goes on from its beginning until the drumroll. In the window where you cut the sound, the orange line shows where it begins; drag it to set a fixed time instead. **The music begins** in the **Anxiety sound** window goes back to the timing, or to playing from the beginning over and over.
- **A drumroll leads up to your words.** It begins while Spark is writing them down, rolls on for as long as that takes, and its last stroke falls as the text drops. The anxiety sound gives way to it. If the button ended the recording, or no words came, there is none. In the **Anxiety sound** window choose under **As your words are typed** what plays instead (two drum hits, a buzzer, a bell, nothing, or a part of a YouTube video), its volume, and the length of the drumroll. The play button beside it lets you hear it. **When the recording stops** can have a sound of its own as well; it has none at first.
- **The screen** takes a picture of what is behind PineNote and puts it on the line of the cursor. PineNote steps aside at once; draw a region on any screen, or click a window, and PineNote is back with the picture. Both snap to window borders (hold Alt to draw freely). Esc goes back without one. It is in the PineSpeak window on a PC.
- **Paste anything on the line:** pictures, films, sound and files of any kind, on a computer, phone or tablet. The cursor goes on below. While you write on a phone or tablet, the bar above the keyboard begins with **Take a picture**, which opens the camera, and **Pictures, films and files**.
- **Pictures in a document are 5 MB at most.** Spark makes larger ones smaller, stands photos upright, and turns an iPhone's HEIC, TIFF and BMP into JPEG, which every browser shows. See-through pictures become WebP, and GIFs keep moving. The larger original is not kept. Files in PineShare are handed on exactly as they are.
- **The camera** records a short film with PineCam (up to 20 seconds), a webcam, or a screen or window of this PC (up to a minute), with no sound, the microphone, or the sound of the computer. Then drag the two ends to choose the part, set the volume, and put it in the page. It is always an MP4 under 20 MB. Click it to play it where it stands; double-click for its file.
- The pencil opens the clipboard: macros, what was copied in PineNote on any PC, PineShare, and what was said lately. The pin keeps something as a macro. Shift+click pastes without formatting.
- **A title that is cut short** scrolls after two seconds under the mouse, and goes on with what the entry says.
- **Videos:** a line with a link to a video has a player under it. This works for YouTube, Vimeo, Twitch, Dailymotion, Streamable, niconico and the many other sites that `yt-dlp` knows, and for an address ending in .mp4 or .webm. Videos of the less common sites are fetched by Spark when you press play, which takes a moment the first time. Right-click a player, or press **Extract** below it, to put the video or its sound into the page or into Downloads. For a site that is not recognised, right-click the link and choose **Show It as a Video**. Spark keeps the downloader up to date by itself. Copy-protected videos, and those that need you to sign in, cannot be fetched. The players step aside while text is being selected, so a copy holds only words and links.
- **Learning from corrections:** when a word that was heard wrong is typed over on a page ("M-Line" to "inline"), it is written right from then on, on every device. A note says so and can undo it. If the word heard is a real word, such as "dependent" for "pendant", PineNote asks after the same correction on two pages. **Review > Correct a word** lists everything learned.
- **Where it went** is the line under a page's heading: the program, its project and the tab or conversation the words were typed into (or that was open when they were copied), and the PC. It comes from the window's title. In front stands the program's own icon in one colour, which PineLink takes from the program the first time words go there. A car means the pendant recorded it on the go, with no computer taking the words; the pine tree means it was said to or added in PineSpeak itself. Antigravity and Claude Code cut their titles short, so PineLink completes them from the lists of conversations those programs keep on that PC, reading only names and project folders. Requests from before this was recorded have less on the line, or none.
- **Click the program, project, tab or computer** on that line to list everything that went there. It is an ordinary search, so it can also be typed: `program:"Visual Studio Code" project:"vidBox" tab:"main.py" pc:"DESK"`, together with other words. **Ctrl-click** a second one to narrow the search. The line above the list says what is shown; its X goes back to the list you were in.
- **Click the date, the time or the device** on the line above it to list what belongs to it: the weekday (every Wednesday), the month, the day, the year, the time (everything said in that hour), **AM or PM** (the last 12 hours), or the icon of the pendant or Nabu (everything said to it). Ctrl-click narrows here too. Typed, that is `date:"Wednesday"`, `date:"2026-12"`, `date:"2026-12-30"`, `date:"2026"`, `time:"2026-12-30 15"`, `time:"last 12 hours"` and `device:"Pendant"`.
- **Words spoken into a project belong to it.** What goes into a window of Visual Studio Code, Cursor or Antigravity is kept under the project folder that window has open. When the folder has the name of a product, the entry gets that product too, unless you chose its products yourself. **By project** at the left lists them, and the sort button can divide any list **By project**.
- **Play buttons in the list** are hidden until you press the triangle above the list; the picture button beside it does the same for the product icons. An open page always has its own play button.
- **Its own window:** on a PC with Pine Box Desktop PineNote runs as PineSpeak itself, not in a browser. The icon at the top right, before the window buttons, shows or hides the desktop widget; right-click it to choose whether the widget comes back when Windows starts. A PC without Pine Box Desktop still uses Edge.
- **Random**, above Off, gives every recording another sound. All of them have their turn in a random order before one comes again: the built-in sounds, Pine Box DJ, parts of your songs, your sound file and the sounds from links. Off and Silence are not among them. A sound that cannot be played, such as the radio while the station does not answer, is skipped. The next sound is chosen about six seconds after a recording ends, so if you speak again before that, the same one goes on.
- **A sound from a link, for others.** In **What Others Hear Instead**, choose **From a Link**, directly below Off. Paste the address, press **Fetch**, choose the part and press **Use this part**. It then plays through the virtual microphone in place of your voice, over and over while you dictate, and stands in the list by its name. The anxiety sound you hear yourself stays as it was. The widget's **Others hear instead** has the same choices.
- **Talkback.** Right-click the microphone and switch on **Talkback: I Hear It Too** (also in the widget's **Others hear instead** and in the **What Others Hear Instead** window). The sound that replaces your voice then plays on this computer as well, on the speakers or headphones Windows uses. Your own voice is never played back. It takes precedence over **Mute While Recording**, so the speakers stay on while you record; with headphones the pendant does not pick the sound up.
- **Tinkle** is the ambient chorus with small glass bells: a run of them as a recording begins, then a few throughout. To add the bells to another sound, tick the box with the alarm clock on the chosen sound in the **What Others Hear Instead** window, or **Add tinkling to the sound** in the widget's **Others hear instead**. Off and Silence have no such box.
- **Lo-fi beat, Hip-hop beat and Dubstep beat** are built from how you speak. Calm speech keeps them serene: chords and a soft pulse. The harder you speak, against how you usually do, the more drums, bass and melody come in; when you calm down, so does the beat. They listen through the microphone of this computer. Without **Rise and fall with my voice** they stay in the middle.
- **Pine Box DJ** is what Pine Box radio is playing right now. It comes from the station through Spark, not from the Pine Box app, so that can be muted or closed. While this sound is chosen, the connection stays open and unheard, so that the radio is there as soon as you record. It runs about ten seconds behind the station. If the station does not answer, others hear nothing, and the window says so.
- **Somber violin** is a lone violin in a minor key, over low strings and a soft down-tempo beat. It never repeats and ends on a last long note.
- **Settings of a sound:** the chosen sound has a button with sliders. It opens a window with its speed, and, where it has them, the amount of drums. The violin also has trembling, brightness and the echo of the hall. The sound plays on this computer's own speakers for as long as the window is open, and every change is heard at once. **As it was** undoes them all.
- **The end of a recording.** Music does not stop at once: it comes to rest on a last quiet chord and fades within five seconds, while others hear you again right away. With the bells on, they run down once at the end.
- **Speak into the open document.** Right-click the microphone and switch on **Speak Into the Open Document** (also in the widget's **Options**). With PineNote in front and the cursor in a page, each thing you say through the pendant or Nabu is added there as a paragraph of its own, and the next one follows below it. Small text under each says when it was said, on which device and what it is about. That note is not part of the text, is not copied or exported, and goes away with the other details when you click the eye. These entries are not listed separately, but search finds them. If a screenshot is taken with the prompt, it appears below the words. Without a cursor in a page your words are typed or copied as usual.
- **A screenshot with each prompt.** Right-click the microphone (or the widget, under **Options**) and switch on **Screenshot With Each Prompt**. As a recording starts, the screen the mouse is on flashes and is captured, and the picture is put on the page with your words. Below the switch you choose what else happens: **Paste It Right After the Words** (the words go in, then the picture, into the same window), **Leave It on the Clipboard**, **Only Keep It on the Page**, or **Open It to Crop and Draw** once the words are in. The picture is pasted only if the window the words went into is still in front, and never when the words themselves had to stay on the clipboard. A recording without words leaves no picture, and questions to Nabu take none. Each computer has its own setting; it is off until you switch it on.
- **Crop and draw.** Click a picture and choose the crop icon, or right-click a picture or film and choose **Crop and Draw** (**Crop, Cut and Draw** for a film). Drag a frame and the view zooms to it. Pull an edge past the side to bring more of the picture back, turn the wheel, or press the magnifier for the whole picture. Draw with the pen, highlighter, arrow, line, rectangle, ellipse and text; Ctrl+Z and Ctrl+Y undo and redo. A film also has in and out points. **OK** in the right corner, Enter, or a click beside the window makes the result the picture in the document. **Cancel** changes nothing, and Esc asks first. The original is kept with the page without being shown twice: on the same computer, **Crop and Draw** opens it again with your frame and drawing, and **Back to the Original** in the right-click menu brings it back. **Copy to Clipboard** (Ctrl+C for a picture) is for pasting elsewhere; **Add as a Second Picture** puts a new file beside the original. A film may be up to 64 MB, and the new one is an MP4 under 20 MB.
- **A screenshot only when you press the button.** In the same menu choose **Only When I Press the Pendant's Button While I Speak**. Nothing is captured as you begin. Each short press on the pendant during the recording takes one picture, as many as you like, and the recording goes on. On the page and when pasted, your words come first and then the pictures, in the order you took them.
- **Several requests in one recording.** Switch on **Pendant's Button While I Speak Starts a New Request** (right-click the microphone; in the widget's **Options** it is below **What I say**). Say "for vidBox, ...", press the button, say "for PineSpeak, ...", and so on. The recording goes on without a gap. All your words are typed as usual and stay together as one entry; below it each part gets an entry of its own, listed under the project it names, or as an idea if you say so. The cut is made in the pause nearest to your press. With screenshots on press as well, each picture goes to the part that the press ended. Presses made away from the computer count too. A recording that was a command, or that went into a document, is not split. A double press still pauses the recording.
- **A crop snaps to windows.** Near the border of a window in a screenshot, the side you drag jumps onto it, in the crop window and with the green lines on the page. A click on a window in the crop window frames it whole. New screenshots carry where the windows were (only places, no names); in older ones the borders are found in the picture. Hold Alt to place a side freely.
- **Double-click a program in a screenshot** and the picture is cropped to that program. Ctrl+Z brings the rest back, Ctrl+Y crops it again; both also work for crops made with the green lines or in the crop window. PineSpeak's own screenshots know where the windows were; in other pictures the largest frame of straight edges around the mouse counts as the program. In the text, a double click where there is no program, or on one that already fills the picture, opens the picture large.
- **Anxiety sound.** Music that plays on this PC while your silence runs out, and on until your words are typed. Speak again and it stops; let it run out and a drumroll plays as your words are typed. If you press the pendant's button to end the recording, you do not hear it. Choose it in the microphone's right-click menu or in the widget's **Options**. **From a Link** fetches the sound of a video, a song or an MP3 from any site (its first 15 minutes) and shows it as a wave: drag the two edges, turn the wheel to look closer, and press **Use this part**. The parts are kept as MP3 files in `%APPDATA%\PineLink\anxiety`. Only you hear it: others in a call go on hearing what they heard. While **Mute While Recording** is on, the other programs stay quiet and only this sound comes through. It works with the pendant and with Nabu in dictation mode. The pendant recognises silence by loudness, so from loud speakers it may take the music for you. The sound then gets softer by itself, and headphones avoid it. Spark fetches the sound; if it cannot, this PC tries with its own `yt-dlp`. Needs `ffmpeg` on the PC.
- **Repeat capture.** Shift+Click the widget (or choose it for another click under **Options**, or at the top of **Options**). Click a window to lock on to it, or draw a region on any screen; both snap to window borders. Every screenshot with a prompt is then of that window alone, also when it is moved or others lie over it, or of that region. The line below the widget says what it is locked on to. Shift+Click again to choose something else, or press **Esc** there to stop. At the top of the widget's **Options** you can also release it, lock on to something else, or, once released, lock on to the same thing again; screenshots are then of the screen with the mouse again. If the window is closed or minimized no screenshot is taken, and the widget says so; when its program is opened again, its window is found again.
- **A picture on a page is only the picture.** Click it for its name and icons: crop and draw, copy, save, add files, delete. The green lines on its four sides trim it where it stands: drag one inwards, or outwards to bring back what was trimmed. The rest of the picture keeps its size. Click elsewhere and they are gone.
- **Typing after a picture:** click below or beside it and the cursor starts a line there. A double click on any empty part of the page does the same.
- **The desktop widget** is the pine tree in a box, with particles round it that show what is being heard: green while listening, drawing together while a pause runs out, amber while transcribing, blue while casual speak is on. Click, double-click, triple-click, Shift+Click, Ctrl+Click and Alt+Click each do a task you choose under **Options** in its right-click menu (casual speak, Notebook, document, watch mode, Nabu dictation, new recordings, or a voice command). Drag any edge or corner to resize it, and the middle to move it. Near the size of another small widget on the desktop it takes exactly that size. The particles pulse as the button goes down, and a click acts at once. What was clicked and what came of it is noted on this PC in `%LOCALAPPDATA%\PineLink\widget-clicks.log`. When a double-click has a task too, Windows' own double-click speed decides what counts as one, and what the first click switched is switched back. Drag it anywhere. It never takes the keyboard away from the program you are in. A single click acts at once, unless a double or triple click has a task too: then it waits a third of a second.
- **The icons above the list** have two tabs. **Products** holds the products. **All** holds everything entries are tagged with, the most used first: the programs the words went into, the devices they were said to, the computers, products and projects. Rest the mouse on an icon for its name and number of entries, and click it to list only those. The tab you used last is kept.
- **Rest the mouse on the widget** to make this computer the one the pendant and Nabu type into. The particles gather round the mouse and churn while the pendant is looked for; when it answers, a ring runs out from the mouse, the border turns bright green and the line below says **Pendant and Nabu ready**. If something is missing, the line says what. On Spark a check every half minute (`pinespeak-pendant-link.timer`) frees the pendant from a Bluetooth link that BlueZ still shows although the radio has none; the pairing stays.
- **Turn the wheel over the widget** to go through everything you said, newest first: beside the widget the entry appears with its clock, title and text. Click the widget, or the entry, to copy its text; the pine tree spins, a shockwave runs out and the entry says **Copied**. Drag over words in the entry to copy just those: they are on the clipboard as soon as you let go, with their formatting, and Shift adds further pieces. Move the mouse away and it closes, and a click does again what it always did. **Options** > **Rolling the wheel shows** leaves the clock out.
- **Hold a key while you turn the wheel over the widget** for another list: Shift goes through PineShare, with its pictures, Ctrl through the idea board and Alt through the reminders. A click copies what is shown. A shared entry is copied with its files and its words, and a single picture also as a picture, so it can be pasted into a folder as well as into a drawing program. **Options** > **Wheel**, **Shift+Wheel**, **Ctrl+Wheel** and **Alt+Wheel** choose the list for each, or nothing.
- **Right-click the widget** for the entries of PineNote, newest first and seven at a time: turn the wheel for older ones, down to the very first. The icons at the top show only one kind of entry: a category, a program, a product or a project. Rest the mouse on an icon for its name, turn the wheel over them for more icons, and click the chosen one again to see everything. Rest the mouse on one and all of its words run by, behind the icons of the program and project they went to; a product named in them has its icon in front of it. A click copies the entry: its words, or its files. The arrow keys, Enter and Esc work too. **Options** holds everything about the widget itself.
- **Drop anything on the widget** to put it in PineShare: files, folders, links, marked text, pictures and films, from any program. It glows while something is held over it. When you let go, it takes that in: the particles burst outwards in a shockwave and gather round the tree again. Meanwhile a window by the clock shows how far it is.
- **Ctrl+V over the widget** puts whatever is on the clipboard in PineShare: copied files and folders, text, links and pictures. Point at the widget and press it; nothing is pasted into the window you work in. While you dictate, and for five seconds after, the key belongs to your windows as always, because your words are typed with it. **Paste into PineShare** in the widget's options does the same at any time.
- **Talking on during a pause:** while the ring counts down, speaking again keeps the recording going, also when you start softly. Each time you pick a thought up again, later pauses in that recording may last half a second longer (up to 4 seconds).
- **Copy a page** with the button that appears faintly when the mouse is near the top left corner of the page. It copies the text without the heading. With several pages open it stays there and copies all of them.
- **Time and words** roll in under the page's clock: how long the recording is and how many words the page holds. Each word is spread out from the first digit above it to the last. A page without a recording shows only the words. Both can be moved, timed and switched off like the other parts.
- **Casual speak** (Pendant tab) collects what you say with the pendant's button or Nabu in one growing document. Nothing is typed into a window or put on the clipboard while it is on. Only the document is in the list; every recording is still kept and found by searching. Recordings made away from home are not added. While it is on for Nabu, the speaker's ring is blue like the widget instead of green, also when the computer is locked or off.
- **Icons list what belongs to them.** Click the program's icon, a product's picture or the idea and reminder signs, in the lines under the title or under the clock: the list shows everything of it. Hold Ctrl to narrow the present search, and the x above the list goes back.
- **Fonts and sizes.** The F in Home > Styles sets the font and size of titles and text for every page, on every computer (`/notebook/lettering`). The faint F left of a title sets the font of that title, and the one left of the text sets that text's; each appears only while the mouse is in its part, and is green when that page has a font of its own. While something is selected there, the copy icon takes the F's place. Words given a font by hand keep it.
- **Ctrl and the mouse wheel** over marked text make it larger or smaller, one pixel for each notch. Different sizes in it stay different. One turn of the wheel is one step for **Ctrl+Z**.
- **When it was made** plays beside a page as it opens: the time rolls in digit by digit, a line grows under it, the day slides out and spreads, and the icons of what the page is about shoot out below it one by one. Click it to play it again, double-click it to edit it in place, right-click it to hide it on that page. The **Transition** tab shows or hides it on every page or this one, and turns the month, seconds, line and day on or off. **Transition engine** there has a preview, a timeline (drag a bar to move a part, drag its right edge to change its length) and the fonts, colour, size, speed, movement and place. Click a part of the preview to move it, Shift+click for several (Ctrl+A for all): drag it, use the arrow keys (Shift goes further), or drag one of the arrows around it to keep to that line. A part it comes to lie on goes above or below it by itself, and goes back when the place is free again. Lines show when it is level with the part beside it, or in line with one above or below, and it snaps to them (hold Alt to move freely). **Put back** and **Put everything back** undo it. The mouse wheel over a field goes through its choices, such as one font after another. The design is kept on Spark, so every computer shows the same one. Its two fonts, Barlow Condensed SemiBold and Bfont, are in the `PineSpeak` folder of the shared fonts.
- **Moving and deleting ink:** with the Select arrow, click a stroke, then drag it or press Delete. Double-click takes everything it touches (an arrow with its head), Shift-click adds more, and Ctrl+Z undoes it.
- **Draw** puts ink on the page itself, over and around the words: pens, highlighter, eraser, lasso, ruler, shapes, rule lines and page colour, replay and a full page view. A second click on a pen changes its colour and thickness. The **A** pen turns handwriting into typed text and **Ink to Math** reads written math and works out sums; both are read by the small model on Spark. Undo works a stroke at a time. Ink is kept beside the words, so **File with fonts**, copying and email leave it out; printing includes it.
- **Sticky Notes** opens a page in a small window. The drawing pad on **Insert** adds a drawing as a picture.

**People:** when a corrected word is somebody, press the person icon beside the window's title and choose them; those you wrote to on Discord are there with their picture. Entries that name them carry their picture, and a click on it lists those and everything typed to them.

**MCP commands:** the **MCP** tab lists what the connected systems can do. **Give it words** makes a voice command of one: type the phrases, and for each of its inputs choose what you say after them, a fixed value, or nothing. **Run it now** tries it for real. Once saved, the words can be spoken at once, and the play button beside them, or **Try these words** in the terminal below, does exactly what saying them does. A command that only looks something up runs by itself when you save its words; one that may change something waits for you. If a system refuses, its reason is shown there and in the bottom bar. bTok, for example, accepts commands only after you turn on **Agent control (MCP)** in its NOCA configuration. Numbers, yes or no, and choices are understood from what was said. A command that takes nothing more only runs when at most four words follow its phrase, so a longer sentence that begins alike is typed as usual. The systems are in `runtime/targets.json` on Spark (`scripts/setup_command_targets.py`), each by its address and key file, or by the command that starts it.

**Programs on a computer** (DocBox, vidBox, fBox) are offered by PineLink there, as long as their MCP server's file is in `_tools` and Node is installed. PineLink asks Spark for work (`POST /commands/programs/poll`), runs it and brings the answer back, so nothing on the computer is open to the network. The computer used last gets the command; one that is off is named in the tab and in the answer. To add another program, put it in `programs` in PineLink's `config.json`: `{"id": "lab", "name": "Lab", "command": ["node", "C:/path/server.js"]}`, with `"window": true` when starting it opens a window. A server stays for ten minutes after its last command, and as long as a recording it started goes on. fBox always opens its window for a command and asks there before it does anything risky; its list of commands is kept until fBox itself is replaced.

**Names of products** are always written the way the product is: "pine box" and "Pinebox" become PineBox. This holds for dictations, stageFright's transcriptions and written titles. Paths and addresses stay as they are, and a spelling taught with **Correct** goes first. Other programs can ask for the names (`GET /notebook/names`) or have texts written right (`POST /notebook/names`). Programs on this computer need no key for that: `POST http://127.0.0.1:8189/names` with `{"texts": [...]}`, up to 500 at a time.

**Correcting a word:** right-click it on a page and choose **Correct**. Type what it should be, choose the product it stands for (its logo then marks every page that says it), and say in a few words what it is. The word is corrected in everything said before, or only on this page, and in everything said from now on. The speech engine is told to expect it, and the model that writes titles is told what it means. **Review > Correct a word** lists the corrections and can stop one. Shift+right-click opens Edge's own menu with spelling suggestions.

**Fonts** come from the shared folder `\\10.89.1.125\QuickSwap\Fonts`. Spark reads them and hands them to the window, so every computer sees the same list without installing anything. The list shows each name in its own font; type to find one. The first folder in `font_dirs` (`runtime/config.json`) that has files is used; by default that is `/mnt/gbox/quickswap-fonts`, where the share can be mounted, then Spark's own copy in `~/samples/Fonts`. New fonts appear within about 10 minutes. TTF, OTF and WOFF files are read; WOFF2, EOT and zips are not.

Fonts used on a page are copied into PineSpeak's own data (`data/fonts`), so the page still looks right if the folder is offline. **File > File with fonts** saves the open pages as one web page with fonts and pictures inside, for computers that have neither. Copied text and Markdown carry only the font's name. Some fonts' licences do not allow passing the font on; check before sharing such a file publicly.

The window reopens where it was: same screen, position and size, or maximized. Edge puts it there itself, because PineLink opens it as `http://localhost:8189/notebook` (Edge loses the place of an app window whose address has dots, such as `127.0.0.1`). As a fallback, PineLink's tray program keeps the place in `%LOCALAPPDATA%\PineLink\notebook-window.txt`, separately on each PC. If that screen is not connected, Edge chooses the place.

After an update, an open notebook reloads itself once your edits are saved and you have not typed for 15 seconds, and returns to the same pages. Opened directly from Spark with a token, it asks you to refresh instead.

Icons are [IBM Carbon](https://github.com/carbon-design-system/carbon) (Apache-2.0), in one colour. Do not add emoji as icons.

Clicking the title of Clipboard History opens PineNote too.

**Status bar**, along the bottom:

- **Left:** the latest thing that happened. Click it for the rolling activity log: what was heard, syncs, transcriptions, commands, connections, Spark's and this PC's PineLink messages, and what this window did. It shows the last 300 lines; choose 100 to 2000, filter, or copy. Keys and constant polling are left out.
- **Middle:** the day or page you are looking at.
- **Right:** an icon for the pendant, Nabu, PineVoice, Pine Box, PineCam, gBox, speech recognition and PineLink on this PC. Green is connected, yellow is partly working or still looking, a red dot is not connected, grey is not known. Click one for its details, its own log and what can be done: look for the pendant or fetch its recordings, switch Nabu's dictation mode, restart Home Assistant (which holds Nabu's and PineVoice's connections) or restart the Pine Box station. Restarts ask first. PineCam reconnects by itself.

**F5 rebuilds everything** (also **Ctrl+R**, F5 with the mouse on the desktop widget, and **Options > Rebuild everything** in the widget's right-click menu). The window falls apart into cubes and a terminal shows each step as it happens:

**The red ring.** When something newer is there than what runs, the tree on the desktop widget turns red and beats slightly. Move the mouse on the widget and its border grows into a red ring; over the ring it grows further, and the tree turns into a reload sign. Click the ring to rebuild and restart everything, as F5 does. While you are speaking it waits until you have finished. Without the mouse on the widget there is no ring, also not during the rebuild.

1. What you were writing is saved.
2. Spark fetches the newest version, hands out the parts for the computers and restarts PineSpeak.
3. This computer fetches those parts, and PineLink, its icon by the clock, the window and the widget are built and started again.
4. The program of this window starts again, at the same place, and comes together out of the cubes.

It takes up to about a minute. While you are dictating or files are being sent it does nothing and says so. If you start to speak while it runs, it waits with replacing PineLink until your words have arrived. The parts come from Spark over the network itself, not from its shared folder. If Spark is in use its restart is left out, and if the new PineLink does not start, the one from before is put back. Pine Box, the radio station, the speech engine and the pendant are not touched. **Esc** skips the animation. On the widget, F5 is only listened for while the mouse is on it and has moved in the last 15 seconds, so that other programs keep theirs. From a terminal: `pinelink rebuild`. When Windows is set to show no animations, only the terminal is shown.

**The list in sections:** entries are set apart by day, with a calendar sheet, and by the hour. The sort button at the top of the list also offers every 15 minutes, day, time only, PC used, application (the program the words went into), command, product, length and alphabetical, each in both directions. **Section headings** in the same menu turns the headings off and on. Moved pages stand in the section of the place they were moved to. Each window remembers its choice. The picture button beside the list's name hides the play buttons and product icons, so that only the words are listed. The day stays at the top while its entries scroll, and turning the mouse wheel over the calendar sheet goes from day to day. When sorted by PC, application, command or product, a click on a section's name lists them all and the one chosen is shown first.

**Failed captures:** the dot at the top of the list shows captures from all days that are probably nothing, by kind: silence, noises (`*clap*`), one word, two words, a few words that were cut off ("So in the..."), the same words over and over, and recordings that are mostly noise. Click a kind to leave it out or list it again. Play any you are unsure of, and use the tick to keep one: it is not listed there again. **Delete all** deletes what is listed, with the recordings, after asking once; the trash can beside a kind deletes only that kind. Click the dot again to go back. Pages you edited, titled, tagged, filed in a notebook or added files to are never listed, nor are ideas, commands, notes and PineShare entries. The rules are in `pinespeak/failed.py`. Over noise the transcriber can get stuck on one sentence or make up words. When a text repeats itself, or has hardly any words for its length, Spark listens again in pieces of at most 28 seconds and keeps only the words it was sure of (`pinespeak/sense.py`). If no piece holds real talk, the recording is mostly noise. So is one of two minutes or more with fewer than eight words a minute, when half of its pieces hold only sounds such as thunder or music. It is listed only here and is not typed, and the few words that were clear stay with it. An idea, a reminder or a command is never treated as noise. Clear noises (silence, sounds, the same words repeated, mostly noise, and "Thank you." or "Bye." alone) are listed only there; searching still finds them. The rest stay in the other lists too until you delete them.

**Undo and redo** are the two arrows at the top right, next to Sticky Notes, or **Ctrl+Z** and **Ctrl+Y**. They cover typing, formatting and pasting, titles, tags, ideas, products, and removing or restoring entries, also after you have opened other pages. Words that were changed on another computer since then are not overwritten. The history lasts until the window is closed or reloaded; **Versions** keeps earlier wording for good. Deleting for good, moving pages and changes to files cannot be undone.

**When you come home** with recordings on the pendant, a turning sync sign appears at the top centre of the window: "Checking the pendant", "Copying from the pendant, 2 of 5", then "Writing down what you said". The window's title bar says the same, so it can be read from the taskbar. When all is in, it says how many new recordings are ready; click it to open them together. It goes away by itself after 10 minutes (20 seconds for a single recording). If something did not come through, it says so. If you leave again halfway, the rest continues when you are back.

**PineShare** (bottom left) moves things between computers. Point at it, or click it, and press **Ctrl+V**; or drop things on it. It takes links, text, copied pictures, folders and any files up to 8 GB each: films, music, playlists, 3D files, archives, programs. Files pasted together become one entry, and a folder stays one item with everything inside it in place.
- **In every list**, a green copy icon marks what came in through PineShare. Click it to list all of that together; click it again to go back to the list you were in.
- **On another computer**, open PineShare, choose the entry and press **Ctrl+C**, then **Ctrl+V** in a folder or program. Each file also has buttons to copy it, save it to Downloads or delete it, and can be dragged out. Pictures can be copied as a picture, and films and recordings can have their speech written down on the page.
- **An entry is a page:** give it a title, headings, text, tags and products, or move it. Drop more files on an open page, or use **Add files**.
- **Into the text:** drag media over an open page and lines show where it can go: above the entry, below it, between its paragraphs, and further down as a new paragraph. The nearest one lights up; deep inside a long paragraph it is the nearest end of a sentence. Pictures show in the text, a film shows a frame (click to play), anything else a label with its name (click to open). Double-click a picture for the original. Drag them again to move them; **Take out of the text** turns one back into a card at the top.
- **In the shared folder**, files are under `Quick Board\Pictures`, `Videos`, `Audio`, `3D`, `Documents`, `Archives`, `Programs`, `Playlists`, `Folders`, `Other`, `Links` and `Notes`. Spark keeps the original in `data/board`; the one PC with `backup_dir` set copies them, straight away for its own and within a minute for the others. Deleting an entry or file removes both. Everything is kept until it is deleted.

**References:** when something said mentions a PineShare entry, the entry is listed at the bottom of that page. Click it to see the words that matched, and to correct them:
- Take a word off, or add another one, and every page is matched again with it.
- **Not about this** takes the entry off this page only; **Add reference** puts one on.
- The wrench chooses how closely words must match for all pages (exact, balanced or loose) and which words never count.
- An entry's own page lists the words it goes by and where it was mentioned. An entry goes by its title, file and folder names, and tags. Everyday words, and words that are in much of what is said, do not count by themselves.

**Send to Pine** puts things on PineShare from the Windows right-click menu, while PineLink is running:
- **Files and folders:** right-click them in Explorer or on the desktop. Several chosen together become one entry. A saved web link (`.url`) is sent as a link.
- **In Edge or Chrome:** right-click text, a link, a picture, a film or the page. Browsers draw their own menus, so this needs a small extension, added once on each PC: PineLink's tray menu > **Add Send to Pine to Edge or Chrome...** shows the steps.
- **From any other program:** copy, then right-click the desktop or an empty spot in a folder and choose **Send clipboard to Pine**, or use the tray menu. Windows has no menu that all programs share.

A small window shows how it is going and takes a title, tags, a note, or that it is an idea. It closes by itself if you leave it alone.

**Deleting:** click the trash can on an entry or under a page's title, or choose one or more entries (Shift-click for several), keep the mouse over the list and press **Delete**. After you confirm, the notes and their recordings are gone from PineSpeak for good. Spark keeps only an empty marker, so the pendant cannot sync them back. The files in the QuickSwap backup and its database entry go too, as soon as a PC with PineLink can reach that folder.

Spark must be allowed to write to the Clip service's recordings folder (`ReadWritePaths` in `pinespeak.service`) to remove the audio. Until then it says the files are still there, and tries again each time it starts.

Deleting an entry in Clipboard History removes its recording but keeps its notebook page.

## The changelog

The **Pendant** tab shows every version of the pendant's firmware where the list of requests normally is, and the changelog of the chosen version where the page is. The arrow keys go from one to the next. Each version has:

- what changed, how it works and what to expect
- the requests that led to it, with the device they came from; a click opens the request
- Glyphy as that version draws him, when he was changed
- when it was built and installed, how full the pendant's memory is, and the change of the code, file by file
- where the firmware comes from and how it is put together

**Help > Changelog** does the same for PineSpeak itself, day by day, from the project's own history. Any other tab, a list at the side or a search brings the requests back.

Spark records every new build by itself. A new version appears at once with its code, its pictures and what was said about the pendant before it; its explanation is written in `docs/firmware/<version>.md`.

## The pendant's documentation

**Pendant > Documentation** opens everything there is to read about the pendant, with pictures and diagrams. **Help > Pendant** leads to the same, and to the firmware itself:

- **What it can do:** the features of your own firmware: presses, recording, watch mode, the screen, added commands, and its limits. Where the maker's manual says something else, this page is right.
- **Documentation:** the maker's whole manual, as it came with the firmware your version is built from: the device, using it, the phone app, how the firmware works, its commands, and writing programs for it.
- **Firmware source code:** every file of the version on the pendant, with what it is for, its functions at the side, and line numbers.
- **Firmware versions:** the changelog above.

The box above the list searches all pages, or all files; the words found are marked. Links lead from page to page, and **Back to ...** returns. The manual and the source are read from the firmware's folder on Spark, so they always belong to the version on the pendant.

## Who the words went to

When the window in front is a chat with one person, the entry carries that person's name and picture. The name comes from the window's title: Discord ("@Name - Discord"), Slack ("Name (DM) - ...") and Teams ("Chat | Name | ..."). A channel or a group is no person. PineLink asks Windows where the window shows the picture with that name, cuts it out, and sends it to Spark (`/notebook/people`), at most once a day for each person. Until there is one, the first letter of the name stands there. Search with `person:"Name"`.

WhatsApp, Telegram and Signal do not put the name into the title of their window, so nothing is recorded for them.

## The documentation in my own words

**Pendant > In my words** tells how PineSpeak was made with the sentences it was asked for with (`pinespeak/ownwords.py`).

- A request belongs there when it was spoken into the pineSpeak project, or when it speaks of PineSpeak, PineNote, the pendant or Nabu elsewhere. Of the latter only the sentences about PineSpeak are used.
- The model (`words_model`, `gemma4:12b-it-qat`) only answers with a chapter, a topic and the numbers of the sentences. The sentences come from the library, so none is made up. Only names that are often misheard are corrected, such as "dependent" for pendant. Sentences that mention a password are left out.
- A request is read two minutes after its last change, never while somebody speaks, and again when its words change. A deleted request disappears from the pages.
- The robot at the right edge appears when the mouse is over the page. It lists the templates. A topic is written the first time it is shown in a style and kept until its words, the template or the model change.

Requests typed on the keyboard into another program are not in the library, and so not in these pages.

## An entry out of a part of a page

Select the words and drag them to the list, or right-click them and choose **Make It an Entry of Its Own**. The new entry takes its header from the page it came from: the time, the device, the program and the computer. It gets a title of its own, and the projects it names. Hold Ctrl while letting go to leave the words in the page as well. Ctrl+Z puts them back into the page.

A paragraph that was spoken into the open document already has an entry, which was only shown inside that page. Dragging the whole paragraph out brings that entry back, with its own time and recording.

## What is not written down

Sounds are not words: descriptions such as `*sad music*`, `[Music]` or `(laughs)` are taken out before anything is saved or typed.

## On your phone, tablet and other computers

This is part of the service on Spark. It is on by itself, needs no computer, and stays on until it is switched off in its window.

Press the computer symbol in the middle of PineNote's title bar. It switches PineNote on for the devices in the house (the symbol turns green) and shows:

- **A device that asks.** Open http://pine.local on a device that is not known yet. PineNote on your computer shows at the top right which device asks, from which address, and a number that the device shows as well. **Allow** lets it in for good; **Turn away** keeps it silent for ten minutes. Only devices on your network can ask, and only a computer with PineLink can allow it. The request disappears when the device closes the page.
- **Copying there.** The copy buttons work in the browser as well, for text and pictures. If fetching a picture took longer than the browser allows, a card with the picture asks for one more press on **Copy**.
- **The code to scan.** Point the device's camera at it, and PineNote opens. Or open http://pine.local on the device and type the six digits. A code lets in one device and changes after ten minutes. The device is then remembered.
- **The wheel over the symbol.** It goes through the entries of the current list: down for the next, up for the previous.
- **The addresses.** `pine.local` works at once on iPhone, iPad, Mac and Windows. Spark's own address works everywhere on the network.
- **The devices that may open it**, each with a trash can that shuts it out at once.
- **Switch off** closes the address for everyone. The devices are remembered for next time.

`pine.note` works on a device that asks Spark for names, because `.note` is not an ending the internet knows. On an iPhone or iPad: Settings, Wi-Fi, the i beside your network, Configure DNS, Manual, and only Spark's address. Type it as `http://pine.note` the first time. That device then needs Spark to be running to find anything on that Wi-Fi.

## On a Mac

**Install it.** On the Mac, open Terminal, paste this line and press Return:

```
curl 10.89.1.246/install | bash
```

The computer symbol in PineNote shows the same line with the current code in it, which lets the Mac in without typing the code. PineNote is put in Applications, starts by itself whenever someone logs in, and is started again if it ends unexpectedly. It needs a Mac with Apple silicon.

The Mac asks for two permissions. **Local Network** lets PineNote reach Spark. **Accessibility** lets it type into other programs; until then your words are put on the clipboard and Command V types them. After an update the Mac may ask for Accessibility again.

**What it does.** PineNote opens as a program of its own, and the pine tree stands on the desktop. Point at the pine tree, and the pendant and Nabu type into this Mac. A click switches casual speak, a double click opens PineNote, and files or text dropped on it go to PineShare. The pine tree in the menu bar has the same and **Look for an update**.

**When something goes wrong,** the installer and the program tell Spark what happened. It is listed under the computer symbol, below **PineNote on a Mac**, and kept in `data/apps/installs.json` on Spark. The reports hold the steps and the error, not what you say or write.

**Take it off again:** `curl 10.89.1.246/install | bash -s remove`

**Export.** Right-click the widget on Windows and choose **Export**. The program lands in Downloads:

- **PineNote for a Mac on my PineNet** is the same program as a file.
- **PineNote for somebody else, with a notebook of its own** needs no Spark. It keeps its notebook on that Mac and holds nothing of yours. It has no dictation and no AI rewriting, because those run on Spark. A Mac blocks a program from the internet the first time: open it once, then allow it under System Settings, Privacy & Security.
- **Copy the line that installs it on a Mac.**

## On a phone and a tablet

**On a phone** the list or a page fills the screen. At the bottom are All, Ideas, Reminders, Projects and More; More has the other views, the days and PineShare. Above a page are "All entries" (back to the list; the phone's own back works too), Undo, Write It Again, Share and Tools. Tools opens the tabs of the computer's window, from File to Pendant. **On a tablet** the list and the page stand side by side, and tapping a tab opens its ribbon. On both, a bar appears while you write: to do, bold, italic, underline, lists, indents, picture, correct a word, undo and Done.

**On the home screen.** On an iPhone or iPad: Share in Safari, then Add to Home Screen. PineNote then opens without Safari's bars. It may ask for the code once more, because it keeps its own sign-in.

On a touch screen, press and hold an entry for the right-click menu. The camera, recording with the device's own microphone, and copying pictures need PineNote on the computer, because browsers allow them only on encrypted pages; what is said to the pendant, the Nabu and the Pine Box arrives as always. The connection inside the house is not encrypted, and only a computer with PineLink can let devices in or remove them.

On Spark, PineSpeak itself opens port 80 while it is on (`pinespeak/share.py`, state in `data/share.json`), and `pinespeak-names.service` (dnsmasq, `/etc/pinespeak-names.conf`) answers for `pine.note`.

## Watch mode

Three presses put the pendant in watch mode; three more, or holding the button, end it. It then listens all the time, but keeps nothing until it hears one of your words: "idea", a product's name, the start of a voice command, or words of your own (**Pendant > Watch mode**). From that word on it saves what you say, with its sound, until you pause for 4 seconds, for at most 3 minutes. After a bare "idea" or product name it waits 12 seconds for the rest. The pendant buzzes and shows "Got It" when it caught a word.

- **What it does not catch is forgotten at once.** The sound goes to Spark over Bluetooth, is turned into words there, and is dropped if no word matches. It is never written to disk, a log or the activity list.
- **Range:** watch mode needs Spark within Bluetooth range. Out of range it ends by itself; what was caught until then is kept.
- **Meanwhile** liveSpeak steps aside and comes back by itself afterwards. New recordings on the pendant are not fetched until watch mode ends.
- **Battery:** the microphone and Bluetooth stay on, so it drains faster than waiting idle. The screen goes dark after a moment; one press shows that it is still watching.
- **Voice commands** caught this way run, but only when a sentence starts with one. Switch that off in the same window if other voices are often around.

When it ends, the results scroll over the pendant's screen: how long it watched, how many clips it caught, and each word with its count. A clock, microphone, bulb (ideas) and tag (products and your own words) mark them. If the pendant is out of range they are shown when it is back within 10 minutes. The last results are also in the Watch mode window.

## The pendant's screen

**Pendant > Animations** lists the moments the pendant shows something. Point at one and paste a GIF, MP4 or picture (Ctrl+V), choose the part and length (up to 7 seconds), and pick small characters, large characters or fine dots. It is turned into the pendant's 88 by 48 dots, exactly as previewed, and sent over Bluetooth; that takes up to a few minutes for a long one and waits for recordings. **Use original** brings back the pendant's own. The idle animation (Pine Link scrolling, ripples, Glyphy winking and zooming in) plays every 15 minutes while nothing happens, unless you choose another interval. Recording, paused, battery and pairing screens cannot be changed.

## Voice commands

A request that starts with a command phrase is carried out by Spark and is **not** typed or copied on the PC. The pill shows "Command heard", and the answer is in the notebook. Edit the phrases, add commands and try words safely (nothing is sent) under **Help > Voice commands**.

| Say | What happens |
|---|---|
| "Add to idea board ..." | Saved as an idea. With nothing after it, the next thing said is the idea. |
| "To the radio ..." | Queued as the DJs' next topic (first 400 characters). |
| "Export the last two minutes of PinePip" | Sent to Pine Box, if Pine Box recognises it as an export. Otherwise it is ordinary dictation. |
| "Pine Box, get the station back up" | Pine Box repairs the show. If its program is down, its lifeboat restarts it. |
| "Prepare a build for the Thor ..." | Sent to gBox's agent. |
| "Pine Box, ..." / "gBox, ..." | An order for that system. "Pine Box needs ..." is ordinary dictation. |

**Commands wait until they can run.** If the system is down, restarting or busy, the command shows "on its way" and is tried again, every 30 seconds at most, for 24 hours, in the order you said them. A restart of Spark does not lose it. Commands recorded out of range run when the recording reaches Spark, up to 24 hours after you said them.

A command is not repeated by itself when it was sent but the answer got lost, because it may have worked. (Radio topics are the exception: PineSpeak looks in the DJs' list first.) Such a command, one the system refused, and one that came too late say why, and have a **Run again** button. Words spoken through Pine Box Desktop's own Live link microphone are kept, but do not run commands.

## Connecting systems

Until systems are connected, only the idea commands act; everything else is typed as before. On Spark:

```bash
cd /home/ehm_eckx/pineSpeak && .venv/bin/python scripts/setup_command_targets.py
```

This writes `runtime/targets.json` and `runtime/pinebox.key` (mode 0600, never committed). To add another MCP server, add an entry to `targets.json`, then make a command for it in the notebook:

```json
{"id": "lamps", "name": "Lamps", "kind": "mcp", "url": "http://127.0.0.1:9000/mcp",
 "token_file": "/path/to/key", "tool": "set_lamp", "arguments": {"text": "{all}"}, "timeout": 600}
```

`{all}` is everything said and `{rest}` is what followed the phrase. The file is re-read when it changes. Addresses and key files can only be set in this file, not from the window or the API.

## API

Under `/api/v1/pinespeak`; reading needs `read`, changing needs `write`.

- `GET /notebook/projects`, `/notebook/days`, `/notebook/pages`, `/notebook/pages/{id}`, `/notebook/export` (Markdown); `POST /notebook/pages`, `/notebook/pages/{id}`
- `view=failed` on `/notebook/days` and `/notebook/pages` lists probably failed captures; each page has `failed` (its kind) and `whole` (kept; set it with `POST /notebook/pages/{id}`)
- `GET /notebook/syncing`: what is being fetched from the pendant and written down (`stage`, `done`, `total`, `failed`, `waiting`, `pages`)
- `GET /notebook/activity` (`after`, `limit`), `/notebook/devices`, `/notebook/devices/{id}/log` (`lines`); `POST /notebook/devices/{id}/{action}` (needs write and device permission)
- `POST /notebook/delete` (`ids`): for good, with recordings; answers `deleted`, `kept` (with reasons) and `files_left`
- `POST /notebook/board?name=&page=&folder=` (the body is the file; `page` adds it to a page, `folder` is its place inside a dropped folder), `GET /notebook/files/{id}` (ranges work), `POST /notebook/files/{id}/delete` and `/words`, `GET /notebook/board/shared`. A page with `board: true` is on PineShare.
- `GET /notebook/pages/{id}/contents` (files inside folders); `GET`/`POST /notebook/pages/{id}/references` (`entry`, `shown`), `GET`/`POST /notebook/board/words/{id}` (`add`, `drop`, `restore`), `GET`/`POST /notebook/board/matching` (`level`, `ignore`)
- `POST /notebook/arrange` (`ids`, `copy`, `day`, `parent`, `anchor`, `side`), `/notebook/books`, `/notebook/books/{id}` (`name`, `add`, `drop`, `removed`), `/notebook/dictate` (base64 16 kHz mono 16-bit PCM); `GET /notebook/tags`
- `GET /notebook/pages/{id}/audio` (pendant recordings and watch mode clips), `/notebook/pages/{id}/files`
- `GET /notebook/products` (`have`), `/notebook/products/{id}/original`; `POST /notebook/products` (`name`, `x`, `y`, `size`, `start`, `end`, `bounce`; the body is the picture, GIF or video), `/notebook/products/{id}/delete`
- `GET /notebook/fonts`, `/notebook/fonts/{id}`; `POST /notebook/packed` (`ids`, `titles`; read) returns a web page with its fonts inside
- `GET /commands`, `/commands/runs`, `/commands/targets/{id}/tools`; `POST /commands`, `/commands/preview`, `/commands/{id}`, `/commands/{id}/delete`, `/commands/runs/{id}/again`
- MCP: `pinespeak_search_notebook`, `pinespeak_list_voice_commands`, `pinespeak_list_command_runs` (all read-only)
- `GET`/`POST /notebook/buttons`; `GET`/`POST /notebook/watch` (`ideas`, `products`, `commands`, `words`, `pause`), `POST /notebook/watch/start` and `/stop` (device permission)
- `GET /notebook/screen`, `/notebook/screen/original`, `/notebook/screen/{moment}/frames`; `POST /notebook/screen/{moment}` (`name`, `step`, `frames`), `.../original`, `.../show`, `/notebook/screen/every`
- `POST /nabu/notebook` (write and device) opens the notebook on the active PC

Browser check: `python scripts/notebook_smoke.py`, and again with `--ribbon`, `--board` and `--lines` (needs Playwright; uses a temporary library).

## Projects in the list, and the timeline

Every line in the list shows the program its words went to and the project they are for. The project comes from the folder open in VS Code or Antigravity; `folders` in `pinespeak/static/projects.json` names folders that are called differently from their product. A project without a product of its own shows two letters of its name.

**Timeline** in the sidebar shows, for one project or all of them: how many prompts, words and minutes, by day, computer and program, what they were about, and every prompt in order. Click a computer or a subject to narrow it. "Copy them all" copies the prompts in order.

## One page out of several entries

Select entries, right-click, **Make a Plan or Document** (or "Make a plan from them" in the timeline). Spark's own model (`plan_model` in the config) writes an action plan, one continuous document, or first asks multiple-choice questions whose answers go into the plan. It takes a few minutes and works in the background. What the model leaves out is added word for word under a heading of its own.

## Radio commands

| Say | What happens |
|---|---|
| "From the manager's office, ..." | The message goes on the air as the manager upstairs and the DJs answer it |
| "Call in, ..." | A caller says this one line |
| "Play song, ..." | The song, or the nearest one to what was said |
| "Add topic, ..." or "Topic, ..." | A topic for the DJs |

These are kept under Commands and left out of the prompt lists. What PineSpeak hands to Pine Box, and what it does until Pine Box has its side of it, is in RADIO_COMMANDS.md.

While dictating into a page, the note follows the pendant and goes away by itself when the pendant stops.

**Clean Up the Wording** (right-click an entry, or "Clean it up" in the Pendant tab for the casual speak document) corrects grammar, words heard wrong and slips in the logic right on the page. Paragraphs, spacing, pictures and formatted text stay as they are, and the earlier wording is kept under Versions.

Casual speak can be on for every device, only for Nabu, or only for the pendant: the two buttons beside it in the Pendant tab, or the widget's right-click menu. A device it is off for types as usual.

## StageFright

VidBox's icon lists what was said in StageFright's recordings. These entries are kept apart from the requests; a search over everything finds them too.

VidBox writes one Markdown file per recording to `%LOCALAPPDATA%\vidBox\pinenote-outbox`. PineLink sends it to Spark and removes it from the outbox once Spark has it. While Spark is away the files wait. The `id` in the file decides which entry it is: sent again it is not doubled, and words edited in PineNote are not written over. Deleting a video, or VidBox's own copy of the text, does not touch the entry.

## Media in the bar, and thumbnails

While something plays, the bar at the bottom has Previous, Play or Pause, Next, and the media of the open pages. Previous starts it over first when more than three seconds have played. The bar stays while what was paused can still be seen.

Pictures and films below an entry show a thumbnail. Two clicks on it, or on the tile beside the page, open the editor. Its **Thumbnail** side chooses the moment of a film (arrow keys go one frame, with Shift one second) and the part that is shown. **As It Was** lets PineNote choose again. The film in the text shows the chosen moment too. Two clicks on the word MEDIA fold the tiles into a line.

Spark makes the thumbnails with ffmpeg and keeps them in the table `file_looks`: `GET` and `POST /notebook/files/{id}/look`.

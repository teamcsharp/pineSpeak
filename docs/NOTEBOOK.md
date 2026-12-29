# Notebook and voice commands

Everything said through the pendant, Nabu or PineSpeak is kept in one searchable notebook on Spark.
Press the pendant's button three times, or triple-press Nabu, and it opens on the PC you used last. You can also open it from the PineLink tray icon (**Notebook...**), or at `http://10.89.1.246:8179/notebook` with a PineSpeak token.

The pendant needs firmware 1.0.4 for the third press, and only reports it while idle and in Bluetooth range. Its first two presses open Clipboard History, which closes again when the notebook opens. Double-pressing Nabu switches dictation mode on and off. The PineVoice speaker cannot do this: its firmware reports only the first press.

## Using the window

- **Left:** search, the special lists (Idea board, By project, General requests, Commands, Removed) and the days. Open a day to see its requests.
- **Middle:** the requests of the chosen day or list, with product icons. In a narrow window the ribbon scrolls with the mouse wheel or the arrows at its ends. The three icons beside its title add a page, sort by time or product, and show a single product: that one opens a grid of product icons, and then wears the icon you chose.
- **Right:** the page. Click and type to edit; it saves by itself. Earlier wording is under **Versions**.
- **Shift-click** selects a run of requests and **Ctrl-click** adds one. They open together, oldest first. **Copy text**, **Copy formatted** and **Copy Markdown** take all of them; **View > Titles** hides the headings; **File > Save as page** makes one new page and leaves the originals alone.

A request is an idea when it contains the word "idea" or follows an "add to idea board" command. Products are recognised by name. Both can be changed on the page, and a correction made by hand is kept.

**Play and folder buttons** are on every entry in the list and under the title of an open page. **Play** plays the original pendant recording. **Folder** opens Explorer on the note and its recording in `\\10.89.1.125\QuickSwap\PineSpeak`, where PineLink's library backup puts them within about a minute. That folder holds the plain words; formatting stays in the notebook. A page that is not there, such as one made by hand, is saved to `Downloads\PineSpeak` first and opened there. Nabu and Live Link keep only words, so their Play button is greyed out. The folder button needs the notebook opened from PineLink.

**Tags** go in the box under the title, separated by commas. To give a tag its own icon, type it and press **Ctrl+V** in that box with a picture, GIF or MP4 on the clipboard (or click the tag's button beside it). You can also drop a file on the box or button. A small window opens to move and zoom the square that becomes the icon. GIFs and videos stay animated: drag the ends of the bar to set the in and out points, up to 6 seconds apart, and choose **Loop** (start again) or **Bounce** (forwards, then backwards). Copying a GIF from a web page keeps only its first frame, so save it and copy the file instead.

A tag with an icon becomes a product: anything said that contains its name is marked with it, in the notebook, in Clipboard History and on the dictation pill, including what was said before. Click the tag's button to change or remove its icon later. A tag named like a built-in product replaces that product's icon. Desktops pick up changes within about 20 seconds.

**Right-click a page**, or several selected pages, for everything that can be done to it:

- **Add to New Notebook** makes a named notebook, listed on the left. Its pages also stay under their days. Add more with **Move or Copy...**; deleting a notebook keeps its pages.
- **Rename, Delete, Cut, Copy, Paste, Copy Link to Page.** Cut and paste moves pages to another place or day; copy and paste makes new pages and also puts the words on the clipboard. Pasting words from another program makes a page. Links open on any PC with PineLink.
- **Move or Copy...** to a day, notebook, the idea board or a product.
- **Make, Promote or Collapse Subpages** (two levels), and **Move Up / Down** within a day. Moving a page never changes the recorded time it was said.
- **Mark as Unread**, navigation pane width, and **Show Page Versions** (greyed out until a page has been edited).

**The ribbon:** **Home** has the clipboard, Format Painter, text formatting, styles, tags, Send Page and Dictate. The other tabs hold tables, pictures, links, drawings, page versions, spelling, word count, zoom, titles, printing and voice commands. The small arrow hides it; click a tab to bring it back.

- **Tags** mark a line: Ctrl+1 To Do, Ctrl+2 Important, up to Ctrl+6. Click a To Do box to tick it. **Find Tags** lists every tagged line.
- **Send Page** opens your email program with the page in it; nothing is sent until you send it.
- **Dictate** uses this PC's microphone and Spark's speech recognition, and types at the cursor. The audio is not kept. It needs the notebook opened from PineLink.
- **Sticky Notes** opens a page in a small window. **Draw** opens a drawing pad and adds the drawing as a picture; you cannot draw directly over text.

**Fonts** come from the shared folder `\\10.89.1.125\QuickSwap\Fonts`. Spark reads them and hands them to the window, so every computer sees the same list without installing anything. The list shows each name in its own font; type to find one. The first folder in `font_dirs` (`runtime/config.json`) that has files is used; by default that is `/mnt/gbox/quickswap-fonts`, where the share can be mounted, then Spark's own copy in `~/samples/Fonts`. New fonts appear within about 10 minutes. TTF, OTF and WOFF files are read; WOFF2, EOT and zips are not.

Fonts used on a page are copied into PineSpeak's own data (`data/fonts`), so the page still looks right if the folder is offline. **File > File with fonts** saves the open pages as one web page with fonts and pictures inside, for computers that have neither. Copied text and Markdown carry only the font's name. Some fonts' licences do not allow passing the font on; check before sharing such a file publicly.

After an update, an open notebook reloads itself once your edits are saved and you have not typed for 15 seconds, and returns to the same pages. Opened directly from Spark with a token, it asks you to refresh instead.

Icons are [IBM Carbon](https://github.com/carbon-design-system/carbon) (Apache-2.0), in one colour. Do not add emoji as icons.

Clicking the title of Clipboard History opens the Notebook too.

**Status bar**, along the bottom:

- **Left:** the latest thing that happened. Click it for the rolling activity log: what was heard, syncs, transcriptions, commands, connections, Spark's and this PC's PineLink messages, and what this window did. It shows the last 300 lines; choose 100 to 2000, filter, or copy. Keys and constant polling are left out.
- **Middle:** the day or page you are looking at.
- **Right:** an icon for the pendant, Nabu, PineVoice, Pine Box, PineCam, gBox, speech recognition and PineLink on this PC. Green is connected, yellow is partly working or still looking, a red dot is not connected, grey is not known. Click one for its details, its own log and what can be done: look for the pendant or fetch its recordings, switch Nabu's dictation mode, restart Home Assistant (which holds Nabu's and PineVoice's connections) or restart the Pine Box station. Restarts ask first. PineCam reconnects by itself.

**Deleting:** choose one or more entries (Shift-click for several), keep the mouse over the list and press **Delete**. After you confirm, the notes and their recordings are gone from PineSpeak for good. Spark keeps only an empty marker, so the pendant cannot sync them back. The QuickSwap backup never deletes, so copies already there stay, and so does a recording still on the pendant itself. **Move to Removed instead**, like the page's **Remove** button, only hides a page.

Spark must be allowed to write to the Clip service's recordings folder (`ReadWritePaths` in `pinespeak.service`) to remove the audio. Until then it says the files are still there, and tries again each time it starts.

Deleting an entry in Clipboard History removes its recording but keeps its notebook page.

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

Each request runs at most once and is never repeated after a restart. Commands that reach Spark late (over 5 minutes; 12 hours for radio topics) are kept but not run. Words spoken through Pine Box Desktop's own Live link microphone are kept, but do not run commands.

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
- `GET /notebook/activity` (`after`, `limit`), `/notebook/devices`, `/notebook/devices/{id}/log` (`lines`); `POST /notebook/devices/{id}/{action}` (needs write and device permission)
- `POST /notebook/delete` (`ids`): for good, with recordings; answers `deleted`, `kept` (with reasons) and `files_left`
- `POST /notebook/arrange` (`ids`, `copy`, `day`, `parent`, `anchor`, `side`), `/notebook/books`, `/notebook/books/{id}` (`name`, `add`, `drop`, `removed`), `/notebook/dictate` (base64 16 kHz mono 16-bit PCM); `GET /notebook/tags`
- `GET /notebook/pages/{id}/audio` (pendant recordings), `/notebook/pages/{id}/files`
- `GET /notebook/products` (`have`), `/notebook/products/{id}/original`; `POST /notebook/products` (`name`, `x`, `y`, `size`, `start`, `end`, `bounce`; the body is the picture, GIF or video), `/notebook/products/{id}/delete`
- `GET /notebook/fonts`, `/notebook/fonts/{id}`; `POST /notebook/packed` (`ids`, `titles`; read) returns a web page with its fonts inside
- `GET /commands`, `/commands/runs`, `/commands/targets/{id}/tools`; `POST /commands`, `/commands/preview`, `/commands/{id}`, `/commands/{id}/delete`
- MCP: `pinespeak_search_notebook`, `pinespeak_list_voice_commands`, `pinespeak_list_command_runs` (all read-only)
- `POST /nabu/notebook` (write and device) opens the notebook on the active PC

Browser check: `python scripts/notebook_smoke.py`, and again with `--ribbon` (needs Playwright; uses a temporary library).

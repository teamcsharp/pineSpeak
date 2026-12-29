# Notebook and voice commands

Everything said through the pendant, Nabu or PineSpeak is kept in one searchable notebook on Spark.
Press the pendant's button three times, or triple-press Nabu, and it opens on the PC you used last. You can also open it from the PineLink tray icon (**Notebook...**), or at `http://10.89.1.246:8179/notebook` with a PineSpeak token.

The pendant needs firmware 1.0.4 for the third press, and only reports it while idle and in Bluetooth range. Its first two presses open Clipboard History, which closes again when the notebook opens. Double-pressing Nabu switches dictation mode on and off. The PineVoice speaker cannot do this: its firmware reports only the first press.

## Using the window

- **Left:** search, the special lists (Idea board, By project, General requests, Commands, Removed) and the days. Open a day to see its requests.
- **Middle:** the requests of the chosen day or list, with product icons. Sort by time or by product.
- **Right:** the page. Click and type to edit; it saves by itself. Earlier wording is under **Versions**.
- **Shift-click** selects a run of requests and **Ctrl-click** adds one. They open together, oldest first. **Copy text**, **Copy formatted** and **Copy Markdown** take all of them; **Titles** hides the headings; **Save as page** makes one new page and leaves the originals alone.

A request is an idea when it contains the word "idea" or follows an "add to idea board" command. Products are recognised by name. Both can be changed on the page, and a correction made by hand is kept.

Removing a page only hides it. Deleting a recording from the library does not delete its page.

## Voice commands

A request that starts with a command phrase is carried out by Spark and is **not** typed or copied on the PC. The pill shows "Command heard", and the answer is in the notebook. Edit the phrases, add commands and try words safely (nothing is sent) under **Commands**.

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
- `GET /commands`, `/commands/runs`, `/commands/targets/{id}/tools`; `POST /commands`, `/commands/preview`, `/commands/{id}`, `/commands/{id}/delete`
- MCP: `pinespeak_search_notebook`, `pinespeak_list_voice_commands`, `pinespeak_list_command_runs` (all read-only)
- `POST /nabu/notebook` (write and device) opens the notebook on the active PC

Browser check: `python scripts/notebook_smoke.py` (needs Playwright; uses a temporary library).

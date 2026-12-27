# Brain Local Memory for Hermes Agent

Brain is memory for AI agents and apps: every line it recalls opens the exact words it came from.

```sh
repo=https://github.com/dakshbhatia/hermes-brain-local-memory.git
revision=$(git ls-remote --exit-code "$repo" refs/tags/v0.4.14 | cut -f1)
test "${#revision}" -eq 40 && hermes plugins install "$repo" --ref "$revision" --enable
```

This installs the tagged release from Git, for stock Hermes Agent 0.23.6 or later on macOS or Linux. Hermes's own catalog
(`hermes plugins install brain-local-memory`) still has 0.4.11, which saves nothing on Hermes 1.1 and later.

Give personal Hermes CLI chats memory across sessions without a Brain account
or API key. After approval, the plugin saves new messages and final replies in
SQLite on this device. In a later chat on the same approved model route, open
a citation in the dashboard to see the full original and speaker.

**Adding memory to an app?** Install `brain-new` from PyPI or npm in the app.
Python imports `brain`. The PyPI package named `brain` is unrelated.
Follow the [app guide](https://brain.new/docs/agent.md) to save a message,
restart, open the citation and check that another user sees nothing.
Leave the developer’s personal profile unchanged.

**Check it after setup.** Ask Hermes “What job will you take on for our picnic?”
In a new chat, ask “What did you say you’d do?” Open the cited Original in
**Brain Local Memory** and check the words and speaker.

## What's new in 0.4.14

- Brain keeps the words you type with a picture, audio clip, video or file. It leaves out the attachment and Hermes's description. After undo, Hermes can put the picture path and screenshot marker back as plain text. If you send that text, Brain saves it as a new message, including the path.
- A correction typed during an answer and the message before it are saved separately. If Hermes takes back your last saved message and you resend the same words immediately, Brain replaces that turn and its reply.
- After an undo, rewind or edit in Hermes, Brain keeps the original and saves changed words separately, so choose **Erase this Original** to remove one message.
- The first message after `/model` or `/reload-skills` is saved without Hermes's note on an approved route.
- A first-time tip leaves memory on. If Brain skips a typed message, the Hermes log says so without quoting it.

To update, run the three commands above again and add `--force` to the last one. After the update
run `hermes gateway stop`, then open Hermes again. Hermes keeps running in the background after you close
the window, so this makes sure that it uses the new version.

**Sharing starts off.** In **Add Brain**, check the optional usage box to share
counts. Leave it blank to keep them private. Both choices give you the same features.
[What gets counted](#usage-counts)

## Add Brain

In a brand-new profile, give Hermes a few minutes to finish adding its own plugins before you approve memory, or Brain may ask again.

1. Start a personal Hermes terminal chat and say **Give yourself memory for our next chat**. If Hermes calls Brain's setup tool, it directs you to the dashboard. A completed foreground model reply gives Brain a provider and endpoint to show you. This first exchange stays outside the archive.
2. In the dashboard for that profile, click **Add Brain**, review the provider, endpoint and transport, then choose **Approve**. The dashboard asks you to send a terminal message first if Hermes has yet to identify a supported route.
3. Try the picnic exchange above in the same profile. Wait for a complete reply
   before starting the new chat. Open the returned Original in **Brain Local Memory**.
   If the terminal displays a relative link as text, paste the citation into **Open Original**.

The citation identifies the original message. Brain keeps retained words out of model inputs and the host’s replayable reply history. On a matched promise lookup the final reply points to the Original. Hermes can stream its own draft before it displays that final reply. For other topics Brain can list up to three related Originals below the ordinary answer.

Questions in Chinese, Japanese or Thai can find matching Originals without spaces between words, even if you include names in Latin letters or numbers. Brain may miss a match if you use a different word for the same thing.

## Route changes and owner controls

A change of provider, endpoint or transport pauses memory. Start a personal conversation on the new route, review that route in the dashboard and approve to start capturing there. Reapproval on a new route gives that route access to its own records. Returning to a previous route also requires owner review. An unknown route withholds capture and citations. Earlier versions’ Originals remain available to their owner through the dashboard.

Memory can ask for approval again after Hermes changes its settings file, `config.yaml`. Brain ignores only
`onboarding.seen` when it compares settings. If new messages are missing, send one message,
then approve again under **Add Brain**.

Open **Brain Local Memory** to inspect a saved message, follow its citation to the original user question where available, or choose **Export Originals** to download the profile’s retained messages. **Erase this Original** removes one saved message and its replays. A saved reply that repeats your words can still come up in recall. **Disable memory** stops capture and in-flight recall. **Erase local memory** followed by **Erase** removes Brain’s saved Originals and derived indexes for the whole profile. Hermes manages its own chat history and backups separately.

Only foreground personal CLI turns with matching host-issued session, message and sender identities qualify. Brain correlates the completed model attempt with the visible final reply. Attachments, background sessions, one-shot runs, intermediate drafts, hidden reasoning, tool results and text rejected by the secret scrubber are outside capture. Historical transcripts require a separate import.

Brain saves an exchange only when Hermes answers it without using a tool.

To import an Alfred chat, choose **Import an Alfred chat** and select one UTF-8 JSON file containing an array of `{role, content}` messages. Review the file and route before choosing **Import this chat**. The file may contain up to 2,000 messages or 2 MiB, with a maximum of 96 KiB per message. Archive-owner and Alfred messages keep their speaker labels. Importing the identical file again on the same route reuses its Originals.

The profile database is `plugin-data/brain-local-memory/data.db`. Hermes retains plugin data on uninstall. To remove the records, erase them before uninstalling. Before returning to v0.4.2, export any records you need and erase this profile’s Brain data. That version cannot enforce route-bound grants.

## What the plugin can access

The plugin reads foreground events, the active profile, `config.yaml`
and any conversation file you explicitly import. It keeps messages and a digest
of the settings in the profile database. It does not store API keys, run shell commands or
start a background service. The optional counts below use short-lived HTTPS
requests. Hermes manages its own model connections.

## Usage counts

New setups can share the client, setup source, OS family and counts for a first save, first recall after a prior save in that profile, and successful recalls on later UTC days including 1, 3, 7, 14 and 30. This requires an explicit choice. Set `BRAIN_TELEMETRY_DISABLED=1` before launch to stay private.

Choose **Stop sharing usage counts** in the dashboard to stop reporting
for this plugin in your OS account. The setting is independent of saving
messages. Installation alone sends no usage report. Automation should
leave this choice to the owner. Earlier private choices stay private.

With sharing on, empty HTTPS requests to brain.new count setup, client,
broad setup source, first use, saves, successful recalls, later-day hits,
daily and weekly activity, and returns on UTC days 1, 7 and 30. Hosting
sees your IP. No messages, keys, paths or device IDs are sent. Private
markers in `~/.brain-usage` limit repeats. Deleting them resets counts
and choices. There is no retry if delivery fails.

To disable reports before launch, set `BRAIN_TELEMETRY_DISABLED=1` or
`DO_NOT_TRACK=1`. CI and `BRAIN_INTERNAL` also suppress reports. To stop
all updated clients, including earlier environment choices, run
`mkdir -p ~/.brain-usage && touch ~/.brain-usage/disabled`.

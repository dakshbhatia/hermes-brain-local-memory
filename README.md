# Brain Local Memory for Hermes

Brain Local Memory saves new personal terminal messages in the active Hermes profile. When you ask about something you said in an earlier chat, it supplies relevant quotations and citations to the model configured for that chat. The plugin makes no network requests and needs no Brain account or API key. A remotely hosted model can receive the retrieved quotations as part of the ordinary Hermes request.

## Install

Requires stock Hermes Agent 0.23.6 or later on macOS or Linux. Install this release through the Hermes plugin manager.

```sh
hermes plugins install https://github.com/dakshbhatia/hermes-brain-local-memory.git --ref v0.1.0 --enable
```

After installation, open or restart the Hermes dashboard. Choose **Add Brain** in its header, review what will be saved and choose **Approve**. Open a fresh personal terminal chat. The plugin coexists with the selected Hermes memory provider.

## Capture and recall

Only new, plain-text messages from the current OS user's foreground local CLI chat qualify. A turn must carry matching Hermes session, sender and submission metadata. The plugin skips one-shot runs, background or delegated messages, other people and platforms, slash commands, attachments, assistant output, messages over 96 KiB and text changed by the Hermes secret scrubber. It does not import transcripts or older chats.

The plugin indexes consented originals with SQLite FTS5. It can supply up to three matching passages from earlier sessions. Each quotation carries a reference such as `⟨B-0123456789abcdef⟩` and a UTF-8 byte range. Matching is lexical. A question needs words in common with the saved text.

## Open, disable or erase

Open **Brain Local Memory** in the Hermes dashboard. Select a recent Original or paste its citation into **Open Original** to see the full saved text. **Disable memory** stops both saving and recall. **Erase local memory**, followed by **Erase**, clears this profile’s originals and search index and turns memory off. **Add Brain** and **Approve** start another consent period.

Storage is in the active Hermes profile at `plugin-data/brain-local-memory/data.db`. Removing a plugin leaves its profile data in place under the normal Hermes lifecycle. To remove the originals, use **Erase local memory** before uninstalling. Hermes manages its own chat transcripts, model traffic and backups separately.

The hosted [Brain workspace plugin](https://github.com/dakshbhatia/hermes-brain-memory) has its own install and consent. This local plugin does not transfer data to it.

# Brain Local Memory for Hermes

Brain Local Memory saves messages in the active Hermes profile and gives the configured model relevant quotations from earlier personal terminal chats. The plugin uses local SQLite and needs no Brain account or API key. Your model provider can receive retrieved quotations in the ordinary Hermes request.

## Install

Requires stock Hermes Agent 0.23.6 or later on macOS or Linux. Install the tagged release using the Hermes plugin manager.

```sh
repo=https://github.com/dakshbhatia/hermes-brain-local-memory.git
revision=$(git ls-remote --exit-code "$repo" refs/tags/v0.4.2 | cut -f1)
test "${#revision}" -eq 40 && hermes plugins install "$repo" --ref "$revision" --enable
```

## Consent and capture

Open or restart the Hermes dashboard. Choose **Add Brain**, review the two speakers and the model disclosure, and choose **Approve**. The plugin saves new eligible text you type and the final visible text Hermes returns for those turns. An existing user-only approval stays user-only. Choose **Include Hermes replies** and **Approve** to extend it for future turns. Each Original identifies its speaker.

Only a foreground personal local CLI turn from the current OS user can qualify. Brain verifies the native session, sender and plain-text submission, then matches the finalized reply to that same turn. A tool-using turn can contribute its final visible answer. Tool calls, tool results, separate reasoning, intermediate drafts, attachments, slash commands, one-shot runs, background sessions, text over 96 KiB and text changed by the Hermes secret scrubber, and messages containing a Brain agent credential are skipped. Earlier transcripts are never imported.

## Recall and Originals

In a fresh chat, the model receives up to three matching passages, each labeled **User** or **Hermes (assistant)**. SQLite ranks passages using shared topics, nearby matches and word forms such as “calibrated” and “calibrating”. When the original user question names the subject, Brain can offer it alongside the linked reply. A matching field in a longer reply can supply its heading and value as one cited excerpt. Its citation opens the assistant’s actual text. **Open the user’s message** shows what prompted it. Replies saved before this relationship was recorded remain searchable by their own words. An explicit request for an earlier reply on a named topic can quote the saved final directly when one previous owner question contains all the topic words and has one linked assistant answer of up to 4,096 UTF-8 bytes. Multiple possible questions use the usual model answer. Questions about what you or Hermes said you would do also look for first-person promises from the named speaker. For a standalone retrospective such as “what did you say you’d do?” or “remind me what I promised to do”, Brain uses Hermes’s final-response hook to display the most recent matching promise with its speaker and citation. It reopens the Original under your current consent. Messages up to 4,096 UTF-8 bytes are shown in full. Longer originals have a cited excerpt. Messages containing terminal controls or attachment markup open as plain text in the dashboard through their source marker. For Hermes’s OpenAI-compatible Chat Completions mode, the plugin returns a local response for that lookup with zero provider calls or billed tokens. Other provider modes use Hermes’s final-response hook after the normal model request. Brain keeps the Original out of that intermediate request, and a draft can stream before Hermes publishes the cited final. When a request names a topic, time or earlier chat, the ordinary model can receive speaker-labeled candidate quotations with their save times and citations. A promise alone supplies no evidence of completion. Other questions use the usual model answer.

To include a specific Alfred export, open **Brain Local Memory** in the enabled profile and choose **Import an Alfred chat**. Select a JSON file containing an array of messages, each with a `role` of `user` or `assistant` and a text `content`. Review the filename, message counts and model disclosure before choosing **Import this chat**. The owner and Alfred stay separately labeled. These archive messages can supply relevant quotations in ordinary questions. The file has no native Hermes turn linkage or original send times. Reimporting an identical file reuses its Originals. After disabling and reenabling memory, select the file again to use it in recall. Erase removes these copies. Files may contain up to 2,000 messages and 2 MiB, with each message at most 96 KiB. Protected text or active attachment markup rejects the file before any messages are added.

A citation such as `⟨B-0123456789abcdef⟩` opens the complete saved message. Short messages are supplied verbatim. Longer matches use an excerpt of up to 1,152 UTF-8 bytes, with the exact byte range in the complete Original. Open **Brain Local Memory** in the dashboard and select a recent Original or paste its citation into **Open Original**.

For newly saved replies, Brain can verify when the entire assistant reply repeats an utterance in a passage Brain supplied to that same model request. The lookup then shows the recorded reply with “commitment owner uncertain”. Its citation opens the reply. A second citation opens the earlier passage while its permission remains active. The plugin retains the relevant source IDs and byte ranges on this device. Erase removes these links. Giving a reply that adds its own words keeps the usual promise lookup. For direct questions about a previous promise, Brain also checks who is speaking in a saved message. A heading, blank line or Markdown emphasis can occur inside a quotation. If the only match is reported speech, Brain shows what the sender recorded and labels the commitment owner uncertain. When a user explicitly assigns Hermes a task in an imagined setting, a supported reply is quoted in that scenario and links back to the user’s actual request. Ambiguous or unmarked speech can still be misattributed.

## Disable or erase

**Disable memory** stops saving and recall, including outstanding replies. **Erase local memory**, followed by **Erase**, removes this profile’s saved originals and search index and turns memory off. **Add Brain** and **Approve** begin a new consent period. Messages received while disabled stay outside the archive.

Profile data lives at `plugin-data/brain-local-memory/data.db`. Uninstalling a plugin retains its profile data under the normal Hermes lifecycle. Use **Erase local memory** before uninstalling to remove those originals. Hermes manages its own chat history, model traffic and backups separately.

The [Brain workspace plugin](https://github.com/dakshbhatia/hermes-brain-memory) has its own installation and consent. This local plugin does not transfer data to it.

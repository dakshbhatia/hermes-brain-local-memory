# Brain Local Memory for Hermes

Brain Local Memory saves messages in the active Hermes profile and gives the configured model relevant quotations from earlier personal terminal chats. The plugin uses local SQLite and needs no Brain account or API key. Your model provider can receive retrieved quotations in the ordinary Hermes request.

## Install

This source targets stock Hermes Agent 0.23.6 or later on macOS or Linux. To install a reviewed checkout into the active profile, use its absolute Git URL and pinned commit.

```sh
hermes plugins install "file://$PWD" --ref "$(git rev-parse HEAD)" --enable
```

The published v0.1.0 release saves only the user's messages. The following conversation-memory behavior is part of the v0.2.0 candidate.

## Consent and capture

Open or restart the Hermes dashboard. Choose **Add Brain**, review the two speakers and the model disclosure, and choose **Approve**. The plugin saves new eligible text you type and the final visible text Hermes returns for those turns. An existing user-only approval stays user-only. Choose **Include Hermes replies** and **Approve** to extend it for future turns. Each Original identifies its speaker.

Only a foreground personal local CLI turn from the current OS user can qualify. Brain verifies the native session, sender and plain-text submission, then matches the finalized reply to that same turn. A tool-using turn can contribute its final visible answer. Tool calls, tool results, separate reasoning, intermediate drafts, attachments, slash commands, one-shot runs, background sessions, text over 96 KiB and text changed by the Hermes secret scrubber are skipped. Earlier transcripts are never imported.

## Recall and Originals

In a fresh chat, the model receives up to three matching passages, each labeled **User** or **Hermes (assistant)**. SQLite FTS5 finds shared terms. Questions about what you or Hermes said you would do also look for first-person promises from the named speaker. A statement records what its speaker said. The model decides how to answer and cite it.

A citation such as `⟨B-0123456789abcdef⟩` opens the complete saved message. Short messages are supplied verbatim. Longer matches use an excerpt of up to 1,152 UTF-8 bytes, with the exact byte range in the complete Original. Open **Brain Local Memory** in the dashboard and select a recent Original or paste its citation into **Open Original**.

## Disable or erase

**Disable memory** stops saving and recall, including outstanding replies. **Erase local memory**, followed by **Erase**, removes this profile’s saved originals and search index and turns memory off. **Add Brain** and **Approve** begin a new consent period. Messages received while disabled stay outside the archive.

Profile data lives at `plugin-data/brain-local-memory/data.db`. Uninstalling a plugin retains its profile data under the normal Hermes lifecycle. Use **Erase local memory** before uninstalling to remove those originals. Hermes manages its own chat history, model traffic and backups separately.

The [Brain workspace plugin](https://github.com/dakshbhatia/hermes-brain-memory) has its own installation and consent. This local plugin does not transfer data to it.

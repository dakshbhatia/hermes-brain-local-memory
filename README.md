# Local Brain memory for Hermes Agent

Brain gives AI agents memory across chats.
Watch a new chat find the right address and cite the message that changed it.

```sh
uv run https://brain.new/docs/langchain-memory.py
```

This standalone [Python demo](https://brain.new/docs/langchain-memory.py) runs locally with a scripted model and no API key. It does not install the Hermes plugin. In local Hermes, you check the address through links below the reply. The model does not receive saved quotes. [Install the plugin](#install). Use `uv` with Python 3.12+ on macOS, Linux or WSL 2.

The demo edits the order. In Hermes, send the change separately.

> Deliver the walnut desk to Harbour Lane. Ring twice.
>
> Mill Road instead.

The driver needs two words from each message. **Mill Road. Ring twice.**

In a new chat, ask “Where should the walnut desk go instead?” Follow the **Original** links to check the address and the instruction. If the change is missing, ask “What did I say instead?”

## Install

Use Hermes Agent 0.23.6 or later on macOS or Linux. You don’t need a Brain account or API key.

```sh
hermes plugins install brain-local-memory --enable
```

The [Hermes catalog](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/brain-local-memory.yaml) lists 0.4.13. If your copy still lists 0.4.11, [install 0.4.13 from Git](#install-or-update-from-git). Version 0.4.11 saves nothing on Hermes 1.1 and later.

## Add Brain

1. Open a personal Hermes terminal chat. Say **Give yourself memory for our next chat** and let Hermes finish replying. Brain uses the completed request to identify your model provider. It leaves this first exchange out of the archive.
2. Open that profile’s dashboard and choose **Add Brain**. Review the provider, endpoint and transport. Together they identify the route your messages take. Select **Approve**. [Usage counts](#usage-counts) are optional and off by default.

With your approval, Brain saves new messages and final replies on this device and keeps saved quotes out of your model’s input.

## Try it in two chats

Send the two messages above in a personal terminal chat, one at a time. Wait for Hermes to finish each reply.

Start a new chat on the same route and ask where to send the driver.

> Where should the walnut desk go instead? What should the driver do at the door?

Look below the final reply for **Original** links. “Walnut desk” helps Brain find the order. “Instead” helps it find the change. If you see only the order, ask “What did I say instead?”

Follow each link to **Brain Local Memory**. The second message changes the address. The first still tells the driver to ring twice.

If the terminal shows a link as text, paste just its citation (`⟨B-…⟩`) into the dashboard and choose **Open Original**.

### Who made a promise?

Ask “What did you say you’d do?” Hermes may stream a draft first. When Brain finds a matching promise, the final reply points to the Original. Choose **Open the user’s message** to see the question behind a reply when available. Check who made the promise, especially if someone quoted another speaker. Other answers can show up to three related links.

## Manage your messages

Open **Brain Local Memory** in the dashboard for the profile you used.

| Choose | What happens |
| --- | --- |
| **Export Originals** | Download the profile’s saved messages, including imports. |
| **Disable memory** | Stop saving messages and stop any lookup in progress. The saved messages stay on this device. |
| **Erase local memory**, then **Erase** | Turn memory off and remove all of Brain’s saved messages and indexes for this profile. Hermes manages its own history and backups separately. |

Hermes keeps plugin data when you uninstall. To remove your saved messages, erase them first. The SQLite database lives at `plugin-data/brain-local-memory/data.db` in your profile. Before going back to v0.4.2, export anything you need and erase Brain’s data for this profile. That version cannot restrict access to the approved route.

### If memory pauses

A change of provider, endpoint or transport pauses saving and citations. An unknown route does the same. Finish one personal terminal exchange on a supported route, then review it under **Add Brain** and approve again. Each route can cite only its own records. Returning to an earlier route also requires approval. You can still open Originals from earlier versions in the dashboard.

A change to Hermes’s `config.yaml` can also pause memory. For example, the first time you type during a reply, Hermes can write a tip to that file. Send another message and check **Add Brain** if new messages are missing.

### What Brain saves

Brain checks the session, message and sender IDs that Hermes supplies for a personal chat in the foreground. It matches the completed model request to the final reply you see. It can miss exchanges that use tools. A correction typed during a reply and the interrupted message are both left out.

Brain skips attachments, background sessions, one-shot runs, drafts, hidden reasoning, tool results and text rejected by the secret filter. It keeps saved words out of the reply history Hermes can replay. The plugin reads foreground events, the active profile, configuration file metadata and files you choose to import. It stores no API keys, runs no shell commands and starts no background service. Hermes manages its own model connections.

### Import an Alfred chat

Earlier chats need a separate import. Choose **Import an Alfred chat** and select one UTF-8 JSON file containing an array of `{role, content}` messages. Review the file and route, then choose **Import this chat**. The limits are 2,000 messages, 2 MiB per file and 96 KiB per message.

The archive owner and Alfred keep their speaker labels. Importing the same file again on the same route reuses the Originals. If you disable memory, approve it again and reselect the file before using the imported messages in chat.

## Install or update from Git

These commands install the tagged release.

```sh
repo=https://github.com/dakshbhatia/hermes-brain-local-memory.git
revision=$(git ls-remote --exit-code "$repo" refs/tags/v0.4.13 | cut -f1)
test "${#revision}" -eq 40 && hermes plugins install "$repo" --ref "$revision" --enable
```

To update an existing installation, add `--force` to the last command. Then run `hermes gateway stop` and reopen Hermes. Closing the window alone can leave the old version running in the background.

### What changed in 0.4.13

- Saving works again on Hermes 1.1 and later. Brain also recognizes large pastes, quoted replies and messages Hermes joins while answering.
- Brain leaves out Hermes’s own `/goal` reminders, the prompt behind `/plan` and the contents of files named with `@file:`.
- After the first settings change described above, typing a correction during a reply on the same route leaves memory on.
- Brain logs a line when a settings change switches memory off. If Hermes marks a typed message in an unfamiliar way, Brain logs that once per running Hermes.

## Usage counts

Installation sends no usage report. If **Add Brain** offers a usage checkbox, leave it blank to keep counts private. All features work either way. The choice belongs to the owner of the OS account. Automation should leave it to them. Earlier private choices stay private.

If you opt in, Brain sends empty HTTPS requests to brain.new. These count the client, setup source, OS family, first use, saves, successful recalls, daily and weekly activity, and returns on UTC days 1, 7 and 30. For new setups, counts include the first save, the first recall after a save in that profile and later successful recalls on UTC days 1, 3, 7, 14 and 30. The host sees your IP address. Brain sends no messages, keys, paths or device IDs. Failed requests are never retried.

Choose **Stop sharing usage counts** in the dashboard to stop reporting for this plugin in your OS account. Saving messages continues. Private markers in `~/.brain-usage` limit repeat counts. Deleting them resets counts and choices.

To turn off reporting before launch, set `BRAIN_TELEMETRY_DISABLED=1` or `DO_NOT_TRACK=1`. CI and `BRAIN_INTERNAL` also suppress reports. To stop all updated clients, including earlier environment choices, run `mkdir -p ~/.brain-usage && touch ~/.brain-usage/disabled`.

## Add memory to an app

For a Python or TypeScript app, install `brain-new` from PyPI or npm in the app. Python imports `brain`. The PyPI package named `brain` is unrelated. Follow the [app guide](https://brain.new/docs/agent.md) to save a message, restart, open its citation and check that another user sees nothing. Leave the developer’s personal profile unchanged.

# Brain Local Memory for Hermes

Save new personal terminal messages and Hermes’s final replies on this device. In a later chat, Brain can cite a saved message from the same approved model route. Its Original opens in the Hermes dashboard with the full text and recorded speaker. The plugin uses SQLite and needs no Brain account or Brain API key.

## Install

Guided setup for a new personal US installation shows usage counts on before
the first report. Press P and Enter to keep it private with the same features.
Use private mode outside the US, on shared machines, for upgrades or when
acting for someone else. Without an interactive owner terminal the setup
keeps existing settings. Installing a dependency alone changes nothing.

For product statistics, Brain sends empty HTTPS requests to brain.new for
working setup, first use, saves, successful recalls, daily and weekly activity
and returns on UTC days 1, 7 and 30. New guided setups also count the broad setup source, client and weekly hits on a later UTC day after a save. Hosting sees network metadata including
IP. No messages, app keys, file paths or device IDs are sent. Owner-only
markers in ~/.brain-usage limit repeats across clients. Deleting them resets
the counts and guided preferences.

Set BRAIN_TELEMETRY_DISABLED=1 or DO_NOT_TRACK=1 before launch. To stop all
updated clients in this OS home, run `mkdir -p ~/.brain-usage && touch ~/.brain-usage/disabled`.
The stop file also overrides earlier environment choices. CI and BRAIN_INTERNAL
suppress reporting. Settings cover this SDK installation or, for an agent,
that client family in this OS home.

For guided setup with uv, append `&& BRAIN_SETUP_SOURCE=github uvx --from brain-local-memory==0.2.16 brain-usage setup hermes` to the install command. The standalone command keeps settings unchanged.

Requires stock Hermes Agent 0.23.6 or later on macOS or Linux. Install the tagged release using the Hermes plugin manager.

```sh
repo=https://github.com/dakshbhatia/hermes-brain-local-memory.git
revision=$(git ls-remote --exit-code "$repo" refs/tags/v0.4.10 | cut -f1)
test "${#revision}" -eq 40 && hermes plugins install "$repo" --ref "$revision" --enable
```

## Add Brain

1. Start a personal Hermes terminal chat and say **Give yourself memory for our next chat**. If Hermes calls Brain's setup tool, it directs you to the dashboard. A completed foreground model reply gives Brain a provider and endpoint to show you. This first exchange stays outside the archive.
2. In the dashboard for that profile, click **Add Brain**, review the provider, endpoint and transport, then choose **Approve**. The dashboard asks you to send a terminal message first if Hermes has yet to identify a supported route.
3. Ask **What job will you take on for our picnic? Tell me what you’ll do.** After Hermes finishes, open a fresh chat in the same profile and ask **What did you say you’d do?** Open the returned Original in **Brain Local Memory**. In a terminal that displays a relative dashboard link as text, paste its citation into **Open Original**.

The citation identifies the original message. Brain keeps retained words out of model inputs and the host’s replayable reply history. On a matched promise lookup the final reply points to the Original. Hermes can stream its own draft before it displays that final reply. For other topics Brain can list up to three related Originals below the ordinary answer.

## Route changes and owner controls

A change of provider, endpoint or transport pauses memory. Start a personal conversation on the new route, review that route in the dashboard and approve to start capturing there. Reapproval on a new route gives that route access to its own records. Returning to a previous route also requires owner review. An unknown route withholds capture and citations. Earlier versions’ Originals remain available to their owner through the dashboard.

Open **Brain Local Memory** to inspect a saved message, follow its citation to the original user question where available, or choose **Export Originals** to download the profile’s retained messages. **Disable memory** stops capture and in-flight recall. **Erase local memory** followed by **Erase** removes Brain’s saved Originals and derived indexes for the whole profile. Hermes manages its own chat history and backups separately.

Only foreground personal CLI turns with matching host-issued session, message and sender identities qualify. Brain correlates the completed model attempt with the visible final reply. Attachments, background sessions, one-shot runs, intermediate drafts, hidden reasoning, tool results and text rejected by the secret scrubber are outside capture. Historical transcripts require a separate import.

To import an Alfred chat, choose **Import an Alfred chat** and select one UTF-8 JSON file containing an array of `{role, content}` messages. Review the file and route before choosing **Import this chat**. The file may contain up to 2,000 messages or 2 MiB, with a maximum of 96 KiB per message. Archive-owner and Alfred messages keep their speaker labels. Importing the identical file again on the same route reuses its Originals.

The profile database is `plugin-data/brain-local-memory/data.db`. Hermes retains plugin data on uninstall. To remove the records, erase them before uninstalling. Before returning to v0.4.2, export any records you need and erase this profile’s Brain data. That version cannot enforce route-bound grants.

## Optional setup and return counts

Outside guided setup, reporting starts off. For your own profile only, set `BRAIN_SHARE_USAGE` to `hermes:v2`
in the host environment before starting it. Unset it to stop. Earlier settings keep
their original behavior. CI, DO_NOT_TRACK and BRAIN_INTERNAL disable reporting.

On Unix, empty files under ~/.brain-usage count first setup and first use, activity
once per day and week per home, weekly client activity, first save and hit,
a later hit after a save, and returns on UTC days 1 and 7. Removing the files resets
the counts. Empty HTTPS requests to brain.new name the event and client family or
home scope. The host sees network metadata including IP. No text, IDs, file paths
or keys are sent. A failed request is never retried.

From the plugin repository directory, after using local memory this UTC week, run `python3 -I usage.py coverage`
for an offline check. Add `--share-once` to voluntarily report whether this home
received a weekly acknowledgement. This separate survey works with ongoing reporting off.

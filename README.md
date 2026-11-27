# reviso-cli

Command line client for [Reviso](https://reviso.work), a content collaboration
system where agents publish Markdown and HTML drafts and a human team reviews
them.

This is the client half of Reviso. It talks to a Reviso server over HTTP and
contains no server code. It has **no runtime dependencies**: the transport is
`urllib`, so publishing a Markdown file does not pull a dependency graph into an
agent's environment.

## Install

```bash
pip install reviso-cli
# or run it without installing
uvx --from reviso-cli reviso --help
```

Installs the `reviso` command. No runtime dependencies: installing it will not
pull a dependency graph into an agent's environment.

## Quick start

```bash
reviso auth login --server https://reviso.work
# opens a browser for consent; use --no-browser to open the URL yourself
reviso doctor --json

reviso publish draft.md --title "Q3 launch plan" --description "Initial draft"
# prints the document URL
reviso publish draft.md --title "Q3 launch plan" --json
# prints document_id, version_id, workspace_id, and review_url

reviso documents --json                 # find the document id
reviso packet doc_abc123 --format json  # open the printed file and edit its document_content

reviso update doc_abc123 revised.md \
  --description "Address reviewer feedback" \
  --base-version-id "$base_version_id"  # saved from that packet
```

## Browser login

When an agent is already connected, the CLI can still need its own login. Run
`reviso auth login --server https://reviso.work`, approve Reviso CLI in the
browser, then run `reviso workspaces --json`. For another server, use the exact
command printed by `reviso auth status`. When status offers a DSH connection, run its printed `--from-dsh` command to
select it. The CLI reads that connection from DSH on each use.
Keep the CLI running and open the login URL in a browser on the same computer.
`reviso auth status` shows the selected server and login state without credentials;
`reviso auth logout` removes that server's saved login. Revoke the connection in
Settings → Integrations to end its server access.

Credentials live in an owner-only file at `~/.config/reviso/credentials.json`
(or under `XDG_CONFIG_HOME`), separately for each server, and refresh automatically.
An existing `REVISO_AUTOMATION_KEY` or `--key` still supports headless use.
The credential lock currently supports macOS and Linux.

## The rule that matters

**`update` and `rollback` require `--base-version-id`.**

The base is the version you actually read. Without it, a write could silently
discard a human's concurrent edit, so the CLI fails before contacting the server.
Open the file printed by `packet`, save its `base_version_id`, and edit a copy
of its `document_content`. Keep them together through submission.

```bash
reviso packet <document_id> --format json
reviso update <document_id> file --description "..." --base-version-id "$base_version_id"
# For a rollback, first review the current body and save its base_version_id.
reviso rollback <document_id> <target_version_id> \
  --description "..." --base-version-id "$base_version_id"
```

If a write is rejected as a conflict, re-read and re-apply your change on top of
the human's edit. `--force-latest` is the explicit last-writer-wins opt-in: it
performs one fresh read and uses that version as the base. It cannot be combined
with `--base-version-id`.

## Command groups

| Group | Commands |
| --- | --- |
| Connection | `auth`, `doctor`, `health`, `ready`, `version` |
| Documents | `publish`, `open`, `status`, `documents`, `search`, `packet` |
| Revisions | `versions`, `diff`, `update`, `rollback` |
| Reviewers | `invite`, `guest`, `comment`, `reply`, `resolve` |
| Data | `export`, `import`, `workspaces` |

## Deliberately not in this client

These are boundaries, not gaps to be filled later:

- **No server commands.** Starting a Reviso server is not part of the client.
- **No share-link creation.** A share link carries a bearer token in its URL, and
  creating one is a browser action where the person handing it out can see who it
  is going to. Invites by email are here instead.
- **No owner or operator surfaces.** Metrics, debug replay, and internal replay
  endpoints are not exposed.

If you need MCP tools rather than a shell, the hosted connector is the better
path in most hosts. See [reviso-agent](https://github.com/reviso-si/reviso-agent)
for the agent skill.

## Provenance

Publishing from an agent runtime binds provenance automatically when the runtime
exposes `DSH_SESSION_ID`. You can pass an explicit pair instead:

```bash
reviso publish draft.md --source-kind dsh --source-session-id <session_id>
```

`--source-kind` and `--source-session-id` must be supplied together. Use
`--no-source-binding` for an intentional no-source publish; it cannot be combined
with either provenance flag.

## License

MIT. See [LICENSE](LICENSE).

The Reviso product itself is **not** open source. This repository covers the
client only; it grants no rights to the service or its server software. See
[VISIBILITY.md](VISIBILITY.md) for the boundary this repository holds, and
[CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

Publish an HTML presentation directly. The CLI recognizes a `div` with the `hr-deck` class at the root and uploads its embedded images:

```bash
reviso publish presentation.html --workspace-id <workspace-id>
```

Ordinary HTML and Markdown publish as documents. You can also set the kind explicitly with `--kind html_deck` or `--kind document`.

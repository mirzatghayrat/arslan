# v0.1.66 release notes (draft)

Every lane appends its user-facing lines here, in plain English, one per change, with its PR. The release step turns
this into `docs/releases/v0.1.66.md`.

### If you're upgrading

- Going back from 0.1.66 to 0.1.65 needs the backup Arslan makes when it upgrades; going back from beta.2 to beta.1
  does not. That backup is in `~/Library/Application Support/Arslan/backups/`, named `upgrade-from-schema-…zip`
  (Arslan keeps the latest three). Going back means restoring that backup and installing 0.1.65, with the same secret
  key. Installing 0.1.65 over the upgraded data is not a way back. The restore commands in `docs/RELIABILITY.md` need
  a copy of Arslan's source.

### Security fixes

- **Credential files reach the model only with their values hidden (#1113).** With your home folder (or a folder
  holding it) as the working folder, `read_file` returned `~/.npmrc`, `~/.netrc`, `~/.aws/credentials`, `~/.ssh/config`
  and the like whole, though the sandbox closes them to commands, and `search_files` found text in them. Now these
  files, and a project's `.env` and `.env.*` (which were refused), are shown with every value hidden except empty and
  true/false-style ones; a file that isn't recognisable settings (a key without an extension, an image), or is larger
  than 2 MB, shows only its name and size. A file such a file links to, or a hard link of one, is masked by its own name too (SECURITY.md
  lists what that misses). Search matches what
  is shown, and an edit that would touch a hidden value is refused. This applies to Arslan's file tools only: commands
  outside the sandbox (and, for a project's `.env`, any command) still print these files whole, and Arslan Hands can
  still show them, as before. Files named `*.key`, `*.pem`, `*.p12`,
  `*.pfx`, `id_rsa*`, `id_dsa*`, `id_ecdsa*` or `id_ed25519*` stay refused; other key files read as before (#1330).
  Under "Ask only when risky" and Full access, writing over an existing `.env` asks the card that says undo can't
  put it back. Shell startup files, launch agents
  and other AI tools' settings read whole, as before.
- A command in the sandbox could read the secrets Arslan's server process was given in its environment, such as its
  secret key and access token when a source install or the shell that started it sets them, off the running server;
  and git and gh, which Arslan runs for the changes view, were given them too. The server process now overwrites them
  in place as the first thing it does, before it starts any other program, so another process reads `x…` there, and
  no program it starts gets them. The app's own window process, and the server for a moment as it starts, still hold
  them; see Known issues (#1214).
- Outside the sandbox (a conversation allowed to run commands outside it, Full access, or the sandbox off), a delete
  through a link made earlier in the same line landed where the link pointed, with no card: `ln -s ~/Documents d &&
  rm -rf d/*` read as a delete inside the working folder. Such a line now asks, as a delete outside the working folder
  does. Found by the audit on v0.1.65 (#1109).
- With your home folder as the working folder, Arslan's file tools reached files its commands can't:
  - They could read and change Arslan's own keys and settings (`~/.arslan`, the signing backup, Arslan Hands'
    folder), under Full access with no card. They now refuse those in every mode, as the commands do.
  - They could write your credential and settings files (`~/.ssh/authorized_keys`, `~/.aws/credentials` and the
    like) after one card for the folder, or under Full access with no card. Each such write now asks on its own
    card, in every mode, as a command naming the file from your home folder does (#1131).
- A command that writes one of the files the sandbox closes as your secrets, named as a path from your home folder
  (`cp a ~/.cargo/credentials.toml`), now asks on its own card, as it already did for `~/.ssh` and the like.
  Before, some of them could be written that way outside the sandbox with no card (#1131). Other spellings and
  programs still can; see Known issues.
- Arslan now asks before changing another AI's instruction files in its own folder (`~/.claude/CLAUDE.md` and
  its skills, `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`), every time, Full access included. In a project folder
  they're ordinary files (#1131).
- Arslan's own browsers are driven through a control socket that can drive the browser and read its cookies. It was
  in a short folder in `/tmp`, where a command in the sandbox whose working folder held `/tmp`, or Arslan's own move to
  the Trash, could move it to a place a command run outside the sandbox could reach (#1154 closed only its first
  place, and only under Arslan's floor). It now lives in Arslan's own data, which commands in the sandbox, commands
  under Arslan's floor outside it, MCP servers and Python runs can't reach, and Arslan removes its name as soon as the
  browser is up and after every browser action. Only a program Arslan starts with no sandbox at all (an AppleScript or
  Shortcut you approve, a file you open, an MCP server you added yourself) could reach it in the moment before, and
  such a program can read the browser's profile anyway (#1156).
- Commands could read your Trash, so files you allowed Arslan to delete were still within reach, including ones from
  folders closed to commands (an old key removed from `~/.ssh`, for example), and with your home folder as the working
  folder they could also add to it. The Trash (`~/.Trash`, and every disk's `.Trashes`) is now closed to commands in
  the sandbox, plugin hooks, commands under Arslan's floor outside it, the MCP servers it installed and Python runs:
  they can't read, list, write, copy out of or run anything from it, and Arslan's `verify` refuses a project in the
  Trash or holding it. Not covered: Arslan's own file tools, a program you start yourself, what a command outside the
  sandbox opens with `open`, iCloud Drive's own Trash folders, and whether a name someone guesses is in the Trash
  (#1162).
- Undoing a turn, or allowing a delete outside the working folder, while a command was running or had left a process
  running, could move the wrong item: a process that swapped a folder at the right moment made Arslan move something
  other than what it checked, and that could be Arslan's whole data folder, its database and keys included. Earlier
  versions had the same race. Arslan now checks and moves each item through the folder it holds open, moves it once,
  and never moves anything back out of the Trash. If what lands in the Trash isn't what it checked, it tells you the
  name there instead (#1161).
- `verify` copied a project by path, so a process left running in your working folder could swap a folder in it for
  a link while the copy ran and get any folder the sandbox closes into the copy the test run reads: Arslan's own data
  and keys, `~/.ssh` and the Trash among them. The copy now goes by open folders, never following a link, and stops
  with nothing run if it reaches a folder or file the sandbox keeps closed, a folder you keep closed included (no leak
  in repeated races under the sandbox). And a
  project folder swapped for a link as the test run started let the test read where it pointed: other apps' private
  data (Mail, Messages, Signal, a password manager's data) and, when Arslan may not read your Desktop, Documents and
  Downloads, those folders; so could a folder above a project that wasn't directly in the working folder. The test run
  now reads its copy; a project in a folder Arslan keeps closed is also read by the path of the folder that was
  checked, never resolved again (#1172, #1182).
- With Desktop, Documents and Downloads off, a command could swap an active project's folder for a link and have
  Arslan reopen what it pointed to: those folders, or another app's data such as Messages; Arslan's window and
  `attach_file` followed it too, so a closed file could reach your iPhone. A project's folder is now recorded when you
  save the project and reopened only as that folder. A folder reached through a link, or one in Arslan's data, your
  keys or another app's data, is refused at the save with its real path shown. Found by the audit on v0.1.65 (#1193).
  If you're upgrading: a project whose folder you reached through a link (a Dropbox, Google Drive or OneDrive folder
  in your home folder is one) isn't reopened until you save it once with its real path, which Arslan shows you in the
  conversation and on the project's page; after restoring or migrating a Mac, a project in Desktop, Documents or
  Downloads needs one save.
- `verify` copied a project into the shared temp folder (`$TMPDIR/arslan-verify-*`), so while its tests ran, the
  commands of another working folder or another conversation, and processes such commands left running, could read the
  project's files there, those of a project in a folder closed to them included. The copy could stay after the run,
  readable: when Arslan was force-quit or crashed during it, or when the project's own tests stopped its removal; the
  tests could also leave processes running and link the project's files into the cache folder commands share. Every
  version since 0.1.64 did this. Each `verify` run now gets a folder of its own that every other command is closed out
  of, for the copy, its temporary files and its cache; its process group is ended when it ends, however it ends (a
  process the tests move to a session of their own isn't: it keeps the run's sandbox, and its folder goes at the next
  start), and its folder is removed. If something there can't be removed, the result says so with its path, it stays
  closed, and Arslan removes it when it next starts. If you used 0.1.64, 0.1.65 or 0.1.66-beta.1, old
  `arslan-verify-*` folders may still be in your temporary folder: Arslan removes them when it starts, or closes them
  when it can't, once they haven't changed for six hours (an older Arslan may still be using a newer one), so it can
  take more than one start; it leaves alone anything it can't be sure is one of them (#1188).

- In 0.1.65, Arslan's check of git hooks and settings after a command could move your own files into its quarantine
  folder (a hooks folder swapped for a link at the right moment, a `core.hooksPath` the command pointed at `~/.ssh`,
  an included file such as `~/.pypirc` the command made git read), could leave a planted hook live (in a hooks folder
  two repositories reach, in a repository git didn't answer for, on another disk), and could write a setting it put
  back into a folder swapped for a link. This version no longer runs that check (see "Arslan no longer checks git
  around every command" under Changes), so none of these happens (#1161, #1174, #1187, #1266).
- Every command in the sandbox could read and write what other conversations' commands kept in their temp folders,
  the server's own temp files, and the one download cache every command shared, so a command in one work folder could
  plant a package that a build in another work folder then installed. Each run's temp folder, the server's temp area
  and `verify`'s area are now closed to every other sandboxed process, and copies that keep a file's attributes
  (Python's `copy2` and `copytree`) work inside them. Each work folder has a download cache of its own, closed to
  commands in other folders; two conversations in the same work folder share it. The cost: each work folder's first
  install downloads again, and disk use grows with the number of work folders until a cache unused for 30 days is
  removed; a work folder on a USB stick, an SD card or a network share gets a fresh cache for each run, so every
  install there downloads. The first start after the update removes the old shared cache (#1190).
- After a Python run (`run_python`), Arslan's cleanup could change the permissions of a file of yours outside the
  run's folder: through a second name for that file (a hard link) the code left in the run's folder, with no race
  needed, or through a link put there at the right moment. The cleanup now changes nothing by path (#1225).
- While a sandboxed command ran in a work folder, it could replace a folder there with a link to a place Arslan keeps
  closed, and what Arslan read from it at that moment could come from the closed place: the file window, the task
  check (whose result is sent to the model) and the model's own listing (`list_dir`). Each now reads only the folder
  it opened and judged; the attach-file tool already refused a link on the way and now also judges the opened file
  again (#1195).

### Changes

- A command that leaves a process running (a dev server, `cmd &`) now says so on its step: which process, by its
  command and pid, and what you can do. Leave it if you wanted it to keep running, or end it in Activity Monitor by
  its PID; Arslan doesn't end the processes it tells you about. Only what that command started is listed, never what
  an earlier one's server starts later, unless a process copies a later command's marker on purpose. A command you
  stop isn't checked. A process that left the command's group isn't found when its environment can't be read (macOS
  hides it for its own programs, such as sh, bash, perl or sleep) or no longer carries the command's marker (cleared,
  or removed on purpose). If Arslan can't check, the step says that instead (#1194).
- `verify`'s test run reads a project's folder as the folder you saved, never where its path leads when it starts
  (#1193, #1182).
- A command that reads or changes the Trash itself (`ls ~/.Trash`, a script that moves files into it or empties it)
  now fails with "Operation not permitted", in the sandbox and under Arslan's floor outside it, and so does taking a
  file back out of the Trash by command, even after you click to allow it. Undo is unaffected. To look in, restore
  from or empty the Trash, use the Finder (#1162).
- Arslan no longer moves a delete outside the working folder to the Trash. A delete whose target it can see is outside
  the working folder, or is Arslan's own data, isn't run, in the sandbox or out: the step names each path, and you
  delete it yourself in the Finder or Terminal. A delete whose targets are all inside the working folder runs as any
  command there does; written with an absolute path (`rm -r /…/project/build`) it used to go to the Trash, and now it
  is deleted like the same command written relatively: undo takes it back where the checkpoint saved it (not
  `node_modules`, a virtual environment, build output, secret files, files over 50 MB on a disk that can't clone, or
  a folder past 20,000 files or 5 GB). Arslan reads the command as the shell splits it and each path as the Mac
  reaches it (`link/../x` is beside where the link points), so a cleanup inside the folder (`find . -name '*.pyc'
  -delete`, `rm -f x 2> /dev/null`, a script written with a heredoc) runs as before. In the sandbox, such a delete
  outside is refused too, where it used to show the sandbox's card. A delete whose targets can't be told from its words
  (a variable, a substitution, `xargs`, `cd -`) keeps its card, which says it's permanent, and under Full access it
  deletes as before. This is a rule about what Arslan runs, not a wall: a move into the Trash, a script's own delete or
  `git clean` aren't read as deletes (#1173, #1198).
- Undo saves a turn only on the disk Arslan's own data is on; when that disk is such a disk, undoing a turn can't take back a file
  there, and the undo sheet says "this disk has no Trash Arslan can use, so it can't be undone". Before, undo copied
  such a file to your home folder's Trash and deleted it. Nothing is ever copied between disks now (#1161).
- On the iPhone, Arslan's own reason for a step now shows as its own line, "Arslan says", under what Arslan read from
  the command. Phones on the current App Store build show no reason on these cards until the v0.1.66 iOS update, which
  ships with this release (#1089).
- The menu-bar island shows Arslan's reason on a command card as its own line, "Arslan says", under the command (#1098).
- The two one-time notes from v0.1.64 are gone (ASK1, #1069).
- A call refused before it ran now shows as a failed step (#1073).
- The card that asks to run a command outside the sandbox leads with what Arslan read from the command, and shows the
  whole command (#1080).
- Copies of the same memory now show as one row in Memory, and deleting it deletes every copy. Before, a copy Arslan
  had kept apart could stay after you deleted the one you saw (#1116).
- After you edit a memory, an older copy with the old wording may appear as its own row; delete it if it's wrong
  (#1116).
- In the sandbox, a delete after a `cd` to the working folder written as its full path (`cd <work folder> && rm -rf x`)
  no longer asks "deletes outside the working folder"; it reads like `cd sub` does. Not when the working folder is your
  home folder or holds it (#1109).
- Outside the sandbox, a delete reads as possibly outside the working folder whenever the same line could have changed
  where it lands: a link made earlier in the line, a `..` in a `cd`, a folder that isn't there, or any other command
  that isn't read-only. In a conversation allowed to run commands outside the sandbox, a line that both does something
  and deletes something asks every time, and that delete is permanent (#1109).
- Arslan is told only that a memory write was recorded. Anything that waits for you is in Memory › To sort (#1117).
- When Arslan edits a memory it names the way it is listed to Arslan (`[<id> vN]`), the edit now waits for you in
  Memory › To sort; before, it failed as an unknown memory (#1125).
- When Anthropic refuses requests carrying newer options (HTTP 403) but answers without them, Claude no longer fails
  every request. Arslan sends them again without those options. If it happens again in a later turn, begun after the
  first one ended, with no request carrying those options accepted in between, it keeps using its basic mode for that
  model and key, and says so once: old tool results then aren't cleared on Anthropic's side, so the standard limits
  apply. The cause can be the account or the network route. When a 403 persists, the error names the model, the usual
  causes (the account's or workspace's policy, the network's region, or an identity verification) and the provider's
  own message; a 404 says the account has no such model (#1120).
- With Claude on Anthropic's own API, a long file Arslan writes is no longer cut off at about 8,000 tokens and
  written again from the start, which cost time and money (#1132).
- Arslan can now look at a picture on your Mac when it opens one: a screenshot or photo goes to the model as an
  image instead of unreadable text, so comparing two screenshots no longer takes a dozen text-recognition steps.
  Other files that aren't text, such as a PDF or a zip, get a short note instead of their bytes (#1135).
- A command Arslan can't fully read (a script it runs, for example) now runs in the sandbox online with no card, but
  reaches only sites you approved on the internet: the package registries and GitHub, Settings › Sites, sites you
  named in the conversation, and sites you remembered. Any other site is refused, and you're asked about it after
  the run. Before, it ran offline, and went online only after a card when it asked for the network. It can also
  reach servers on this Mac, such as a dev server or a local database, except Arslan's own ports and a proxy set in
  System Settings; a local proxy that isn't set there is a known issue, below. When it ends, a background job it
  started in its own process group is stopped, and Arslan is told so (#1104, #1149).
- With a Secure Web Proxy (HTTPS) set on your Mac (Clash and the like), commands in the sandbox reach sites such as
  YouTube and Google when the Mac's own DNS gives wrong answers for them, as Tailscale's DNS or a polluted ISP resolver
  can. Arslan refused them as "local or non-public" because of the Mac's answer; on that path Arslan no longer judges
  the Mac's answer and leaves the name to the proxy. With only a Web Proxy (HTTP), a SOCKS proxy or an automatic (PAC)
  setup, commands still go direct and are judged as before. The trade-off: a name that really points into your local network, such as an intranet, VPN or
  tailnet name, is the system proxy's to stop on that path, not Arslan's (SECURITY.md) (#1148).
- Reports and HTML pages now come out as one compact page by default: a title, a line on scope and a table per
  finding. Ask for a designed report to get the full design; a `design.md` in your project, a report skill of your
  own, or telling Arslan once that you prefer designed reports changes the default (#1144).
- Arslan no longer checks git around every command. It used to record each repository's settings and hooks before a
  command in the sandbox, put changed settings back, move new hooks into a quarantine folder and rename a new `.git`
  aside; that took seconds per command in a work folder with many repositories (8.1 s with 290 repositories) and much
  longer after a command removed many. The sandbox still refuses writes to a repository's hooks and settings, as Claude
  Code's does; what it doesn't hold by name (a new repository, a bare repository's hooks and settings, a folder a
  setting points to, a `.git` file or `commondir` that sends git to another folder, an objects source (`alternates`),
  a submodule's hooks and settings deeper than one name, such as one added at `libs/foo`) is no longer looked at, as in
  Claude Code, and a notice for it is planned (#1244). Nothing is put back after a command, so a setting or hook you
  change yourself while a command runs stays as you left it. Under the "Let git update this repository's settings"
  card, the settings a command sets now stay as it set them, and the card says so; a config with a second name (a
  hard link) still keeps git from updating it (#1266, #1196, #1241).
  One case 0.1.66-beta.2 fixed is back, as in Claude Code: a sandboxed command can add a line to a repository's
  `.git/objects/info/alternates` that points into its run's temp folder. After your own `git gc`, the repository then
  relies on objects in that folder, and once Arslan removes the folder the repository is broken; Undo can't restore it
  (#1243). Before you run `git gc` in a repository Arslan has run commands in, check that
  `.git/objects/info/alternates` doesn't exist or holds only lines you added.

#### Behaviour changes in beta.4

- In a scheduled task's run, a command that actually reached the internet (`npm ci`, `pip install`) now counts as
  the run having read outside content, so the run's later commands go offline (#1299).
- A pasted picture's saved location is shown to the model on later turns, so it can still open the picture (#1300).
- When you undo a turn, its pictures stay on disk until the conversation is deleted (#1300).
- A regular backup that would go over its size limits leaves pictures out, and says so in the archive's manifest,
  instead of failing (#1300).
- After you switch from a local model to a cloud one, what tools returned in earlier turns of the conversation goes
  to the cloud provider with the rest of the conversation, as in mainstream agents (#1302).

### v0.1.66-beta.4: commands and the sandbox (#1303)

- Commands in the sandbox can write `/tmp` and `/var/tmp` again, as in Codex, so here-documents (`python3 - <<'PY'`)
  work from any folder. What that costs: a sandboxed command can permanently delete any file in `/tmp` or `/var/tmp`,
  another program's included, through the ordinary delete card, and can leave or replace files there that a program
  outside the sandbox reads later. A socket there can be removed but not connected to. `verify`, plugin hooks and Plan
  keep those folders closed.
- No sandboxed command can change your shell startup files (`~/.zshrc`, `~/.bashrc`, `~/.profile` and the like), your
  git config (`~/.gitconfig`, `~/.config/git`), fish's config or `~/.ssh`, even when the working folder is your home,
  as in Claude Code.
- Leaving the sandbox is per call, as in Claude Code: the card to run a command outside the sandbox no longer offers
  "In this conversation". Answers given before are kept but no longer used. `my_status` says when commands can leave
  the sandbox (never in a scheduled task's run or a sub-session).
- Under "Full access", a command Arslan can't read runs with no card, in the sandbox, even when the working folder is
  your home: what it can write there is what any command can (your shell startup and git config files are held, as
  above). If Arslan can't tell which folder that is, it still asks.
- HTTPS from Apple's `curl` and Python works in the sandbox, and a site the sandbox refused is named in the result,
  with the reason.

### Known issues

- A command that reaches a site through a local proxy without naming it in the command (for example a script that
  opens 127.0.0.1 itself, or `source env.sh && curl …` where env.sh sets a local proxy) is shown to the model as
  ordinary command output, not marked as web content (#1299).
- Data a command receives on a port it listens on (what `nc -l` prints, the request log of `python -m http.server`),
  and local services a tool reaches by default (`redis-cli` or `mongosh` with no host given), also come back to the model as
  ordinary command output, not marked as web content.
- A program that ignores the proxy settings Arslan gives a command, and reaches a local proxy on this Mac by a name
  rather than an address, isn't marked as web content either.
- Proxy settings a tool keeps in its own configuration aren't recognised either: a proxy in your `~/.curlrc` or set
  with `git config --global http.proxy`, npm's and pip's config variables, Java's `-Dhttp.proxyHost`, a `git config
  http.proxy` set in an earlier command, ssh's ProxyJump or ProxyCommand, and a curl config file read with `-K`. What
  such a command fetches comes back to the model as ordinary command output (#1304).
- The check that keeps a password out of what a tool is asked to do lets through a password written as an all-caps
  variable name with a digit (`$HUNTER22`), because it can't tell it from a real variable such as `$AWS_KEY2` (#1301).
- A command the model runs, in the sandbox, offline or online, can read the start-up environment and command-line
  arguments of most other programs running as you, and so any key passed that way: a key you gave an MCP server in
  its settings, or one you exported in a terminal (every program started from that terminal has it). It can put what
  it reads in its output, which the model sees, write it to a file in the work folder, or send it to a site it is
  allowed to reach. None of the sandbox rules we tried closes this (measured on macOS 27.2). This version closes it
  for Arslan's own server process (see Security fixes), with two gaps: the Arslan app's own window process keeps
  whatever it was started with (what a login session sets for every app, or the shell you opened it from), and while
  the server starts, for about two seconds in a source install and less in the app, a process already running can
  still read its keys. The MCP server part is planned for 0.1.67. Programs you start yourself stay readable in every
  version. Meanwhile, give MCP servers keys scoped to what they need, prefer servers that read their key from a file
  or the Keychain, and replace a key after running commands from content you don't trust (#1214).
- Opening a file in its app from Arslan's file window still goes by the file's path. A sandboxed command running in
  that work folder can replace a folder on the way with a link at that moment, and the app then opens what the link
  leads to, on your screen; nothing of it reaches the model, a provider or your iPhone. Arslan's own reads (the file
  window, the task check, `list_dir`, the attach-file tool) now read only what they checked (#1195).
- A command in the sandbox, or a process it leaves running, can write a git hook into a bare git repository in the
  work folder, and can change that repository's `core.sshCommand` setting, as with Claude Code's sandbox (see "Arslan
  no longer checks git around every command" under Changes). Nothing is said about the hook, and it runs later when
  you use git there yourself. Arslan tells you on the command's step when a command leaves a process running (not one
  that left the command's group when its environment can't be read, as for macOS's own programs such as sh, bash, perl
  or sleep, or no longer carries the command's marker). If a work folder holds a bare repository, look at its `hooks`
  folder and its `config` before you use git there after Arslan has run commands in that folder (#1194, #1244).
- #1195 and #1194 also affect 0.1.65, and #1214 is expected to; none has been measured on 0.1.64.
- Once a model refuses a picture in a turn, the rest of that turn's pictures, Hands screenshots included, go to it
  as the text this Mac reads off them. When the refusal says plainly that the model can't take pictures, Arslan
  remembers that until it restarts; otherwise the next turn sends pictures again (#1135).
- Outside the sandbox (Full access, a conversation allowed to run commands outside it, or the sandbox off), some
  commands can still write your credential files with no card, because Arslan reads how the command spells the
  path, not where it writes: `curl -o`, `tar -C`, `unzip -d` or `git clone` into `~/.aws`, `~/.netrc`,
  `~/.kube` and the like, a path relative to your home folder when it is the working folder (`cp a
  .aws/credentials`), a redirect to a path with a quoted part (`> ~/".aws"/credentials`), or one through `~/./` or
  `../`. In the sandbox these files stay closed. Arslan's file tools already ask for these files. The fix comes in a
  later version (#1140).
- Opening a file in an app goes around the file tools' rules. Once you've let Arslan use an app (TextEdit, say), it
  can open any file in that app with no further card, Arslan's own keys (`~/.arslan/secret_key`) and your
  `~/.ssh` files included, and then read it by looking at the window. Under Full access even the first card is
  skipped. The card that does ask names only the file, not its folder. Asking to open a file that isn't there
  also tells Arslan, with no card, whether any path on your Mac exists. A later version fixes how Arslan opens a file
  in an app. An app Arslan may use can also open files on its own (its Open dialog, its recent files, a link in a
  document), and what to do about that is still being designed (#1138). Meanwhile you can turn off "Let Arslan
  use Mac apps" in Settings › Arslan Hands — Mac apps, or add an app to "Also never touch" there.
- A command in the sandbox can reach any port on this Mac that a local program listens on, a local proxy included,
  as it can a local dev server. If you run a proxy that doesn't set itself as the Mac's proxy (Tor, `ssh -D`, a proxy app in TUN mode),
  a command can reach the internet through it, including sites Arslan would otherwise refuse after reading a web
  page, and a command Arslan can't fully read, which otherwise reaches only sites you approved, can reach any site
  through it with no card. Every command in the sandbox also reaches the other services listening on this Mac, such
  as a browser's remote-debugging port, Docker's API or a database. This holds in every mode but Plan, where commands run offline. Meanwhile, quit such a proxy while Arslan
  works, or set it as the Mac's proxy in System Settings (the port set there is closed to commands; a proxy app's
  other ports, and a proxy set only through an automatic proxy configuration file, are not). How to fix it
  is being decided (#1111).
- Outside the sandbox, `rsync --delete` into a folder outside the working folder deletes files there with no card
  that says so: under Full access with no card at all, and under "Ask only when risky" once the conversation may
  run commands outside the sandbox. In the sandbox it can't. A separate `mv` of files out of such a folder isn't
  read as a delete either. Meanwhile, keep such work in the sandbox, or use "Ask every step", where every command
  shows its card. How to fix it is being decided (#1114).
- In three rare cases, what Arslan is told about its own memory writes can depend on a memory of yours that it can't
  see, such as a sensitive copy of the same words. Arslan never receives the hidden memory's words or id; at most it
  can tell that something it can't see held back an earlier write of its own. The fix comes in a later version
  (#1245). The three cases:
  - Arslan writes something that contradicts a memory it wrote earlier, and that memory was held back: Arslan gets a
    new id instead of the earlier memory's id.
  - Arslan removes a memory it wrote that was held back: it is told the memory isn't in the set.
  - Arslan rewrites one of its notes into the same words as another note of its own that was held back: whether the
    write is accepted or refused depends on the hidden copy.
- On a Mac whose DNS gives wrong answers for sites such as YouTube (Tailscale's DNS, a polluted ISP resolver), Arslan's
  own browser and its web fetch and search can still refuse those sites as local, with a system proxy too. Only
  commands in the sandbox got this fix (#1148).
- In long tasks, rarely, a working note Arslan writes to itself, for example about saving its progress, can appear as
  part of its reply. When the task then stops at its limit, that note can be the whole reply. The fix comes in a
  later version (#1128).
- Each working folder now has a download cache of its own, closed to commands in other folders. In a race, a
  process left running by a command in a working folder can make that folder's next command able to write to a folder
  of its choosing: it has to remove the folder's cache and put a link in its place in the moment the command starts.
  Before this version every command shared one cache, which was easier to misuse. This version tells you on the step
  when a command leaves a process running (#1208) (#1236).
- After a Python run (`run_python`), the list of the files it made and their export as the run's downloads still read
  the run's folder by path. A process its code left running can replace a folder there with a link at that moment:
  the size of a file outside the run's folder can then reach the model through the file list, and its contents the
  run's downloads through the export, as before (#1231).
- A delete command whose target Arslan can't follow still gets the card that says the delete is permanent, as in
  0.1.65, and under Full access runs where it leads, outside the working folder too: a target with a variable in it
  (`rm -rf $HOME/x`), a delete run through `sh -c` or `bash -c`, and a few other forms of the shell. A delete Arslan
  can read that reaches outside the working folder is refused (#1219).
- If your working folder holds your Mac's per-user temp folder (the folder `$TMPDIR` names, under
  `/private/var/folders`), a command can rename that folder away and read what Arslan keeps there under the new name,
  its page previews included, then put a copy back; as in 0.1.65, where the same went through `/tmp`. Meanwhile,
  don't use a folder that holds it as a working folder (#1239).

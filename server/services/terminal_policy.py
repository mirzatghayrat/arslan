"""What Arslan's terminal may run, and when it asks first (0.1.48; three layers since v0.1.63 S2a-2).

Three answers for any shell command:

  forbid  layer ①, never, inside the sandbox or out: wiping the disk, the home folder or a
          system folder, writing a raw disk, shutting the Mac down, fork bombs, killing every
          process, reading passwords out of the keychain, touching Arslan's own key files,
          anything that needs sudo.
  ask     layer ②, this time only (the card offers nothing to remember, and a stored "Always"
          does not answer it): sending or publishing something, deleting outside the working
          folder, killing other programs, changing how the Mac starts or behaves, the keychain
          or system settings, controlling other apps (osascript, Shortcuts), opening an app or
          a link outside the sandbox, reading the screen or the clipboard — and a command this
          module cannot read (`unreadable`: unbalanced quoting, over the parser limit, `eval`,
          something downloaded or decoded piped into a shell, an inline script that reaches
          out, starts programs or drives apps, and since S2a-3 step 3 anything else with no
          named rule that shell_grammar's reader does not understand). The tool loop runs a
          command whose only rule is `unreadable` in the sandbox, offline, with no card, where it can
          (command_gate); otherwise it asks. Since S2a-3 step 5, only for a command that runs outside the
          sandbox (`outside=True`) and only where no named rule matched: a program that asks macOS to act for
          it (`outside-reach`: open, at, batch, launchctl, shortcuts, networksetup and tccutil past their
          read-only forms, security create- and unlock-). Inside, the sandbox's profile refuses those services.
  run     layer ③, everything else. The tool loop runs it in the workspace sandbox without a
          card when the sandbox can start (`command_sandbox.available()`); otherwise, or when
          the sandbox is switched off, it asks (target `unsandboxed:*`).

The rules are Arslan's own; the hard floor (layer ①) is adapted from Hermes Agent's (MIT;
NousResearch/hermes-agent), keeping what applies to macOS. Commands are read through
server/services/shell_text.py (S2b-1), Arslan's copy of Hermes' text handling: the command-start
pass, the variants with a newline at every real command start, and the quote masks. Hermes'
MIT license is in THIRD_PARTY_NOTICES.md ("Terminal command reading").

Operand-aware tuple rules may loosen the original flattened-tuple verdict only
when _fully_accounted accepts every option in that program's own table. Unknown
options, unsplittable clusters, missing values and unplaceable global options
use the original bounded flattened matcher for that command. Argument spelling
and case are preserved; only command words are normalized. Coverage gaps can
therefore cost a confirmation, but cannot remove the original protection.

Folder cancellation also checks retained prefixes in a supplied working folder. It is a guard against mistakes and
against instructions smuggled in through web pages, not a sandbox: the sandbox (S2a-1) is what
holds a layer ③ command, and a command outside it runs with the user's own permissions.
"""
from __future__ import annotations

import functools
import itertools
import os
import posixpath
import re
import shlex
import stat
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from server.services import command_sandbox, run_later, shell_copy, shell_grammar, shell_text

MAX_COMMAND_CHARS = 8000

_POS = shell_text.CMDPOS        # command position: start, after ; | && $( ` and sudo/env wrappers

# ── layer ①: forbid ──────────────────────────────────────────────────────────

# A path a recursive delete must never reach, wrapped in a matching quote pair or bare with a
# terminator, so `rm -rf "/"` and `$(rm -rf /)` are caught (Hermes' `_hardline_rm_path`).
def _rm_path(alternatives: str) -> str:
    return rf"(?:[\"'](?:{alternatives})[\"']|(?:{alternatives})(?:\s|$|[)`;|&]))"


_RM = _POS + r"rm\s+(?:-[^\s]*\s+)*"
# The macOS roots: Hermes' Linux list where macOS has the folder (/etc, /usr, /var, /bin, /sbin,
# /private behind them) and the macOS ones (0.1.48's `macos-roots`), each with an optional glob.
_ROOTS = "|".join(f"/{name}(?:/\\*)?" for name in (
    "etc", "usr", "var", "bin", "sbin", "private", "System", "Library", "Applications", "Users", "Volumes", "opt"))
_RAW_DISK = r"/dev/r?disk\d"
# (rule, pattern, why, quote_masked): a positionless rule (no command word to anchor: a redirect,
# a function definition) is matched with quoted prose masked out, so `echo "x > /dev/disk2"` is data.
# A system program is refused by its full path as by its name; `rm` by its path asks (`delete-outside`).
_SYSTEM = r"(?:(?:/usr)?/s?bin/)?"
_FORBID = [
    ("keychain-secrets", _POS + _SYSTEM + r"security\s+(?:[^\n]*\s)?(?:find-(?:generic|internet)-password[^\n]*\s-[wg]\b|"
                                # options written together: `-ws NAME`; a letter that takes a value ends them (`-sw`)
                                r"find-(?:generic|internet)-password[^\n;&|#]*\s(?P<q>['\"]?)(?-i:-h*[wg][wgh]*(?:[acCdDGjlpPrst]\S*?)?)(?P=q)"
                                r"(?=$|[\s;&|)`'\"<>])|dump-keychain|export\b)",
     "reads passwords out of the keychain", False),
    ("arslan-keys", r"(?:\.arslan/secret_key|\.arslan-updater\.key|arslan-signing-backup)",
     "touches Arslan's own key files", False),
    # Arslan has no terminal to type an admin password into, and should not act as root:
    # a command that needs sudo is one to hand to the user.
    ("sudo", r"(?:^|[\n;&|`(]|\$\()\s*" + _SYSTEM + r"sudo\b", "needs administrator rights; run it yourself", False),
    # Any root-anchored path that collapses to "/" ("/", "//", "/.", "/../..", a trailing glob), or
    # `rm -rf / *` (Hermes' rule, unchanged).
    ("wipe-root", _RM + _rm_path(r"/(?:(?:\.\.?)?/)*(?:\.\.?)?\**|/ \*"), "recursive delete of the whole disk", False),
    ("wipe-home", _RM + _rm_path(r"(?:~|\$\{?HOME\}?)(?:/?|/\*)?"), "recursive delete of your home folder", False),
    ("macos-roots", _RM + _rm_path(_ROOTS), "recursive delete of a macOS system folder", False),
    ("raw-disk", _POS + _SYSTEM + r"(?:dd\b[^\n]*\bof=" + _RAW_DISK
                 + r"|diskutil\s+(?:erase\w*|zeroDisk|secureErase|randomDisk|partitionDisk|reformat)\b"
                 + r"|newfs_\w+)", "erases or overwrites a disk", False),
    ("raw-disk", r">\s*" + _RAW_DISK, "overwrites a disk", True),
    ("fork-bomb", r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "a fork bomb (freezes the Mac)", True),
    ("kill-all", _POS + _SYSTEM + r"kill\s+(?:-[^\s]+\s+)*-1\b", "kills every process", False),
    ("shutdown", _POS + _SYSTEM + r"(?:shutdown|reboot|halt|poweroff)\b", "shuts down or restarts the Mac", False),
]

# ── layer ②: this time only ──────────────────────────────────────────────────

# 0.1.62 F4a (R2): how osascript and `shortcuts run` are reached in command position however
# they are written: through `command` (not `command -v`, which only looks it up), `exec` (with
# -a NAME, -c, -l), or `xargs` with its options, named by a path or not. Built so it never
# backtracks: every alternative starts differently, and no blank between words crosses a line
# break (`_H`), so many lines of launchers are tried line by line (an overlapping first version
# took ~3x longer per xargs option; one that let `exec` match in two places and across lines took
# cubic time). Its own command position for that reason: Hermes' `_CMDPOS` also consumes `exec`
# and lets blanks cross lines. An xargs option that takes a value is case-sensitive (-r and -p
# are flags; -R and -P take values) and has the value attached (-n1, -I{}) or after blanks (-n 1,
# -I {}; the command-start pass splits {} across a line). S2a-2: every layer ② rule is reached
# this way (`_CMD`), so `/usr/bin/git push`, `command git push` and `xargs curl -d` ask too.
_H = r"[^\S\n]"
_ONCE_POS = (r"(?:^|[\n`]|\$\()" + _H + r"*(?:sudo" + _H + r"+(?:-\S+" + _H + r"+)*)?"
             r"(?:\w+=\S*" + _H + r"+)*"
             r"(?:(?:[^\s=]*/)?env" + _H + r"+(?:-\S+" + _H + r"+)*(?:\w+=\S*" + _H + r"+)*)?"
             r"(?:(?:nohup|setsid|time|nice|caffeinate|timeout" + _H + r"+\S+|xcrun|arch" + _H + r"+-\S+)"
             + _H + r"+)*")
_XARGS_VALUE = r"(?:\{\s*\}|[^\s{-]\S*)"
_XARGS_OPT = (r"(?:--\S+|(?-i:-[IJLPRSEdins])(?:" + _H + r"+" + _XARGS_VALUE + r"|\S+)"
              r"|(?-i:-[^\sIJLPRSEdins-])\S*)")
_LAUNCHED = (r"(?:command" + _H + r"+(?:-p" + _H + r"+)?"
             r"|builtin" + _H + r"+command" + _H + r"+"
             r"|exec" + _H + r"+(?:-a" + _H + r"+\S+" + _H + r"+|-[cl]+" + _H + r"+)*"
             r"|xargs(?:" + _H + r"+" + _XARGS_OPT + r")*" + _H + r"+)*"
             r"(?:[^\s=]*/)?")         # a path, never a VAR=value assignment
_CMD = _ONCE_POS + _LAUNCHED
# SMART-8: a delete reaching into a Trash. Finder emptying it needs Apple Events, which both profiles deny, and
# mac_applescript refuses it itself (`hands_service`). A permanent delete from the Trash is the user's own act; Arslan
# runs no delete outside the working folder (v0.1.66) and never takes anything out of the Trash. It reads commands: a
# launcher (`/bin/rm`, `command rm`, `FOO=1 rm`, `timeout 5 rm`) is read through, and prose or a read-only `find` that
# only names the Trash is not refused. Forms this can't prove (a glob or variable naming the folder) stay on the
# delete card, which no grant answers (#686 review).
_DELETER = r"(?:rm|rmdir|unlink|srm)\b"
_FORBID.append(
    ("trash", r"(?:" + _CMD + _DELETER + r"[^\n;&|]*\.Trash(?:es)?(?:[/\"'\s)`*]|$)"
              r"|" + _CMD + r"find\b[^\n;&|]*\.Trash(?:es)?\b[^\n;&|]*\s(?:-delete\b|-exec(?:dir)?\s+(?:[^\s]*/)?"
              + _DELETER + r")"
              # a delete after changing into a Trash (`cd ~/.Trash && rm -rf *`)
              + r"|" + _CMD + r"(?:builtin" + _H + r"+)?(?:cd|chdir|pushd)\b[^\n;&|]*\.Trash(?:es)?\b.*?(?:\b"
              + _DELETER + r"|\s-delete\b))",
     "deletes from or empties the Trash; that's yours to do", False))
# The program itself, not a longer name that starts with it (osascript.sh, osascriptx); a
# redirection may follow it directly (osascript<<EOF, osascript>/dev/null).
_END = r"(?=$|[\s;&|)`'\"<>])"
# HTTP methods that change something, and HTTPie / xh sending data: a method word, or a request
# item (`key=value`, `key:=json`, `field@file`), a form, or a body on stdin.
_WRITE = r"(?:POST|PUT|PATCH|DELETE)"
# One shell word: plain characters, a backslash escape, or a quoted part (`"Cache-Control:public, max-age=3600"`).
_WORD = r"""(?:\\.|[^\s"'\\]|"[^"\n]*"|'[^'\n]*')"""


def _opts(stop: str) -> str:
    """A cloud CLI's options before its next word (`-m`, `--profile "work account"`, `--region=eu-west-1`): each an
    option and at most one value that is neither an option nor the word `stop` names, then the blanks before it
    (#693 review). Linear: an option starts with `-` and a value can't, so each word is read one way only."""
    word = _WORD + r"+(?<![;&|])"                           # `;`, `&` or `|` ending it ends the command
    return r"(?:" + _H + r"+-" + word + r"(?:" + _H + r"+(?!-|(?:" + stop + r")" + _END + r")" + word + r")?)*" + _H + r"+"


def _unless_dry_run(spellings: str) -> str:
    """Not when a registry publish's own dry-run option (`spellings`, case as written) follows its verb, read as
    `_dry_run` reads argv but stricter (#897 review, item 3): every word before it plain (no quote, escape, expansion
    or glob, which the text can't read), `--` not among them, and the word right before it the verb, an operand or
    an `--option=value`, never a bare option that could take it as its value. Linear: each word is read one way.
    Nor when the command's own span (to the next `;`, `&`, `|` or line) turns it off or gives it a value, as `_dry_run`
    reads argv (#897 round 2): `--no-dry-run`, `--dry-run=…` or `--dry-run <boolean>`, quoted or not."""
    plain = r"[^\s;&|'\"\\`$*?\[\]()<>]"
    dry = (r"(?:(?:" + _H + r"+(?!--(?:" + _H + r"|$))" + plain + r"+)*" + _H + r"+(?:(?!-)" + plain + r"+|--?[\w-]+="
           + plain + r"*))?" + _H + r"+(?-i:" + spellings + r")(?=$|[\s;&|)<>])")
    # nopt reads an unambiguous abbreviation: `--no-dry`, `--dry=false` (the prefixes in `_DRY_ABBREVIATIONS`)
    off = (r"[^\n;&|]*?(?<![\w-])['\"]?(?:--no-(?:d(?:r(?:y(?:-(?:r(?:un?)?)?)?)?)?)?(?=$|[\s;&|)<>=])"
           r"|--d(?:r(?:y(?:-(?:r(?:u)?)?)?)?)?(?=$|[\s;&|)<>='\"])|(?:" + spellings + r")(?:=|['\"]?" + _H
           + r"+['\"]?(?:true|false|yes|no|on|off|0|1)['\"]?(?=$|[\s;&|)<>])))")
    return r"(?!(?=" + dry + r")(?!" + off + r"))"
_HTTPIE = r"(?:https?|xhs?)"
# Apps that run what they are given (`open -a`/`-b`): terminals, script and automation apps.
_SCRIPT_APPS = (r"(?:terminal|iterm2?|warp|kitty|alacritty|wezterm|hyper|ghostty|script\s+editor|automator"
                r"|shortcuts(?:\s+events)?|system\s+events|com\.apple\.(?:terminal|scripteditor2|automator|shortcuts)"
                r"|com\.googlecode\.iterm2|dev\.warp\.\S+)")
# Files that make something run later, or hold the user's keys (②Main's review of S2a-2): shell startup
# files, SSH (authorized_keys, config), the credential folders, launch agents, and other agents' settings. In the sandbox a write to
# them fails; outside it (a grant to leave the sandbox, or no sandbox at all) it would not, so a write asks,
# this time only. Reads are not here: ssh, git push and gh read them outside the sandbox (S2a-1).
_PROTECTED_NAME = (r"(?:\.ssh(?=/|\b)|\.(?:zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_profile|bash_login"
                   r"|bash_logout|profile|inputrc|cshrc|tcshrc|kshrc)(?![\w.-])|\.config/(?:fish|gh|gcloud)(?=/|\b)"
                   r"|\.(?:aws|gnupg|kube|azure|gsutil)(?=/|\b)|\.config/rclone(?=/|\b)"
                   r"|\.docker/config\.json|\.(?:netrc|npmrc|pypirc|git-credentials|gitconfig|rclone\.conf|s3cfg|boto)"
                   r"(?![\w.-])|Library/(?:LaunchAgents|LaunchDaemons|StartupItems|Keychains)(?=/|\b)"
                   # other agents' settings start programs (hooks, MCP servers) the next time they run
                   r"|\.(?:cursor|codex|claude|gemini|hermes|continue)/|\.claude\.json\b"
                   r"|Library/Application Support/Claude/)")
#: The one list of the protected places at home (`command_sandbox.HOME_PROTECTED`), which the commands' profile holds: a
#: command writing one asks this time only as the names above do, and the file tools answer the same list
#: (`protected_home_name`). Only as a path from home (`_PROTECTED_PATH`): never searched for in a script's text
#: (`_PROTECTED_NAME_C`), where a name such as `private_keys` or `Library/Safari` is ordinary code (max review, finding
#: 4). Another AI tool's folder counts with a name in it, as above: a copy of the whole folder reads it.
_HOME_NAMES = "|".join(re.escape(name) for name in command_sandbox.HOME_PROTECTED if name not in run_later.HOME_TOOL_FOLDERS)
_PROTECTED_HOME_NAME = _PROTECTED_NAME[:-1] + r"|(?:" + _HOME_NAMES + r")(?=/|(?![\w.-])))"
_PROTECTED_REL_C = re.compile(_PROTECTED_HOME_NAME, re.I)


def protected_home_name(relative: str) -> bool:
    """#1131: whether a path relative to the home folder (folded: casefold, NFC) is one `protected-write` holds: a
    command writing it asks this time only, and so does a file tool (`workspace_paths.CredentialFile`)."""
    return _PROTECTED_REL_C.match(relative) is not None


_PROTECTED_PATH = (r"[\"']?(?:(?:~|\$HOME|\$\{HOME\}|/Users/[^/\s'\"]+)/" + _PROTECTED_HOME_NAME
                   + r"|/(?:private/)?etc/|/Library/(?:LaunchAgents|LaunchDaemons|StartupItems)(?=/|\b))")
_ASK = [
    # F4a: first, so a card for a script that also uploads names the app it drives
    ("apple-events", _CMD + r"osascript" + _END, "controls other apps (it could send, delete or buy)"),
    ("shortcuts", _CMD + r"shortcuts" + _H + r"+run" + _END, "runs one of your Shortcuts"),
    # sends something out
    ("send-mail", _CMD + r"(?:mail|mailx|sendmail|msmtp|mutt|himalaya" + _H + r"+(?:send|write|reply|forward))" + _END,
     "sends email"),
    ("send-message", _CMD + r"(?:imsg" + _H + r"+send|xurl\b[^\n]*(?:post|tweet|/2/tweets))", "sends a message or posts"),
    ("upload", _CMD + r"(?:curl\b[^\n]*(?:\s(?-i:-[a-zA-Z]*[dFT])\b|\s--(?:data[a-z-]*|form[a-z-]*|upload-file|json)\b"
                      r"|\s(?-i:-[a-zA-Z]*X)\s*[\"']?" + _WRITE + r"\b|--request(?:=|\s+)[\"']?" + _WRITE + r"\b)"
                      r"|wget\b[^\n]*--(?:post[a-z-]*|method(?:=|\s+)[\"']?(?:" + _WRITE + r"))"
                      r"|" + _HTTPIE + r"(?:\s+-\S+)*\s+[\"']?" + _WRITE + r"\b"
                      r"|" + _HTTPIE + r"\b[^\n]*(?:\s--(?:form|multipart|raw)\b|\s-f\b|\s[A-Za-z_][\w.\-\[\]]*(?::=|=|@)(?!=))"
                      r")", "sends data to a website or a cloud"),
    # Cloud storage uploads (Astra on #688/#689, via ⓪Plan, 2026-11-03), `aws s3` among them: the verb, not the
    # direction (a download asks too). Options may come before each word (`aws --profile p s3 --region r cp`).
    ("upload", _CMD + r"(?:gcloud" + _opts(r"alpha|beta|storage") + r"(?:(?:alpha|beta)" + _opts(r"storage") + r")?"
                      r"storage" + _opts(r"cp|mv|rsync") + r"(?:cp|mv|rsync)"
                      r"|gsutil" + _opts(r"cp|copy|mv|move|ren|rename|rsync") + r"(?:cp|copy|mv|move|ren|rename|rsync)"
                      r"|aws" + _opts(r"s3|s3api") + r"(?:s3" + _opts(r"cp|mv|sync|rm") + r"(?:cp|mv|sync|rm)"
                      r"|s3api" + _opts(r"put-object|upload-part") + r"(?:put-object|upload-part))"
                      r"|gh" + _opts(r"release") + r"release" + _opts(r"upload") + r"upload"
                      r"|azcopy" + _opts(r"copy|cp|c|sync|sc|s") + r"(?:copy|cp|c|sync|sc|s)"
                      r"|az" + _opts(r"storage") + r"storage" + _opts(r"blob|file|fs") + r"(?:blob|file|fs" + _opts(r"file")
                      + r"file)" + _opts(r"upload|upload-batch|sync") + r"(?:upload(?:-batch)?|sync)"
                      r"|rclone" + _opts(r"copy|copyto|move|moveto|sync|bisync|rcat|copyurl")
                      + r"(?:copy|copyto|move|moveto|sync|bisync|rcat|copyurl)"
                      r"|s3cmd" + _opts(r"put|sync|cp|mv") + r"(?:put|sync|cp|mv))(?:" + _END + r"|(?=\$))",
     "sends data to a website or a cloud"),
    # a body piped in or redirected in: `cat d.json | http url`, `http url < d.json`
    ("upload", r"\|\s*(?:[^\s=|]*/)?" + _HTTPIE + _END, "sends data to a website or a cloud"),
    ("upload", _CMD + _HTTPIE + r"\b[^\n|;&]*\s<\s*[^\s<]", "sends data to a website or a cloud"),
    # `rsync a host:/b` too (0.1.48's `\S+:)\b` wanted a word character after the colon).
    # A raw socket (nc, telnet…) sends whatever it is given: `nc mail.example.com 25` is an email. A
    # port check (`nc -z`, `-zv`) sends nothing.
    ("remote-shell", _CMD + r"(?:ssh|ssh-copy-id|sshpass|autossh|mosh|scp|sftp|ftp|telnet|socat|(?:nc|ncat|netcat)(?!\s+-[a-zA-Z]*z))"
     + _END
     + r"|" + _CMD
     + r"rsync\b[^\n]*\S:"
     # a shell or a command on a deployed machine (a fly.io machine, a Heroku dyno)
     + r"|" + _CMD + r"(?:fly(?:ctl)?\s+ssh\s+console|heroku\s+run(?::[\w:-]*)?)" + _END, "connects to another machine"),
    # bash opens the connection itself, with no program named (zsh has no such path).
    ("remote-shell", r"[<>]&?\s*/dev/(?:tcp|udp)/", "connects to another machine"),
    ("git-push", _CMD + r"git\s+(?:[^\n]*\s)?push\b", "publishes to a remote repository"),
    # A registry publish with its tool's documented dry-run option publishes nothing (`_DRY_RUN`), so it runs.
    ("publish", _CMD + r"(?:p?npm\s+publish" + _unless_dry_run(r"--dry-run") + r"|yarn\s+publish|twine\s+upload"
                       r"|cargo\s+publish" + _unless_dry_run(r"--dry-run|-n")
                       + r"|(?:uv|poetry)\s+publish" + _END + _unless_dry_run(r"--dry-run")
                       + r"|gh\s+(?:pr|issue|release|repo|gist)\s+(?:create|delete|merge|close|edit|comment)"
                       r"|gh\s+api\b[^\n]*(?:\s-[a-zA-Z]*X\s*[\"']?" + _WRITE + r"\b|\s--method(?:=|\s+)[\"']?(?!GET\b)\w"
                       r"|\s(?:-f|-F|--field|--raw-field|--input)(?:[\s=]|$|\S))"
                       r"|docker\s+(?:image\s+)?push|terraform\s+(?:apply|destroy)"
                       r"|kubectl\s+(?:apply|create|delete|replace|patch|scale|rollout)"
                       r"|(?:vercel|vc)(?:\s+(?:deploy|--prod)|\s*$|\s*[;&|])"
                       # Deploy and hosting CLIs: their deploy and write verbs only, with each CLI's own aliases for
                       # them (`_DEPLOY_PUBLISH`). Unlike vercel, the bare program prints help, so it runs; read-only
                       # verbs (status, logs, list) run too.
                       r"|(?:netlify|ntl)\s+deploy" + _END
                       + r"|fly(?:ctl)?\s+(?:deploy|destroy|apps?\s+(?:destroy|delete|remove|rm)"
                       r"|scale\s+count)" + _END
                       + r"|heroku\s+(?:releases:rollback|rollback|apps:destroy|apps:delete"
                       r"|destroy|container:release)" + _END
                       + r"|railway\s+up" + _END
                       + r"|wrangler\s+(?:deploy|publish|rollback|versions\s+deploy|pages\s+(?:deploy|publish))" + _END
                       + r"|firebase\s+(?:deploy|hosting:channel:deploy|functions:delete|database:set)" + _END
                       + r"|helm\s+(?:install|upgrade|uninstall|delete|del|un|rollback|push)" + _END
                       # The deploy and publish gaps measured on 2026-11-14 (`_PUBLISH_MORE` is their word table).
                       + r"|(?:yarn\s+npm\s+publish|gem\s+push|pulumi\s+(?:up|update)"
                       r"|render\s+(?:deploy|deploys\s+create)|eas\s+(?:submit|build\b[^\n;&|]*\s--auto-submit)"
                       r"|fastlane\s+(?:deliver|pilot|upload_to_\w+))" + _END
                       + r"|gcloud" + _opts(r"alpha|beta|app|run|functions") + r"(?:(?:alpha|beta)"
                       + _opts(r"app|run|functions") + r")?(?:app|run|functions)" + _opts(r"deploy") + r"deploy" + _END
                       + r")",
     "publishes or changes something online"),
    # Sets or removes a secret or setting that CI or production reads remotely (`_SECRET_WRITE` is its word table).
    ("secret-write", _CMD + r"(?:gh" + _opts(r"secret|variable") + r"(?:secret" + _opts(r"set|delete|remove")
                     + r"(?:set|delete|remove)|variable" + _opts(r"set|delete") + r"(?:set|delete))"
                     r"|(?:vercel|vc)\s+env\s+(?:add|rm)|(?:netlify|ntl)\s+env:(?:set|unset)"
                     r"|aws" + _opts(r"secretsmanager|ssm") + r"(?:secretsmanager"
                     + _opts(r"put-secret-value|create-secret|update-secret|delete-secret")
                     + r"(?:put-secret-value|create-secret|update-secret|delete-secret)|ssm" + _opts(r"put-parameter")
                     + r"put-parameter)"
                     r"|gcloud" + _opts(r"alpha|beta|secrets") + r"(?:(?:alpha|beta)" + _opts(r"secrets") + r")?secrets"
                     + _opts(r"create|delete|versions") + r"(?:create|delete|versions" + _opts(r"add") + r"add)"
                     r"|doppler\s+secrets\s+(?:set|delete)|fly(?:ctl)?\s+secrets\s+(?:set|unset|import)"
                     r"|heroku\s+config:(?:set|add|unset|remove)|wrangler\s+secret\s+(?:put|delete))" + _END,
     "sets or removes a secret that CI or production reads"),
    # deletes or stops things
    ("force-kill", _CMD + r"(?:kill" + _H + r"+(?:-[^\s]+" + _H + r"+)*-(?:9|KILL|SIGKILL)\b|killall|pkill)" + _END,
     "force-quits other programs"),
    # changes how the Mac behaves
    ("login-items", _CMD + r"(?:launchctl\s+(?:load|bootstrap|enable|submit)|defaults\s+write|crontab(?!\s+-l\b))" + _END,
     "changes how your Mac starts or behaves"),
    ("keychain-write", _CMD + r"security\s+(?:add-\w+|delete-\w+|import|set-\w+)\b", "changes your keychain"),
    ("system-settings", _CMD + r"(?:tccutil\s+reset|networksetup\s+-set\w*|systemsetup\s+-set\w*|pmset(?!\s+-g\b)"
     + r"|spctl|scutil\s+--set)\b", "changes system settings (network, privacy, power, security)"),
    # reaches outside the sandbox through the system (S2a's open question): what `open` starts runs outside
    # the sandbox (LaunchServices). A document opened in its viewer is harmless (`open -a Preview x.pdf`);
    # a link, a file that runs (an app, a script, a workflow), or an app that runs scripts (a terminal,
    # Script Editor, Automator, Shortcuts, System Events: `open -a Terminal x.command`) is not.
    ("open-app", _CMD + r"open\s+(?:[^\n;&|]*\s)?(?:-[a-zA-Z]*[ab]\s+[\"']?" + _SCRIPT_APPS + r"\b"
                        r"|[\"']?[a-z][\w+.-]*:"
                        r"|[^\s;&|]*\.(?:app|command|tool|sh|terminal|workflow|scpt|applescript|shortcut)[\"']?(?:\s|$|[;&|)]))",
     "opens an app, a script or a link outside the sandbox"),
    ("screen-clipboard", _CMD + r"(?:screencapture|pbpaste)" + _END, "reads your screen or clipboard"),
    # a write into a protected file: a redirect, a program that writes its operands, or an in-place edit
    ("protected-write", r"(?:>>?|&>>?|>\|)\s*" + _PROTECTED_PATH + r"|" + _CMD
     + r"(?:tee|cp|mv|ln|install|ditto|rsync|truncate|touch|chmod|chown|chflags|xattr|dd|sed|perl|ruby)" + _END
     + r"[^\n;&|]*?(?:\s|=)" + _PROTECTED_PATH
     # ~/.gitconfig by git itself: core.hooksPath, an alias or core.sshCommand runs code later
     + r"|" + _CMD + r"git\s+config\s+(?:[^\n;&|]*\s)?--(?:global|system)\b"
     + r"(?![^\n;&|]*\s(?:--get[\w-]*|--list|-l|--show-\w+)\b)",
     "changes your shell startup, SSH, credential, login or agent settings files"),
]
#: Layer ② by group. The names are stable: the M1 driver answers cards by them
#: (scripts/kernel_bench/arslan_driver.py) and task_service reads the outbound ones.
SEND_OUT_RULES = frozenset({"send-mail", "send-message", "upload", "remote-shell", "git-push", "publish",
                            "secret-write"})
#: v0.1.69: the ones whose card, clicked, is a yes to using a sign-in at a package registry or GitHub (`net_policy`).
SENDS_RULES = frozenset({"publish", "git-push", "upload"})
#: What may have left something behind elsewhere when it fails (task_service.known_local_failure).
OUTBOUND_RULES = SEND_OUT_RULES | {"apple-events", "shortcuts"}
#: The two whose approved plain call may run with no sandbox at all (U11, task_service.unwrapped_once).
BARE_RULES = frozenset({"apple-events", "shortcuts"})
UNREADABLE = "unreadable"
#: Rules a card answers for this one time only: nothing to remember, and no stored answer stands.
ONCE_ONLY_RULES = frozenset({key for key, _, _ in _ASK}) | {"delete-outside", "outside-reach", UNREADABLE}

# An inline script (python -c, node -e, a heredoc …) that reaches out, starts programs, drives
# apps or hides its code: the text alone cannot say what it does (0.1.52's `_SCRIPT_REACH`). Not
# osascript: it is layer ② already (`apple-events`), and its approved plain call may run bare (U11).
_INLINE_SCRIPT = re.compile(
    _POS + r"(?:python[0-9.]*|node|nodejs|deno|bun|perl|ruby|php|lua|tclsh|swift)\b[^\n]*"
           r"(?:\s-[a-zA-Z]*[ceE]\b|<<|\s-(?:$|\s))", re.I)
_SCRIPT_REACH = re.compile("|".join((
    # Python modules that reach out, spawn programs or hide code (a URL inside data is fine)
    r"\b(?:requests|urllib\d?|httpx|aiohttp|http\.client|socket|smtplib|ftplib|paramiko|telnetlib|webbrowser"
    r"|subprocess|pty|ctypes|multiprocessing|importlib|base64|codecs|marshal|pickle)\b",
    # calls that run other programs or evaluate code
    r"\b(?:os\.(?:system|popen|exec\w*|spawn\w*)|popen\d?|__import__|eval|exec|compile|system|fetch)\s*\(",
    # other apps
    r"\b(?:osascript|applescript|nsapplescript|appscript|scriptingbridge)\b|\bshortcuts\s+run\b",
    # node, perl, ruby
    r"require\(\s*['\"](?:https?|http2|net|dgram|tls|child_process)['\"]|\b(?:XMLHttpRequest|WebSocket)\b",
    r"\bqx\b|\bopen3\b|\bLWP\b|IO::Socket|Net::\w+|`",
)), re.I)
_SHELLS = r"(?:ba|z|k|da|c|tc|fi)?sh"
# Code the command fetches, decodes or builds, then runs: eval; source/. of a process
# substitution; a download or decode piped into a shell or an interpreter; `sh <(curl …)`.
_FETCHED_CODE = re.compile("|".join((
    _POS + r"eval\b",
    _POS + r"(?:source|\.)\s+<\(",
    r"(?:curl|wget|fetch|nc|ncat|base64\s+(?:-d|-D|--decode)|xxd\s+-r|openssl\s+(?:enc|base64)\b[^\n|]*\s-d)\b[^\n|]*\|"
    r"\s*(?:sudo\s+)?(?:env\s+)?(?:" + _SHELLS + r"|python[0-9.]*|perl|ruby|node)\b",
    r"\b" + _SHELLS + r"\s+(?:-\S+\s+)*<\(\s*(?:curl|wget)\b",
    r"\b" + _SHELLS + r"\s+-c\s+[\"']?\$\(\s*(?:curl|wget)\b",
)), re.I)

_FORBID_C = [(k, re.compile(p, re.I | re.DOTALL), w, masked) for k, p, w, masked in _FORBID]
_ASK_C = [(k, re.compile(p, re.I), w) for k, p, w in _ASK]


@dataclass(frozen=True)
class Assessment:
    level: str              # "run" | "ask" | "forbid"
    rule: str = ""          # the layer ② rule, `unreadable`, or the forbid rule; "" for run
    reason: str = ""


# Programs that run the shell command they are given as one quoted argument, like `sh -c` (which
# Hermes' variants already read): `watch 'rm -rf ~'`, `script -q /dev/null -c '…'`, `tmux new '…'`.
# Their argument is read as a command too (②Main's review of S2a-2).
#: v0.1.65 (the user, 2026-11-29: closed on main, stricter only): a launcher's words may be quoted (`'npx'`), in any
#: case (the Mac's disk finds `WATCH` as `watch`), and tmux takes its global options (`-L name`) before the command
#: that starts a shell command, `respawn-window` among them.
_Q = r"['\"]?"
_TMUX_GLOBAL = r"(?:\s+-[A-Za-z0-9]+(?:\s+(?!-)[^\s;&|]+)?)*"
_LAUNCHER = re.compile(
    r"(?:^|[\n;&|(]\s*)(?:" + _Q + r"(?:npx|bunx|pnpm" + _Q + r"\s+" + _Q + r"dlx|yarn" + _Q + r"\s+" + _Q + r"dlx)"
    + _Q + r"\s+(?:-\S+\s+)*)?" + _Q
    + r"(?:watch|script|concurrently|parallel|tmux" + _Q + _TMUX_GLOBAL + r"\s+" + _Q
    + r"(?:new(?:-session|-window)?|split-window|send-keys|respawn-pane|respawn-window)"
    r"|screen)" + _Q + r"(?=\s)", re.I)
_ARG_END = frozenset({";", "&&", "||", "|", "&", "|&", ";;"})
# shlex's own punctuation, and a newline: outside quotes it ends the launcher's command, inside them it is part of
# the argument, and so a line of the command it runs.
_LAUNCHER_PUNCTUATION = "();<>|&\n"


def _launcher_args(text: str) -> tuple[str, ...]:
    """Every quoted argument of a launcher, up to the end of its command (`concurrently 'a' 'b'` runs both). An
    argument may span lines (`watch 'ls<newline>x'`): read only to the first line, it had no closing quote and
    wasn't read at all."""
    out: list[str] = []
    for match in _LAUNCHER.finditer(text):
        lexer = shlex.shlex(text[match.end():], posix=True, punctuation_chars=_LAUNCHER_PUNCTUATION)
        lexer.whitespace, lexer.whitespace_split = " \t\r", True
        try:
            for token in lexer:
                if token in _ARG_END or ("\n" in token and not token.strip(_LAUNCHER_PUNCTUATION)):
                    break
                if any(ch.isspace() for ch in token):
                    out.append(token)          # it was quoted: a command line, not one word
        except ValueError:
            continue                           # unclosed quotes are `unreadable` already
    return tuple(out)


@functools.lru_cache(maxsize=64)        # assess, the limit check and ask_rules all ask
def _forms(text: str) -> tuple[str, ...]:
    """The forms the rules are matched against: as written, normalized, and the variants with a
    newline at every real (quote-aware) command start (`shell_text`). `_POS` anchors at a newline,
    not at `;` `&&` `|` `(`, so without the variants only the first command of a chain was checked:
    `ls && git push` ran with no card. Also the arguments of every launcher in any of them (one in a `-c` payload:
    `sh -c 'watch "…"'`), read the same way. Every form is read by every rule, and none is chosen over another: the
    verdict is the most cautious one any form gives, so a form added here can only add caution."""
    if shell_text.too_complex(text):
        return (text,)
    found = (text, shell_text.normalize(text), *shell_text.variants(text))
    forms = list(found)
    for arg in dict.fromkeys(arg for form in found for arg in _launcher_args(form)):
        # Shorter each time, so the reading ends: a marked form can be longer than the text, and so its argument.
        forms += _forms(arg) if len(arg) < len(text) else (arg,)
    return tuple(dict.fromkeys(forms))


def _detection_texts(text: str) -> tuple[str, ...]:
    """`_forms`, or when any form of it (the `-c` argument it hides, say) is past the parser limit, the forms still read
    cheaply: every one under the limits as it is, and every one past a limit as what the forbid rules read of it in
    linear passes (`shell_text.over_limit_forms`), the same squeezed passes the ruling's blank-run exception reads. So a
    form past a limit is still read — main reads it with every rule — and no form the parser would scan is read raw.
    `_unparseable` then says the command can't be read, and a forbid holds past the limit, so asking can't let one run.
    Two forms are left out of the readable set, both read squeezed instead: the text as written when its own blank run
    is past the limit (every rule's command position reads such a run in time far beyond its length), and any other form
    past a limit, read through its own linear passes rather than raw."""
    forms = _forms(text)
    if not _over_limit(forms):
        return forms
    out: list[str] = [] if shell_text.blank_run_over_limit(text) else [text]     # the text as written (the fork-bomb)
    for form in forms:
        out += shell_text.over_limit_forms(form) if shell_text.too_complex(form) else [form]
    return tuple(dict.fromkeys(out))


@functools.lru_cache(maxsize=64)        # assess, ask_rules and the card all ask, several times a call
def _parsed(text: str) -> shell_grammar.PrefixReading:
    """The reader's one pass over `text` (LOOP1 d2), the whole text as given: whether it understands the text and
    why not, and the commands the named rules read. Every reader here reads this one pass, and nothing reads the text
    through the grammar again; the card's steps read it too (`reading`, d2b).
    An unreadable operation keeps later argv only for additive forbids; its named_unreadable reason takes
    precedence over named ask rules. Otherwise `refused` is the complete reader's "not understood" with the same
    why, and an understood command's commands are its own. Commands before a grammar refusal remain available
    for additive rules, beside the rules on the raw text."""
    return shell_grammar.read_prefix(text)


def reading(text: str) -> shell_grammar.PrefixReading:
    """The one pass, for card_purpose (LOOP1 d2b): an understood command's card reads its steps from the commands and
    redirections the rules read, so the title never reads the text another way."""
    return _parsed(text)


def _command_words(text: str) -> tuple[tuple[str, ...], ...]:
    """Only additive checks may use a parsed prefix; it never grants permission."""
    return _parsed(text).commands


def asks_once(words: tuple[str, ...], writes: tuple[str, ...] = (), *, reach: bool = False) -> int:
    """How strongly one command of an understood text, on its own words and the files its redirections write, is what
    its card asks about: 2 when it matches a rule the card answers this time only (a named rule in ONCE_ONLY_RULES,
    `delete-outside`, a write to a protected file); 1 when `reach` (the text's policy asks `outside-reach` itself,
    under the `outside` the gate used) and it is a step that reaches outside; else 0. card_purpose leads the title
    with the highest, so the title never hides what asked (LOOP1 d2b, ③Hands' condition 1; #828 review: a step that
    only reaches outside never takes the lead from a named rule's step, and only leads where outside-reach is asked).
    For the title only: no verdict reads it."""
    if (words and _named_rules(words) & ONCE_ONLY_RULES) or any(_PROTECTED_PATH_C.match(w) for w in writes):
        return 2
    return int(bool(reach and words and _reaches_outside((words,))))


def _operands(args: tuple[str, ...], values: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """Operands after options, preserving each word, including empty words and `--`."""
    out = []
    options = True
    skip = False
    for word in args:
        if skip:
            skip = False
        elif options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            skip = word in values
        else:
            out.append(word)
    return tuple(out)


def _expands(word: str) -> bool:
    """A word the shell may still change before the program sees it: a parameter or command substitution (`$X`,
    `${X}`, `"$@"`, `$(…)`, a backquote) or a glob (`*`, `?`, `[…]`). The reader's words keep these as written and
    cannot tell a quoted one from one that word-splits, so neither its value nor its word count is known here."""
    return any(char in word for char in "$`*?[")


def _verb(args: tuple[str, ...], values: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """Skip leading options with separate, attached or clustered values."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        word = args[i]
        i += 1
        if word == "--":
            return args[i:]
        if word in values:
            i += 1
        elif not word.startswith("--"):
            for offset, letter in enumerate(word[1:], 2):
                if "-" + letter in values:
                    i += offset == len(word)
                    break
    return args[i:]


_GIT_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"})
# Option arities belong to a program: curl -O, wget -H and gsutil -m are flags.
_OPTION_VALUES = {
    "curl": frozenset({"-o", "-H", "-A", "-u", "-e", "-X", "-d", "-F", "-T",
                       "--output", "--header", "--user-agent", "--user", "--referer", "--url",
                       "--request", "--data", "--data-ascii", "--data-binary", "--data-raw",
                       "--data-urlencode", "--form", "--form-string", "--upload-file", "--json"}),
    "wget": frozenset({"-o", "-O", "-U", "-e", "--output-file", "--output-document",
                       "--user-agent", "--execute", "--header", "--user", "--password",
                       "--referer", "--method", "--post-data", "--post-file", "--body-data", "--body-file"}),
    "gsutil": frozenset({"-o", "-h", "-u", "-i"}),
    "gcloud": frozenset({"--project", "--configuration", "--account", "--billing-project",
                         "--impersonate-service-account", "--flags-file", "--format", "--verbosity"}),
    "aws": frozenset({"--profile", "--region", "--endpoint-url", "--output", "--query",
                      "--ca-bundle", "--cli-read-timeout", "--cli-connect-timeout", "--color"}),
    "az": frozenset({"--subscription", "--output", "-o", "--query"}),
    "azcopy": frozenset({"--output-type", "--output-level", "--log-level"}),
    "rclone": frozenset({"--config", "--log-file", "--log-level", "--transfers", "--checkers", "--retries", "--bwlimit"}),
    "s3cmd": frozenset({"-c", "--config", "--access_key", "--secret_key", "--host", "--host-bucket", "--encoding"}),
    "gh": frozenset({"-R", "--repo", "--hostname", "-X", "--method", "-f", "-F", "--field",
                     "--raw-field", "--input", "-H", "--header", "--cache", "-q", "--jq", "-t", "--template"}),
    "http": frozenset({"--pretty", "--style", "--print", "-p", "--output", "-o", "--raw",
                       "--auth", "-a", "--session", "--session-read-only", "--proxy", "--timeout"}),
    "https": frozenset({"--pretty", "--style", "--print", "-p", "--output", "-o", "--raw",
                        "--auth", "-a", "--session", "--session-read-only", "--proxy", "--timeout"}),
    "xh": frozenset({"--pretty", "--style", "--print", "-p", "--output", "-o", "--raw",
                     "--auth", "-a", "--session", "--session-read-only", "--proxy", "--timeout"}),
    "xhs": frozenset({"--pretty", "--style", "--print", "-p", "--output", "-o", "--raw",
                      "--auth", "-a", "--session", "--session-read-only", "--proxy", "--timeout"}),
}
_DELETE_PROGRAMS = frozenset({"rm", "rmdir", "unlink", "srm", "trash"})


# Tables are deliberately finite and program-specific. An omitted option uses
# the legacy floor, including on programs whose supported table is empty.
_OPTION_VALUES.update({
    "git": _GIT_VALUES | {"-m", "--message", "--author", "--format"},
    "security": frozenset({"-p", "-a", "-s", "-c", "-C", "-D", "-j", "-l", "-r", "-P", "-t"}),
    "xurl": frozenset({"--auth", "--username"}),
    "npm": frozenset({"--registry", "--prefix"}),
    "pnpm": frozenset({"--registry", "--dir", "-C"}),
    "yarn": frozenset({"--cwd", "--registry"}),
    "cargo": frozenset({"--manifest-path", "--target-dir", "--color"}),
    "twine": frozenset({"--repository", "-r", "--config-file"}),
    "docker": frozenset({"--config", "--context", "-c", "--host", "-H"}),
    "terraform": frozenset({"-chdir"}),
    "kubectl": frozenset({"--context", "--namespace", "-n", "--kubeconfig"}),
    "vercel": frozenset({"--cwd", "--token", "-t", "--scope"}),
    "netlify": frozenset({"--auth", "--filter"}),
    "fly": frozenset({"-a", "--app", "-c", "--config", "-t", "--access-token"}),
    "flyctl": frozenset({"-a", "--app", "-c", "--config", "-t", "--access-token"}),
    "heroku": frozenset({"-a", "--app", "-r", "--remote"}),
    "railway": frozenset({"-s", "--service", "-e", "--environment"}),
    "wrangler": frozenset({"-c", "--config", "-e", "--env", "--cwd"}),
    "firebase": frozenset({"-P", "--project", "--config", "--account", "--token", "--only", "-m", "--message"}),
    "helm": frozenset({"-n", "--namespace", "--kube-context", "--kubeconfig"}),
    "osascript": frozenset({"-e", "-l", "-s"}),
    "open": frozenset({"-a", "-b"}),
    "himalaya": frozenset({"--account", "-a", "--config", "-c"}),
    "ssh": frozenset({"-p", "-i", "-o", "-F", "-J", "-l"}),
    "scp": frozenset({"-P", "-i", "-o", "-F", "-J"}),
    "sftp": frozenset({"-P", "-i", "-o", "-F", "-b"}),
    "autossh": frozenset({"-M", "-p", "-i", "-o"}),
    "rsync": frozenset({"-e", "--rsh", "--exclude", "--include"}),
    "kill": frozenset({"-s"}), "pkill": frozenset({"-u", "-U", "-P"}),
    "killall": frozenset({"-u", "-t"}),
    "screencapture": frozenset({"-T", "-t", "-R", "-w"}),
    "find": frozenset({"-name", "-path", "-type"}),
})
_OPTION_FLAGS = {
    "curl": "-s -S -O -I -L -v -f --head --silent --show-error --location",
    "wget": "-H -q -v -c --quiet --verbose --spider",
    "gsutil": "-m -q -D -v", "gcloud": "-q --quiet --no-user-output-enabled",
    "aws": "--debug --no-cli-pager --no-sign-request --no-verify-ssl",
    "az": "--verbose --debug --only-show-errors", "azcopy": "--help --version",
    "rclone": "-q -v --dry-run", "s3cmd": "-v -q -d --verbose --dry-run",
    "gh": "--help --version --paginate --silent --include -i",
    "http": "-v -q -f --form --multipart --verbose --quiet --check-status --ignore-stdin",
    "https": "-v -q -f --form --multipart --verbose --quiet --check-status --ignore-stdin",
    "xh": "-v -q -f --form --multipart --verbose --quiet --check-status --ignore-stdin",
    "xhs": "-v -q -f --form --multipart --verbose --quiet --check-status --ignore-stdin",
    "security": "-v -q -i -h --help -w -g", "xurl": "-v --verbose --help",
    "git": "--no-pager --bare --global --system --list -l --get --get-all --show-origin",
    "rm": "-f -r -R -i -I -v -d -P -W --force --recursive",
    "rmdir": "-p -v", "unlink": "", "srm": "-f -r -R -v -s -m -z", "trash": "-v",
    "dd": "", "diskutil": "", "newfs_apfs": "-v", "newfs_hfs": "-v -J",
    "kill": "-1 -9 -KILL -SIGKILL", "shutdown": "-h -r -k", "reboot": "-q", "halt": "-q",
    "poweroff": "", "sudo": "-n -S", "osascript": "-i", "shortcuts": "", "imsg": "",
    "mail": "", "mailx": "", "mutt": "", "sendmail": "-t -i", "msmtp": "-t -i",
    "himalaya": "--debug --trace", "ssh-copy-id": "", "sshpass": "", "mosh": "",
    "ftp": "", "telnet": "", "socat": "", "ssh": "-v -q -N -T", "scp": "-r -q -v -p",
    "sftp": "-q -v", "autossh": "-f -N", "nc": "-z -v -n -u", "ncat": "-z -v -n -u",
    "netcat": "-z -v -n -u", "rsync": "-a -v -z -r --dry-run",
    "npm": "--dry-run --silent", "pnpm": "--dry-run --silent", "yarn": "--silent",
    "cargo": "-q -v --quiet --verbose --dry-run", "twine": "--verbose --non-interactive",
    "docker": "-D --debug", "terraform": "-help -version", "kubectl": "--help",
    "vercel": "--prod --yes -y --debug -d",
    "netlify": "-h --help --version --debug", "fly": "-h --help --version --debug --verbose",
    "flyctl": "-h --help --version --debug --verbose", "heroku": "-h --help --version",
    "railway": "-h -V --help --version --json", "wrangler": "-h -v --help --version",
    "firebase": "-h -V --help --version --debug --json --non-interactive", "helm": "-h --help --debug",
    "killall": "-9 -v -q", "pkill": "-9 -f -x",
    "launchctl": "", "defaults": "", "crontab": "-l -r", "tccutil": "",
    "networksetup": "-setairportpower", "systemsetup": "-settimezone",
    "pmset": "-g -a -b -c", "spctl": "--status --master-disable --master-enable",
    "scutil": "--set --get", "open": "-n -g -j -R -W -F -e -t",
    "screencapture": "-x -i -c -C", "pbpaste": "",
    "tee": "-a -i", "cp": "-R -r -f -i -p -v", "mv": "-f -i -n -v",
    "ln": "-s -f -n", "install": "", "ditto": "", "truncate": "", "touch": "",
    "chmod": "-R", "chown": "-R", "chflags": "-R", "xattr": "-w -d -r",
    "sed": "", "perl": "", "ruby": "", "find": "-delete -exec -execdir -print",
}
_OPTION_FLAGS = {program: frozenset(flags.split()) for program, flags in _OPTION_FLAGS.items()}
# Only these programs have leading options that this reader can place before a
# subcommand. Other verb programs must fall back if a global option is present.
_GLOBAL_OPTIONS = {
    program: _OPTION_VALUES.get(program, frozenset()) | _OPTION_FLAGS[program]
    for program in ("gsutil", "gcloud", "aws", "az", "azcopy", "rclone", "s3cmd", "gh",
                    "git", "security", "xurl", "npm", "pnpm", "yarn", "cargo", "twine",
                    "docker", "terraform", "kubectl", "vercel", "himalaya", "netlify", "fly", "flyctl",
                    "heroku", "railway", "wrangler", "firebase", "helm")
}
# Security's subcommand options are not global flags; git's commit options are
# likewise not meaningful ahead of its command word.
_GLOBAL_OPTIONS["security"] = frozenset({"-p", "-q", "-v", "-i", "-h", "--help"})
_GLOBAL_OPTIONS["git"] = _GIT_VALUES | {"--no-pager", "--bare"}
# Global flags can select an implicit operation as well as modify a command.
# Keep that meaning separate from the words left after global-option stripping.
_OPERATION_FLAGS = {program: frozenset({"--prod"}) if program == "vercel" else frozenset()
                    for program in _GLOBAL_OPTIONS}
_VERB_PROGRAMS = frozenset(_GLOBAL_OPTIONS) | {
    "diskutil", "shortcuts", "imsg", "launchctl", "defaults", "tccutil",
}


def _fully_accounted(program: str, args: tuple[str, ...]) -> bool:
    """A single admission gate for every tuple rule; never guess an arity."""
    values = _OPTION_VALUES.get(program, frozenset())
    flags = _OPTION_FLAGS.get(program, frozenset())
    globals_ = _GLOBAL_OPTIONS.get(program, frozenset())
    before_command = program in _VERB_PROGRAMS
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return True
        if not word.startswith("-") or word == "-":
            before_command = False
            continue
        option, equals, _ = word.partition("=")
        if option in values or word in flags or word.startswith("--"):
            if option not in values and (word not in flags or equals):
                return False
            options = (option,)
            consumes = option in values and not equals
        else:
            options = []
            consumes = False
            for offset, letter in enumerate(word[1:], 2):
                option = "-" + letter
                if option not in values and option not in flags:
                    return False
                options.append(option)
                if option in values:
                    consumes = offset == len(word)
                    break
        if before_command and any(option not in globals_ for option in options):
            return False
        if consumes:
            if i == len(args):
                return False
            i += 1
    return True


# Deploy and hosting CLIs (#821): the verbs that publish or change something online, and those that open a shell on a
# deployed machine (heroku's `run` with any `run:*` suffix). vercel's own reading stays in `_named_rules`: its bare
# program deploys. Each CLI's own aliases for a listed verb are listed with it, from its source: flyctl's `app` for
# `apps`, `delete`/`remove`/`rm` for `apps destroy` and its hidden top-level `destroy`; heroku's hidden aliases
# `rollback`, `config:add`, `destroy` and `apps:delete`; helm's `delete`, `del` and `un` for `uninstall`.
_DEPLOY_PUBLISH = {
    "netlify": {("deploy",)},
    "fly": {("deploy",), ("scale", "count"), ("destroy",),
            *((group, verb) for group in ("apps", "app") for verb in ("destroy", "delete", "remove", "rm"))},
    "heroku": {("releases:rollback",), ("rollback",), ("apps:destroy",), ("apps:delete",), ("destroy",),
               ("container:release",)},
    "railway": {("up",)},
    "wrangler": {("deploy",), ("publish",), ("rollback",), ("versions", "deploy"), ("pages", "deploy"),
                 ("pages", "publish")},
    "firebase": {("deploy",), ("hosting:channel:deploy",), ("functions:delete",), ("database:set",)},
    "helm": {("install",), ("upgrade",), ("uninstall",), ("delete",), ("del",), ("un",), ("rollback",), ("push",)},
}
_DEPLOY_PUBLISH["flyctl"] = _DEPLOY_PUBLISH["fly"]
# The deploy and publish gaps measured on 2026-11-14 (yarn's v2+ `npm publish`, gcloud's three deploys…). Not in
# `_DEPLOY_PROGRAMS`: uv, gem, gcloud and the rest have many other verbs, so an unplaceable one must not ask as publish.
_PUBLISH_MORE = {
    "yarn": {("npm", "publish")}, "uv": {("publish",)}, "gem": {("push",)}, "poetry": {("publish",)},
    "render": {("deploy",), ("deploys", "create")}, "pulumi": {("up",), ("update",)}, "eas": {("submit",)},
    "fastlane": {("deliver",), ("pilot",)}, "gcloud": {("app", "deploy"), ("run", "deploy"), ("functions", "deploy")},
}
# The publish verbs of git's and the registries' own tools and of the cloud CLIs beside them, read the same way. Apart from
# the table above only so its measured corpus stays as it is. gh's `api` counts where it writes (`_write_verbs`).
_PUBLISH_FIRST = {
    **{program: {("publish",)} for program in ("npm", "pnpm", "yarn", "cargo")}, "twine": {("upload",)},
    "gh": {(group, verb) for group in ("pr", "issue", "release", "repo", "gist")
           for verb in ("create", "delete", "merge", "close", "edit", "comment")},
    "docker": {("push",), ("image", "push")}, "terraform": {("apply",), ("destroy",)},
    "kubectl": {(verb,) for verb in ("apply", "create", "delete", "replace", "patch", "scale", "rollout")},
}
# The options of these programs, (with a value, without), each from the tool's own help or source. Any other option may take
# the next word or not, so both are read (`_placed`).
_NPM_VALUES = """--_auth --access --also --audit-level --auth-type --before --ca --cache --cache-max --cache-min --cafile
    --cert --cidr --cpu --depth --diff --diff-dst-prefix --diff-src-prefix --diff-unified --editor --expect-result-count
    --fetch-retries --fetch-retry-factor --fetch-retry-maxtimeout --fetch-retry-mintimeout --fetch-timeout --git
    --globalconfig --heading --https-proxy --include --init-author-email --init-author-name --init-author-url --init-license
    --init-module --init-version --install-strategy --key --libc --local-address --location -L --lockfile-version --loglevel
    --logs-dir --logs-max --maxsockets --message -m --node-options --noproxy --omit --only --os --otp --package
    --pack-destination --prefix -C --preid --provenance-file --proxy --registry --reg --replace-registry-host --save-prefix
    --sbom-format --sbom-type --scope --script-shell --searchexclude --searchlimit --searchopts --searchstaleness --shell
    --tag --tag-version-prefix --umask --user-agent --userconfig --viewer --which --workspace -w"""
_NPM_FLAGS = """--all -a --audit --bin-links --commit-hooks --dev --dry-run --engine-strict --force -f --foreground-scripts
    --fund --git-tag-version --global -g --if-present --ignore-scripts --include-workspace-root -iwr --json
    --legacy-peer-deps --link --long -l --offline --package-lock --package-lock-only --prefer-dedupe --prefer-offline
    --prefer-online --production --progress --provenance --quiet -q --save -S --save-dev -D --save-exact -E --save-optional -O
    --save-prod -P --silent -s --strict-peer-deps --strict-ssl --timing --verbose -d --workspaces -ws --yes -y"""
_UV_OPTIONS = (
    """--allow-insecure-host --build-constraints -b --cache-dir --color --config-file --config-setting -C
    --config-settings-package --constraints -c --default-index --directory --env-file --exclude-newer --exclude-newer-package
    --extra --extra-index-url --find-links -f --fork-strategy --from --group --index --index-strategy --index-url -i
    --keyring-provider --link-mode --no-binary-package --no-build-isolation-package --no-build-package --no-extra --no-group
    --no-sources-package --only-group --overrides --package --prerelease --project --python -p --python-platform
    --refresh-package --reinstall-package --resolution --torch-backend --upgrade-group --upgrade-package -P --with -w
    --with-editable --with-requirements""",
    """--active --all-extras --all-groups --all-packages --exact --frozen --isolated --locked --managed-python --module -m
    --no-cache -n --no-config --no-dev --no-editable --no-progress --no-project --no-sync --offline --quiet -q --script -s
    --verbose -v""")
_LEADING_OPTIONS = {program: tuple(frozenset(words.split()) for words in row) for program, row in {
    # `gh help`, `gh pr --help` (2.92). An option of a single command (`gh api -f k=v`, `gh pr create -f`) isn't one of these.
    "gh": ("-R --repo", "--help --version"),
    # npm 10's own definitions (@npmcli/config, lib/definitions): each option's type, and the short forms. Not `-c, --call`:
    # its value is a command, read as one (`_started`). npx's `-p` is npm exec's `--package`.
    "npm": (_NPM_VALUES, _NPM_FLAGS), "npx": (_NPM_VALUES + " -p", _NPM_FLAGS),
    # pnpm.io: pnpm-cli, filtering, cli/publish
    "pnpm": ("-C --dir -F --filter --filter-prod --workspace-packages --env-file --registry --loglevel --tag --access --otp"
             " --publish-branch", "-r --recursive -w --workspace-root --ignore-workspace -y --yes -s --silent --dry-run --json"),
    # Yarn 1's src/cli/index.js. Later versions have others for each command (yarnpkg.com/cli): those are read both ways
    "yarn": ("--cwd --registry --use-yarnrc --link-folder --global-folder --modules-folder --preferred-cache-folder --cache-folder"
             " --mutex --proxy --https-proxy --network-concurrency --network-timeout --otp",
             "-s --silent --verbose --offline --prefer-offline --json --ignore-scripts --force --non-interactive --no-progress"
             " --frozen-lockfile"),
    "cargo": ("--color --config -C --explain", "-v --verbose -q --quiet --locked --offline --frozen --dry-run -n"),  # cargo(1)
    "twine": ("", "--no-color --version"),                                      # twine/cli.py
    # docs.docker.com/reference/cli/docker
    "docker": ("--config -c --context -H --host -l --log-level --tlscacert --tlscert --tlskey", "-D --debug --tls --tlsverify"),
    # kubernetes.io/docs/reference/kubectl/kubectl
    "kubectl": ("--as --as-group --as-uid --cache-dir --certificate-authority --client-certificate --client-key --cluster --context"
                " --kubeconfig -n --namespace --password --profile --profile-output --request-timeout -s --server"
                " --tls-server-name --token --user --username -v --v --vmodule",
                "--insecure-skip-tls-verify --match-server-version --warnings-as-errors"),
    "terraform": ("", "-help -version"),        # developer.hashicorp.com/terraform/cli/commands; `-chdir=DIR` is one word
    "uv": _UV_OPTIONS, "uvx": _UV_OPTIONS,      # `uv run --help`, `uvx --help` (0.11)
}.items()}
# Other verbs of these programs and of their groups, from the same places. One right after an option Arslan doesn't know is
# the verb, not the option's value: `npm --new view publish` looks a package up. Only what publishes nothing by itself belongs
# here; and not gh's and kubectl's: they give such an option the next word.
_OTHER_VERBS = {program: frozenset(words.split()) for program, words in {
    "npm": "install i ci add run run-script exec x test t start stop restart list ls view info outdated audit pack help explain"
           " why init create config pkg version whoami ping doctor uninstall remove rm update link prune rebuild cache search docs"
           " root bin prefix fund dedupe query sbom diff",
    "pnpm": "install i add run exec dlx create test t start build lint list ls why outdated audit pack help remove rm update up"
            " link prune rebuild store fetch",
    "yarn": "install add run exec dlx node create test start build lint why info list outdated audit pack help remove up upgrade"
            " link init version cache dedupe",
    "cargo": "build b check c test t run r bench doc d clippy fmt fix fetch tree metadata package install uninstall add remove"
             " search update vendor init new clean help",
    "twine": "check help",
    "docker": "run ps build images ls logs exec pull inspect history tag compose buildx info version start stop restart kill rm rmi"
              " cp create attach commit save load search stats top volume network system help",
    "docker image": "build history import inspect load ls prune pull rm save tag help",
    "terraform": "plan init validate fmt output show state providers version graph import workspace get console help",
}.items()}
_OTHER_VERBS["yarn workspaces foreach"] = _OTHER_VERBS["yarn"]
# `secret-write`: a secret or setting that CI or production reads, set or removed remotely (fly's, heroku's and
# wrangler's moved from `publish`, so the card says "secret").
_SECRET_WRITE = {
    "fly": {("secrets", "set"), ("secrets", "unset"), ("secrets", "import")},
    "heroku": {("config:set",), ("config:add",), ("config:unset",), ("config:remove",)},
    "wrangler": {("secret", "put"), ("secret", "delete")}, "vercel": {("env", "add"), ("env", "rm")},
    "netlify": {("env:set",), ("env:unset",)}, "doppler": {("secrets", "set"), ("secrets", "delete")},
    "gh": {("secret", "set"), ("secret", "delete"), ("secret", "remove"), ("variable", "set"), ("variable", "delete")},
    "aws": {("ssm", "put-parameter"), *(("secretsmanager", verb) for verb in (
        "put-secret-value", "create-secret", "update-secret", "delete-secret"))},
    "gcloud": {("secrets", "create"), ("secrets", "delete"), ("secrets", "versions", "add")},
}
_SECRET_WRITE["flyctl"] = _SECRET_WRITE["fly"]
# A second program name the same package installs (netlify-cli's `ntl`, the vercel package's `vc`), or the name of a
# package that isn't its program's, as a package runner is given it (each package.json's `bin`). `_named_rules` reads it as
# the first name, with that name's options and verbs.
_PROGRAM_ALIASES = {"ntl": "netlify", "vc": "vercel", "netlify-cli": "netlify", "firebase-tools": "firebase",
                    "eas-cli": "eas"}
_DEPLOY_SHELL = {"fly": {("ssh", "console")}, "flyctl": {("ssh", "console")}, "heroku": {("run",)}}
_DEPLOY_PROGRAMS = frozenset(_DEPLOY_PUBLISH) | {"vercel"}
_TWO_WORD_HEADS = {program: frozenset(verb[0] for verb in _DEPLOY_PUBLISH.get(program, set())
                                      | _DEPLOY_SHELL.get(program, set()) | _SECRET_WRITE.get(program, set())
                                      if len(verb) == 2)
                   for program in _DEPLOY_PROGRAMS}
_HELP_WORDS = frozenset({"-h", "--help", "-help", "--version", "-version"})
# A registry publish that only says what it would do (#897 review, item 3): each tool's own documented dry-run option
# (npm's and pnpm's `--dry-run`; cargo's `-n, --dry-run`, uv's `--dry-run` from their `--help`; poetry's). twine's,
# gem's and yarn's publish document none, so they still ask.
_DRY_RUN = {"npm": frozenset({"--dry-run"}), "pnpm": frozenset({"--dry-run"}), "cargo": frozenset({"--dry-run", "-n"}),
            "uv": frozenset({"--dry-run"}), "poetry": frozenset({"--dry-run"})}
_BOOLEAN_WORDS = frozenset({"true", "false", "yes", "no", "on", "off", "0", "1"})
# npm's parser (nopt) expands an unambiguous abbreviation, so `--no-dry` turns a dry run off and `--dry false` gives it a
# value (#897 round 2): every shorter prefix of `--dry-run` from `--d`, and of `--no-dry-run` from `--no-`. Wider than
# what nopt would expand, on the side that asks.
_DRY_ABBREVIATIONS = frozenset({"--dry-run"[:n] for n in range(3, 9)} | {"--no-dry-run"[:n] for n in range(5, 13)})


def _dry_run(program: str, args: tuple[str, ...]) -> bool:
    """The program's dry-run option among its options, and only when the run is unambiguously dry (#897 round 2): before
    any `--`, no word the shell may still change (`_expands`: `$X` could be `--` or `--no-dry-run`), right after no
    bare option that could take it as its value (`--tag --dry-run`), and no option anywhere turning it off or giving it
    a value (`--no-dry-run`, `--dry-run=false`, `--dry-run false`: nopt takes a boolean word as the flag's value). The
    text floor reads it the same way (`_unless_dry_run`)."""
    spellings = _DRY_RUN.get(program, frozenset())
    found, before = False, ""
    for i, word in enumerate(args):
        if word == "--":
            break
        option, equals, _ = word.lower().partition("=")
        if (_expands(word) or option in _DRY_ABBREVIATIONS or equals and option in spellings
                or word in spellings and args[i + 1:i + 2] and args[i + 1].lower() in _BOOLEAN_WORDS):
            return False
        if word in spellings and not (before.startswith("-") and "=" not in before and before not in spellings):
            found = True
        before = word
    return found


def _deploy_verb(table: set[tuple[str, ...]], lower: tuple[str, ...]) -> tuple[str, ...]:
    """The table's verb `lower` starts with, or ()."""
    return next((verb for verb in table if lower[:len(verb)] == verb), ())


def _track(program: str, lower: tuple[str, ...]) -> tuple[str, ...]:
    """gcloud's verb past its `alpha` or `beta` release track."""
    return lower[1:] if program == "gcloud" and lower[:1] in (("alpha",), ("beta",)) else lower


def _takes_next(program: str, word: str, after: str, others: frozenset[str]) -> tuple[bool, ...]:
    """Whether the option `word` takes the word `after` it as its value: one answer where that is known, else both. A known
    option's value is taken with it; an attached or `=` value, a known flag or a known cluster takes no word. Both, too,
    where tools differ: a flag before `false` (npm reads it as the flag's value), a missing value before an option. An option
    that isn't known takes none of `others`, the verbs that may stand there (`_OTHER_VERBS`)."""
    values, flags = _LEADING_OPTIONS.get(program) or (_OPTION_VALUES.get(program, frozenset()),
                                                      _OPTION_FLAGS.get(program, frozenset()))
    either = (False,) if after.lower() in others else (False, True)
    if "=" in word:
        return (False,)
    if word in flags:
        return either if after.lower() in _BOOLEAN_WORDS else (False,)
    if word in values:
        return either if after.startswith("-") else (True,)
    if word.startswith("--"):
        return either
    for offset, letter in enumerate(word[1:], 2):
        if "-" + letter in values:
            return (offset == len(word),)
        if "-" + letter not in flags:
            return either
    return (False,)


def _placed(program: str, args: tuple[str, ...], verbs) -> Iterator[tuple[tuple[str | None, ...], int]]:
    """Each of `verbs` that the words of `args` start with, past the options before and between them, and the place after it,
    in every way the options can be read (#897 review): these CLIs read an option wherever it stands, so
    `gcloud app --project X deploy` is `gcloud app deploy`. None in a verb stands for any word. After `--` every word is an
    operand. A word the shell may still change can turn out to be options, or nothing: it is read past too, but for the
    deploy CLIs, which ask at such a word already (`_verb_unplaceable`). Linear: only words that can still become one of
    `verbs` are kept."""
    todo: list[tuple[int, tuple[str, ...], bool]] = [(0, (), True)]
    seen = set(todo)
    while todo:
        i, words, options = todo.pop()
        if i >= len(args):
            continue
        word = args[i]
        if options and word == "--":
            more = [(i + 1, words, False)]
        elif not words and program == "cargo" and word.startswith("+"):          # rustup's toolchain
            more = [(i + 1, words, options)]
        elif options and word.startswith("-") and word != "-":
            others = _OTHER_VERBS.get(" ".join((program, *words)), frozenset())
            more = [(i + 1 + takes, words, True) for takes in _takes_next(program, word, "".join(args[i + 1:i + 2]), others)]
        else:
            more = [(i + 1, words, options)] if program not in _DEPLOY_PROGRAMS and _expands(word) else []
            words = _track(program, (*words, word.lower()))
            alike = [verb for verb in verbs if len(verb) >= len(words)
                     and all(part in (None, word) for part, word in zip(verb, words))]
            yield from ((verb, i + 1) for verb in alike if len(verb) == len(words))
            if any(len(verb) > len(words) for verb in alike):
                more.append((i + 1, words, options))
        todo += (state for state in more if state not in seen)
        seen.update(more)


def _write_verbs(program: str, args: tuple[str, ...]) -> set[str]:
    """`publish` or `secret-write` when a reading of the verb path past its options (`_placed`) is one of the tables' write
    verbs; the stricter reading wins, so either one placing a write asks."""
    verbs = {verb: rule for rule, table in (("publish", _DEPLOY_PUBLISH), ("publish", _PUBLISH_MORE),
                                           ("publish", _PUBLISH_FIRST), ("secret-write", _SECRET_WRITE))
             for verb in table.get(program, ())}
    if program == "eas" and any(word.lower().startswith("--auto-submit") for word in args):
        verbs["build",] = "publish"
    elif program == "fastlane":
        verbs.update(((word.lower(),), "publish") for word in args if word.lower().startswith("upload_to_"))
    elif program == "gh" and _api_writes(args):
        verbs["api",] = "publish"
    found = {verbs[verb] for verb, _ in _placed(program, args, verbs)}
    if "publish" in found and _dry_run(program, args):    # a registry publish that is a dry run (item 3)
        found.discard("publish")
    return found


# Programs that start another one from a package, by the words in front of it (None: any word), each from its own help or
# documentation: npm-exec(1), `pnpm exec|dlx|<bin>`, `yarn run|exec|dlx|<bin>` and its workspace commands (which take a
# yarn command), `bun x`, `corepack npm`, `uv run`, `uv tool run`, `pipx run`, and the project runners of the other package managers.
_RUNNERS = {
    **{program: {(None,)} for program in ("npx", "bunx", "pnpx", "uvx", "corepack")},
    "npm": {("exec", None), ("x", None)}, "pnpm": {("exec", None), ("dlx", None), (None,)},
    "yarn": {("run", None), ("exec", None), ("dlx", None), (None,), (None, "npm"), ("workspace", None, None), ("workspaces", "foreach", None)},
    "bun": {("run", None), ("x", None), (None,)}, "uv": {("run", None), ("tool", "run", None)}, "bundle": {("exec", None)},
    **{program: {("run", None)} for program in ("pipx", "poetry", "pipenv", "pdm", "rye", "hatch", "conda")},
}
#: What a command behind a package runner asks for: the kinds the sandbox doesn't hold by itself, so the card must be right.
#: A shell on a deployed machine (`_DEPLOY_SHELL`) is one too.
_BEHIND_RUNNER = frozenset({"git-push", "publish", "secret-write", "upload"})
_STARTS_CAP = 64
#: The programs with a rule of these kinds.
_SENDERS = frozenset().union(_OPTION_VALUES, _PUBLISH_FIRST, _PUBLISH_MORE, _DEPLOY_PROGRAMS, _SECRET_WRITE, _PROGRAM_ALIASES)
#: What the reader reads through to the command it starts: it reads these here too.
_READ_THROUGH = shell_grammar._PLAIN_WRAPPERS | {"env", "timeout", "gtimeout", "bash", "sh"}
_PYTHON = re.compile(r"(?:python|pypy)[0-9.]*")
#: Python's options before `-m MODULE`: a cluster of flags, then one that takes the rest of the word or the next one.
_PYTHON_OPTION = re.compile(r"-[bBdEiIOPqRsSuvx]*(?:(?P<takes>[cmWX])(?P<value>.*))?", re.S)
#: `vercel@latest`, `twine==6.1`, `twine[extra]`: the package's name. One with a scope is no program a rule names.
_PACKAGE = re.compile(r"[^@=<>~!\[]+")


def _module(args: tuple[str, ...]) -> tuple[str, ...]:
    """The words from the module on that `python … -m MODULE` starts, or ()."""
    while args and (option := _PYTHON_OPTION.fullmatch(args[0])) and args[0] != "-":
        value = (option["value"],) if option["value"] else args[1:2] if option["takes"] else ()
        args = args[1 + bool(option["takes"] and not option["value"]):]
        if option["takes"] == "m":
            return value + args
        if option["takes"] == "c":
            break
    return ()


@functools.lru_cache(maxsize=256)       # the forbid floor, the rules and the card's line all ask
def _started(words: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    """The commands a package runner or `python -m` in `words` starts, each as its own words, in every way the runner's
    options can be read; and what those start, one behind `env` or in a `bash -c` too.
    Past `_STARTS_CAP`, or four times the longest line in all (only a crafted one), a publish stands for the rest."""
    out: list[tuple[str, ...]] = []
    todo, size = [words], 0
    while todo:
        program, *args = todo.pop()
        program, args = program.lower(), tuple(args)
        starts = [(program,) * str(verb[0]).startswith("workspace") + args[after - 1:]     # what it starts is a yarn command
                  for verb, after in _placed(program, args, _RUNNERS.get(program, ()))]
        if _PYTHON.fullmatch(program):
            starts = [_module(args)]
        elif program in ("npx", "npm"):                          # `--call='…'`; with a blank it is a word of its own
            starts += [(word[7:],) for word in args if word.startswith("--call=")]
        for first, *rest in filter(None, starts):
            name = _PACKAGE.match(first.rsplit("/", 1)[-1]) if first[:1] != "@" else None
            if re.search(r"\s", first):                          # a command line in one word
                commands = _parsed(first).commands
            elif name and name.group().lower() in _READ_THROUGH:
                commands = _parsed(shlex.join([name.group(), *rest])).commands
            else:
                commands = ((name.group(), *rest),) if name else ()
            new = [command for command in commands if command not in out]
            out += new
            todo += new
            size += sum(len(word) + 3 for command in new for word in command)       # with a blank and quotes
            if len(out) > _STARTS_CAP or size > 4 * MAX_COMMAND_CHARS:
                return (*out, ("npm", "publish"))
    return tuple(out)


def _verb_unplaceable(program: str, args: tuple[str, ...]) -> bool:
    """A deploy CLI whose verb this reader cannot place (#821): a word before the verb that is neither one of the
    program's global options nor such an option's value (`firebase --foo deploy`, `netlify --weird status`), or an
    option between the two words of a two-word verb (`fly secrets -a x set`). Then the reader cannot tell a deploy
    from a read, so `_named_rules` asks as `publish`. Known means the program's own `_GLOBAL_OPTIONS` row: a help or
    version spelling that row does not list is unknown before a verb (`netlify -help deploy`, `vercel -h deploy`).
    Only a command of help and version words alone (`vercel --help`) has nothing to place; it keeps main's reading.
    A word the shell may still expand (`_expands`) at or before the verb is unplaceable too: as the verb or its second
    word (`fly $X`, `fly secrets $Y K=V`, `fly deplo*`), before it (`fly $OPTS deploy`), or as an option's value,
    which can split into a verb (`fly -a $X`). After a placed verb it is only that verb's data (`fly status -a "$APP"`)."""
    if all(word in _HELP_WORDS for word in args):
        return False
    verb = _verb(args, _OPTION_VALUES.get(program, frozenset()))
    head = args[:len(args) - len(verb) + 1]
    two_word = bool(verb) and verb[0].lower() in _TWO_WORD_HEADS[program]
    split = two_word and len(verb) > 2 and verb[1].startswith("-")
    placed = head + verb[1:2] if two_word else head
    return split or any(_expands(word) for word in placed) or not _fully_accounted(program, head)


def _legacy_named_rules(words: tuple[str, ...]) -> set[str]:
    """The original bounded flattened-tuple matcher, used only on coverage gaps. `publish` also reads the words joined
    quoted (`shlex.join`), so a value holding a blank stays one word and its dry run exempts nothing (#897 round 2:
    `--user-agent 'audit --dry-run marker'`). Additive only: every other rule keeps the plain join it was measured on
    (the quoted join alone let `rm '-rf /'` and `curl -H '-d x'` run)."""
    command, quoted = " ".join(words), shlex.join(words)
    if shell_text.too_complex(command):
        command = shell_text.over_limit_forms(command)[0]
    if shell_text.too_complex(quoted):
        quoted = shell_text.over_limit_forms(quoted)[0]
    found = {key for key, pattern, _, masked in _FORBID_C
             if not masked and key != "arslan-keys" and pattern.match(command)}
    found.update(key for key, pattern, _ in _ASK_C if pattern.match(command) or key == "publish" and pattern.match(quoted))
    if ((_DELETE_LINE.match(command) or _FIND_DELETE.match(command))
            and _deletes_outside((command,))):
        found.add("delete-outside")
    return found


def _options(args: tuple[str, ...], values: frozenset[str]):
    """Yield options with their values, or an empty option for a positional word.

    Long assignments and attached short values never consume the next word.
    A separate value is data even when it resembles an operation or option.
    """
    i = 0
    ended = False
    while i < len(args):
        word = args[i]
        i += 1
        if not ended and word == "--":
            ended = True
        elif ended or not word.startswith("-") or word == "-":
            yield "", word
        elif word.startswith("--"):
            option, equals, value = word.partition("=")
            if not equals and option in values and i < len(args):
                value, i = args[i], i + 1
            yield option, value
        else:
            for offset, letter in enumerate(word[1:], 2):
                option = "-" + letter
                value = ""
                if option in values:
                    value = word[offset:]
                    if not value and i < len(args):
                        value, i = args[i], i + 1
                    yield option, value
                    break
                yield option, value


#: The find-…-password options that take a value, even one that looks like another option.
_SECURITY_VALUES = frozenset("-" + letter for letter in "acCdDGjlpPrst")


def _security_verb(args: tuple[str, ...]) -> tuple[str, ...]:
    return shell_grammar.security_operation(args)[0]


def _dispatch_args(program: str, args: tuple[str, ...]) -> tuple[tuple[str, ...], frozenset[str]]:
    values = _OPTION_VALUES.get(program, frozenset())
    operations = frozenset(option for option, _ in _options(args, values)
                           if option in _OPERATION_FLAGS[program])
    return _verb(args, values), operations


def _named_rules(words: tuple[str, ...]) -> set[str]:
    """What a command asks for by its own words (`_own_rules`), and by those of what it starts from a package."""
    return _own_rules(words).union(*(
        _own_rules(command) & (_BEHIND_RUNNER | {"remote-shell"} if command[0].lower() in _DEPLOY_SHELL else _BEHIND_RUNNER)
        for command in _started(words) if command[0].lower() in _SENDERS))


def _own_rules(words: tuple[str, ...]) -> set[str]:
    """Named operations on parsed argv, never on a flattened or reparsed command.

    Each program decides which words are verbs, flags, option values or paths.
    The old text rules remain an independent conservative floor.
    """
    program, args = words[0].lower(), words[1:]
    program = _PROGRAM_ALIASES.get(program, program)
    # Deploy, publish and secret-write verbs read past options between their words, in every branch (#897 review).
    writes = _write_verbs(program, args)
    if program in _DEPLOY_PROGRAMS and _verb_unplaceable(program, args):
        return _legacy_named_rules(words) | (writes or {"publish"})
    if not _fully_accounted(program, args):
        return _legacy_named_rules(words) | writes
    operations = frozenset()
    if program in _GLOBAL_OPTIONS and program not in {"security", "git"}:
        args, operations = _dispatch_args(program, args)
    lower = tuple(w.lower() for w in args)
    first = lower[0] if lower else ""
    found: set[str] = set(writes)

    def add(rule: str, matches: bool) -> None:
        if matches:
            found.add(rule)

    if program == "sudo":
        found.add("sudo")
    if program == "security":
        operation = _security_verb(args)
        subcommand = operation[0].lower() if operation else ""
        add("keychain-secrets", subcommand in {"dump-keychain", "export"} or
            subcommand in {"find-generic-password", "find-internet-password"} and
            any(option in {"-w", "-g"} for option, _ in _options(operation[1:], _SECURITY_VALUES)))
        add("keychain-write", bool(re.fullmatch(r"(?:add-|delete-|set-)[\w-]+|import", subcommand)))
    if program in _DELETE_PROGRAMS:
        targets = _operands(args)
        add("delete-outside", not targets or any(_outside_target(w) for w in targets))
        add("trash", any(re.search(r"(?:^|/)\.Trash(?:es)?(?:/|$)", w, re.I) for w in targets))
        if program == "rm":
            add("wipe-root", any(re.fullmatch(r"/(?:(?:\.\.?)?/)*(?:\.\.?)?\**", w) for w in targets))
            add("wipe-home", any(re.fullmatch(r"(?:~|\$\{?HOME\}?)(?:/?|/\*)?", w, re.I) for w in targets))
            add("macos-roots", any(re.fullmatch(_ROOTS, w, re.I) for w in targets))
    if program == "find":
        actions = {"-delete", "-exec", "-execdir"}.intersection(args)
        deleting = "-delete" in actions or any(
            args[i] in {"-exec", "-execdir"} and args[i + 1].lower() in _DELETE_PROGRAMS
            for i in range(len(args) - 1))
        starts = args[:next((i for i, w in enumerate(args) if w.startswith("-") or w in {"!", "("}), len(args))]
        add("delete-outside", deleting and (not starts or any(_outside_target(w) for w in starts)))
        add("trash", deleting and any(re.search(r"(?:^|/)\.Trash(?:es)?(?:/|$)", w, re.I) for w in starts))
    add("raw-disk", program == "dd" and any(re.match(r"of=/dev/r?disk\d", w, re.I) for w in args)
        or program == "diskutil" and bool(re.fullmatch(r"erase\w*|zeroDisk|secureErase|randomDisk|partitionDisk|reformat", first, re.I))
        or bool(re.fullmatch(r"newfs_\w+", program)))
    if program == "kill":
        add("kill-all", "-1" in args)
        add("force-kill", any(w in {"-9", "-kill", "-sigkill"} for w in lower))
    add("shutdown", program in {"shutdown", "reboot", "halt", "poweroff"})
    add("apple-events", program == "osascript")
    add("shortcuts", program == "shortcuts" and first == "run")
    add("send-mail", program in {"mail", "mailx", "sendmail", "msmtp", "mutt"}
        or program == "himalaya" and first in {"send", "write", "reply", "forward"})
    add("send-message", program == "imsg" and first == "send"
        or program == "xurl" and first in {"post", "tweet", "/2/tweets"})
    add("upload", _uploads(program, args))
    add("remote-shell", program in {"ssh", "ssh-copy-id", "sshpass", "autossh", "mosh", "scp", "sftp", "ftp", "telnet", "socat"}
        or program in {"nc", "ncat", "netcat"} and not any(w.startswith("-") and "z" in w for w in args)
        or program == "rsync" and any(":" in w for w in _operands(args))
        or program in _DEPLOY_SHELL and _deploy_verb(_DEPLOY_SHELL[program], (first.partition(":")[0], *lower[1:])))
    if program == "git":
        verb = _verb(args, _GIT_VALUES)
        add("git-push", bool(verb) and verb[0].lower() == "push")
        add("protected-write", bool(verb) and verb[0].lower() == "config"
            and bool({"--global", "--system"}.intersection(verb[1:]))
            and not any(w in {"-l", "--list"} or w.startswith(("--get", "--show-")) for w in verb[1:]))
    add("publish", program == "vercel" and (not args or first in {"deploy", "--prod"} or "--prod" in operations))
    add("force-kill", program in {"killall", "pkill"})
    add("login-items", program == "launchctl" and first in {"load", "bootstrap", "enable", "submit"}
        or program == "defaults" and first == "write" or program == "crontab" and first != "-l")
    add("system-settings", program == "tccutil" and first == "reset"
        or program in {"networksetup", "systemsetup"} and bool(re.fullmatch(r"-set\w*", first))
        or program == "pmset" and first != "-g" or program == "spctl" or program == "scutil" and first == "--set")
    if program == "open":
        add("open-app", any(re.fullmatch(_SCRIPT_APPS, args[i + 1], re.I)
                            for i, w in enumerate(args[:-1]) if re.fullmatch(r"-[a-zA-Z]*[ab]", w))
            or any(re.match(r"[a-z][\w+.-]*:", w, re.I) or
                   re.search(r"\.(?:app|command|tool|sh|terminal|workflow|scpt|applescript|shortcut)$", w, re.I)
                   for w in _operands(args, frozenset({"-a", "-b"}))))
    add("screen-clipboard", program in {"screencapture", "pbpaste"})
    if program in {"tee", "cp", "mv", "ln", "install", "ditto", "rsync", "truncate", "touch",
                   "chmod", "chown", "chflags", "xattr", "dd", "sed", "perl", "ruby"}:
        add("protected-write", any(re.match(_PROTECTED_PATH, w.split("=", 1)[-1], re.I) for w in args))
    return found


def _api_writes(args: tuple[str, ...]) -> bool:
    return any(option in {"-f", "-F", "--field", "--raw-field", "--input"} or
               option in {"-X", "--method"} and bool(value) and value.upper() != "GET"
               for option, value in _options(args, _OPTION_VALUES["gh"]))


def _uploads(program: str, args: tuple[str, ...]) -> bool:
    if program in {"curl", "wget"}:
        methods = {"-X", "--request"} if program == "curl" else {"--method"}
        for option, value in _options(args, _OPTION_VALUES[program]):
            if program == "curl" and (re.match(r"--(?:data|form|upload-file|json)(?:-|$)", option)
                                       or option in {"-d", "-F", "-T"}):
                return True
            if program == "wget" and option in {"--post-data", "--post-file", "--body-data", "--body-file"}:
                return True
            if option in methods and value.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                return True
        return False
    if program in {"http", "https", "xh", "xhs"}:
        options = tuple(_options(args, _OPTION_VALUES[program]))
        operands = tuple(value for option, value in options if not option)
        return bool(operands and operands[0].upper() in {"POST", "PUT", "PATCH", "DELETE"}) or any(
            option in {"--form", "--multipart", "--raw", "-f"} for option, _ in options) or any(
            re.match(r"[A-Za-z_][\w.\-\[\]]*(?::=|=|@)(?!=)", w) for w in operands[1:])
    values = _OPTION_VALUES.get(program, frozenset())
    verb = _verb(args, values)
    if program == "gcloud" and verb and verb[0].lower() in {"alpha", "beta"}:
        verb = _verb(verb[1:], values)
    paths = {"gcloud": {"storage": {"cp", "mv", "rsync"}},
             "aws": {"s3": {"cp", "mv", "sync", "rm"}, "s3api": {"put-object", "upload-part"}},
             "gh": {"release": {"upload"}}}
    if program in paths and verb:
        rest = _verb(verb[1:], values)
        return bool(rest and rest[0].lower() in paths[program].get(verb[0].lower(), ()))
    if program == "az" and verb and verb[0].lower() == "storage":
        rest = _verb(verb[1:], values)
        if rest and rest[0].lower() in {"blob", "file", "fs"}:
            tail = _verb(rest[1:], values)
            if rest[0].lower() == "fs" and tail and tail[0].lower() == "file":
                tail = _verb(tail[1:], values)
            return bool(tail and tail[0].lower() in {"upload", "upload-batch", "sync"})
    verbs = {"gsutil": {"cp", "copy", "mv", "move", "ren", "rename", "rsync"},
             "azcopy": {"copy", "cp", "c", "sync", "sc", "s"},
             "rclone": {"copy", "copyto", "move", "moveto", "sync", "bisync", "rcat", "copyurl"},
             "s3cmd": {"put", "sync", "cp", "mv"}}
    return bool(verb and verb[0].lower() in verbs.get(program, ()))


def _over_limit(forms: tuple[str, ...]) -> bool:
    return any(shell_text.too_complex(form) for form in forms)


def _masked_texts(texts: tuple[str, ...]) -> tuple[str, ...]:
    """Quoted prose masked out for the positionless forbid rules, except under a shell carrier
    (sh -c, eval, source), whose quoted argument is code (Hermes' hardline matcher). A text with no quote has nothing
    to mask."""
    return tuple(t if not ("'" in t or '"' in t) or shell_text.has_shell_carrier(t) else shell_text.mask_quoted_prose(t)
                 for t in texts)


def _matches(pattern, texts) -> bool:
    return any(pattern.search(t) for t in texts)


_HEREDOC = re.compile(r"<<-?\s*([\"']?)(\w+)\1[^\n]*\n.*?(?:\n\s*\2[^\S\n]*(?=\n|$)|\Z)", re.S)


def _quotes_close(text: str) -> bool:
    """Whether the command's own quoting closes. A heredoc's body is data, not shell (a "don't" in a
    script's prose is fine), so it is left out; a `#` comment ends its line."""
    shell = _HEREDOC.sub("<<HEREDOC\n", text)
    lexer = shlex.shlex(shell, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        for _token in lexer:
            pass
    except ValueError:
        return False
    return True


def _unparseable(text: str) -> str:
    """Why the command's text cannot be read at all, or "": then no other rule can be trusted."""
    if _over_limit(_forms(text)):
        return "too complex to read before running"
    if shell_text.grep_unreadable(shell_text.mask_quoted_newlines(text)) or not _quotes_close(text):
        return "its quoting does not close, so what runs cannot be read"
    # The shared pass keeps literalness when selecting the operation, while
    # retaining later argv for the forbid floor that has already run.
    if why := _parsed(text).named_unreadable:
        return why
    return ""


def _inline_scripts(text: str):
    """Each inline script's own code: the rest of its line (`python3 -c "…"`) and, for a heredoc, its body."""
    for match in _INLINE_SCRIPT.finditer(text):
        # its line starts at the program, past the blank lines `_POS` reads through: from the match start, a blank line
        # before the program (`ls<newline><newline>python3 -c …`) was the script's whole line
        end = text.find("\n", match.start() + len(match.group()) - len(match.group().lstrip()))
        line = text[match.start():] if end == -1 else text[match.start():end]
        body = _HEREDOC.match(text, text.find("<<", match.start())) if "<<" in line else None
        yield line + ("\n" + body.group(0) if body else "")


def _scripts(texts: tuple[str, ...]):
    """Every inline script in every form. A form with a newline at each command start ends a script's line where its
    command does; a form with fewer lines reads more of it; a `-c` payload read with its own newlines can have more
    lines than the whole command but holds only part of it. Any of them can be the one that shows what the script
    reaches, so none is chosen over the others: the most cautious reading of them all is the verdict."""
    return (script for form in texts for script in _inline_scripts(form))


def _hidden_code(texts: tuple[str, ...]) -> str:
    """Why what this command runs cannot be read from its text, or "" (layer ②'s `unreadable`)."""
    if _matches(_FETCHED_CODE, texts):
        return "it runs code it downloads, decodes or builds"
    if any(_SCRIPT_REACH.search(script) for script in _scripts(texts)):
        return "its script reaches out, starts programs or drives apps"
    return ""


#: S2a-3 interim (0.1.64 release blocker): a tool whose option value is a command it runs (`tar --to-command`,
#: `rsync -e`, `vim -c`, `emacs --eval`). The reader treated the value as data, so a never-list command there ran with
#: no card. Until Codex's payload reading reads the value itself (0.1.65; delete this table when it lands), the option
#: alone asks as `unreadable`, inside the sandbox and outside, and never forbids. Long names also match GNU-style
#: abbreviations (`--to-com`); short letters match inside a cluster (`-avze`).
_VIM = ("vi", "vim", "nvim", "vimdiff", "nvimdiff", "view", "rview", "rvim", "gvim", "gview", "mvim", "evim", "ex",
        "gvimdiff", "gex")
_OPTION_COMMANDS: dict[str, tuple[tuple[str, ...], str]] = {
    "tar": (("to-command", "use-compress-program", "checkpoint-action", "info-script", "new-volume-script",
             "rsh-command", "rmt-command"), "IF"),
    "gtar": (("to-command", "use-compress-program", "checkpoint-action", "info-script", "new-volume-script",
              "rsh-command", "rmt-command"), "IF"),
    "rsync": (("rsh", "rsync-path"), "e"),
    # v0.1.65: sort runs its compress program on its temporary files (the user, 2026-11-29: closed on main).
    "sort": (("compress-program",), ""),
    "gsort": (("compress-program",), ""),
    "emacs": (("eval", "execute", "load", "funcall", "script"), "lfx"),
    "emacsclient": (("eval", "alternate-editor"), "ea"),
    **{name: (("cmd", "remote-expr", "remote-send"), "cSusU" + ("l" if name in ("nvim", "nvimdiff") else ""))
       for name in _VIM},
}
#: Real options that are also a prefix of a command option's name (`--checkpoint` alone runs nothing).
_OPTION_COMMAND_EXACT = frozenset({"checkpoint"})
HIDDEN_OPTION = "it runs a command hidden in one of its options"


def _option_command(commands: tuple[tuple[str, ...], ...]) -> str:
    """HIDDEN_OPTION when a command of the text gives a tool a command to run in an option's value, or ""."""
    for words in commands:
        if not words:
            continue
        program = words[0].rsplit("/", 1)[-1].lower()
        if program not in _OPTION_COMMANDS:
            continue
        longs, shorts = _OPTION_COMMANDS[program]
        args = words[1:]
        old_tar = program in ("tar", "gtar") and args and re.fullmatch(r"[A-Za-z]+", args[0])
        if old_tar and set(args[0]) & set(shorts):
            return HIDDEN_OPTION                # old-style bundled letters (`tar xIf …`)
        for index, word in enumerate(args):
            if word == "--":
                # A required option value can itself be `--`. Without a complete arity table, conservatively
                # keep scanning after any option-shaped predecessor. Traditional tar bundles can consume several
                # later values, so their `--` is ambiguous too. False positives stay for payload reading to fix.
                previous = args[index - 1] if index else ""
                if old_tar or (previous.startswith("-") and previous != "--"):
                    continue
                break
            if program in _VIM and word.startswith("+") and not re.fullmatch(r"\+\d*", word):
                return HIDDEN_OPTION            # `+cmd` runs an Ex command; `+` and `+N` only move the cursor
            # emacs also takes its long options with one dash (`-eval`)
            single = program == "emacs" and word.startswith("-") and not word.startswith("--")
            if word.startswith("--") or single:
                name = word.lstrip("-").split("=", 1)[0].lower()
                minimum = 1 if program == "emacsclient" else 2  # getopt_long_only accepts unique `--e` / `--a`
                if len(name) >= minimum and name not in _OPTION_COMMAND_EXACT and any(n.startswith(name) for n in longs):
                    return HIDDEN_OPTION
            letters = r"[A-Za-z0-9]*" if program in _VIM else r"[A-Za-z]*"
            if word.startswith("-") and not word.startswith("--") \
                    and set(re.match(letters, word[1:]).group()) & set(shorts):
                return HIDDEN_OPTION            # editor count digits do not end a cluster (`-o2c`)
    return ""


# rm and its kin at a command start, and their operands; a target outside the working folder (the
# command's cwd), or one the text cannot pin down, asks.
_DELETE_LINE = re.compile(_ONCE_POS + _LAUNCHED + r"(rm|rmdir|unlink|trash|srm)" + _END + r"([^\n;&|)`]*)", re.I)
_FIND_DELETE = re.compile(_POS + r"find\s+([^\n;&|]*?)\s(?:-delete\b|-exec(?:dir)?\s+(?:[^\s]*/)?rm\b)", re.I)


def _outside_target(word: str) -> bool:
    word = word.strip()
    if not word:
        return False
    if word.startswith(("/", "~", "$")) or "$(" in word or "`" in word or "${" in word:
        return True
    if "{" in word and "}" in word:
        return True                     # a placeholder (`parallel 'rm {}'`): filled in from what it reads
    return ".." in word.replace("\\", "/").split("/")


def _deletes_outside(texts: tuple[str, ...]) -> bool:
    for text in texts:
        for match in _DELETE_LINE.finditer(text):
            if re.search(r"\bxargs\b", match.group(0), re.I):
                return True                     # xargs adds what it reads to the targets: unknown
            try:
                words = shlex.split(match.group(2), comments=False, posix=True)
            except ValueError:
                return True                     # the text cannot say what it deletes
            plain = [w for w in words if not w.startswith("-") or w == "-"]
            # #1109 review 3: what follows `--` is a target too; a line with no plain target asks, as before.
            if not plain or any(_outside_target(w) for w in _delete_operands(words)):
                return True
        for match in _FIND_DELETE.finditer(text):
            words = match.group(1).split()
            if not words or words[0].startswith("-") or any(_outside_target(w) for w in _find_starts(words)):
                return True
    return False


_DELETE_OUTSIDE = ("delete-outside", "deletes files outside the working folder")   # in ONCE_ONLY_RULES above
# S2a-3 step 5: outside the sandbox, a program that hands work to a macOS service (LaunchServices, atrun, launchd,
# the Shortcuts, network configuration and privacy daemons, securityd) acts past the command. Asked only there, only
# where no named rule matched, and read from the reader's commands. In ONCE_ONLY_RULES above.
OUTSIDE_REACH = ("outside-reach", "asks macOS to act for it outside the sandbox")
_REACH_PROGRAMS = frozenset({"open", "at", "batch", "launchctl", "shortcuts", "networksetup", "tccutil"})
# A small allow set of the forms that only read, which run outside too: at's -l listing, launchctl's list and print
# verbs, shortcuts list, networksetup's -get/-list/-print/-show/-is queries, and help (a bare name prints usage, except
# at and batch, which read a job from stdin). crontab needs no entry: every form but -l is login-items already.
_REACH_READ_ONLY = {
    "at": frozenset({"-l"}),
    "launchctl": frozenset({"", "list", "print", "print-cache", "print-disabled", "blame", "error", "help", "version",
                            "getenv", "managerpid", "manageruid", "managername"}),
    "shortcuts": frozenset({"", "list", "help", "-h", "--help"}),
    "tccutil": frozenset({"", "-h", "--help", "--version"}),
}
# #798 review: a help or version word reads only when it is the whole command; with more after it, a verb there may
# still act. networksetup takes one query, so every option word on it must be one. The other read-only verbs (at -l,
# launchctl list/print…, shortcuts list) are judged on the first word only: their later words are labels, folders and
# job numbers, and no table here says which of those a real program would also act on.
_REACH_HELP = frozenset({"help", "version", "-h", "--help", "-help", "--version", "-version"})
_NETWORKSETUP_READS = re.compile(r"-(?:get|list|print|show|is)\w*|-help|-version")


def _launchctl_words(commands: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
    """v0.1.66 (the launchd gap): the reader's launchctl commands. launchd changes its own state for a sandboxed caller
    (its disabled-services database), so inside the sandbox launchctl reads as it does outside: every verb off
    `_REACH_READ_ONLY`, a verb a later macOS adds included, asks `outside-reach`. The kernel is what holds it: the
    commands profile never starts launchctl (`command_sandbox.LAUNCHCTL`); this reading only routes the command to
    the card that lets it out (`command_gate`). Read as launchctl: the bare name in any case, and inside the wrappers the
    reader unwraps (`sh -c`, `env`). Not read as launchctl: a path (`/bin/launchctl`), a variable, `PATH=`, `env -i`,
    `zsh -c`, `xargs`, `find -exec` and an interpreter's subprocess. Those read `unreadable` as any such text does, so
    they get the general card or note, and only the kernel holds them (terminal_exec's note names launchctl when the
    EPERM line does)."""
    return tuple(words for words in commands if words and words[0].rsplit("/", 1)[-1].lower() == "launchctl")


def runs_launchctl(command: str) -> bool:
    """One of the reader's commands is launchctl, whatever its verb (`_launchctl_words`)."""
    return bool(_launchctl_words(_command_words(str(command or ""))))


#: v0.1.69: commands that hand their work to another program, which has the network whatever the command's own is:
#: `open` (an address, a file in its app), launchctl (a job) and the simulator's tool. After outside content the card
#: that lets one out of the sandbox asks for the network too (`command_gate._hands_work_over`): with the network off
#: it can't work, and "outside the sandbox" alone doesn't say what a yes to `open <address>` sends.
#: This list only saves clicks; it is no wall. A command that isn't on it fails closed with a note and asks then. So
#: there is no reason to add one for safety.
_HANDS_OVER = frozenset({"open", "launchctl", "simctl"})
_THEIR_FOLDER = re.compile(r"(?<![^\s;&|(])/(?:usr/)?bin/(?=(?:open|launchctl|xcrun)\s)")     # the reader reads no path


def hands_work_over(command: str, *, launchctl: bool = True) -> bool:
    """One of the reader's commands is in `_HANDS_OVER`, by its name or macOS's own path to it; the simulator's tool as
    `xcrun simctl` too. `launchctl` False: that one doesn't count (it won't start, so the network is no use to it)."""
    for words in _command_words(_THEIR_FOLDER.sub("", str(command or ""))):
        if words[:1] == ("xcrun",):
            words = words[3:] if words[1:2] == ("--sdk",) else words[1:]
        name = words[0].rsplit("/", 1)[-1].lower() if words else ""
        if name in _HANDS_OVER and (launchctl or name != "launchctl"):
            return True
    return False


def runs_crontab(command: str) -> bool:
    """S1-R1: one of the reader's commands is crontab (any form). `login-items` routes to the card that leaves the
    sandbox for launchd and `defaults`, and keeps its own card for crontab (the S1 table: crontab isn't measured)."""
    return any(words and words[0].rsplit("/", 1)[-1].lower() == "crontab"
               for words in _command_words(str(command or "")))


def launchctl_acts(command: str) -> bool:
    """A launchctl command the reader reads, with a verb that isn't a read (`_launchctl_words`)."""
    return _reaches_outside(_launchctl_words(_command_words(str(command or ""))))


def _reaches_outside(commands: tuple[tuple[str, ...], ...]) -> bool:
    for words in commands:
        if not words:
            continue
        program, args = words[0].rsplit("/", 1)[-1].lower(), words[1:]
        verb = args[0].lower() if args else ""
        if program == "security":
            operation = _security_verb(args)
            if operation and operation[0].lower().startswith(("create-", "unlock-")):
                return True
        elif program not in _REACH_PROGRAMS:
            continue
        elif verb in _REACH_HELP and len(args) > 1:
            return True
        elif program == "networksetup":
            options = [word.lower() for word in args if word.startswith("-")]     # a bare name prints its usage
            if args and (not args[0].startswith("-") or not all(_NETWORKSETUP_READS.fullmatch(o) for o in options)):
                return True
        elif verb not in _REACH_READ_ONLY.get(program, frozenset()):
            return True
    return False


# S2a-3 step 4: the path rules again, for a command after a change of folder, with each relative path joined to every
# folder shell_grammar says it may run in. Text the reader doesn't understand is judged as before (step 3 wires that).
_MOVED_DELETERS = frozenset({"rm", "rmdir", "unlink", "trash", "srm"})
_MOVED_WRITERS = frozenset({"tee", "cp", "mv", "ln", "install", "ditto", "rsync", "truncate", "touch", "chmod", "chown",
                            "chflags", "xattr", "dd", "sed", "perl", "ruby"})
_MOVED_FINDERS = frozenset({"find"})
_PROTECTED_PATH_C = re.compile(_PROTECTED_PATH, re.I)


def _joined(folder: str, word: str) -> str:
    return word if word.startswith(("/", "~", "$")) else f"{folder.rstrip('/')}/{word}"


def _relative(word: str) -> bool:
    """A path the text alone can't place (not `/…` or `~…`, nor a redirection to a descriptor)."""
    return not word.startswith(("/", "~", "&"))


def _links_out(real_folder, folder: str, word: str) -> bool:
    """#872 review B2: a relative path whose existing folders lead out of the working folder (`real_folder()`, its real
    path, or None when it could not be resolved) through a link to a folder outside. Read-only, resolved strictly: a
    failure to resolve asks (review delta 2), except a missing folder, where there is nothing to delete. A target named
    with no trailing slash is itself removed, not followed, so only its folder is resolved."""
    path = word if not folder else _joined(folder, word)
    if not path or path.startswith(("/", "~", "$")):
        return False
    if (real := real_folder()) is None:
        return True                    # the working folder given could not be resolved: as a path outside
    try:
        joined = os.path.join(real, path)
        resolved = os.path.realpath(joined if path.endswith("/") else os.path.dirname(joined), strict=True)
    except FileNotFoundError:
        return False                   # no such folder: nothing in it to delete
    except (OSError, ValueError):
        return True                    # it can't be placed: as a path outside
    return resolved != real and not resolved.startswith(real.rstrip("/") + "/")


#: v0.1.66 (the same-line property): programs that can't change where a path leads. Outside the sandbox a line with a
#: delete in it reads as deleting outside unless every other command in it is one of these (#1109 round 3: no `mkdir`
#: or deleter exemption).
_READ_ONLY_STEPS = frozenset({"cd", "pwd", "echo", "printf", "ls", "cat", "true", "false", "test", "[", "grep",
                              "wc", "head", "tail", "sort", "uniq", "date", "whoami", "id", "stat", "file", "which"})
#: A word part the shell may expand: a glob, a variable, a command, `~` or a brace. Never followed as a name.
_EXPANDS = re.compile(r"[*?\[\]{}$`~\\]")


def _delete_operands(args) -> list[str]:
    """A deleter's operands: words that aren't options, and every word after `--` (`rm -rf -- -x/*`)."""
    out, ended = [], False
    for word in args:
        if ended or not word.startswith("-") or word == "-":
            out.append(word)
        elif word == "--":
            ended = True
    return out


def _find_starts(args) -> list[str]:
    """Every path a find starts from: the words before its first option or expression (`find sub d/ -delete`)."""
    starts = []
    for word in args:
        if word.startswith(("-", "(", "!", ")")):
            break
        starts.append(word)
    return starts or ["."]


def _join_dir(base: str, path: str) -> str:
    return path if path.startswith(("/", "~", "$")) or base in ("", ".") else f"{base.rstrip('/')}/{path}"


def _git_clean(args) -> tuple[str, list[str]] | None:
    """Where a `git … clean` deletes, read as a cd (#1109 review 4): its `-C` folders in turn, then `--work-tree` from
    there; and its pathspecs. None when the words aren't a clean."""
    here, tree, i = ".", None, 0
    while i < len(args):
        word = args[i]
        if word == "clean":
            return (_join_dir(here, tree) if tree is not None else here), _clean_pathspecs(args[i + 1:])
        if word == "-C" and i + 1 < len(args):
            here, i = _join_dir(here, args[i + 1]), i + 2
        elif word.startswith("-C") and len(word) > 2:
            here, i = _join_dir(here, word[2:]), i + 1
        elif word == "--work-tree" and i + 1 < len(args):
            tree, i = args[i + 1], i + 2
        elif word.startswith("--work-tree="):
            tree, i = word.split("=", 1)[1], i + 1
        elif word in ("-c", "--git-dir", "--namespace", "--exec-path", "--config-env") and i + 1 < len(args):
            i += 2
        elif word.startswith("-"):
            i += 1
        else:
            return None                                  # another git command: not a clean
    return None


def _clean_pathspecs(args) -> list[str]:
    """A `git clean`'s pathspecs: its words that aren't options or an `-e`/`--exclude` pattern, and all after `--`."""
    out, ended, skip = [], False, False
    for word in args:
        if skip:
            skip = False
        elif ended or not word.startswith("-"):
            out.append(word)
        elif word == "--":
            ended = True
        elif word in ("-e", "--exclude"):
            skip = True
    return out


def _clean_spec_outside(spec: str) -> bool:
    """#1109 round 3: a clean pathspec that may reach past the working folder: `..`, an absolute path, or `:` magic
    (`:/` is the repository's top, which may hold the working folder)."""
    return spec.startswith(":") or _outside_target(spec)


def _holds_home(real: str) -> bool:
    """#1109 round 3 (the audit): whether the working folder is the home folder or holds it, as the gate reads it
    (`command_gate._work_folder_holds_home`: case ignored). There the sandbox may write all of home and a delete is
    permanent, so S1 keeps `delete-outside` asking and no absolute `cd` is read as inside. Unreadable counts as yes."""
    try:
        home = [part.casefold() for part in PurePosixPath(os.path.realpath(os.path.expanduser("~"))).parts]
    except (OSError, RuntimeError, ValueError):
        return True
    work = [part.casefold() for part in PurePosixPath(real).parts]
    return home[:len(work)] == work


def _real_dirs(path: str) -> bool:
    """Every part of `path` exists and is a directory, not a link: what bash's logical `cd` and the kernel agree on."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _inside_literal(folder: str, real_folder) -> str:
    """v0.1.66 (absolute cd): a `cd` folder written as a literal absolute path (the reader gives no folder for an
    unquoted variable, glob or `~`; a quoted one is a literal name) without `..`, that leads into the working folder, as the relative path from there ("" for the folder itself), so relative deletes
    after it read as from the working folder. The working folder is found by identity along the path; every part
    below it must be a directory that isn't a link (#1109 review 1 and 6: bash 3.2 retries a folded path that isn't a
    directory unfolded, and the kernel then follows the link). Anything else unchanged, so it reads as outside."""
    if not folder.startswith("/") or ".." in folder.split("/"):
        return folder
    real = real_folder()
    if real is None:
        return folder
    parts = [part for part in folder.split("/") if part not in ("", ".")]
    for cut in range(len(parts) + 1):                     # the shortest prefix that is the working folder itself
        try:
            if os.path.samefile("/" + "/".join(parts[:cut]), real):
                break
        except OSError:
            continue
    else:
        return folder
    below = parts[cut:]
    if not all(_real_dirs(os.path.join(real, *below[:depth])) for depth in range(1, len(below) + 1)):
        return folder
    return "/".join(below)


def _line_may_have_moved(others, real_folder, folder: str, word: str) -> bool:
    """v0.1.66 (the same-line property, outside the sandbox, fail closed: #1109 round 3): whether a delete of `word`
    from `folder` (relative to the working folder) may land somewhere the line itself changed. That is: any OTHER
    command in the line, before or after it in the text (a loop or a background job runs them in any order: review 2),
    that isn't a known read-only program, whether or not the delete goes through a folder (`mv ~/Documents x; rm -rf
    x`); or a folder on the way that doesn't exist, isn't a directory, is a link, has a part the shell may expand (a
    glob: review 3), or is `..`. A path the text alone can't place (`/…`, `~…`, `$…`) is left to the other rules."""
    if any(w and w[0].rsplit("/", 1)[-1].lower() not in _READ_ONLY_STEPS for w in others):
        return True
    path = _joined(folder, word) if folder else word
    if not path or path.startswith(("/", "~", "$")):
        return False
    raw = path.split("/")
    parts = [part for part in raw if part not in ("", ".")]
    on_way = parts if raw[-1] in ("", ".", "..") else parts[:-1]      # `d/`, `d/.` and `d/..` go through d
    if not on_way:
        return False
    if any(part == ".." or _EXPANDS.search(part) for part in on_way):
        return True
    real = real_folder()
    if real is None:
        return True
    for depth in range(1, len(on_way) + 1):
        try:
            st = os.lstat(os.path.join(real, *on_way[:depth]))
        except OSError:
            return True                                   # not there (round 3: no `mkdir` exemption) or unreadable
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return True
    return False


def _protected(folders: tuple[str, ...], word: str) -> bool:
    paths = [_joined(f, part) for f in folders if f for part in {word, word.split("=", 1)[-1]}]
    return any(_PROTECTED_PATH_C.match(p) or _PROTECTED_PATH_C.match(posixpath.normpath(p)) for p in paths)


# These names prove only the effects of the understood command text. Unknown options,
# assignments, wrappers and launchers never inherit their child's proof.
# Git is excluded: even status, log and diff can invoke configured helpers.
_FOLD_BUILTINS = frozenset({"cd", "pushd", "popd", "pwd", "echo", "printf", "true", "false", ":", "test", "[", "[["})
_FOLD_READ_OPTIONS = {
    "ls": frozenset({"-a", "-A", "-l", "-h", "-1", "-d", "-F", "-R"}),
    "cat": frozenset({"-n", "-b", "-s", "-v", "-e", "-t", "-u"}),
    "grep": frozenset({"-i", "-v", "-n", "-c", "-l", "-L", "-h", "-H", "-q", "-s", "-w", "-x", "-F", "-E"}),
    "head": frozenset({"-q", "-v"}),
    "tail": frozenset({"-q", "-v"}),
    "wc": frozenset({"-c", "-m", "-l", "-w", "-L"}),
}


def _fold_effect_safe(words: tuple[str, ...] | None) -> bool:
    if not words:
        return False
    name, *args = words
    # Do not mistake an arbitrary executable with a builtin's basename for that builtin.
    if name in _FOLD_BUILTINS:
        return True
    if name in _FOLD_READ_OPTIONS:
        options = _FOLD_READ_OPTIONS[name]
    else:
        return False
    operands = False
    for arg in args:
        # Expansion can supply an option; even quoted expansion has no known value here.
        if _expands(arg):
            return False
        if arg == "--":
            operands = True
        elif not operands and arg.startswith("-") and arg != "-" and arg not in options:
            return False
    return True


def _fold_effects_allow(reading: shell_grammar.Reading, point: int) -> bool:
    dependencies = set(range(point))
    for start, end, other_start, other_end in reading.effect_scopes:
        if start <= point - 1 < end:
            dependencies.update(range(other_start, other_end))
    return all(_fold_effect_safe(reading.effects[event]) for event in dependencies)


def _valid_fold_anchor(cwd) -> str | None:
    """Accept an existing, exactly spelled absolute directory, with no linked component."""
    try:
        path = os.fspath(cwd)
        if (not isinstance(path, str) or not path.startswith("/") or "\0" in path
                or any(part in ("", ".", "..") for part in path.split("/")[1:])):
            return None
        if os.path.realpath(path, strict=True) != path:
            return None
        current = "/"
        for part in path.split("/")[1:]:
            # realpath does not canonicalize case on every case-insensitive filesystem.
            if part not in os.listdir(current):
                return None
            current = os.path.join(current, part)
            mode = os.lstat(current).st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                return None
        return path
    except (OSError, ValueError, TypeError):
        return None


def _safe_fold_prefix(prefix: str, cwd: str | os.PathLike[str] | None, checked: dict[str, bool]) -> bool:
    """Assessment-local lstat walk: missing, linked or uncheckable prefixes stay unfolded."""
    if cwd is None:
        return False
    path = os.fspath(cwd)
    parts = []
    for part in prefix.split("/"):
        parts.append(part)
        key = "/".join(parts)
        path = os.path.join(path, part)
        if key not in checked:
            try:
                mode = os.lstat(path).st_mode
                checked[key] = not stat.S_ISLNK(mode) and stat.S_ISDIR(mode)
            except OSError:
                checked[key] = False
        if not checked[key]:
            return False
    return True


# The scripts that macOS's sed and GNU's read alike and that write nothing: commands joined by `;`, each one letter or a
# substitution, after an address or two. Everything else is "not sure": labels, braces, a text or a name, a newline.
def _sed_field(end: str) -> str:
    """What stands before the next `end`: no control character, only escapes both know, brackets that hold
    something and no `end` (`[^]` is still open to both)."""
    plain = rf"(?!{end})[^][\\\x00-\x1f\x7f]"
    return rf"(?:{plain}|\\(?!{end})[][.*^$(){{}}+?|\\&nt0-9]|\[\^?(?!\^)(?:{plain}|\[(?!{end}):[a-z]+:\])+\])*"


_SED_ADDRESS = rf"(?:[0-9]+|\$|/{_sed_field('/')}/)"
_SED_READS = re.compile(
    rf"(?: *(?:{_SED_ADDRESS}(?:,{_SED_ADDRESS})?!?)?(?:[pd=qnNgGhHxDPl]|s(?P<d>[/|,#@%:!]){_sed_field('(?P=d)')}(?P=d)"
    rf"{_sed_field('(?P=d)')}(?P=d)[gpI0-9]*) *(?:;|\Z))+")


def _sed_only_reads(args: tuple[str, ...]) -> bool:
    """A few options, then a script or each `-e` with one, then files; for words the shell doesn't change
    (`Reading.fixed`). macOS's sed reads a script in pieces of 2048 bytes, so only short ones."""
    scripts, i = [], 0
    while i < len(args) and (option := re.fullmatch(r"-(?:[nErsuz]+|[nErsuz]*(e))", args[i])):
        i += 1
        if option[1]:
            scripts.append(args[i] if i < len(args) else "")
            i += 1
    if not scripts:
        scripts, i = [*args[i:i + 1]], i + 1
    return (len("".join(scripts).encode("utf-8", "surrogatepass")) < 1000
            and all(_SED_READS.fullmatch(script) for script in scripts)
            and not any(word.startswith("-") and word != "-" for word in args[i:]))


def _after_moves(text: str, cwd: str | os.PathLike[str] | None = None, *, outside_run: bool = False) -> tuple[bool, bool]:
    """(deletes outside the working folder, writes a protected file) once a change of folder is followed.

    v0.1.66 (the same-line property): a path reads as inside the working folder only when the line itself can't have
    changed what it leads to. In the sandbox, where the kernel holds every delete to the writable folders (S1), a `cd`
    to a literal absolute path whose real path is inside the working folder is read from there (`_inside_literal`).
    Outside it (`outside_run`) nothing is relaxed (#1109 round 3, fail closed): an absolute `cd` reads as before, a `..`
    in any `cd` word reads as outside, and so does a delete with any other command in the line that isn't a known
    read-only program, or through a folder that isn't there, is a link or isn't a directory (`_line_may_have_moved`)."""
    # Folder observations are additive only when the caller supplies a work folder.
    # With no anchor, preserve main's text-only verdict and named rules exactly.
    if cwd is None:
        return False, False
    # Parse without partial work-relative folds, then choose each candidate at assessment time.
    # No filesystem verdict is cached across assessments.
    # Past quoted braces too: the line is refused for them, and what is found here only adds to that.
    reading = shell_grammar.read(text, fold_partial=False, past_braces=True)
    checked: dict[str, bool] = {}
    anchor_checked = False
    anchor = None

    def guard(prefix: str, point: int) -> bool:
        nonlocal anchor_checked, anchor
        if not _fold_effects_allow(reading, point):
            return False
        # Complete returns need no retained-prefix evidence, but earlier effects can
        # replace the work anchor too, so they use the same effect veto.
        if not prefix:
            return True
        if not anchor_checked:
            anchor = _valid_fold_anchor(cwd) if cwd is not None else None
            anchor_checked = True
        return _safe_fold_prefix(prefix, anchor, checked)

    real: list = []

    def real_folder() -> str | None:
        """#872 review B2: the working folder's real path, read once, only for a relative delete."""
        if not real:
            try:
                path = os.fspath(cwd)
                real.append(os.path.realpath(path) if isinstance(path, str) and path.startswith("/") else None)
            except (OSError, TypeError, ValueError):
                real.append(None)
        return real[0]

    if reading.understood:
        reading = shell_grammar.read(text, fold_partial=False, fold_guard=guard, past_braces=True)
        if not reading.understood:
            # Vetoed complete returns can grow the folder union past its cap.
            # Losing that extent must not discard all path evidence toward run.
            return True, True

    # #1109 review 1: an absolute cd written with `..` reads as before, outside. The reader folds it as bash's logical
    # cd does, but bash 3.2 retries the path unfolded when the folded one isn't a directory, and the kernel then follows
    # a link on the way (`cd <wf>/up/../Documents` with `up -> ..`).
    cd_words = [a for w in reading.commands if w and w[0].rsplit("/", 1)[-1].lower() in ("cd", "pushd") for a in w[1:]]
    dotdot = any(".." in a.split("/") for a in cd_words if a.startswith("/"))
    # #1109 round 3, outside the sandbox: a `..` in any cd word, relative too (`cd <wf> && cd up/../Pics2`), and no
    # absolute cd read as inside: the line may have re-pointed it (`mv <wf> <wf>.bak && ln -s ~/Documents <wf>`).
    relax = not outside_run and not dotdot and (work := real_folder()) is not None and not _holds_home(work)
    any_dotdot = any(".." in a.split("/") for a in cd_words)
    outside = protected = False
    for index, (words, folders) in enumerate(zip(reading.commands, reading.folders)):
        name, args = words[0].rsplit("/", 1)[-1].lower(), words[1:]
        clean = _git_clean(args) if name == "git" else None
        if name not in _MOVED_DELETERS | _MOVED_FINDERS | _MOVED_WRITERS and clean is None:
            continue
        # #872 review B1: `()` is a change of folder the reader can't follow (`folders_known`): from a known starting
        # folder, a relative path after it may be anywhere, so the path rules ask (fail closed).
        if relax:
            folders = tuple(_inside_literal(f, real_folder) for f in folders)
        unknown, moved = not folders, tuple(f for f in folders if f)
        plain = [w for w in args if not w.startswith("-") or w == "-"]
        operands = _delete_operands(args) if name in _MOVED_DELETERS else plain
        finds = name in _MOVED_FINDERS and "-delete" in args
        # #1109 review 2: every OTHER command in the line counts, before or after it: a loop or `&` runs them in any order.
        others = reading.commands[:index] + reading.commands[index + 1:]
        if outside_run and any_dotdot and (name in _MOVED_DELETERS or finds or clean is not None):
            outside = True
        if clean is not None:
            # #1109 review 4: `git -C d clean`, `--work-tree` and `cd /abs && git clean` delete where a cd would lead.
            # In the sandbox the kernel holds it; outside it reads as main does for an absolute folder (round 3).
            clean_dir, specs = clean
            if outside_run:
                paths = ([clean_dir] if clean_dir.startswith(("/", "~", "$")) or not folders
                         else [_joined(f, clean_dir) if f else clean_dir for f in folders])
                outside |= unknown or any(_clean_spec_outside(spec) for spec in specs) or any(
                    _outside_target(path) or _links_out(real_folder, "", path.rstrip("/") + "/")
                    or _line_may_have_moved(others, real_folder, "", path.rstrip("/") + "/") for path in paths)
            continue
        if outside_run and (name in _MOVED_DELETERS or finds):
            targets = _find_starts(args) if finds else operands
            outside |= any(_line_may_have_moved(others, real_folder, f, w)
                           for f in (folders or ("",)) for w in targets)
        if name in _MOVED_DELETERS:
            outside |= unknown or (bool(moved) and (not plain or any(
                _outside_target(_joined(f, w)) for f in moved for w in operands)))
            outside |= any(_links_out(real_folder, f, w) for f in folders for w in operands)
        elif finds:
            starts = _find_starts(args)                    # #1109 review 3: every start, not the first
            outside |= unknown or any(_outside_target(_joined(f, start)) for f in moved for start in starts)
            outside |= any(_links_out(real_folder, f, start) for f in folders for start in starts)
        elif name in _MOVED_WRITERS and not (unknown and name == "sed" and reading.fixed[index] and _sed_only_reads(args)):
            protected |= any(_protected(moved, w) or (unknown and _relative(w)) for w in operands)
    protected |= any(_protected(folders, target) or (not folders and _relative(target))
                     for target, folders in reading.writes)
    return outside, protected


def as_shell(command: str, argv=None) -> str:
    """One shell string from either form the tool accepts ({command} or legacy {command, argv})."""
    command = str(command or "").strip()
    if not command:
        return ""          # argv alone is not a command; joining would run `'' <argv>`
    if isinstance(argv, list) and argv:
        command = shlex.join([command, *[str(a) for a in argv]])
    return command


# find's -exec family and xargs start the command written after them, where no rule's command position reads it. The
# wipe rules read it there too, so `find . -exec rm -rf / \;` and `xargs -I{} rm -rf ~` are refused as `rm -rf /` and
# `rm -rf ~` are: either wipes the writable work folder, in the sandbox too. Read in the text's forms, where a `{}` the
# reader stops at is no matter (it stops before it records the find or xargs), and in each find or xargs the reader
# did record, its words joined again, so a quoted `'rm'` reads as rm there (#376's PR1b found the find form).
_FIND_LINE = re.compile(_POS + r"find" + _H + r"[^\n&|]*", re.I)
_FIND_STARTS = re.compile(_H + r"-(?:exec|execdir|ok|okdir)" + _H + r"+")
_XARGS_STARTS = re.compile(_POS + r"xargs(?:" + _H + r"+" + _XARGS_OPT + r")*" + _H + r"+", re.I)
_PAYLOAD_RULES = frozenset({"wipe-root", "wipe-home"})


def _payloads(texts: tuple[str, ...]) -> tuple[str, ...]:
    """The text from each command a find -exec family or an xargs in `texts` starts, to the end of its line."""
    out = []
    for text in texts:
        for line in _FIND_LINE.finditer(text):
            out += (line.group()[start.end():] for start in _FIND_STARTS.finditer(line.group()))
        out += (text[start.end():] for start in _XARGS_STARTS.finditer(text))
    return tuple(out)


def _forbid(text: str, texts: tuple[str, ...]) -> Assessment | None:
    masked = None
    named_rules = set().union(*(_named_rules(words) for words in _command_words(text)))
    for key, pattern, why, quote_masked in _FORBID_C:
        if quote_masked:
            masked = masked or _masked_texts(texts)
        named = not quote_masked and key != "arslan-keys"
        if (_matches(pattern, masked if quote_masked else texts)
                or (named and key in named_rules)):
            return Assessment("forbid", key, why)
    # After every other rule, so what one refuses keeps its rule.
    payloads = _payloads(texts + tuple(shlex.join(words) for words in _command_words(text)
                                       if words[0].lower() in ("find", "xargs")))
    for key, pattern, why, _ in _FORBID_C:
        if key in _PAYLOAD_RULES and _matches(pattern, payloads):
            return Assessment("forbid", key, why)
    return None


_PROTECTED_NAME_C = re.compile(_PROTECTED_NAME + r"|/(?:private/)?etc/")


def _script_names_protected(texts: tuple[str, ...]) -> bool:
    """An inline script whose code names a protected file: a script reaches ~/.zshrc through
    expanduser or Path.home(), which no path pattern sees."""
    return any(_PROTECTED_NAME_C.search(script) for script in _scripts(texts))


def _layer_two(texts: tuple[str, ...], commands: tuple[tuple[str, ...], ...], *,
               text: str, cwd: str | os.PathLike[str] | None = None, outside: bool = False) -> list[tuple[str, str]]:
    named_rules = set().union(*(_named_rules(words) for words in commands))
    found = [(key, why) for key, pattern, why in _ASK_C
             if _matches(pattern, texts) or key in named_rules]
    moved_outside, moved_protected = _after_moves(text, cwd, outside_run=outside)
    if (_script_names_protected(texts) or moved_protected) and not any(k == "protected-write" for k, _ in found):
        found.append(("protected-write", describe("protected-write")))
    if _deletes_outside(texts) or moved_outside or "delete-outside" in named_rules:
        found.insert(0, _DELETE_OUTSIDE)
    # S2a-3 step 5: on the words themselves, never through `_named_rules` (its `_fully_accounted` fallback reads text)
    # v0.1.66 (the launchd gap): launchctl reads the same inside the sandbox as outside it (`_launchctl_words`).
    if not found and _reaches_outside(commands if outside else _launchctl_words(commands)):
        found.append(OUTSIDE_REACH)
    seen: set[str] = set()
    return [(k, w) for k, w in found if not (k in seen or seen.add(k))]


# `vercel` alone on a line publishes. Read in the copy only: in the text itself such a line may be data.
_BARE_VERCEL = re.compile(r"\b(vercel|vc)\n")


@functools.lru_cache(maxsize=64)        # both second looks ask, several times a call
def _copy(text: str) -> tuple[str, tuple[str, ...]]:
    """The shorter copy of a command Arslan doesn't understand (`shell_copy.without_data`) and the forms of it the rules
    read: none where one is past a limit, or where reading them is slow."""
    short = shell_copy.without_data(text)
    if short.count("<") + short.count(">") > 200:         # each redirection reads the ones after it again
        return short, ()
    forms = _forms(short)
    return short, (() if _over_limit(forms) else forms)


#: A program with a rule that sends (`_SENDERS`), or one that starts such a one, at the start of a command; and its words.
_WRITTEN = re.compile(_CMD + r"(?P<words>(?:python[\d.]*|pypy[\d.]*|" + "|".join(sorted(map(
    re.escape, {*_RUNNERS, *_SENDERS}), key=len, reverse=True)) + r")(?:" + _H + r"+(?:\\.|[^\s\"'\\;&|()`]|\"[^\"\n]*\"|'[^'\n]*')+)+)", re.I)


def _written_commands(forms: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    """The words of each such command in `forms`, for a line the reader stops in: the rules above read its text there, where
    options or a runner would hide the verb."""
    out = {}
    for text in dict.fromkeys(match["words"] for form in forms for match in _WRITTEN.finditer(form)):
        try:
            out[tuple(shlex.split(text))] = None
        except ValueError:
            continue
    return tuple(out)


def _ask_found(text: str, cwd: str | os.PathLike[str] | None, outside: bool) -> tuple[list[tuple[str, str]], ...]:
    """The named rules a command matches, and those only a second look finds where Arslan doesn't understand it: past a
    limit, a quote that doesn't close, a step the reader stops at. So a long text or an apostrophe hides no other part of
    the line. The second look reads the reader's own words, then a shorter copy without what is data
    (`shell_copy.without_data`), and where that is past a limit too, or a quote or a bracket never closes, each word that
    could start a command as one that does (`shell_copy.every_start`), which may ask too much.
    It only adds: the command stays `unreadable` too. `force-kill` alone adds nothing, since the sandbox holds it."""
    words, unparseable = _command_words(text), _unparseable(text)
    found = [] if unparseable else _layer_two(_detection_texts(text), words, text=text, cwd=cwd, outside=outside)
    if not unparseable and not _parsed(text).refused:
        return found, []
    short, forms = _copy(text)
    more = dict(_layer_two((), words, text=text, cwd=cwd, outside=outside) if unparseable else [])
    forms = tuple(_BARE_VERCEL.sub(r"\1;\n", form) for form in forms) + shell_copy.every_start(text, forms)
    more |= _layer_two(forms, _command_words(short), text=short, cwd=cwd, outside=outside)
    behind = set().union(*map(_named_rules, _written_commands(forms)))
    more |= {rule: describe(rule) for rule in sorted(behind & (_BEHIND_RUNNER | {"remote-shell"})) if rule not in more}
    more = [(rule, why) for rule, why in more.items() if rule not in dict(found)]
    return found, [] if not found and dict(more).keys() == {"force-kill"} else more


def _assessed(command: str, cwd: str | os.PathLike[str] | None, outside: bool, places: bool = True) -> tuple[Assessment, frozenset[str]]:
    """The verdict and every layer ② rule it comes from, in one reading. `places` False: without `protected-write`."""
    text = str(command or "")
    if not text.strip():
        return Assessment("forbid", "empty", "no command"), frozenset()
    if len(text) > MAX_COMMAND_CHARS:
        return Assessment("forbid", "too-long", "command is too long to review"), frozenset()
    texts = _detection_texts(text)
    forbidden = _forbid(text, texts)
    if forbidden is None and _parsed(text).refused:      # once more, where Arslan doesn't understand it
        forbidden = _forbid(*_copy(text))
    if forbidden is not None:
        return forbidden, frozenset()
    named, more = _ask_found(text, cwd, outside)
    if not places:
        named, more = ([found for found in rules if found[0] != "protected-write"] for rules in (named, more))
    # With no named rule, what asks is unreadable: its code is hidden, or the reader does not understand it.
    why = _unparseable(text) or _hidden_code(texts) or _option_command(_command_words(text)) or (
        "" if named else _not_understood(text))
    rules = frozenset(dict(named + more)) | ({UNREADABLE} if why else set())
    if named or more:
        return Assessment("ask", *(named + more)[0]), rules     # the named rule first: its card says what it is
    return Assessment("ask", UNREADABLE, why) if why else Assessment("run"), rules


def assess(command: str, *, cwd: str | os.PathLike[str] | None = None, outside: bool = False) -> Assessment:
    """The layer and first rule; without cwd, folder observations never change the verdict. `outside`: the command
    runs outside the sandbox (S2a-3 step 5, `outside-reach`); False reads exactly as before it."""
    return _assessed(command, cwd, outside)[0]


def forbidden_by_its_text(command: str) -> bool:
    """Whether a forbidden command is one by a text it only passes on: Arslan understands it, and the commands it runs and
    the files they write, without that text, aren't forbidden. For a note to the model, never for a verdict."""
    if "<<" not in command or len(command) > MAX_COMMAND_CHARS or (read := _parsed(command)).refused:
        return False
    steps = [*map(shlex.join, read.commands), *("> " + shlex.quote(name) for name, _ in read.writes)]
    return assess("\n".join(steps)).level != "forbid"


def _not_understood(text: str) -> str:
    """S2a-3 step 3 (design point 4): why shell_grammar's reader does not understand the command, or "". With no named
    rule, such a command is `unreadable`, so its card, the approvals, the Island and the risk grade all read one table.
    Named layer ② rules still read the raw text, so they come first. The same parse as the named rules' (`_parsed`)."""
    prefix = _parsed(text)
    return (prefix.why or "Arslan does not understand all of it") if prefix.refused else ""


#: A name that only starts as a protected one does, or may (`~/.ssh-old`, a numbered backup of Claude Code's own file,
#: `~/.ssh*`): it asks, and isn't on the list, so the sandbox doesn't hold it.
_BESIDE_A_NAME = re.compile(_PROTECTED_NAME + r"(?<!/)(?=[\w.~@+%*?\[{$-])", re.I)


def held_reading(command: str, *, cwd: str | os.PathLike[str] | None = None) -> tuple[Assessment, set[str]] | None:
    """The verdict and the rules without `protected-write`, for a command in the sandbox whose card could open nothing: the
    commands' profile holds every place on the list, whatever Arslan can read of the line. None when the line has a name
    that asks and isn't held (`_BESIDE_A_NAME`): that card stays."""
    text = str(command or "")
    if any(map(_BESIDE_A_NAME.search, (text, *_detection_texts(text)))):
        return None
    verdict, rules = _assessed(text, cwd, False, places=False)
    return verdict, set(rules)


def ask_rules(command: str, *, cwd: str | os.PathLike[str] | None = None, outside: bool = False) -> set[str]:
    """Every layer ② rule the command matches (and `unreadable`). `assess` names only the first,
    which is what the card shows; a card's target lists all of them (`rules:<rule>|<rule>`)."""
    return set(_assessed(command, cwd, outside)[1])


# ── HR-3 part 1: the direct forms of a write into a file that runs later ─────
#
# `run_later_targets` reads a command through shell_grammar's reader (`read`, folders followed) and names what it writes
# that makes something run later: run_later's names (git hooks and config, .envrc, editor tasks and settings, agents'
# settings, package-manager settings, pre-commit and husky), at any depth, and the home-level ones (`_HOME_RUN_LATER`).
# Not CI files nor instruction files (AGENTS.md, CLAUDE.md…): the user's rulings in run_later's docstring. The gate asks
# with it where the kernel's hold doesn't stand (`command_gate.check`, the click-lift rule); hard_rules.never_auto reads
# it too. Pure: no file is read, no folder listed, so a link or a file's contents are not followed (see the docstring).

#: A command, or one write in it, that this can't pin down: the caller treats it as a hit (fails closed). Never a target
#: a write names: a lone `?` is a pattern, which a writer's word never is here (`_expands` makes it unknown first).
RUN_LATER_UNKNOWN = "?"
#: A target that names a git setting for this one run (`git -c`, `--config-env`, `--exec-path=`) rather than a file.
RUN_LATER_SETTING = "git -c "

#: Home-level names that make something run later, below the home folder (`~/…`, `/Users/<name>/…`) or relative to
#: the folder a command runs in (which may be home): shell startup files, git's global config, fish's config folder,
#: ssh's per-user config and rc, launch agents, and Claude Code's user settings file. Agents' settings folders are
#: run_later's names already; the rest of `~/.claude` etc. is `protected-write`'s (once-only already).
_HOME_RUN_LATER = re.compile(
    r"(?:\.(?:zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_profile|bash_login|bash_logout|profile|kshrc|cshrc"
    r"|tcshrc|login|logout)|\.gitconfig|\.config/git/config|\.config/fish|\.ssh/(?:config|rc|authorized_keys)"
    r"|Library/(?:LaunchAgents|LaunchDaemons|StartupItems)|\.claude\.json)(?:/.*)?", re.I)
#: The home-level folders above those names: a copy or move into one may carry one of them in.
_HOME_PARENTS = frozenset({".config", ".config/git", ".ssh", "library"})
_DEPENDENCIES = frozenset(name.casefold() for name in run_later.DEPENDENCY_FOLDERS)
#: Programs that write nothing they are given (redirections are read on their own, `reading.writes`): they read, or
#: delete (a deleted hook runs nothing; deletes have their own rules, `delete-outside`).
_READS_ONLY = frozenset({"cat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ls", "wc", "file",
                         "stat", "diff", "cmp", "od", "hexdump", "shasum", "md5", "cksum", "realpath", "readlink",
                         "basename", "dirname", "du", "echo", "printf", "test", "[", "true", "false", ":", "pwd",
                         "type", "which", "cd", "pushd", "popd", "nl", "strings", "tree",
                         "rm", "rmdir", "unlink", "srm", "trash"})
#: Programs that put their operands somewhere (the last operand, or `-t DIR`, is where): every operand is read as a
#: path, the folder `**` names too (`cp x .git/hooks`), and the destination joined with each source's name.
_COPIERS = frozenset({"cp", "mv", "ln", "install", "ditto", "rsync", "gcp", "gmv", "gln", "ginstall"})
#: Programs that write or change the files they name.
_FILE_WRITERS = frozenset({"tee", "touch", "truncate", "chmod", "chown", "chgrp", "chflags", "xattr", "dd", "gtee",
                           "gtouch", "gtruncate", "gchmod", "gchown", "gchgrp"})
_SEDS = frozenset({"sed", "gsed"})
#: git's options before its subcommand that take a value, and those that don't.
_GIT_GLOBAL_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix",
                                "--attr-source", "--list-cmds"})
_GIT_GLOBAL_FLAGS = frozenset({"-p", "--paginate", "-P", "--no-pager", "--bare", "--no-replace-objects",
                               "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs",
                               "--no-optional-locks", "--no-lazy-fetch", "--no-advice", "--version", "-v", "--help",
                               "-h", "--html-path", "--man-path", "--info-path", "--exec-path"})
#: `git -c` keys that start no program: anything else, for this run, may (core.hooksPath, core.fsmonitor, aliases…).
_GIT_HARMLESS_KEYS = re.compile(r"user\.(?:name|email)|color\.[\w.-]+|advice\.[\w.-]+|core\.quotepath"
                                r"|init\.defaultbranch", re.I)
#: git subcommands that write no working file by a name given on the line (their other effects are not this check's).
#: `remote` and `branch` stay reads on purpose: adding a remote, set-url and setting an upstream write .git/config, but
#: only keys that name no program (a url, a refspec, an upstream). A repository a url names may run its own hooks on a
#: push; a push run here gets its once-only card (`git-push`, HR-2b's push card; it names the remote, not its url).
#: Under this conversation's outside grant with no click, HR-1's floor holds the write (for adding a remote, pinned in
#: tests/server/sbx/test_hr3_git_remote_floor.py); with the sandbox off, or where seatbelt can't start, it lands (a
#: residual, `run_later_targets`).
_GIT_READS = frozenset({"status", "log", "diff", "show", "blame", "ls-files", "ls-tree", "grep", "cat-file",
                        "rev-parse", "add", "describe", "shortlog", "reflog", "check-ignore", "check-attr", "diff-files",
                        "diff-index", "diff-tree", "rev-list", "for-each-ref", "show-ref", "name-rev", "version",
                        "help", "branch", "tag", "fetch", "commit", "remote", "stash", "rm", "switch", "merge-base"})
_GIT_CONFIG_READS = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color",
                               "--get-colorbool", "-l", "--list"})
_GIT_CONFIG_WRITES = frozenset({"--add", "--unset", "--unset-all", "--replace-all", "--rename-section",
                                "--remove-section", "-e", "--edit"})
_GIT_CONFIG_VALUES = frozenset({"-f", "--file", "--blob", "--type", "--default", "--comment", "--value"})
_GIT_CONFIG_FLAGS = frozenset({"--global", "--system", "--local", "--worktree", "--bool", "--int", "--bool-or-int",
                               "--path", "--expiry-date", "-z", "--null", "--name-only", "--show-origin",
                               "--show-scope", "--includes", "--no-includes", "--fixed-value", "--all"})
#: Other programs' own forms that write a file that runs later: (program, verb words) → the file they write.
_TOOL_WRITES = {
    ("npm", ("config", "set")): ".npmrc", ("npm", ("config", "delete")): ".npmrc",
    ("npm", ("config", "edit")): ".npmrc", ("npm", ("config", "fix")): ".npmrc", ("npm", ("set",)): ".npmrc",
    ("pnpm", ("config", "set")): ".npmrc", ("pnpm", ("config", "delete")): ".npmrc", ("pnpm", ("set",)): ".npmrc",
    ("yarn", ("config", "set")): ".yarnrc.yml", ("yarn", ("config", "unset")): ".yarnrc.yml",
    ("yarn", ("config", "delete")): ".yarnrc.yml",
    ("pip", ("config", "set")): "pip.conf", ("pip", ("config", "unset")): "pip.conf",
    ("pip", ("config", "edit")): "pip.conf", ("pip3", ("config", "set")): "pip.conf",
    ("pip3", ("config", "unset")): "pip.conf", ("pip3", ("config", "edit")): "pip.conf",
    ("pre-commit", ("install",)): ".git/hooks/pre-commit", ("pre-commit", ("install-hooks",)): ".git/hooks/pre-commit",
    ("pre-commit", ("init-templatedir",)): ".git/hooks/pre-commit",
    ("direnv", ("allow",)): ".envrc", ("direnv", ("permit",)): ".envrc", ("direnv", ("grant",)): ".envrc",
    ("direnv", ("edit",)): ".envrc",
}
_TOOLS = frozenset(program for program, _ in _TOOL_WRITES) | {"husky"}
#: Indirect writers of a LaunchAgent (the login jobs launchd starts at every login; run_later.HOME_NAMES holds the
#: folder in the kernel): `git maintenance start` writes git's three schedule plists and registers the repository in
#: ~/.gitconfig, `register` that only; `brew services start|restart` writes the service's plist. `brew services run`
#: starts it for this login only, and `stop`, `list`, `info` and `cleanup` write none.
LAUNCH_AGENTS = "~/Library/LaunchAgents"
_GIT_MAINTENANCE_PLISTS = tuple(f"{LAUNCH_AGENTS}/org.git-scm.git.{when}.plist" for when in ("hourly", "daily", "weekly"))
_BREW_PLIST = re.compile(re.escape(LAUNCH_AGENTS) + r"/homebrew\.mxcl\.(?P<service>[^/]+)\.plist")
#: A service word that names its plist as is (`postgresql@16`); a tap's path, `--all` or anything else: the folder.
_BREW_SERVICE = re.compile(r"[A-Za-z0-9][\w@.+-]*")
_BREW_SERVICE_VALUES = frozenset({"--file", "--sudo-service-user", "--max-wait"})


def _home_relative(path: str) -> str | None:
    """`path` below the home folder, as written (`~/x`, `~user/x`, `/Users/name/x`, its Data-volume spelling), or as
    given when it is relative (the command may run in home); None for any other absolute path."""
    if path.startswith("~"):
        _, slash, rest = path.partition("/")
        return rest if slash else ""
    home = re.match(r"(?:/System/Volumes/Data)?/Users/[^/]+(?:/(.*))?\Z", path, re.I | re.S)
    if home:
        return home.group(1) or ""
    return None if path.startswith("/") else path


def _held(path: str, *, below: bool) -> bool:
    """A write to `path` writes a file that runs later: run_later's names at any depth (with its dependency-folder
    exemption) or a home-level one; with `below`, also a folder with one of them at or below it (`.git`, `.vscode`,
    `~/Library`), where a copy or a move may put one. As written and with `.` and `x/..` folded (links not followed)."""
    for spelling in dict.fromkeys((path, posixpath.normpath(path) if path else path)):
        if not spelling:
            continue
        parts = run_later._parts(spelling)
        # inside a dependency folder neither form holds (run_later.family's exemption, which `matches` applies)
        dependency = any(part.casefold() in _DEPENDENCIES for part in parts[:-1])
        if run_later.matches(spelling) or (below and not dependency and run_later._below(parts)):
            return True
        rel = _home_relative(spelling)
        if rel is not None and (_HOME_RUN_LATER.fullmatch(rel)
                                or (below and posixpath.normpath(rel or ".").casefold() in _HOME_PARENTS)):
            return True
    return False


def _in(folder: str, word: str) -> str:
    """`word` as a path from `folder` (shell_grammar's: "" is the work folder)."""
    return word if not folder or word.startswith(("/", "~")) else posixpath.join(folder, word)


def _at(word: str, folders: tuple[str, ...], *, strict: bool) -> list[str]:
    """`word`, in each folder the command may run in, where a write there is held (`_held`, `below`). With `strict` (a
    program that writes the path it is given), a relative word whose folder the reader lost is unknown."""
    if word.startswith(("/", "~")) or (not folders and not strict):
        return [word] if _held(word, below=True) else []
    if not folders:
        return [RUN_LATER_UNKNOWN]
    return [path for path in dict.fromkeys(_in(f, word) for f in folders) if _held(path, below=True)]


def _spellings(word: str) -> tuple[str, ...]:
    """The paths a word may name: itself, the value after its first `=` (`--output=x`, `of=x`) and, for a short
    option, what follows its letter (`-o.envrc`)."""
    out = [word]
    if "=" in word:
        out.append(word.split("=", 1)[1])
    if word.startswith("-") and not word.startswith("--") and len(word) > 2:
        out.append(word[2:])
    return tuple(out)


def _non_options(words: tuple[str, ...]) -> list[str]:
    """The words that are not options (every word after `--`)."""
    out, ended = [], False
    for word in words:
        if ended or word == "-" or not word.startswith("-"):
            out.append(word)
        elif word == "--":
            ended = True
    return out


def _copier_targets(args: tuple[str, ...], folders: tuple[str, ...], program: str) -> list[str]:
    found = [hit for word in args for spelling in _spellings(word) for hit in _at(spelling, folders, strict=True)]
    operands = _non_options(args)
    into = next((args[i + 1] for i, w in enumerate(args[:-1]) if w == "-t"), None) or next(
        (w.split("=", 1)[1] for w in args if w.startswith("--target-directory=")), None)
    if into is not None:
        dest, sources = into, operands
    elif len(operands) >= 2:
        dest, sources = operands[-1], operands[:-1]
    elif len(operands) == 1 and program in ("ln", "gln"):
        dest, sources = ".", operands                       # `ln -s /x/.envrc` makes ./.envrc
    else:
        return found
    for source in sources:
        name = posixpath.basename(source.rstrip("/"))
        if name and name not in (".", ".."):
            found += _at(posixpath.join(dest, name), folders, strict=True)
    return found


def _sed_script_targets(script: str, folders: tuple[str, ...]) -> list[str]:
    """Read command boundaries and substitution fields before interpreting a `w` as a write."""
    def field_end(start: int, delimiter: str) -> int:
        while start < len(script):
            if script[start] == "\\":
                start += 2
            elif script[start] == delimiter:
                return start + 1
            else:
                start += 1
        return len(script) + 1

    found, i = [], 0
    while i < len(script):
        ch = script[i]
        # Addresses, ranges, negation, and groups precede a command. Regex addresses
        # consume their delimiter too, so a `w` in an address is never a command.
        if ch in " \t\r\n;{},!$+~" or ch.isdigit():
            i += 1
            continue
        if ch == "/" or (ch == "\\" and i + 1 < len(script)):
            start = i + (ch == "\\")
            i = field_end(start + 1, script[start])
            continue
        i += 1
        if ch in ("s", "y") and i < len(script):
            delimiter = script[i]
            i = field_end(i + 1, delimiter)
            i = field_end(i, delimiter)
            if ch == "s":
                while i < len(script) and (script[i] in "gpIiMme \t" or script[i].isdigit()):
                    i += 1
                if i < len(script) and script[i] == "w":
                    ch, i = "w", i + 1
        if ch in ("w", "W"):
            end = script.find("\n", i)
            end = len(script) if end < 0 else end
            filename = script[i:end].lstrip(" \t")
            if filename:
                found += _at(filename, folders, strict=True)
            i = end
        elif ch in ("a", "i", "c", "#", "r", "R"):
            # Text and file operands run to the newline, including any semicolons.
            end = script.find("\n", i)
            i = len(script) if end < 0 else end
        else:
            while i < len(script) and script[i] not in ";\n{}":
                i += 1
    return found


def _sed_targets(args: tuple[str, ...], folders: tuple[str, ...]) -> list[str]:
    """In-place operands and inline `w`/`W` or substitution writes; file scripts are unknown.
    Keep the older whitespace/semicolon path scan as an additive conservative check."""
    in_place = any(w.startswith("--in-place") or (w.startswith("-") and not w.startswith("--") and
                                                   ("i" in w[1:] or "I" in w[1:])) for w in args)
    found = [hit for w in _non_options(args) for hit in _at(w, folders, strict=True)] if in_place else []
    for word in args:
        if any(ch in word for ch in " \t\n;"):
            found += [hit for piece in re.split(r"[\s;]+", word) if piece for hit in _at(piece, folders, strict=True)]
    scripts, operands, explicit, ended = [], [], False, False
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        option, equals, value = word.partition("=")
        if ended or not word.startswith("-") or word == "-":
            operands.append(word)
        elif word == "--":
            ended = True
        elif option in ("-f", "--file") or (word.startswith("-f") and not word.startswith("--")):
            return [RUN_LATER_UNKNOWN]
        elif option in ("-e", "--expression"):
            explicit = True
            if not equals:
                if i >= len(args):
                    return [RUN_LATER_UNKNOWN]
                value, i = args[i], i + 1
            scripts.append(value)
        elif word.startswith("-e") and not word.startswith("--"):
            explicit = True
            scripts.append(word[2:])
    if not explicit and operands:
        scripts.append(operands[0])
    for script in scripts:
        found += _sed_script_targets(script, folders)
    return found


def _git_config_targets(args: tuple[str, ...], repo: str, git_dir: str | None,
                        folders: tuple[str, ...]) -> list[str]:
    """`git config` that writes: the file it writes, named (always a hit: git's config can start programs). A read
    (`--get…`, `--list`, `get`, `list`, one operand) writes nothing; an option this doesn't know reads as a write."""
    operands, writes, reads, scope, file, ended = [], False, False, "local", None, False
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        option, equals, value = word.partition("=")
        if ended or not word.startswith("-") or word == "-":
            operands.append(word)
        elif word == "--":
            ended = True
        elif option in _GIT_CONFIG_VALUES:
            if not equals:
                if i >= len(args):
                    return [RUN_LATER_UNKNOWN]
                value, i = args[i], i + 1
            if option in ("-f", "--file"):
                scope, file = "file", value
        elif word in _GIT_CONFIG_WRITES:
            writes = True
        elif word in _GIT_CONFIG_READS:
            reads = True
        elif word in _GIT_CONFIG_FLAGS:
            if word in ("--global", "--system", "--worktree", "--local"):
                scope = word[2:]
        else:
            writes = True                                   # an option this doesn't know: read as a write
    verb = operands[0].lower() if operands else ""
    if not writes and (reads or verb in ("get", "list") or (len(operands) <= 1 and verb not in
                                                              ("set", "unset", "rename-section", "remove-section",
                                                               "edit"))):
        return [RUN_LATER_UNKNOWN] if any(_expands(w) for w in args) else []
    if scope == "global":
        return ["~/.gitconfig"]
    if scope == "system":
        return ["/etc/gitconfig"]
    if scope == "file":
        return _at(file, folders, strict=True) if not _expands(file) else [RUN_LATER_UNKNOWN]
    name = "config.worktree" if scope == "worktree" else "config"
    path = posixpath.join(git_dir, name) if git_dir is not None else posixpath.join(repo, ".git", name)
    if path.startswith(("/", "~")) or not folders:
        return [path]
    return list(dict.fromkeys(_in(f, path) for f in folders))


def _git_targets(args: tuple[str, ...], folders: tuple[str, ...]) -> list[str]:
    """git's direct forms: a `-c` or `--config-env` setting that may start a program in this run, and `--exec-path=`,
    the folder git runs its subcommands from; `git config` writing; `init` and `clone`, which write a repository's hooks (from a template git or its environment may name:
    an assignment before the command is not among the reader's words); `submodule`, which writes .gitmodules and
    the submodules' git folders; any other subcommand's word naming a held path (`git checkout -- .envrc`)."""
    found: list[str] = []
    repo, git_dir, placed = "", None, True
    i = 0
    while i < len(args) and args[i].startswith("-"):
        word = args[i]
        i += 1
        option, equals, value = word.partition("=")
        if option in _GIT_GLOBAL_VALUES:                    # `--git-dir=x`, or the next word (`-c k=v`, `-C x`)
            if not equals:
                if i >= len(args):
                    return [RUN_LATER_UNKNOWN]
                value, i = args[i], i + 1
            if _expands(value):
                placed = False
            if option == "-c":
                key = value.split("=", 1)[0]
                if _expands(value):
                    found.append(RUN_LATER_UNKNOWN)
                elif not _GIT_HARMLESS_KEYS.fullmatch(key):
                    found.append(RUN_LATER_SETTING + key)
            elif option == "--config-env":
                found.append(RUN_LATER_SETTING + value.split("=", 1)[0])
            elif option == "-C":
                repo = posixpath.join(repo, value)
            elif option == "--git-dir":
                git_dir = value
        elif option == "--exec-path" and equals:            # where git runs its subcommands' programs from
            found.append(RUN_LATER_SETTING + option)
        elif word not in _GIT_GLOBAL_FLAGS:
            return [RUN_LATER_UNKNOWN]                      # a global option this doesn't know: the verb can't be placed
    sub = args[i].lower() if i < len(args) else ""
    rest = args[i + 1:]
    if _expands(sub):
        return [*found, RUN_LATER_UNKNOWN]
    if sub == "config":
        targets = _git_config_targets(rest, repo, git_dir, folders)
        return [*found, *([RUN_LATER_UNKNOWN] if targets and not placed else targets)]
    if sub in ("init", "clone"):
        return [*found, posixpath.join(git_dir, "hooks") if git_dir is not None else ".git/hooks"]
    if sub == "submodule":
        verb = next((w.lower() for w in rest if not w.startswith("-")), "")
        if verb in ("", "status", "summary"):
            return found
        return [*found, ".gitmodules" if verb in ("add", "set-url", "set-branch") else ".git/modules"]
    if sub == "maintenance":                                # a LaunchAgent and ~/.gitconfig (`LAUNCH_AGENTS`)
        verb = next((w for w in rest if not w.startswith("-")), "")
        if _expands(verb):
            return [*found, RUN_LATER_UNKNOWN]
        if verb.lower() == "start":
            return [*found, *_GIT_MAINTENANCE_PLISTS, "~/.gitconfig"]
        if verb.lower() == "register":
            return [*found, "~/.gitconfig"]
    if sub in _GIT_READS or not sub:
        return found
    return [*found, *(hit for word in rest for spelling in _spellings(word) if not _expands(spelling)
                      for hit in _at(spelling, folders, strict=False))]


def _tool_targets(program: str, args: tuple[str, ...]) -> list[str]:
    """A package manager's or hook tool's own form that writes its settings or hooks (`_TOOL_WRITES`); husky, any
    form but help (it sets core.hooksPath and writes .husky). A verb that comes from an expansion is unknown."""
    if program in ("npm", "pnpm", "yarn", "pip"):
        values = {
            "npm": {"--prefix", "--location", "--userconfig", "--globalconfig", "--workspace", "-w",
                    "--registry", "--cache", "--loglevel", "--otp"},
            "pnpm": {"--cwd", "-C", "--dir", "--filter", "-F", "--prefix"},
            "yarn": {"--cwd", "-C", "--dir", "--filter", "-F", "--prefix"},
            "pip": {"--python", "--cache-dir", "--log"},
        }[program]
        flags = {"--isolated", "--require-virtualenv", "-v"} if program == "pip" else set()
        verbs, optional, ended, i = [], False, False, 0
        while i < len(args):
            word = args[i]
            i += 1
            if ended or not word.startswith("-") or word == "-":
                verbs.append((word.lower(), optional))
                optional = False
            elif word == "--":
                ended, optional = True, False
            else:
                option, equals, _ = word.partition("=")
                optional = not equals and option not in values | flags
                if option in values and not equals:
                    i += 1
        # An unknown option's following word may be a value or a verb. Keep both
        # readings without constructing exponentially many complete word lists.
        previous, required, found = set(), 0, []
        for word, maybe_value in verbs:
            if _expands(word) and (required < 2 or "config" in previous or "c" in previous):
                return [RUN_LATER_UNKNOWN]
            word = "config" if program == "npm" and word == "c" else word
            for (name, pair), file in _TOOL_WRITES.items():
                if name == program and ((len(pair) == 2 and pair[0] in previous and pair[1] == word)
                                        or (len(pair) == 1 and required == 0 and pair[0] == word)):
                    found.append(file)
            previous = previous | {word} if maybe_value else {word}
            required += not maybe_value
        if found:
            return found[:1]
        # Keep existing prefix hits as conservative holds, even for ambiguous
        # option/value spellings. The new verb scan must not remove a hold.
    verbs = tuple(w for w in args if not w.startswith("-"))
    if any(_expands(w) for w in verbs[:2]):
        return [RUN_LATER_UNKNOWN]
    if program == "husky":
        return [] if not verbs and any(w in ("-h", "--help", "-v", "--version") for w in args) else [".husky"]
    lowered = tuple(w.lower() for w in verbs)
    return [file for (name, words), file in _TOOL_WRITES.items()
            if name == program and lowered[:len(words)] == words][:1]


def _brew_services_targets(args: tuple[str, ...]) -> list[str] | None:
    """`brew services start|restart <service>`: its LaunchAgent, the plist by name when the word is plain, else the
    folder (`--all`, a tap's path). brew's global options (all flags) may come before `services`, and an option may
    come anywhere after it. None: no `services` command here; [] for one that writes no plist."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        i += 1
    if i >= len(args) or args[i].lower() != "services":
        return None
    operands, rest, j = [], args[i + 1:], 0
    while j < len(rest):
        word = rest[j]
        j += 1
        if word.startswith("-") and word != "-":
            j += word.partition("=")[0] in _BREW_SERVICE_VALUES and "=" not in word
        else:
            operands.append(word)
    verb = operands[0] if operands else ""
    if _expands(verb):
        return [RUN_LATER_UNKNOWN]
    if verb.lower() not in ("start", "restart"):
        return []
    service = operands[1] if len(operands) == 2 else ""         # more than one service: the folder (#940 review)
    if service and _BREW_SERVICE.fullmatch(service):
        return [f"{LAUNCH_AGENTS}/homebrew.mxcl.{service}.plist"]
    return [LAUNCH_AGENTS]


def launch_agent(targets) -> tuple[str, dict[str, str]] | None:
    """The card line for a write of a LaunchAgent by its indirect writers (`run_later_targets`' `LAUNCH_AGENTS` rows),
    as a card-purposes.json `fact` key and its values: `launchAgentService` (service) for brew's plist by name,
    `launchAgentGit` for git maintenance's, `launchAgent` for the folder. None: no such target."""
    for target in targets:
        if target in _GIT_MAINTENANCE_PLISTS:
            return "launchAgentGit", {}
        if found := _BREW_PLIST.fullmatch(target):
            return "launchAgentService", {"service": found["service"]}
        if target == LAUNCH_AGENTS:
            return "launchAgent", {}
    return None


def _command_targets(words: tuple[str, ...], folders: tuple[str, ...]) -> list[str]:
    program, args = words[0].lower(), words[1:]             # by name, in any case: the default disk ignores case
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", program) and args[:2] == ("-m", "pip"):
        program, args = "pip", args[2:]
    elif re.fullmatch(r"pip3(?:\.\d+)?", program):
        program = "pip"
    if program == "git":
        return _git_targets(args, folders)
    if program == "brew" and (services := _brew_services_targets(args)) is not None:
        return services
    if program == "find":
        # read-only but for its -fprint family (shell_grammar refuses its -exec family, and any expansion in it)
        return [hit for i, w in enumerate(args[:-1]) if w in ("-fprint", "-fprint0", "-fprintf", "-fls")
                for hit in _at(args[i + 1], folders, strict=True)]
    if program in _READS_ONLY:
        return []
    strict = program in _COPIERS or program in _FILE_WRITERS or program in _SEDS
    if strict and any(_expands(w) for w in args):
        return [RUN_LATER_UNKNOWN]                          # a name or an option the shell makes: can't be pinned
    found = _tool_targets(program, args) if program in _TOOLS else []
    if program in _COPIERS:
        return found + _copier_targets(args, folders, program)
    if program in _SEDS:
        return found + _sed_targets(args, folders)
    return found + [hit for word in args for spelling in _spellings(word) if not _expands(spelling)
                    for hit in _at(spelling, folders, strict=strict)]


def later_unread(command: str, targets: list[str] | tuple[str, ...]) -> bool:
    """Whether `targets` (`run_later_targets`) says no more than that the reader refused the text: it gave up before it
    looked for a write, so what the text plainly names is `unread_shows`'s to find."""
    return tuple(targets) == (RUN_LATER_UNKNOWN,) and _parsed(command).refused


# ── #1353: what the text of a line Arslan can't read plainly shows ───────────
# Full access asks for that much outside the sandbox and no more: a delete or a login item such a line hides is accepted
# (the owner's decision of 2026-12-30). So these are patterns over the text, not a reader: a contrived spelling they miss
# and a card too many are both cheap. The longest text the policy reads takes them under a fifth of a second.
_HERE_TEXT = re.compile(r"(?<!<)(<<-?\s*[\"']?(\w+)[\"']?[^\n<]*)\n.*?(?:\n\s*\2[^\S\n]*(?=\n|$)|\Z)", re.S)
_A_SHELL = re.compile(r"(?<![\w.-])" + _SHELLS + r"(?![\w.-])")
#: Where a command begins, past what starts another and its options: `_plain` puts a \x01 there.
_BEGINS = re.compile(
    r"(?:^|[\n;&|{(][\n;&|{( ]*|(?<![\w.-])(?!command -v)(?:then|do|else|if|while|until|trap|xargs|xcrun|arch|-[a-z]*c|"
    + "|".join(sorted(shell_text._COMMAND_WRAPPER_WORDS | shell_grammar._PLAIN_WRAPPERS))
    + r") ) ?(?:(?:-[^\s;&|({]*|\w+=[^\s;&|({`]*|\d[\d.]*[smh]?) ){0,6}")
_PATH = r"\x01(?:[\w.~$+-]*/)*"
_INTERPRETER = shell_grammar._INTERPRETER.pattern + r"(?![\w/.-])"
_SPELLED_PROGRAM = re.compile(r"\x01[\w./-]*(?:`|\$(?!\w+/|[\s)]|$))")
_ASKED_BY_NAME = re.compile(_PATH + r"(?:open(?!\()|batch|at(?! -l)|osascript|crontab(?! -l)|shortcuts run)(?![\w.-])|launchctl", re.I)
_WRITER = re.compile(r">(?!&)|(?<![\w.-])(?:tee|cp|mv|ln|install|rsync|ditto|dd|touch|truncate|chmod|sed -i|w!)(?![\w-])")
_HELD_NAME = re.compile("(?=[.lpu])(?:" + "|".join((_PROTECTED_NAME, *sorted({
    re.escape(name.split("*")[0].rstrip("/") or name.lstrip("*")) for _, names in run_later.FAMILIES for name in names}))) + ")", re.I)
#: Whose work can be to set something up to run later, or to write a file it names: `_command_targets` tells, as for the
#: command alone.
_SETS_UP = _TOOLS | _COPIERS | {"git", "brew", "curl", "wget"}
_FETCHES = r"(?<![\w.-])(?:curl|wget|fetch(?!\()|nc|ncat|base64 (?:-d|-D|--decode)|xxd -r|openssl (?:enc|base64))(?![\w.-])"
_FETCHED = re.compile(_FETCHES + r"(?:(?!&&)[^\n;])*")
#: `eval`, a process substitution sourced, and a shell or an interpreter given a download in a substitution, or an address.
_RUNS_CODE = re.compile(r"\x01(?:eval |(?:source|\.) <\()|" + _PATH + r"(?:source|\.|" + _INTERPRETER + r")(?: run| -[^\s(]*| ?<{1,3}(?!\()| /dev/stdin|\x01)*"
                        r" ?(?:https?://|(?:<\(|\$\(|`)[ \x01]*" + _FETCHES + ")", re.I)
#: After a download: one with no script of its own (it runs what it is given), or told to read its input, a file made
#: executable, and a download piped into a shell, or into a Python module, but for `json.tool`, which only reads it.
_RUNS_ITS_INPUT = re.compile(_PATH + _INTERPRETER + r"(?: run| -[^\s;&|<]*)* ?(?:$|[\n;&|)]|<(?!<))|\x01chmod (?:-\S+ )*\S*[x1357](?!\S)"
                             r"|" + _PATH + _INTERPRETER + r"(?: run| -[^\s;&|<]+)* - (?![^\n;&|]*<<)"
                             r"|\|[^\n;&|]*(?:" + _PATH + _SHELLS + r"(?![\w./-])|(?<![\w.$-])" + _SHELLS + r" -s?(?!\S))"
                             r"|\|[^\n;&|]*" + _PATH + _INTERPRETER + r"(?: -[^\s;&|<]*)*(?<=m) (?!json(?:\.tool)?(?![\w.-]))", re.I)
_EVALUATES = re.compile(r"(?<![/.\w-])(?:exec|eval|compile|system)(?![/\w.-])|os\.(?:system|popen|exec)|subprocess|child_process"
                        r"|(?<![/\w-])(?:posix_)?spawn|runpy|new Function|(?:instance|class)_eval|(?:perl|ruby)[\d.]* -[^\n`]{0,200}`")
_SAVED = re.compile(r"(?: -\w*o ?|--output(?:-document)?[ =]|> ?|tee |/)([\w.$-]+)(?=$|[\s?#)])")
_RUNS_A_FILE = re.compile(r"\x01(?:(?:source|\.|cd|(?:[\w.~$+-]*/)*" + _INTERPRETER + r") (?:-[^\s;&|]* )*)?([^\s;&|()<>\x01]+)", re.I)
#: A download kept in a variable; an unpacked one; and what then runs from a folder, whose name an archive needn't show.
_FILLED = re.compile(r"(?<!\w)(\w+)=\$\([ \x01]*" + _FETCHES)
_UNPACKS = re.compile(_PATH + r"(?:\w*tar|unzip|ditto|unar|7z)(?![\w.-])")
_RUNS_FROM_A_FOLDER = re.compile(r"\x01(?:[\w.~$+-]*/)+[\w.$+-]|\x01cd [^\x01]*" + _PATH + _INTERPRETER + r"(?: -[^\s;&|]*)* [\w./$]")


@functools.lru_cache(maxsize=64)        # each rule under Full access asks
def _plain(command: str) -> str:
    """The text with its quotes and backslashes, blank runs and here-documents taken out (not one a shell may read), and a
    \\x01 where a command begins."""
    text = re.sub(r"\x01|\\\n|(?<=>)\||(?<=-[ce] [\"'])\n", "", command)  # (`>|`; a script that starts on the next line)
    if not any("<<" in line and _A_SHELL.search(line) for line in text.split("\n")):
        text = _HERE_TEXT.sub(r"\1", text)
    text = re.sub(r"(?<=\w=)([\"'])([^\"'\n;&|$`]*)\1(?=[ \t]+[\w./~])", lambda m: m[2].replace(" ", ""), text)      # (`A="b c" sh`: one word)
    text = re.sub(r"\$\{(\w+)\}", r"$\1", re.sub(r"[\"'\\]|\(\((?!\()", "", text))      # `((`: arithmetic
    text = "\n".join(filter(None, (" ".join(line.split()) for line in text.split("\n"))))
    return _BEGINS.sub("\\g<0>\x01", text)


def words_from(command: str, programs: frozenset[str]) -> list[list[str]]:
    """The words of each command of the text that names one of `programs`, from that name (without its folder) on."""
    def name(word: str) -> str:
        return re.split(r"[/(`]", word)[-1]
    found = ([word.rstrip("`)") for word in part.split()] for part in re.split(r"[\n;&|]", _plain(command).replace("\x01", "")))
    return [[name(words[i]), *words[i + 1:]] for words in found for i in [next((i for i, w in enumerate(words) if name(w) in programs), -1)] if i >= 0]


def spells_a_program(command: str) -> bool:
    """An expansion where a command begins (`$X f`, `r${x}m f`), but for a path in a folder it names (`$HOME/bin/tool`)."""
    return _SPELLED_PROGRAM.search(_plain(command)) is not None


def _runs_fetched_code(plain: str) -> bool:
    """Code the text downloads or decodes and runs at once, or a file it downloads and then runs. Not a download that an
    interpreter's own code on the line reads as data (`| python3 -c …`, `-m json.tool`), unless that code evaluates."""
    if _RUNS_CODE.search(plain):
        return True
    fetched = list(_FETCHED.finditer(plain))
    if not fetched:
        return False
    after = plain[fetched[0].start():]
    names = {name for m in fetched for name in _SAVED.findall(re.sub(r"\| ?\x01(?!tee )\S+", "|", m[0]))}
    names |= {name[:i] for name in names for i, c in enumerate(name[:99]) if i and c == "."}         # (`a-1.2.tgz` unpacks to `a-1.2`)
    unpacked, filled = _UNPACKS.search(after), set(_FILLED.findall(plain))
    return bool(_RUNS_ITS_INPUT.search(after) or _EVALUATES.search(after) or unpacked and _RUNS_FROM_A_FOLDER.search(after, unpacked.end())
                or filled and re.search(_PATH + _INTERPRETER + r"[^\n;&|]*(?: -\w*[ce]|<<<) ?\$(?:" + "|".join(filled) + r")(?!\w)", after)
                or any(names & set(m[1].split("/")) for m in _RUNS_A_FILE.finditer(after)))


def unread_shows(command: str) -> bool:
    """Whether the text of a line Arslan can't read shows what Full access asks for: code it downloads and runs at once, a
    program that is asked by name, a program the shell spells, a command that sets something up to run later, a write
    beside a name that runs later or is protected, or what a never-run rule names (its pattern, here with the quotes out; a
    delete from the Trash asks as any delete)."""
    plain = _plain(command)
    lines = re.sub(r"\x01(?=(?:time|exec|nohup) \x01)", "", plain).replace("\x01", "\n")      # (their rows are read as one: a square)
    sets_up = (_command_targets(tuple(words), ("",)) for words in words_from(command, _SETS_UP))
    return bool(_runs_fetched_code(plain) or any(p.search(lines) for key, p, _, _ in _FORBID_C if key != "trash")
                or _ASKED_BY_NAME.search(plain) or spells_a_program(command) or any(hit != RUN_LATER_UNKNOWN for hits in sets_up for hit in hits)
                or _HELD_NAME.search(plain)
                and any(_WRITER.search(part) and _HELD_NAME.search(part) for part in re.split(r"[\n;&|]", plain)))


def run_later_targets(command: str) -> list[str]:
    """HR-3 part 1: what `command` writes, by a direct form, that makes something run later, as named on its line (and
    joined to a folder its `cd` leads to), each once, in order; [] for none. `[RUN_LATER_UNKNOWN]` (with any it did
    name) when it can't tell: text the reader doesn't understand (an interpreter's script, xargs, eval, find -exec, a
    program named by a path, an assignment to GIT_DIR or GIT_CONFIG*, …), a writer's word the shell expands, or a
    write after a change of folder the reader couldn't follow. The caller treats any non-empty answer as a hit.

    Covered: redirections (`>`, `>>`, `>|`, `&>`, a here-document's command's); `tee`, `touch`, `truncate`, `chmod`,
    `chown`, `chflags`, `xattr`, `dd of=`; `cp`, `mv`, `ln`, `install`, `ditto`, `rsync` (every operand, a held folder
    as one too, and the destination joined with each source's name, `-t DIR`); `sed` in place, and a `w` file in its
    script; `git config` writing (any scope; `--file` when it names a held file), `git -c` and `--config-env` with a
    key that may start a program, `git --exec-path=`, `git init`, `git clone`, `git submodule` (but status);
    LaunchAgents' indirect writers, `git maintenance start` and `register`, `brew services start` and `restart`
    (`LAUNCH_AGENTS`; with git's `--scheduler=crontab` too, which writes the crontab instead); npm,
    pnpm, yarn and pip `config set`…; `pre-commit install`, husky, `direnv allow` and `edit`; and any other program
    (not one that only reads) given a held path as a word, an `=` value or a short option's value. Through the
    reader's wrappers and `bash -c` scripts.

    Not covered (no file is read here): a link already on disk that leads to a held name; what a program writes by
    names it doesn't take on the line (a checkout, merge, pull, patch, archive or copied tree whose contents hold such
    names; a script or a Makefile); a path that reaches a held name only through a variable in a program that isn't a
    writer above; git's other config writers (`remote add`, `branch -u`: reads on purpose, see `_GIT_READS`); CI files
    and instruction files (the user's rulings, run_later)."""
    text = str(command or "")
    if not text.strip():
        return []
    if len(text) > MAX_COMMAND_CHARS:
        return [RUN_LATER_UNKNOWN]
    reading = shell_grammar.read(text, past_braces=True)    # what it names there is named, and the line is unknown still
    carriers = _parsed(text).carriers                       # the same pass: its commands are read's, in order
    if not reading.understood or len(_parsed(text).commands) != len(reading.commands):
        return [RUN_LATER_UNKNOWN]
    found: list[str] = []
    for target, folders in reading.writes:
        found += _at(target, folders, strict=True)
    for index, (words, folders) in enumerate(zip(reading.commands, reading.folders)):
        if index not in carriers:                           # a wrapper's words are its command's, read there
            found += _command_targets(words, folders)
    if _parsed(text).refused:                               # for its quoted braces: the words they make aren't known
        found.append(RUN_LATER_UNKNOWN)
    return list(dict.fromkeys(found))


#: What takes the place of the named file with a new one it wrote beside it, by the letters after which an option of its
#: own ends (`-e` takes the rest of the word).
_EDITORS = {"sed": "ef", "gsed": "ef", "perl": "eEIMmCDFx", "ruby": "eEIrCFKx"}


#: The copiers that put a new file where the old one was.
_REPLACERS = frozenset({"mv", "install", "gmv", "ginstall"})
#: What only changes a file that is there, with a mode, an owner, a flag or an attribute among its words.
_CHANGERS = frozenset({"chmod", "chown", "chgrp", "chflags", "xattr", "gchmod", "gchown", "gchgrp"})


def _edits_in_place(program: str, args: tuple[str, ...]) -> bool:
    """`sed -i`, `perl -pi -e …`, `ruby -i`: whether an option says so."""
    value = False
    for word in args:
        if value:
            value = False
        elif word.startswith("--in-place"):
            return True
        elif not word.startswith("-") or word in ("-", "--"):
            if "sed" not in program:
                return False                                # perl's and ruby's options end at the first other word
        elif not word.startswith("--"):
            for at, letter in enumerate(word[1:], 2):
                if letter == "i" or letter == "I" and "sed" in program:
                    return True
                if letter in _EDITORS[program]:
                    value = at == len(word) and letter in "eEf"
                    break
    return False


def protected_writes(command: str, cwd=None) -> tuple[list[str], list[str]]:
    """The protected places (`command_sandbox.opens_on_click` knows them) that `command` writes by a name on its line, as
    absolute paths: (written by its name, edited in place, moved or replaced where the opening doesn't cover that). For the card that opens them and for what is refused without
    one, so a name the shell makes, a script's text or a line Arslan can't read names nothing here. A link isn't
    followed: its own name is what is named."""
    text, home = str(command or ""), str(Path.home())
    reading, real = shell_grammar.read(text), os.path.realpath(home)
    written: list[str] = []
    edited: list[str] = []
    made: list[str] = []
    # a work folder in an AI tool's folder (Codex keeps its worktrees there) isn't held, so nothing in it has to open
    work = os.path.realpath(cwd) + "/" if cwd else ""

    def paths(word: str, folders: tuple[str, ...]) -> list[str]:
        word = re.sub(r"\A(?:~|\$HOME|\$\{HOME\})(?=/|\Z)", lambda _: real, word)
        if not word.startswith("/"):
            if len(folders) != 1 or folders[0] == "" and not cwd:
                return []                                   # it can't be told which folder it runs in
            word = posixpath.join(os.path.realpath(cwd or "/"), re.sub(r"\A~(?=/|\Z)", lambda _: real, folders[0]), word)
        path = posixpath.normpath(word)
        if path.startswith(home + "/"):
            path = real + path[len(home):]
        return [] if _expands(path) else [path]

    def name(into: list[str], words, folders, there: bool = False) -> None:
        """`there`: a word that is no file's name may be among them, so only what is there counts."""
        for path in (p for word in words for p in paths(word, folders)):
            if path in into or command_sandbox.opens_on_click(path) is None or there and not os.path.lexists(path):
                continue
            if not (work and (path + "/").startswith(work) and command_sandbox.in_tool_folder(work)
                    and command_sandbox.in_tool_folder(path)):
                into.append(path)
    for target, folders in reading.writes:
        name(written, [target], folders)
    # an edit in place is seen in a line the reader refuses too (perl's script is code to it), its folders not
    for words, folders in itertools.zip_longest(_parsed(text).commands, reading.folders, fillvalue=()):
        if not words:
            continue
        program, args = words[0].lower(), words[1:]
        if program in _EDITORS and _edits_in_place(program, args):
            name(edited, filter(None, args), folders, there=True)       # its script and options are words too
        elif program == "git" and "protected-write" in _named_rules(words):
            name(edited, ["/etc/gitconfig" if "--system" in args else "~/.gitconfig"], folders)
        elif not reading.understood:
            continue
        elif program == "dd":
            name(written, [w[3:] for w in args if w.startswith("of=")], folders)
        elif program == "xattr" and not any(re.match(r"-\w*[wdc]", word) for word in args):
            continue                                        # it only reads
        elif program in _FILE_WRITERS:
            for word in _non_options(args):                 # a path from home or `/` is no mode and no owner
                name(written, [word], folders, there=program in _CHANGERS and word[:1] not in ("~", "/", "$"))
        elif program == "mkdir":                            # what isn't there yet, with the folders on the way
            new = [p for word in _non_options(args) for p in paths(word, folders)]
            made += new
            name(written, [q for p in new for q in map(str, (*reversed(Path(p).parents), p))
                           if command_sandbox.opens_on_click(q) is not None and not os.path.lexists(q)], folders)
        elif program in _COPIERS:
            operands = _non_options(args)
            sources, into = operands[:-1], operands[-1] if len(operands) > 1 else ""
            # the disk is asked about home and what is on the list, never about a share the line only reads
            folder = into.endswith("/") or any(p in made or os.path.isdir(p) for p in paths(into, folders)
                                               if (p + "/").startswith(real + "/"))
            here: list[str] = []
            if program in ("mv", "gmv"):                    # it takes them away from where they are
                name(here, sources, folders)
            name(here, [posixpath.join(into, posixpath.basename(s.rstrip("/"))) for s in sources] if folder else [into],
                 folders)
            if here and program not in ("mv", "gmv") and any(
                    os.path.isdir(path) for source in sources for path in paths(source, folders)):
                continue                                    # a whole folder's names aren't on the line
            for path in here:                               # the others copy into the file that is there
                never = program in ("ln", "gln", "rsync")   # a link; a file made beside it first
                replaced = program in _REPLACERS and os.path.lexists(path)
                name(edited if never or replaced else written, [path], folders)
    return written, edited


def run_later_file(targets) -> str:
    """The first file `run_later_targets` named (for the card's line), or "" when it named only a setting or nothing
    it could pin down."""
    return next((t for t in targets if t != RUN_LATER_UNKNOWN and not t.startswith(RUN_LATER_SETTING)), "")


# JXA and any other OSA language than AppleScript (`osascript -l JavaScript`). It can bridge to
# Objective-C, so U11's bare run is plain AppleScript only: wrapped, its Apple Events are blocked.
_OTHER_OSA_LANGUAGE = re.compile(_CMD + r"osascript\b[^\n;&|]*\s-l\s*[\"']?(?!applescript\b)\w", re.I)


# bash 3.2 scans a substitution without knowing here-documents, so text in one can end it early and the rest runs: a
# numbered list in a commit message can delete a folder (#723 review). `$((` is arithmetic and `<<<` a here-string.
_HEREDOC_IN_SUBSTITUTION = re.compile(r"""(?:\$\((?!\()|[<>]\()[^)]*(?<!<)<<-?\s*[\\'"]?\w""")


def heredoc_in_substitution(command: str) -> bool:
    """A here-document inside `$( )`, `<( )` or `>( )`. Misses one after a `)` in the same substitution, which text
    inside the body can't write."""
    return bool(_HEREDOC_IN_SUBSTITUTION.search(str(command or "")))


def other_osa_language(command: str) -> bool:
    """An osascript in a language other than AppleScript (JXA): it cannot reach an app from a command."""
    return _matches(_OTHER_OSA_LANGUAGE, _detection_texts(str(command or "")))


def risk_grade(command: str, *, outside: bool = False) -> str:
    """The LOW/MEDIUM/HIGH grade the confirmation layer speaks (run/ask/forbid)."""
    return {"run": "LOW", "ask": "MEDIUM", "forbid": "HIGH"}[assess(command, outside=outside).level]


# S6 (v0.1.64): the "don't ask again" rules of 0.1.48–0.1.62 (`legacy_rule` rows) are gone: migration 0092
# deleted them, nothing writes one, and their Settings list and `/settings/terminal-rules` went with them.

def describe(rule: str) -> str:
    """What a rule is about, in the words its card used when it asked."""
    for key, _, why in _ASK:
        if key == rule:
            return why
    if rule == _DELETE_OUTSIDE[0]:
        return _DELETE_OUTSIDE[1]
    if rule == OUTSIDE_REACH[0]:
        return OUTSIDE_REACH[1]
    return rule.split(":", 1)[1] if rule.startswith("hermes:") else rule


# ── the consequence a publish, deploy or secret-write card states (⓪Plan's condition on the deploy rule) ──────────
# Filled from the command's own words where they say it, else the registry or service the program is for. Display
# only: no verdict reads it. A word is taken for a name only before any option this can't place, and only where the
# program's own table says that word is a name (#897 review, item 2), so an option's value (a password, a token, a
# secret's value) is never shown as one.
_REGISTRIES = {"npm": "npm", "pnpm": "npm", "yarn": "npm", "cargo": "crates.io", "twine": "PyPI", "uv": "PyPI",
               "poetry": "PyPI", "gem": "RubyGems"}
# The words each program names its package, deploy target, secret and the secret's place with: those options, and the
# first operand after the verb where the program is listed for it. Every other option's value is dropped (twine's,
# uv's and poetry's `-p` is a password, netlify's `-a` a token, gh's `-a` an app kind, eas's `-p` a platform, pulumi's
# `-p` a parallelism), and a `K=v` shows `K` only.
_PACKAGE_NAMES = {"cargo": ("-p", "--package")}
_TARGET_NAMES = {"netlify": ("--site", "--dir"), "fly": ("-a", "--app"), "flyctl": ("-a", "--app"),
                 "heroku": ("-a", "--app"), "railway": ("-s", "--service"), "firebase": ("-P", "--project"),
                 "wrangler": ("--name", "--project-name"), "pulumi": ("-s", "--stack"), "gcloud": ("--project",)}
_TARGET_OPERAND = frozenset({"vercel", "fly", "flyctl", "heroku", "railway", "wrangler", "render", "gcloud"})
_SECRET_NAMES = {"aws": ("--secret-id", "--name")}
_SECRET_OPERAND = frozenset(_SECRET_WRITE) - {"aws"}
_SECRET_PLACES = {"gh": ("-R", "--repo"), "fly": ("-a", "--app"), "flyctl": ("-a", "--app"), "heroku": ("-a", "--app")}
# Where a registry tool publishes (#897 review, item 5): the options that choose it (npm's, pnpm's and yarn's
# `--registry`; cargo's `--registry` name and `--index` URL; twine's `-r, --repository` name and `--repository-url`;
# uv's `--publish-url` and `--index` name; poetry's `-r, --repository`; gem's `--host`), the names and hosts its public
# registry goes by, and the environment settings that choose one too.
_REGISTRY_OPTIONS = {"npm": ("--registry",), "pnpm": ("--registry",), "yarn": ("--registry",),
                     "cargo": ("--registry", "--index"), "twine": ("-r", "--repository", "--repository-url"),
                     "uv": ("--publish-url", "--index"), "poetry": ("-r", "--repository"), "gem": ("--host",)}
_PUBLIC_REGISTRY = {"npm": {"registry.npmjs.org"}, "pnpm": {"registry.npmjs.org"},
                    "yarn": {"registry.npmjs.org", "registry.yarnpkg.com"}, "cargo": {"crates-io", "index.crates.io"},
                    "twine": {"pypi", "upload.pypi.org"}, "uv": {"upload.pypi.org"}, "poetry": {"pypi"},
                    "gem": {"rubygems.org"}}
_REGISTRY_ENV = re.compile(r"(?<![\w$])(?:npm_config_[\w@:./-]*registry|yarn_\w*registry\w*|cargo_registr\w+"
                           r"|twine_repository\w*|uv_publish_(?:url|index)|poetry_repositories_\w+|gem_host\w*"
                           r"|rubygems_host|npm_config_(?:user|global)config|uv_config_file)=", re.I)
#: Options that have a registry tool read other settings, which can name a registry.
_SETTINGS_OPTIONS = ("--userconfig", "--globalconfig", "--use-yarnrc", "--config", "--config-file")
_REGISTRY_VERBS = {("publish",), ("npm", "publish"), ("upload",), ("push",)}
_DEPLOYS = {"vercel": {("deploy",)}, "netlify": {("deploy",)}, "fly": {("deploy",)}, "flyctl": {("deploy",)},
            "heroku": {("container:release",)}, "railway": {("up",)}, "firebase": {("deploy",), ("hosting:channel:deploy",)},
            "wrangler": {("deploy",), ("publish",), ("versions", "deploy"), ("pages", "deploy"), ("pages", "publish")},
            "eas": {("submit",), ("build",)}, **{p: _PUBLISH_MORE[p] for p in ("render", "pulumi", "fastlane", "gcloud")}}
_SERVICES = {"vercel": "Vercel", "netlify": "Netlify", "fly": "Fly.io", "flyctl": "Fly.io", "heroku": "Heroku",
             "railway": "Railway", "firebase": "Firebase", "wrangler": "Cloudflare", "render": "Render",
             "pulumi": "Pulumi", "eas": "EAS", "fastlane": "App Store Connect", "gcloud": "Google Cloud", "gh": "GitHub",
             "doppler": "Doppler", "aws": "AWS", "aws secretsmanager": "AWS Secrets Manager", "aws ssm": "AWS Systems Manager",
             "gcloud secrets": "Google Secret Manager", "gcloud app": "App Engine", "gcloud run": "Cloud Run",
             "gcloud functions": "Cloud Functions", "fastlane pilot": "TestFlight",
             "fastlane upload_to_testflight": "TestFlight", "fastlane upload_to_play_store": "Google Play"}
_REMOVES = frozenset({"delete", "remove", "rm", "unset", "config:unset", "config:remove", "env:unset", "delete-secret"})
# Options that take a value in these CLIs (arity only: whether one is shown is the tables above).
_VALUED = frozenset({"-a", "--app", "-R", "--repo", "--site", "--dir", "--project", "-P", "--service", "-s", "--stack",
                     "--name", "--project-name", "--secret-id", "-p", "--package", "-e", "--env", "--environment", "-t",
                     "--token", "--scope", "--cwd", "-c", "--config", "--region", "--profile", "-o", "--org",
                     "--registry", "-r", "--repository", "--repository-url", "--publish-url", "--index", "--host",
                     "--platform"})
_FLAGS = frozenset({"--prod", "--yes", "-y", "--remote-only", "--detach", "--quiet", "-q", "--json", "--non-interactive",
                    "--no-wait", "--skip-preview", "--dry-run", "--auto-submit"})
_ARTIFACT = re.compile(r"(?P<name>[A-Za-z0-9][\w.]*?(?:-[A-Za-z_][\w.]*?)*)(?:-(?P<version>\d[\w.+]*?))?(?:-[^/]*)?"
                       r"\.(?:tgz|gem|tar\.gz|zip|whl)")


def _scan(words: tuple[str, ...], program: str = "") -> tuple[dict[str, str], str]:
    """The options with values and the first operand, read up to the first option this can't place. An option's arity
    is the program's own (`_OPTION_FLAGS`, `_OPTION_VALUES`), else these CLIs' (`_VALUED`, `_FLAGS`)."""
    flags = _OPTION_FLAGS.get(program, frozenset())
    values = _OPTION_VALUES.get(program, frozenset()) | _VALUED
    named: dict[str, str] = {}
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if not word.startswith("-") or word == "-":
            return named, "" if _expands(word) else word
        option, equals, value = word.partition("=")
        if equals or word in flags:
            pass
        elif option in values and i < len(words):
            value, i = words[i], i + 1
        elif option not in _FLAGS:
            break                       # unknown: its value, if any, could be the next word
        if not _expands(value):
            named.setdefault(option, value)
    return named, ""


def _place(program: str, args: tuple[str, ...], table) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    """(verb, options, rest): the first of `table`'s verbs `args` spells, read past the options before and between its
    words as the rule reads them (`_write_verbs`, #897 review items 1 and 6: `gcloud app --project X deploy`), with
    those options and the words after it. A known option's value is skipped with it; after an option this can't
    place, the next word is the verb's when it is the one due, else that option's value. gcloud's release track may
    lead. None: none of the verbs placed."""
    flags = _OPTION_FLAGS.get(program, frozenset()) | _FLAGS
    values = _OPTION_VALUES.get(program, frozenset()) | _VALUED
    tracks = ((), ("alpha",), ("beta",)) if program == "gcloud" else ((),)
    for verb in sorted(table, key=lambda verb: (-len(verb), verb)):
        for path in (track + verb for track in tracks):
            done, i, options, unknown = 0, 0, [], False
            while i < len(args) and done < len(path) and args[i] != "--":
                word = args[i]
                i += 1
                if word.startswith("-") and word != "-":
                    options.append(word)
                    option, equals, _ = word.partition("=")
                    unknown = not (equals or word in flags or option in values)
                    if not (equals or word in flags) and option in values and i < len(args):
                        options.append(args[i])
                        i += 1
                elif word.lower() == path[done]:
                    done, unknown = done + 1, False
                elif unknown:
                    options.append(word)
                    unknown = False
                else:
                    break
            if done == len(path):
                return verb, tuple(options), args[i:]
    return None


def _registry(program: str, args: tuple[str, ...], text: str) -> str | None:
    """Where a registry tool publishes (#897 review, item 5): None when the command proves the public registry (no
    option or environment setting choosing another, or each naming the public one); else the host they all name; ""
    when that can't be read (a name from the tool's config, a variable, a value that is no URL, a scope's registry,
    two that differ, other settings (`_SETTINGS_OPTIONS`), an address after an option Arslan doesn't know). Every word is
    read, past options this can't place: such an option never hides `--registry`. These tools take the start of an option's
    name for the whole, so that counts as the option too, its value unread."""
    options = _REGISTRY_OPTIONS.get(program, ())
    known = frozenset().union(*_LEADING_OPTIONS.get(program, ()), _OPTION_VALUES.get(program, ()), _OPTION_FLAGS.get(program, ()))
    last = ""                                         # the option Arslan doesn't know right before this word
    chosen = [""] if _REGISTRY_ENV.search(text) else []
    for i, word in enumerate(args):
        if word == "--":
            break
        option, equals, value = word.partition("=")
        if option in options:
            chosen.append(value if equals else args[i + 1] if i + 1 < len(args) else "")
        elif any(len(short) == 2 and word.startswith(short) for short in options):
            chosen.append(word[2:])                   # an attached short value (`-rtestpypi`)
        elif word.startswith("-") and ("registry" in word.lower() or _starts(option, options)
                                       or option in _SETTINGS_OPTIONS or option not in known and _starts(option, _SETTINGS_OPTIONS)):
            chosen.append("")                         # another spelling choosing one (npm's `--@scope:registry=…`)
        elif (last or word.startswith("-") and option not in known) and ("//" in word or "\\" in word):
            chosen.append("")
        last = option if word.startswith("-") and not equals and option not in known and option not in options else ""
    hosts = {_registry_host(program, value) for value in chosen}
    if hosts <= {None}:
        return None
    return hosts.pop() if len(hosts) == 1 else ""


def _starts(option: str, names: tuple[str, ...]) -> bool:
    """`option` is the start of one of the long `names`, with one dash or two. One letter is a short option."""
    word = option.lstrip("-").lower()
    return len(word) > 1 and any(name.startswith("--" + word) for name in names)


def _registry_host(program: str, value: str) -> str | None:
    """None: `value` names the program's public registry; else the host of the URL it is; "" when it is no URL, or has a
    backslash, which these tools don't all read alike."""
    if not value or _expands(value) or "\\" in value:
        return ""
    if value.lower() in _PUBLIC_REGISTRY[program]:
        return None
    try:
        host = urllib.parse.urlsplit(value).hostname if "://" in value else None
    except ValueError:
        host = None
    return "" if not host else None if host in _PUBLIC_REGISTRY[program] else host


def _service(program: str, verb: tuple[str, ...]) -> str:
    """The service a program's verb reaches, else the program's own, else the program's name."""
    return _SERVICES.get(f"{program} {verb[0]}" if verb else "") or _SERVICES.get(program, program)


def _shown(named: dict[str, str], options: tuple[str, ...], word: str = "") -> str:
    """The first of `options` the words gave a value, else `word`; of a `K=v`, `K` only."""
    return (next((named[o] for o in options if named.get(o)), "") or word).split("=", 1)[0]


def _program_line(program: str, rules: set[str]) -> tuple[str, dict[str, str]] | None:
    """The line a covered command gets when its verb isn't read (#897 review, item 4): what its rule says the program
    does there, no more (`fly destroy` is no deploy; an unread secret verb may set or remove)."""
    if "secret-write" in rules and program in _SECRET_WRITE:
        return "changesASecret", {"where": _service(program, ())}
    if "publish" in rules and program in _REGISTRIES:
        return "publishesToARegistry", {}
    if "publish" in rules and program in _DEPLOYS:
        return "changesOn", {"service": _service(program, ())}
    return None


def _words_line(program: str, args: tuple[str, ...], rules: set[str], text: str,
                runner: tuple[str, ...] = ()) -> tuple[str, dict[str, str]] | None:
    """One command's line from its own words (`consequence`), else its program's (`_program_line`). `runner`: the words of
    the npx or npm that starts it, which hands its own `--registry` on."""
    placed = _place(program, args, _SECRET_WRITE.get(program, set()))
    if "secret-write" in rules and placed:
        verb, options, rest = placed
        more, word = _scan(rest, program)
        named = {**_scan(options, program)[0], **more}
        name = _shown(named, _SECRET_NAMES.get(program, ()), word if program in _SECRET_OPERAND else "")
        where = _shown(named, _SECRET_PLACES.get(program, ())) or _service(program, verb)
        key = "removesSecret" if verb[-1] in _REMOVES else "setsSecret"
        return (key, {"name": name, "where": where}) if name else (key.replace("Secret", "ASecret"), {"where": where})
    if "publish" not in rules:
        return None
    placed = _place(program, args, _REGISTRY_VERBS) if program in _REGISTRIES else None
    if placed:
        verb, options, rest = placed
        more, word = _scan(rest, program)
        found = _ARTIFACT.fullmatch(word.rsplit("/", 1)[-1])
        package = _shown({**_scan(options, program)[0], **more}, _PACKAGE_NAMES.get(program, ())) or (
            found and found["name"]) or ""
        version = found["version"] if found and package == found["name"] else ""
        package = f"{package}@{version}" if version else package
        # yarn 2's `npm publish` reads no setting of npm's
        where = _registry(program, (*(runner if verb != ("npm", "publish") else ()), *args), text)
        if where is None:
            return ("publishes", {"package": package, "registry": _REGISTRIES[program]}) if package else (
                "publishesTo", {"registry": _REGISTRIES[program]})
        if where:
            return ("publishesHost", {"package": package, "host": where}) if package else (
                "publishesToHost", {"host": where})
        return ("publishesSomewhere", {"package": package}) if package else ("publishesToARegistry", {})
    placed = _place(program, args, _DEPLOYS.get(program, set()))
    first = next((word.lower() for word in args if not word.startswith("-")), "")
    if not placed and program == "fastlane" and first.startswith("upload_to_"):
        placed = _place(program, args, {(first,)})
    if not placed and program == "vercel":
        lead = _verb(args, _OPTION_VALUES["vercel"])
        if not lead or lead[0].startswith("-"):
            placed = ((), args[:len(args) - len(lead)], lead)     # the bare program deploys the folder it runs in
    if not placed:
        return _program_line(program, rules)
    verb, options, rest = placed
    more, word = _scan(rest, program)
    target = _shown({**_scan(options, program)[0], **more}, _TARGET_NAMES.get(program, ()),
                    word if program in _TARGET_OPERAND else "")
    service = _service(program, verb)
    return ("deploys", {"target": target, "service": service}) if target else ("deploysTo", {"service": service})


# A covered program in command position, for a line the reader did not read (`/usr/local/bin/heroku config:add`).
_COVERED_AT = re.compile(_CMD + r"(?P<program>" + "|".join(sorted(
    map(re.escape, {*_REGISTRIES, *_DEPLOYS, *_SECRET_WRITE, *_PROGRAM_ALIASES}), key=len, reverse=True)) + r")" + _END,
    re.I)
_RULE_TEXT = {key: pattern for key, pattern, _ in _ASK_C if key in {"publish", "secret-write"}}
_SPAN_END = re.compile(r"[;&|\n]")


def told_step(commands: tuple[tuple[str, ...], ...], text: str
              ) -> tuple[int, tuple[str, ...], tuple[str, dict[str, str]]] | None:
    """The step of `commands`, the words of `text`, that `consequence` tells of: the index of its command, its own words
    (those of what a runner starts, where that is the step) and its line. What the click on the card opens goes by it too
    (`sent_to`)."""
    for i, command in enumerate(commands):
        for words in (command, *_started(command)):
            program = words[0].rsplit("/", 1)[-1].lower()
            program = _PROGRAM_ALIASES.get(program, program)
            runner = ()
            if words is not command and program in ("npm", "pnpm", "yarn"):
                runner = tuple(itertools.dropwhile(lambda word: word.lower() not in ("npx", "npm"), command))
                runner = runner[1:runner.index("--") if "--" in runner else None]
            found = _words_line(program, words[1:], _own_rules((program, *words[1:])), text, runner)
            if found:
                return i, words, found
    return None


def consequence(command: str) -> tuple[str, dict[str, str]] | None:
    """The first publish, deploy or secret write in `command` as a card line's key (card-purposes.json `fact`) and its
    values: `publishes` (package, registry), `publishesHost` (package, host) or `publishesSomewhere` (package) by the
    registry it goes to, `deploys` (target, service), `setsSecret` / `removesSecret` (name, where), each with an
    `…To…`/`…A…` form when the words don't name it. A command the rule's text catches but the reader did not read gets
    its program's line (#897 review, item 4). None: no such step."""
    text = str(command or "")
    if step := told_step(_command_words(text), text):
        return step[2]
    for form in _detection_texts(text):
        for match in _COVERED_AT.finditer(form):
            # the rules on this command's own span only (#897 round 2): `gh secret list; heroku config:unset K` is Heroku's
            end = _SPAN_END.search(form, match.end())
            span = form[match.start():end.start() if end else len(form)]
            rules = {key for key, pattern in _RULE_TEXT.items() if pattern.search(span)}
            program = match["program"].lower()
            if found := _program_line(_PROGRAM_ALIASES.get(program, program), rules):
                return found
    return None

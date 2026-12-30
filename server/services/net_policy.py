"""NET-a (v0.1.64): which sites a sandboxed command may reach, judged for each connection at Arslan's local proxy.

Every sandboxed run gets a token in its proxy address (`start_run`, `sandbox_proxy.proxy_url`), registered while it
runs and bound to the process it was started for (`bind`): the proxy serves it only to that process's run (`owns`), and
ends the run's connections with it (`end_run`). The proxy reads each connection's token and asks `admits` about the host
it names, before its own checks (public addresses, the user's trusted devices), which still run as they did. A host is
- `allow`: a package registry (`PACKAGE_HOSTS`; for a command Arslan can't read `UNREAD_HOSTS`), another host that
  installs and builds read from (`DOWNLOAD_HOSTS`; for a command Arslan reads `READ_HOSTS` too), each by its exact
  name, a site in Settings (`sandbox_allowed_sites`), or one the user named in this conversation, or in the one a
  sub-session was started from (`_and_above`; `_named`): in their own words, or by a link they pasted with nothing else
  (not a sub-session's brief, one stored before briefs were tagged too, nor a file's name);
- `outside_only`: seen in outside content this conversation read (recorded where that content is marked:
  `untrusted.mark_external`, `untrusted.carried`), or in any tool's result (`note_sites`) unless the model had typed it
  first (`note_used`), or in any other text the user pasted or brought back from a side chat (`_named` too, from the
  stored messages), and none of the above; and in a sub-session or a side chat, one its parent's conversation would
  refuse now for one of these (`_above`);
- `unknown`: anything else, also a site the command's own text names.
Only `allow` passes (v0.1.69; the user's decision of 2026-12-25). Any other site is refused (403), unless the user
allowed it for this conversation (a `network:<host>` grant) or remembered it for every conversation (a `network:<host>`
rule, v0.1.66: `remembered_sites`), each for the host asked about and what is under it (`_opens`). Before, an `unknown`
one passed: a site that appears nowhere was steered by nothing. It was steered by code nobody had read: a project's
script, a package's install script, the address a tool has built in. An address is judged apart (`judge`), and what the
proxy refuses by its name alone is left to it (`_refused_anyway`). The command is told why (`refusal_note`), and the
user is asked once whether commands in this conversation may reach the site (`offer`), or before the run for a site its
text connects to (NET-b: `preflight`). The card after a run comes after verify's run too (Codex round 1, F8). Where it
can't be asked or isn't answered, the Inbox lists it, and its "In this conversation" there stores what the card's would
(`allow_from_inbox`, F7): not for a scheduled run's entry, since a run with nobody to ask reads no grant (S1).

v0.1.69: what is allowed is allowed at the web ports (`WEB_PORTS`). At another port the same site asks (`port`): a yes, a
rule, an entry in Settings and a refusal name it with that port (`at_port`), and each is for that port alone. A site the
user typed with its port passes there, and a trusted device at every port.

Hosts are compared after IDNA (UTS 46), in lower case, with no port and no trailing dot: the exact host, or a subdomain
of a listed, named or recorded one within that one's own site, never one a public suffix keeps apart from it
(`_covers`). A public suffix is a name anyone can have a site under, as the Public Suffix List says, both its sections
and its wildcard and exception rules (`is_public_suffix`, Codex round 1 F4): it is never a listed, named or recorded
site, nor is a bare TLD (`listable`), and outside content that names one refuses that host alone (`_shared`). An
address is matched only as itself, read in every spelling as the proxy reads a destination (`normalize`), in what the
user typed too (`addresses_in`). A text is read for hosts as people write them, in full-width forms, with an
ideographic full stop for a dot, and with text in a script written without spaces running on into them (`hosts_in`).
Outside content is read with JSON's string escapes undone as well, however deeply JSON nests in it, since it is often
recorded as its JSON (a tool's result, a resumed task's saved progress); what the user typed is read as written. And
what the user typed names a host only where its beginning and end can be told (`_typed_hosts`, Codex round 2): never
a guess at where one begins, which outside content's reading takes (in doubt, more hosts recorded).

Known limits:
- A pasted text is told from a typed one by what the client said of it (`whose_words`): a message from before that, or
  from a client that doesn't say, counts as typed, as it always did. The label of a choice card's pick is sent without
  it, so it names sites too. Where the window couldn't tell which part was pasted, all of it counts as pasted.
- A quoted line is known by its letters and digits in one of Arslan's replies (`_pointers`). One the window shows in other
  letters than the reply has (a formula, a picture, a comment), one of a reply that was still being written when the user
  sent it (its row comes later, and it may hold the user's paste again), and one past `_EFFORT` count as pasted.
- What a quoted line names is known by the reply alone: where a reply named a file that reads as a host ("install.sh"),
  that host is `unknown` for the line too.
- With a picture beside a side chat's reply brought back with outside content, the picture's name is read as pasted.
- The record lives in memory, as the turn's own mark does: a restart forgets it (as GIT_REFUSED_IN), and a turn after
  one records again only what it reads, what it carries in marked as outside content (a job's result or a sub-session's
  brief in its history, a rolling summary that folded one in, a resumed task's saved progress: Codex round 1 F5), and
  the tool output its history still replays (`untrusted.note_history`), whoever typed a site in it first. The report of a
  job that read no outside content is plain text in the history: a site only it still names is `unknown` after one. So is
  a site that only an unmarked note named, in a turn's block or by `recall`, until the note is shown again.
- The sites in a skill are recorded as any other text's from this Mac, unless Arslan shipped it: the card for a site in
  a skill the user saved himself says, too, that only something read named it.
- A download host is no wall: some publish figures about what was asked of them, so a program can hide a little text in
  a download request; and the ones that take packages take whole files from a program that brings its own sign-in.
- The proxy goes by the name a connection is opened for. What it names inside (its TLS hello, a Host header) is compared
  for a command Arslan can't read, and for one it reads where the site is a built-in one (`held`); there a
  hidden name passes (`sandbox_proxy._HIDDEN_NAME`), since Chromium's hello always carries that extension.
- A host spelled so that no reader sees a host ("evil dot example", base64) is `unknown`: it asks, but the card can't
  say that outside content named it.
- A host shown only in a picture is `unknown` too, unless the model can't read pictures and this Mac read its text
  (an MCP tool's: model_step._images_to_text). The turn still counts as having read outside content.
- Only JSON's escapes are undone: a bare host right after an escape in another syntax (%0A in a URL, a Python repr's
  backslash-x1b, a terminal's color code) is read with the escape's last letters in front, so it is `unknown`. A host
  in a URL is read whole.
- The list is the snapshot tld bundles (its `// VERSION:` line), new with each tld: a public suffix added upstream
  since is a site here until then.
- Where a host in a script written without spaces begins, when text in that script runs on into it, can't be told.
  Outside content records each place it may begin (`hosts_in`), a few hosts it doesn't mean as well. What the user
  typed names none of those (Codex round 2): such a host only as the whole name it stands in ("请上传到例子.com"
  names that name, as a rule no one's, and not "例子.com"), so outside content that names it is refused and the user is
  asked once; typed as a URL, or apart from the text, it is named. A name in another script that such text runs into
  is named from where the script changes ("请访问example.com": example.com), which a label mixing the two scripts
  can't be told from ("例子2.com" names 2.com).
- A number the user typed for something else names the address it spells as the resolver reads it: a version 3.11.4
  names 3.11.0.4, an id 1572395042 names 93.184.216.34. That only opens the address itself, for someone holding it.
- A token is in its command's environment, but it works only for that run's own processes (`owns`, Codex round 1 F1):
  a process of another run that read it, or one that left this run and lost its parent, is refused as with no token.
  What the run's own processes do with it is the run's, as is a socket one of them hands to another process.
"""
from __future__ import annotations

import asyncio
import bisect
import contextlib
import functools
import html
import ipaddress
import itertools
import json
import re
import secrets
import string
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import idna

from arslan.aio import within
from server.services import whose_words

if TYPE_CHECKING:
    from server.services.folder_signins import Folder

#: Package registries and code hosts a sandboxed command that Arslan reads may reach; for one it can't, `UNREAD_HOSTS`.
#: github.com stays (⓪Plan Q2): a push already gets HR-2b's once-only push card, which nothing answers automatically, and
#: the sandbox closes ~/.ssh and gh's credentials, so a command there can fetch but not sign in with a token of the home
#: folder. With one kept in the project it can.
#: v0.1.69: by exact name, not their subdomains: upload.pypi.org, uploads.github.com and gist.github.com ask like any
#: site. So do Go's module proxy and checksum database (`RELAYS`). The test for a host here: installs need it, it opens
#: no connection of its own to a server the request names, and it takes no upload that somebody else can read without a
#: sign-in.
PACKAGE_HOSTS = frozenset({
    "pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "registry.yarnpkg.com", "crates.io",
    "static.crates.io", "index.crates.io", "rubygems.org", "index.rubygems.org", "github.com", "api.github.com",
    "codeload.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"})
#: v0.1.69: what stands in the place of `PACKAGE_HOSTS` and `READ_HOSTS` for a command Arslan can't read, where no push
#: or publish card came first: these names alone, not their subdomains (upload.pypi.org), and `DOWNLOAD_HOSTS`. Each
#: serves downloads and takes no package.
UNREAD_HOSTS = frozenset({
    "pypi.org", "files.pythonhosted.org", "static.crates.io", "index.crates.io", "codeload.github.com",
    "objects.githubusercontent.com", "release-assets.githubusercontent.com"})

#: v0.1.69: hosts that installs and builds read from, by exact name, for a command Arslan reads and for one it can't: a
#: file of a repository, PyTorch's own index, Corepack's Yarn, Prisma's engines, JSR's modules for npm, and the rustup
#: script. For a command Arslan can't read the connection has to name the host itself. The test for a host here:
#: (a) its name takes nothing from a caller;
#: (b) its operator runs no hosting that anybody can publish to behind the same servers;
#: (c) on a delivery network, that network says it refuses a request for another name than the connection's (`REFUSES`);
#: and its documented use is a line Arslan can't read. Another host that installs or builds read from goes to `READ_HOSTS`.
DOWNLOAD_HOSTS = frozenset({
    "raw.githubusercontent.com", "download.pytorch.org", "download-r2.pytorch.org", "repo.yarnpkg.com",
    "binaries.prisma.sh", "npm.jsr.io", "sh.rustup.rs"})
#: (c) for each of them: the network, what says the host is on it, and what the network's own documentation says (read
#: 2026-12-30). None: no documentation found that says which network it is on.
_CLOUDFRONT = ("https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/CNAMEs.html (Domain fronting): a request for "
               "a name of another AWS account than the connection's gets 421; one that names no host at all is let in, which "
               "Arslan's proxy refuses for a command it can't read")
_CLOUDFLARE = ("https://developers.cloudflare.com/support/troubleshooting/http-status-codes/4xx-client-error/error-421/: a request "
               "whose Host isn't the connection's name gets 421 from Cloudflare itself")
REFUSES: dict[str, str | None] = {
    "sh.rustup.rs": ("CloudFront (https://github.com/rust-lang/rustup/blob/master/ci/sync-dist.py clears its cache there). "
                     + _CLOUDFRONT),
    "npm.jsr.io": f"Cloudflare (https://github.com/jsr-io/jsr, its README). {_CLOUDFLARE}",
    "raw.githubusercontent.com": None, "download.pytorch.org": None, "download-r2.pytorch.org": None,
    "repo.yarnpkg.com": None, "binaries.prisma.sh": None}
#: The same, by exact name, for a command Arslan reads alone; one it can't read asks. jsr.io serves modules and takes
#: packages too; the hosts of Google's fonts share their servers with other services, and deno.land shares its servers
#: with Deno's hosting (public DNS listings). Playwright's browsers and uv's own releases are fetched by lines Arslan
#: reads. On no list: static.rust-lang.org, which the rustup script fetches from next.
READ_HOSTS = frozenset({"jsr.io", "fonts.googleapis.com", "fonts.gstatic.com", "deno.land",
                        "cdn.playwright.dev", "releases.astral.sh"})
_RUNNER_DOC = "D: https://docs.github.com/en/actions/reference/runners/self-hosted-runners"
#: Where each built-in host comes from. "R: a tool": that tool's own request for it was recorded. "D: a page": the
#: tool's or the host's documentation names it. A name without one doesn't go on a list.
HOST_SOURCES = {
    "pypi.org": "R: pip and uv", "files.pythonhosted.org": "D: https://docs.pypi.org/api/index-api/",
    "registry.npmjs.org": "R: npm, npx and deno", "registry.yarnpkg.com": "D: https://yarnpkg.com/getting-started/qa",
    "crates.io": "D: https://doc.rust-lang.org/cargo/reference/registry-web-api.html",
    "static.crates.io": "D: https://forge.rust-lang.org/infra/docs/cdn.html",
    "index.crates.io": "R: cargo build and cargo install",
    "rubygems.org": "R: gem and bundle", "index.rubygems.org": "R: bundle",
    "github.com": "R: git, swift and cargo", "api.github.com": "R: cargo, for a git dependency",
    "codeload.github.com": _RUNNER_DOC, "objects.githubusercontent.com": _RUNNER_DOC,
    "release-assets.githubusercontent.com": _RUNNER_DOC,
    "raw.githubusercontent.com": "R: curl",
    "fonts.googleapis.com": "D: https://web.dev/articles/font-best-practices",
    "fonts.gstatic.com": "D: https://web.dev/articles/font-best-practices",
    "download.pytorch.org": "R: uv, with that index",
    "download-r2.pytorch.org": "D: https://download.pytorch.org/whl/cpu/torch/",
    "repo.yarnpkg.com": "D: https://raw.githubusercontent.com/nodejs/corepack/main/config.json",
    "binaries.prisma.sh": "D: https://www.prisma.io/docs/orm/v6/reference/environment-variables-reference",
    "jsr.io": "R: deno add", "npm.jsr.io": "D: https://jsr.io/docs/npm-compatibility", "deno.land": "R: deno run",
    "cdn.playwright.dev": ("D: https://raw.githubusercontent.com/microsoft/playwright/main/packages/"
                           "playwright-core/src/server/registry/index.ts"),
    "releases.astral.sh": "D: https://docs.astral.sh/uv/reference/environment/",
    "sh.rustup.rs": "D: https://rust-lang.github.io/rustup/installation/other.html",
}

#: v0.1.69: hosts that fetch from a server the request names. Never built in; the user's yes to one holds as to any
#: site, and its card and its row in Settings say so (`KNOWN_FOR`).
RELAYS = frozenset({"proxy.golang.org", "sum.golang.org"})
#: Hosts where anybody can have a place of their own to receive what is sent.
ANYBODYS = frozenset({"storage.googleapis.com"})
#: Host → the sentence about it, by its key in card-purposes.json (`card`) and in Settings (`sandboxNet`).
KNOWN_FOR = {**dict.fromkeys(RELAYS, "siteRelay"), **dict.fromkeys(ANYBODYS, "siteAnybody")}
#: Hosts one tool always asks for together: a yes to one is a yes to all. Hugging Face's as its page gives them
#: (https://huggingface.co/docs/hub/datasets-downloading).
TOGETHER = (RELAYS, frozenset({
    "huggingface.co", "cas-server.xethub.hf.co", "cas-server.xethub-eu.hf.co", "transfer.xethub.hf.co",
    "transfer.xethub-eu.hf.co", "us.aws.cdn.hf.co", "us.gcp.cdn.hf.co", "cdn-lfs-us-1.hf.co", "cdn-lfs-eu-1.hf.co"}))
#: Delivery networks of one owner that name a host for each file (YouTube's `rr3---sn-….googlevideo.com`): a refusal, a
#: card and an entry name the site, not the file's host, or every file would ask and no yes would hold for the next one.
ONE_SITE = frozenset({"googlevideo.com"})

#: The Public Suffix List as the `tld` package bundles it (a locked dependency: THIRD_PARTY_NOTICES.md): upstream's
#: file at the commit its `// COMMIT:` line names, MPL-2.0. Codex round 1, F4: the whole list, not a short set kept
#: here. Read as a file on first use, and never through tld's own lookups, which fetch the list over the network when
#: their copy is missing: nothing here goes online. The app carries it by packaging/arslan-server.spec, and its
#: selftest asks it (packaging/server_entry.py).
_SUFFIX_LIST = ("tld", "res", "effective_tld_names.dat.txt")


def _suffix_list_text() -> str:
    package, folder, name = _SUFFIX_LIST
    try:
        return (resources.files(package) / folder / name).read_text(encoding="utf-8")
    except (ImportError, OSError) as exc:
        raise RuntimeError(f"NET-a: the Public Suffix List ({'/'.join(_SUFFIX_LIST)}) can't be read: {exc}") from exc


@functools.cache
def _psl() -> tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str]]:
    """The list's rules, each name as `normalize` writes one: its rules; its wildcard rules (`*.ck`) less their `*.`;
    its exception rules (`!www.ck`) less their `!`; and its TLDs, an IDN one both in its own script and after IDNA.
    Read once. Both sections count, ICANN's and the PRIVATE one (F4): the private one is shared hosting (github.io,
    blogspot.com, s3.us-east-1.amazonaws.com), where anyone gets a site, so naming or listing one of those must vouch
    for none of its tenants. Browsers keep sites apart by both sections too."""
    rules: set[str] = set()
    wildcards: set[str] = set()
    exceptions: set[str] = set()
    tlds: set[str] = set()
    for line in _suffix_list_text().splitlines():
        rule = line.split(maxsplit=1)[0] if line.strip() else ""        # a rule is read up to its first space
        if not rule or rule.startswith("//"):
            continue
        kind, name = ((exceptions, rule[1:]) if rule.startswith("!") else
                      (wildcards, rule[2:]) if rule.startswith("*.") else (rules, rule))
        tlds.add(name.rsplit(".", 1)[-1].lower())
        try:
            written = name.lower() if name.isascii() else idna.encode(name, uts46=True).decode("ascii")
        except idna.IDNAError:
            continue                     # no host is written so (`normalize` reads none), so no host is under it
        kind.add(written)
        tlds.add(written.rsplit(".", 1)[-1])
    return frozenset(rules), frozenset(wildcards), frozenset(exceptions), frozenset(tlds)


def _suffix_labels(name: str) -> int:
    """How many of `name`'s last labels are its public suffix, by the list's own algorithm (publicsuffix.org/list): an
    exception rule that matches prevails, and its suffix is the rule less its first label (`!www.ck`: ck); else the
    longest rule that matches, a wildcard's `*` matching any one label in its place (`*.ck`: foo.ck); else the last
    label alone (the implicit `*`)."""
    rules, wildcards, exceptions, _ = _psl()
    labels = name.split(".")
    tails = [".".join(labels[i:]) for i in range(len(labels))]
    for i, tail in enumerate(tails):
        if tail in exceptions:
            return len(labels) - i - 1
    for i, tail in enumerate(tails):
        if tail in rules or (i + 1 < len(tails) and tails[i + 1] in wildcards):
            return len(labels) - i
    return 1


def is_public_suffix(name: str) -> bool:
    """`name`, as `normalize` writes one, is a public suffix: a TLD, or a name anyone can have a site under."""
    return _suffix_labels(name) >= name.count(".") + 1


#: A name's labels, after IDNA: letters, digits, "-" and "_" (some real hosts carry one).
_NAME = re.compile(r"[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63})*")
#: One part of an IPv4 address as inet_aton reads it: hex (0x), octal (a leading 0) or decimal.
_PART = re.compile(r"0x[0-9a-f]*|0[0-7]*|[1-9][0-9]*")
#: A last label that is a number: no TLD is, so such a name is an address in some spelling, or no host.
_ENDS_IN_NUMBER = re.compile(r"(?:^|\.)(?:0x[0-9a-f]*|[0-9]+)$")
#: Hosts a text names: a URL's host (after any user part), a bare name with a dot ending in letters (or punycode), and
#: a dotted IPv4 address. A run of a scheme's characters is read once, whole (`*+`), and names no host (group 1 None)
#: with no "://" and host after it: a scheme can only end where the run does, so a try from a later letter of the run
#: reads to the same end and fails too. Tried from each letter, a run of 65,536 (a.a.a...) took seconds.
_URL_HOST = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*+(?:://(?:[^\s/?#@\[\]]*@)?(\[[^\]\s/]*\]|[^\s/?#:@\[\]<>'\"`]+))?")
_BARE_NAME = re.compile(r"(?<![\w.-])((?:[^\W_](?:[\w-]{0,61}[^\W_])?\.)+(?:[^\W\d_]{2,63}|xn--[a-z0-9-]{1,59}))"
                        r"(?![\w-])", re.I)
_BARE_IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w-]|\.\w)")
#: A URL's host as `_URL_HOST` reads one, after any "://": in what the user typed (`_typed_hosts`) where a URL says it
#: begins, text in any script running into its scheme too.
_AFTER_SCHEME = re.compile(r"://(?:[^\s/?#@\[\]]*@)?(\[[^\]\s/]*\]|[^\s/?#:@\[\]<>'\"`]+)")
#: A token that may spell an address (inet_aton's IPv4 forms; IPv6, bracketed or not; with a port), never one inside a
#: longer name or word: `normalize`, the proxy's own reading of a destination, says which one is.
_ADDRESS = re.compile(r"(?<![\w.-])[0-9a-fx:.]+(?![\w-]|\.\w)", re.I | re.A)
#: Scripts written without spaces between words, as code point ranges: Thai and Lao, Myanmar, Hangul's jamo, Khmer,
#: the CJK radicals, symbols and punctuation, kana, Bopomofo, Han, Hangul, and Han's compatibility and supplementary
#: planes. Text in them runs straight on into a host beside it: a host in another script begins or ends where they do.
_SPACELESS_RANGES = ((0x0E00, 0x0EFF), (0x1000, 0x109F), (0x1100, 0x11FF), (0x1780, 0x17FF), (0x2E80, 0x2FDF),
                     (0x3000, 0x31FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xA960, 0xA97F), (0xAC00, 0xD7FF),
                     (0xF900, 0xFAFF), (0x20000, 0x3FFFF))
_SPACELESS = re.compile("[" + "".join(f"{chr(low)}-{chr(high)}" for low, high in _SPACELESS_RANGES) + "]")
#: The ideographic full stop, which IDNA (UTS 46), and so curl and browsers, read as a host's dot (NFKC makes the
#: half-width one it, and the full-width one a dot). In a text it is that where a host has one: between two labels in
#: ASCII ("evil。example"), or before a TLD the list has that ends there. Anywhere else it ends a sentence, and stays:
#: as dots, sentences in CJK would run together into names.
_STOP = chr(0x3002)
_STOP_IN_ASCII = re.compile(f"(?<=[a-z0-9-]){_STOP}(?=[a-z0-9-])", re.I | re.A)
_STOP_BEFORE_LABEL = re.compile(_STOP + r"(?=([^\W_][\w-]{0,62})(?![\w-]))")
#: A host's last label as written in ASCII: letters, or punycode. In another script a TLD is one the list has.
_ASCII_TLD = re.compile(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}", re.I)
#: A label in ASCII, as one between a host's first label and its TLD.
_ASCII_LABEL = re.compile(r"[a-z0-9_-]{1,63}", re.I | re.A)
#: Up to four labels after a dot, in any script: the first may run on into other text (`_tld_cuts`).
_LABELS_AFTER = re.compile(r"(?:\.[^\W_][\w-]{0,62}){1,4}")
#: How far before a dot a host in a spaceless script may begin: a label of more such characters is past IDNA's 63
#: bytes (20 of Han or Hangul, 31 of kana).
_LEAD_KEPT = 32
#: How many hosts a text may name by where one in a spaceless script may begin (`hosts_in`): a page of them can't
#: stall the turn reading it.
_GUESSES_KEPT = 1024
#: A JSON string escape (RFC 8259): a letter's (\n, \t, \r, \b, \f), \" and \/, or a character by its code (\uXXXX, as
#: json.dumps writes all but ASCII by default), after one backslash or more, since JSON inside JSON (a command's output
#: that was JSON, in its result's JSON) escapes each backslash again. Left as written, an escape's letter or code runs
#: on into the host after it. An escaped backslash stays: a backslash stands apart from a host anyway. A run of
#: backslashes is read once, from its first (a long run is no slower to read than any other text).
_JSON_ESCAPE = re.compile(r'(?<!\\)\\++(?:u([0-9a-fA-F]{4})|([bfnrt"/]))')
_JSON_ESCAPED = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", '"': '"', "/": "/"}


def _ipv4(host: str) -> ipaddress.IPv4Address | None:
    """`host` read as inet_aton reads it, the resolver's reading of an address in any spelling: one to four parts, the
    last filling the bytes left, so 1572395042, 0x5db8d822, 0135.0270.0330.042 and 93.12113954 are 93.184.216.34."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4 or not all(_PART.fullmatch(part) for part in parts):
        return None
    *head, last = [int(p[2:] or "0", 16) if p.startswith("0x") else int(p, 8) if p.startswith("0") else int(p)
                   for p in parts]
    if any(value > 255 for value in head) or last >= 1 << (8 * (4 - len(head))):
        return None
    return ipaddress.IPv4Address(sum(value << (8 * (3 - i)) for i, value in enumerate(head)) + last)


def _ip(name: str | None):
    try:
        return ipaddress.ip_address(name or "")
    except ValueError:
        return None


def normalize(text) -> str | None:
    """A host as everything here holds it: lower case, IDNA (UTS 46) for a name that isn't ASCII, no port, no trailing
    dot, and an address in any spelling as `ipaddress` writes it (an IPv4-mapped one as IPv4). None: no host."""
    host = str(text or "").strip().lower()
    bracketed = host.startswith("[")                     # only an IPv6 address is written in brackets
    if bracketed:
        host = host[1:].partition("]")[0]
    elif host.count(":") == 1:
        host, _, port = host.partition(":")
        if not port.isdigit():
            return None
    host = host.rstrip(".")
    if bracketed or ":" in host:
        try:
            address = ipaddress.IPv6Address(host)
        except ValueError:
            return None
        return str(address.ipv4_mapped or address)
    if (address := _ipv4(host)) is not None:
        return str(address)
    if not host.isascii():
        try:
            host = idna.encode(host, uts46=True).decode("ascii")
        except idna.IDNAError:
            return None
    return host if len(host) <= 253 and _NAME.fullmatch(host) else None


def leading_zero(host: str) -> bool:
    """v0.1.69: `host` is an address with a leading zero in it (`010.1.1.1`): one program reads that part as octal, the
    next as decimal, so what is judged may be another address than the one connected to. A name never is
    (`01.example.com`), nor an IPv6 group."""
    from server.registry import net_pin
    name = host.strip("[]").rstrip(".")
    tail = name.rpartition(":")[2]
    return bool(re.search(r"(?:^|\.)0\d", tail)) and ("." in tail or tail == name) and net_pin._is_ip_literal(tail)


def _address_like(name: str | None) -> bool:
    """An address in any spelling, or what no reader reads as a host: judged as an address (`judge`)."""
    return name is None or _ip(name) is not None or bool(_ENDS_IN_NUMBER.search(name))


def listable(name: str) -> bool:
    """Whether a list, the user's words or outside content can name `name` as a site, it and its subdomains in it: a
    name with a dot that is no public suffix (`is_public_suffix`). An address is matched only as itself."""
    return "." in name and not _address_like(name) and not is_public_suffix(name)


def _unescaped(text: str) -> str:
    """`text` with each JSON string escape in it undone (`_JSON_ESCAPE`): a surrogate pair is the one character its two
    codes spell, and a lone surrogate U+FFFD."""
    text = _JSON_ESCAPE.sub(lambda escape: chr(int(escape.group(1), 16)) if escape.group(1)
                            else _JSON_ESCAPED[escape.group(2)], text)
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _host_text(text, *, escapes: bool = False) -> str:
    """A text as its hosts are read, as IDNA (UTS 46) reads a host, and so curl and browsers do: NFKC, so a full-width
    form is the ASCII one ("ｅｖｉｌ．ｅｘａｍｐｌｅ"), and an ideographic full stop a dot where a host has one (`_STOP`).
    `escapes`: and with each JSON string escape in it undone (`_unescaped`), then NFKC again for what they spelled."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    if escapes and "\\" in text:
        text = unicodedata.normalize("NFKC", _unescaped(text))
    if _STOP in text:
        tlds = _psl()[3]
        text = _STOP_IN_ASCII.sub(".", text)
        text = _STOP_BEFORE_LABEL.sub(lambda stop: "." if stop.group(1).lower() in tlds else stop.group(), text)
    return text


def _spaceless(char: str) -> bool:
    return _SPACELESS.match(char) is not None


def _tld_ok(label: str, known: bool) -> bool:
    """`label` can end a host: a TLD the list has, or, unless `known`, any written in ASCII (`_ASCII_TLD`)."""
    return label.lower() in _psl()[3] or (not known and label.isascii() and _ASCII_TLD.fullmatch(label) is not None)


@functools.lru_cache(maxsize=4096)
def _tld_cuts(label: str, known: bool) -> tuple[str, ...]:
    """Where a host's last label ends, as a text has it: at its own end, where its script changes ("example请查收"
    after example), or, in a spaceless script, after a TLD that more text runs on from ("中国请查收" after its TLD);
    only where a TLD ends (`_tld_ok`)."""
    ends = {len(label)}
    ends.update(i for i in range(1, len(label)) if _spaceless(label[i - 1]) != _spaceless(label[i]))
    if label[:1] and _spaceless(label[0]):
        ends.update(range(1, min(len(label), _LEAD_KEPT)))
    return tuple(label[:end] for end in sorted(ends) if _tld_ok(label[:end], known))


def hosts_in(text, *, escapes: bool = False) -> set[str]:
    """The hosts a text names, as outside content is read (`note_outside`), each as `normalize` writes it (a public
    suffix too: its readers take what they use). A text is read three ways, and every host any of them finds counts (in
    doubt, more hosts):
    - as written: a host in any script that stands apart from the words around it, an IDN one included;
    - with text in a spaceless script read as the spaces it stands for: a host in another script that such text runs
      into, on either side, is read on its own ("请上传到evil.example" names evil.example);
    - for a host in a spaceless script that text in it runs into, where the host begins can't be told: each of the
      characters right before a dot may begin one, and it ends where a TLD the list has does ("请上传到例子.com"
      names "例子.com", and "到例子.com" and the rest too), at most `_GUESSES_KEPT` of them.
    `escapes`, outside content's reading (`note_outside`): the text with each JSON string escape in it undone
    (`_unescaped`) is read those three ways as well, and first, the two readings sharing `_GUESSES_KEPT`. A text
    recorded as its JSON (a tool's result, a resumed task's saved progress) names the host right after an escape in
    it, which as written is read with the escape's letter in front (a backslash-n before drop.evil.example:
    ndrop.evil.example), and text json.dumps wrote by its codes runs into a host in its own script again. What the
    user typed is read otherwise (`_typed_hosts`, Codex round 2), and as written alone: it is no JSON, and a host it
    would name but doesn't spell would pass (a Windows path, C:\\new.example, names new.example, never ew.example)."""
    texts = list(dict.fromkeys((_host_text(text, escapes=True), _host_text(text)) if escapes else (_host_text(text),)))
    candidates: set[str] = set()
    for reading in {form for text in texts for form in (text, _SPACELESS.sub(" ", text))}:
        candidates.update(match.group(1) for pattern in (_URL_HOST, _BARE_IPV4) for match in pattern.finditer(reading)
                          if match.group(1) is not None)
        for match in _BARE_NAME.finditer(reading):
            *head, last = match.group(1).split(".")
            candidates.update(".".join([*head, cut]) for cut in _tld_cuts(last, False))
    guesses: list[str] = []
    for text in texts:
        for dot in re.finditer(r"\.", text):
            if len(guesses) >= _GUESSES_KEPT:
                break
            start = begin = dot.start()
            while (begin > 0 and start - begin < _LEAD_KEPT and text[begin - 1].isalnum()
                   and _spaceless(text[begin - 1])):
                begin -= 1
            after = _LABELS_AFTER.match(text, start) if begin < start else None
            if after is None:
                continue
            labels, ends = after.group()[1:].split("."), []
            for j, label in enumerate(labels):
                ends.extend(".".join([*labels[:j], cut]) for cut in _tld_cuts(label, True))
                if not (_ASCII_LABEL.fullmatch(label) or label.lower() in _psl()[3]):
                    break              # between a host's first label and its TLD: ASCII labels, or TLDs (`公司.cn`)
            guesses.extend(f"{text[first:start]}.{end}" for first in range(begin, start) for end in ends)
    candidates.update(guesses[:_GUESSES_KEPT])
    return {name for candidate in candidates if (name := normalize(candidate)) is not None}


def _mixed(label: str) -> bool:
    """`label` has text in a spaceless script and in another: where one runs into the other."""
    return len({_spaceless(char) for char in label}) > 1


def _typed_name(name: str, *, url: bool = False) -> str | None:
    """A name in what the user typed (`_typed_hosts`), as the host it names: up to where its last label's script first
    changes, if it does (text in a spaceless script runs on from it there: "evil.example请查收", "例子.com请查收"), and
    then ending in a TLD (`_tld_ok`); with no label that mixes a spaceless script with another, unless it is a URL's
    host (`url`), which begins where the URL says. Elsewhere such a label is where text in one script runs into a name
    in the other ("请访问example.com"), which is read where the script changes. None: no host (an address in a URL is
    `addresses_in`'s)."""
    *head, last = name.split(".")
    end = next((i for i in range(1, len(last)) if _spaceless(last[i - 1]) != _spaceless(last[i])), None)
    labels = [*head, last[:end]]
    if not _tld_ok(labels[-1], False) or (not url and any(map(_mixed, labels))):
        return None
    return ".".join(labels)


def _typed_hosts(text) -> set[str]:
    """Codex round 2: the hosts what the user typed names, each as `normalize` writes it, read only where a host's
    beginning and end can be told, never by a guess (`hosts_in`'s third reading, outside content's alone):
    - a URL's host, from where the URL says it begins, and no host inside it: "https://例子.com/" names "例子.com",
      and not "子.com";
    - a name standing apart from the words around it, in any script (an IDN one included);
    - a name in another script that text in a spaceless script runs into, read with that text as the spaces it stands
      for (`hosts_in`'s second reading): "请访问example.com" names example.com, not that whole run.
    Each ends where its last label's script changes, if it does (`_typed_name`). So a host in a spaceless script that
    text in that script runs into is named only as the whole name it stands in as written ("请上传到例子.com" names
    that, which is no one's as a rule, and not "例子.com"): where it begins can't be told. Read as written, as
    `hosts_in` reads a text (full-width forms, an ideographic full stop), and never as JSON."""
    text = _host_text(text)
    urls = [match.span(1) for match in _AFTER_SCHEME.finditer(text)]
    starts = [start for start, _ in urls]

    def in_url(at: int) -> bool:
        """`at` is inside a URL's host, read above: the last one that begins before it, as they don't overlap (a
        check against each URL took seconds for a paste of many)."""
        i = bisect.bisect_left(starts, at) - 1
        return i >= 0 and at < urls[i][1]
    found = {_typed_name(text[start:end], url=True) for start, end in urls}
    for reading in (text, _SPACELESS.sub(" ", text)):
        found.update(_typed_name(match.group(1)) for match in _BARE_NAME.finditer(reading)
                     if not in_url(match.start(1)))
    return {name for candidate in found if candidate and (name := normalize(candidate)) is not None}


def _apart(text: str, start: int, end: int) -> bool:
    """Whether `text[start:end]`, a token `_ADDRESS` read (so with no ASCII letter or digit beside it), stands apart
    from the words beside it in any script (Codex round 2): beside it on each side, no letter or digit, or one of a
    spaceless script, whose text runs straight into it there ("服务器在10.0.0.5上"). A dot between it and a letter or
    digit of any script joins it to that word as a longer name ("例子.10.0.0.5", as "1.2.3.4.example.com")."""
    def beside(char: str, dot: bool) -> bool:
        return not char.isalnum() or (_spaceless(char) and not dot)
    return ((start == 0 or beside(text[start - 1], text[start] == "."))
            and (end == len(text) or beside(text[end], text[end - 1] == ".")))


def addresses_in(text, *, whole: bool = False) -> set[str]:
    """Codex round 1, F6: the addresses a text spells out, each as the proxy reads a destination (`normalize`), so in
    any spelling: 10.0.0.5, 167772165, 0xa000005, 012.0.0.05, 10.5, [::ffff:a00:5] and ::ffff:10.0.0.5 are each
    10.0.0.5 there, with a port or without. Not one inside a longer name or word, in any script (1.2.3.4.example.com,
    v1.2.3.4, café10.0.0.5, "例子.10.0.0.5": `_apart`). The text is read as `hosts_in` reads it (full-width forms, an
    ideographic full stop). `whole`: not the short forms (10.5, 167772165), which are a version or a count as often."""
    found = set()
    text = _host_text(text)
    for match in _ADDRESS.finditer(text):
        if not _apart(text, *match.span()):
            continue
        token = match.group()
        if whole and token.count(":") < 2 and token.strip(".").count(".") != 3:
            continue
        name = normalize(token)
        if _ip(name) is None:
            name = normalize(token.strip(".").rstrip(":"))  # one that ends a sentence ("at 10.0.0.5:") or follows "..."
        if _ip(name) is not None:
            found.add(name)
    return found


def _plain_addresses(text) -> set[str]:
    """The addresses nobody takes for another number: written whole (four parts, or IPv6) or in a URL, in any spelling."""
    return {name for name in hosts_in(text) if _ip(name) is not None} | addresses_in(text, whole=True)


def _sites_named(texts) -> set[str]:
    """What the user's words name: sites (`listable`) where a host's beginning and end can be told (`_typed_hosts`,
    Codex round 2), and addresses in any spelling the proxy reads (`addresses_in`), each address matched as itself."""
    named: set[str] = set()
    for text in texts:
        named.update(name for name in _typed_hosts(text) if listable(name) or _ip(name) is not None)
        named.update(addresses_in(text))
    return named


def _covers(hosts, name: str) -> bool:
    """`name` is one of `hosts`, or a subdomain of one within that one's site: never across a public suffix (F4), so a
    listed amazonaws.com.cn covers none of the buckets under s3.cn-north-1.amazonaws.com.cn, each its owner's site,
    and a public suffix covers only itself. An address only as itself. One of `ONE_SITE` is also what named a host of it."""
    if name in hosts or name in ONE_SITE and any(host.endswith(f".{name}") for host in hosts):
        return True
    if not hosts or _address_like(name):
        return False
    labels = name.split(".")
    site = _suffix_labels(name) + 1                      # its site's labels: its public suffix, and one more
    return any(".".join(labels[i:]) in hosts for i in range(1, len(labels) - site + 1))


# ── a site at a port ─────────────────────────────────────────────────────────

#: v0.1.69: what a yes to a site opens, a built-in one's place on its list too. Any other port is a yes of its own.
WEB_PORTS = frozenset({80, 443})


def at_port(name: str, port: int | None) -> str:
    """A site as an approval, a card and a run's refusals name it: the host alone at the web ports, else `host:port`
    (an IPv6 address in brackets)."""
    if port is None or port in WEB_PORTS:
        return name
    return f"[{name}]:{port}" if ":" in name else f"{name}:{port}"


def split_port(text) -> tuple[str | None, int | None]:
    """`at_port` read back, in any spelling `normalize` reads: the host, and its port where it isn't a web port.
    (None, None): no host, or no port there can be."""
    written = str(text or "").strip()
    name = normalize(written)
    _, colon, port = written.rpartition(":")
    if name is None or not colon or not port.isdecimal() or not (written.startswith("[") or written.count(":") == 1):
        return name, None
    number = int(port) if len(port) <= 5 else 0
    if not 1 <= number <= 65535:
        return None, None
    return name, None if number in WEB_PORTS else number


def _open_at(entries, port: int | None) -> set[str]:
    """The hosts that `entries`, approvals as `at_port` writes them, open at `port`."""
    wanted = None if port in WEB_PORTS else port
    return {name for name, own in map(split_port, entries) if name is not None and own == wanted}


def _asked_as(name: str) -> str:
    """The site a refusal and a card name for the host `name`: itself, or the one of `ONE_SITE` it is a host of."""
    return next((site for site in ONE_SITE if _covers({site}, name)), name)


def _together(name: str) -> frozenset[str]:
    """The hosts asked for together with `name`, itself among them; empty: it is in no such group."""
    return next((group for group in TOGETHER if name in group), frozenset())


def _opens(entries, port: int | None, name: str) -> bool:
    """Whether the user's `entries` (what they listed, remembered or typed, as `at_port` writes them) open `name` at
    `port`: one of them is that host, one it stands under (`_covers`), or one always asked for together with it."""
    hosts = _open_at(entries, port)
    return _covers(hosts, name) or not hosts.isdisjoint(_together(name))


def _yes_to(name: str) -> list[str]:
    """The names a yes for this conversation may stand under that opens `name`, as refusals and grants name a site, the
    exact one first: that host, each one it stands under within its own site (`_covers`), and those of its group."""
    host, port = split_port(name) if split_folder(name)[1] is None else (None, None)
    if host is None:
        return [name]                                   # a folder's sign-in (`in_folder`), or no host: only itself
    labels = host.split(".")
    above = [parent for i in range(1, len(labels)) if _covers({parent := ".".join(labels[i:])}, host)]
    return [at_port(one, port) for one in dict.fromkeys([host, *above, *sorted(_together(host))])]


def _each_once(sites) -> list[str]:
    """`sites` in order, without one that a yes to another of them opens too (`_yes_to`)."""
    kept: list[str] = []
    for site in dict.fromkeys(sites):
        if not set(_yes_to(site)) & set(kept):
            kept = [*(one for one in kept if site not in _yes_to(one)), site]
    return kept


#: What may be a port a text gives a host: digits after a colon, with nothing after them that would make them more.
_PORT = re.compile(r":([0-9]{1,5})(?![\w:@-]|\.\w)")
_BEFORE_PORT = re.compile(r"[^\s,;()<>'\"`]{1,300}$")
#: How many of them are read in one text: a paste of a page of them can't stall the turn.
_PORTS_KEPT = 200


def _ports_typed(text) -> set[str]:
    """The sites a text the user typed names with a port that isn't a web port ("git.example:8443", in a URL or alone),
    each as `at_port` writes it, by the same reading that names the host without it (`_sites_named`)."""
    text, found, seen = _host_text(text), set(), set()
    for match in _PORT.finditer(text):
        before = _BEFORE_PORT.search(text[max(0, match.start() - 300):match.start()])
        port = split_port(f"x.example:{match.group(1)}")[1]
        if before is None or port is None or (before.group(), port) in seen:
            continue
        if len(seen) >= _PORTS_KEPT:
            break
        seen.add((before.group(), port))
        found.update(at_port(name, port) for name in _sites_named([before.group()]))
    return found


# ── what outside content named, per conversation (in memory) ─────────────────

_outside: dict[str, set[str]] = {}
#: The public suffixes outside content named, per conversation. None is a site (`listable`): it covers no one's site
#: under it. But each is a host as reachable as any, and refused as itself alone: a bucket endpoint that takes
#: path-style uploads (s3.us-east-1.amazonaws.com), an EC2 instance's name (a wildcard's: *.compute-1.amazonaws.com).
#: Unrecorded, such a host would be `unknown` and pass, where before F4 it was recorded and refused.
_shared: dict[str, set[str]] = {}


def note_outside(conversation_id: str | None, text: str | None = None) -> None:
    """This conversation read outside content (`untrusted.mark_external`, a turn that carried some in); `text`, what was
    read where the caller has it, adds the sites it names, and the public suffixes it names to `_shared`: read as
    written and as its JSON (`hosts_in`'s `escapes`), as it may be recorded."""
    if not conversation_id:
        return
    hosts = _outside.setdefault(conversation_id, set())
    for name in hosts_in(text, escapes=True) if text else ():
        if listable(name):
            hosts.add(name)
        elif "." in name and not _address_like(name):
            _shared.setdefault(conversation_id, set()).add(name)


# ── what every other tool result named, and what the model typed itself ──────
# The sites in a result that doesn't mark its turn (a command's output, a listing) stand in outside content all the
# same, so a command that goes to one asks as for a page's. Kept apart from `_outside`: these leave an address as it is
# judged before outside content (`outside_seen`), and a site the model had typed in a call, or the user on a card, before
# anything named it isn't one that stands only there: its echo says nothing new. A site a marking result names counts
# whoever typed it.

_named_by_tools: dict[str, set[str]] = {}
_used: dict[str, set[str]] = {}
#: The history's texts whose sites were read, by their hash: every turn is given them all again, hundreds of kilobytes in
#: a long conversation, and reading them holds up the server (92 ms for 440 KB).
_replayed: dict[str, set[int]] = {}
#: The names kept for a conversation (a listing's file names read as hosts too). Past it nothing more is kept, and a host
#: that isn't known to be typed first counts as named.
_NAMES_KEPT = 50_000


def _told(conversation_id: str, name: str) -> bool:
    """A tool result that doesn't mark its turn named it, or may have, past `_NAMES_KEPT`."""
    seen = _named_by_tools.get(conversation_id, ())
    return len(seen) >= _NAMES_KEPT or _covers(seen, name)


def _by_a_mark(conversation_id: str, name: str) -> bool:
    """Outside content that marked a turn named it (`note_outside`)."""
    return _covers(_outside.get(conversation_id, ()), name) or name in _shared.get(conversation_id, ())


def _recorded(conversation_id: str, name: str) -> bool:
    """A tool result or other outside content named it, or may have."""
    return _told(conversation_id, name) or _by_a_mark(conversation_id, name)


def _names(text: str) -> set[str]:
    return {name for name in hosts_in(text, escapes=True) if "." in name and not _address_like(name)} if text else set()


def _keep(names: set[str], found: set[str]) -> None:
    names.update(itertools.islice(found, max(0, _NAMES_KEPT - len(names))))


def note_sites(conversation_id: str | None, text: str, *, replayed: bool = False) -> None:
    """A tool's result this conversation was shown, which doesn't mark the turn."""
    if conversation_id:
        names = _names(text) - _used.get(conversation_id, set())
        _keep(_named_by_tools.setdefault(conversation_id, set()),
              {name for name in names if not _by_a_mark(conversation_id, name)} if replayed else names)


def note_replayed(conversation_id: str | None, texts: list[str]) -> None:
    """The tool output its history replays (`untrusted.note_history`), each text read once. A reply shows the pages and
    files its turn read among it, so a site known from those stays known from them alone (`_card` asks which it was);
    after a restart, so does one that a listing of such a turn named."""
    if conversation_id:
        read = _replayed.setdefault(conversation_id, set())
        note_sites(conversation_id, "\n".join(text for text in texts if hash(text) not in read), replayed=True)
        read.update(map(hash, texts))


def forget_replayed(conversation_id: str) -> None:
    """The conversation was deleted. The sites stay known: a command of it can still be running."""
    _replayed.pop(conversation_id, None)


def note_used(conversation_id: str | None, text: str) -> None:
    """What the model typed in its calls, before any of them runs, or the user on a card: a site nothing had named."""
    if conversation_id and text:
        _keep(_used.setdefault(conversation_id, set()),
              {name for name in _names(text) if not _recorded(conversation_id, name)})


def hand_on(from_id: str, to_id: str) -> None:
    """One conversation's words go to another (a sub-session's brief and its report, a side chat's part of its parent):
    the sites it was shown count there too, unless they were typed there first."""
    if from_id in _named_by_tools or from_id in _outside:
        names = _named_by_tools.get(from_id, set()) | _outside.get(from_id, set()) | _shared.get(from_id, set())
        _keep(_named_by_tools.setdefault(to_id, set()), names - _used.get(to_id, set()))


def _outsides(key: str, name: str) -> bool:
    """This conversation knows `name` from outside content or a tool's result, and from nothing typed before."""
    return _by_a_mark(key, name) or (_told(key, name) and name not in _used.get(key, ()))


async def names_a_shown_site(conversation_id: str, text: str) -> bool:
    """Whether `text`, words of this conversation, names a site it knows only from what it was shown, a text the user
    pasted there too, or an address the user didn't name there: which addresses it was shown isn't kept."""
    his, pasted = await _named(conversation_id)
    return pasted is None or any(
        (_outsides(conversation_id, name) or _covers(pasted, name)) and not _covers(his, name)
        for name in _names(text)) or any(
        name not in his and not _ip(name).is_loopback for name in _plain_addresses(text))


def outside_seen(conversation_id: str | None) -> bool:
    return bool(conversation_id) and conversation_id in _outside


def outside_hosts(conversation_id: str | None) -> frozenset[str]:
    return frozenset(_outside.get(conversation_id or "", ()))


# ── the settings: the sites list ─────────────────────────────────────────────

async def remembered_sites() -> list[str]:
    """v0.1.66 (remembered sites): the hosts the user said "Always" to on a site card (`network:<host>` rules), each
    as `normalize` writes it, read as the Sites list is (`_covers`), in every conversation, and with nobody to ask too
    (as Settings › Permissions › Sites commands may always reach already counts there: the design note). A rule that isn't a listable host counts for nothing.
    Unreadable means none: the host is then judged without them."""
    return list(await _remembered_rules())


async def _remembered_rules() -> dict[str, int]:
    """`remembered_sites`, each as `at_port` writes it, with its rule's id (the first rule for it), for counting its
    use."""
    from server.db import session as db_session
    from server.services import permission_store
    try:
        async with db_session.AsyncSessionLocal() as db:
            rules = await permission_store.list_rules(db, "network")
    except Exception:  # noqa: BLE001 — unreadable: nothing remembered counts
        return {}
    out: dict[str, int] = {}
    for rule in rules:
        host, port = (split_port(rule.target.removeprefix("network:")) if rule.target.startswith("network:") else
                      (None, None))
        if host is not None and listable(host):
            out.setdefault(at_port(host, port), rule.id)
    return out


def parse_sites(raw, *, strict: bool = False) -> list[str]:
    """`sandbox_allowed_sites`, a JSON list of hosts, each once as `normalize` writes it, with its port where that isn't
    a web port (`at_port`). An entry no list can hold (a
    public suffix, a bare TLD, not a host) is left out and anything malformed lists nothing; `strict` (a save) raises
    ValueError instead."""
    try:
        entries = json.loads(raw) if raw else []
    except ValueError:
        entries = None
    if not isinstance(entries, list):
        if strict:
            raise ValueError("the sites list is a JSON list of host names")
        return []
    sites: list[str] = []
    for entry in entries:
        name, port = split_port(entry) if isinstance(entry, str) else (None, None)
        if name is None or not (listable(name) or _ip(name) is not None):
            if strict:
                raise ValueError(f"not a site Arslan can list: {str(entry)[:100]}")
            continue
        if (site := at_port(name, port)) not in sites:
            sites.append(site)
    return sites


async def _sites() -> list[str]:
    from server.db import session as db_session
    from server.services import settings_service
    try:
        async with db_session.AsyncSessionLocal() as db:
            return parse_sites(await settings_service.sandbox_allowed_sites(db))
    except Exception:  # noqa: BLE001 — fails closed: an unreadable list allows no site beyond the package hosts
        return []


class _Named(NamedTuple):
    """What a conversation's user messages name: `sites`, the user's, as `at_port` writes them; `pasted`, the
    hosts and addresses in what else they pasted (None: the messages can't be read, so any host may stand there)."""
    sites: frozenset[str] = frozenset()
    pasted: frozenset[str] | None = frozenset()


#: `_named` of each conversation, kept until a message comes or goes (their count and last id).
_named_cache: dict[str, tuple[tuple[int, int], _Named]] = {}

#: A link and nothing else (`_link`): a URL of these schemes, a host or an address as people write one alone, with a path,
#: or git's own "git@host:path". Its host is a group; what follows it is ASCII, as a browser copies it, so no sentence in a
#: script without spaces hides there. No user name but git's: a URL can hold a sentence, or another host, in one.
_LINK_HOST = r"([^\s/?#:@\[\]<>'\"`\\]+|\[[0-9a-f:.]+\])"
_LINK = re.compile(rf"(?:(?:https?|ssh|git|ftp)://(?:git@)?|(?=[^/?#]*\.)){_LINK_HOST}(?::([0-9]{{1,5}}))?(?:[/?#][!-~]*)?"
                   rf"|git@{_LINK_HOST}:[!-~]+", re.I)


def _link(token: str) -> tuple[str, str] | None:
    """The host of a token that is one link and nothing else, and that host with the link's port (`at_port`), else None.
    In angle brackets, or with a full stop behind it, a link is still that."""
    token = token.rstrip(".\u3002")
    if "://" in token and token[0] == "<" and token[-1] == ">":
        token = token[1:-1]
    match = _LINK.fullmatch(token)
    host = match and (match.group(1) or match.group(3))
    name = normalize(host) if host else None
    if name is None or not (_ip(name) is not None or _typed_name(host, url=True) == host):
        return None
    return name, at_port(name, split_port(f"x.example:{match.group(2)}")[1])


def _quotes(content: str, came_in: str | None, pasted_at: str | None) -> list[tuple[int, int]]:
    """The lines of a message that may quote an earlier reply, as the window's "Reply" puts one in (web/src/lib/quote.ts):
    those that start with ">" in a place that isn't the user's. Where the message doesn't say, each that starts so."""
    at, found, start = whose_words.pastes(content, came_in, pasted_at), [], 0
    for line in content.splitlines(keepends=True):
        mark = start + len(line) - len(line.lstrip())
        if content[mark:mark + 1] == ">" and (came_in is None or any(first <= mark < last for first, last in at)):
            found.append((start, start + len(line)))
        start += len(line)
    return found


def _letters(text: str) -> str:
    """A text's letters and digits: what of a reply is the same as stored and as quoted from the window."""
    return re.sub(r"[\W_]+", "", text)


def _shown(reply: str) -> str:
    """One of Arslan's replies about as the window shows it: a link's words without where it goes, no marks around words,
    "&" for "&amp;"."""
    shown = re.sub(r"\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\[\]\n]*\])|[*`]", "", reply)
    return re.sub(r"&#?\w+;", lambda one: html.unescape(one[0]), shown)              # not a link's "&region="


#: How much `_pointers` does for one conversation, in characters looked through: a small fraction of a second.
_EFFORT = 200_000_000


def _pointers(asked: list[tuple[int, str, set[str]]], replies: list[tuple[int, str]]) -> dict[int, set[str]]:
    """By message, which quoted lines that name a site (`asked`: the message's id, the line, its sites) only point to one
    reply from before that message: all of the line stands in that one, and so does each site, as a site there. Both
    lists newest first. Past `_EFFORT` a line points to nothing, so it counts as what it is in its message: thousands of
    pasted lines against thousands of replies would hold up everything else."""
    ids, left = [-at for at, _ in replies], _EFFORT
    found: dict[int, set[str]] = {}
    read: dict[int, tuple[str, str]] = {}
    sites: dict[int, set[str]] = {}
    for message, line, named in asked:
        said, word = _letters(line), max(re.findall("[A-Za-z0-9]+", line), key=len, default="")
        for n in range(bisect.bisect_right(ids, -message), len(replies)):
            reply = replies[n][1]
            left -= 300 + len(reply)
            if left < 0:
                return found
            if word not in reply:                        # most replies are passed over by this alone
                continue
            if n not in read:
                shown = _shown(reply)
                read[n] = shown, _letters(shown)
                left -= 50 * len(reply)
            shown, letters = read[n]
            if said not in letters:
                continue
            if n not in sites:
                sites[n] = _brought(shown)
                left -= 1000 * len(shown)
            if named <= sites[n]:
                found.setdefault(message, set()).add(line)
                break
    return found


def _read(content: str, came_in: str | None, pasted_at: str | None, pointers: set[str]) -> _Named:
    """What one stored message names. By whom is decided by position (`whose_words.pastes`):
    - the user names a host, or a port of it, that stands whole in what they typed, with nothing pasted that goes on from it. Of a pasted
      place only the signs are read here, and each letter as one no host has (`_filled`). So "https://api.example/" is
      theirs before a pasted id, "good.example" isn't before a pasted ".other.example", and a pasted line is no file's
      line (`typed_text`);
    - a pasted place is pasted, whole, whatever its lines start with: a ">" or a file's line can stand in any page. A
      host the user began or ended is read with it (`whose_words.widened`). A place that is nothing but links names the
      sites they go to as typed ones do;
    - a line that quotes an earlier reply (`pointers`) points to text the conversation already holds, so it brings nothing
      of its own: it is left out here, and its site is judged where it stood.
    A message that doesn't say how it came in counts as typed, but for its quoted lines, which are nobody's."""
    from server.orchestrator.arslan import typed_text
    at, links, text = whose_words.pastes(content, came_in, pasted_at), set(), list(content)
    for start, end in at:
        found = [_link(token) for token in content[start:end].split()]
        if None not in found:
            links.update(found)
    for start, end in _quotes(content, came_in, pasted_at):
        if came_in is None or content[start:end] in pointers:
            text[start:end] = " " * (end - start)
    typed = text.copy()
    for start, end in at:
        typed[start:end] = "".join(map(_filled, typed[start:end])).replace("::", "\ufffd\ufffd")     # "::" is an address
    said = typed_text("".join(typed))
    return _Named(frozenset(_sites_named([said]) | _ports_typed(said) | {
        site for link in links if listable(link[0]) or _ip(link[0]) is not None for site in link}),
        frozenset().union(*(_brought("".join(text[start:end])) for start, end in whose_words.widened(content, at)))
        - {host for host, _ in links})


#: What of a pasted text may stay where the user's own words are read (`_filled`): the signs where a host begins or ends, as
#: ASCII has them. A list of what stays, and not of what goes: many characters become letters only when a
#: host is read (`_host_text`), as a circled or a squared one does.
_SIGNS = frozenset(string.punctuation) - {"_"}
#: What stands for every other one: a letter in which no TLD ends, one of a script with spaces and one of a script
#: without, since a host ends where those meet (`_typed_name`).
_OTHERS = ("\u01bf", "\u3005")


@functools.lru_cache(maxsize=4096)
def _filled(char: str) -> str:
    """What stands for a pasted character among the user's words: itself for a sign or a space, else one of `_OTHERS` for
    what is read as a letter, a digit or part of one, and U+FFFD for the rest."""
    form = unicodedata.normalize("NFKC", char).replace(_STOP, ".")         # a host's dot too
    if form in _SIGNS or (len(form) == 1 and form.isspace()):
        return form
    letters = [one for one in form if whose_words.letter(one)]
    return _OTHERS[all(map(_spaceless, letters))] if letters else "\ufffd"


def _brought(text: str) -> set[str]:
    """The hosts and addresses in a text that isn't the user's, read as outside content is (`note_outside`)."""
    return {name for name in hosts_in(text, escapes=True) if "." in name or ":" in name} | addresses_in(text)


def _brief_id(conversation_id: str, ids) -> int | None:
    """Codex round 2, F3: which of a conversation's user messages (`ids`) is a sub-session's brief, tagged or not: a
    sub-session's first. Read from where a brief is, since one stored before `sub_sessions.BRIEF_SOURCE` (every
    sub-session started before NET-a) has no `source`, and a clean one no frame, so it read as typed. Only
    `sub_sessions.create_child` gives an id `CHILD_PREFIX`, as it has since sub-sessions began (SUB3), and the id stays
    when the sub-session is kept as an ordinary conversation or its row is gone. `start` stores the brief as its first
    message, before its job starts and before anyone has its id; ids are never handed out again (migration 0069); and
    an undo takes back a typed turn and the ones after it, never a brief, whose turn is a job's. So every message typed
    there has a larger id. None: this is no sub-session."""
    from server.services import sub_sessions
    return min(ids, default=None) if conversation_id.startswith(sub_sessions.CHILD_PREFIX) else None


async def _quotable(db, conversation_id: str) -> list[tuple[int, str]]:
    """What a message here may quote, newest first: Arslan's replies, as the window has them. In a side chat also what it was
    started from, its parent up to there: the replies, and what the user typed or said."""
    from sqlalchemy import and_, func, or_, select
    from server.db.models import ArslanMessage, ConversationContext
    from server.services import sub_sessions
    reply = ArslanMessage.role == "arslan"
    where = and_(ArslanMessage.conversation_id == conversation_id, reply)
    row = await db.get(ConversationContext, conversation_id)
    if row is not None and row.kind == sub_sessions.SIDE:
        where = or_(where, and_(ArslanMessage.conversation_id == row.parent_id, ArslanMessage.id <= row.branch_message_id,
                                or_(reply, ArslanMessage.came_in.in_(("typed", "spoken")))))
    return [tuple(one) for one in await db.execute(select(ArslanMessage.id, func.coalesce(
        ArslanMessage.display_content, ArslanMessage.content)).where(where).order_by(ArslanMessage.id.desc()))]


async def _and_above(db, conversation_id: str | None) -> list[str]:
    """This conversation, and where it is a sub-session the ones it was started from, nearest first: v0.1.69, a site the
    user typed there counts in it as it does there. Their answers on cards don't (`approvals.SubSessionAsker`: a
    parent's grants never answer for a sub-session). A chain that isn't whole counts this one alone. A side chat is
    judged by itself."""
    from server.db.models import ConversationContext
    from server.services import sub_sessions
    if not conversation_id or not conversation_id.startswith(sub_sessions.CHILD_PREFIX):
        return [conversation_id] if conversation_id else []
    row = await db.get(ConversationContext, conversation_id)
    if row is None or row.kind != sub_sessions.SUB:
        return [conversation_id]
    chain, whole = await sub_sessions._chain(db, row)
    above = [one.id for one in chain[1:] if not sub_sessions.is_deleted(one.id, one)]
    return [conversation_id, *above] if whole and len(above) == len(chain) - 1 else [conversation_id]


async def _opens_here(conversation_id: str | None, port: int | None, name: str) -> bool:
    """Whether what the user typed in this conversation, or in one it was started from (`_and_above`), opens `name`."""
    if not conversation_id:
        return False
    from server.db import session as db_session
    try:
        async with db_session.AsyncSessionLocal() as db:
            conversations = await _and_above(db, conversation_id)
    except Exception:  # noqa: BLE001 — fails closed: one that can't be read adds nothing
        conversations = [conversation_id]
    for one in conversations:
        if _opens((await _named(one)).sites, port, name):
            return True
    return False


async def _named(conversation_id: str | None) -> _Named:
    """What the user's messages in this conversation (role user) name (`_read`). Codex round 1, F3: never a
    sub-session's brief, the commander's words, framed or not (`sub_sessions.BRIEF_SOURCE`; a framed one also by SUB5b's
    header, `untrusted.BRIEF_FROM_OUTSIDE`; one stored before either, by where it is: `_brief_id`, Codex round 2), nor the
    names of the files sent with a message (`typed_text`). A side chat's reply brought back is text the user brings in
    that isn't their words, so its sites are a pasted text's: one that carries outside content is known by its source
    (`side_chats.BACK_SOURCE`, SIDE-2), one that doesn't by its place, or as pasted (`arslan.handle_user_message`). Every
    other user-role row is the user's: from the window, the phone (a chat message, a task's goal), or sent while a turn ran
    (K9b). A choice card's pick is sent as the user's message: its label, shown in full, is what they chose to send."""
    if not conversation_id:
        return _Named()
    from sqlalchemy import func, select
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    from server.orchestrator import memory, untrusted
    from server.services import sub_sessions
    from server.services.side_chats import BACK_SOURCE
    mine = (ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user", memory.not_taken_back())
    try:
        async with db_session.AsyncSessionLocal() as db:
            count, last = (await db.execute(select(func.count(), func.max(ArslanMessage.id)).where(*mine))).one()
            cached = _named_cache.get(conversation_id)
            if cached is not None and cached[0] == (count, last or 0):
                return cached[1]
            rows = (await db.execute(select(ArslanMessage.id, ArslanMessage.content, ArslanMessage.came_in,
                                            ArslanMessage.pasted_at, ArslanMessage.source).where(*mine)
                                     .order_by(ArslanMessage.id.desc()))).all()
            brief = _brief_id(conversation_id, (row.id for row in rows))
            # nothing in one points to a text that is there already: where its sites are from is told by this alone
            back = [_Named(pasted=frozenset(_brought(row.content))) for row in rows if row.source == BACK_SOURCE]
            sent = [(row.id, (row.content, row.came_in, row.pasted_at))
                    for row in rows if row.source != BACK_SOURCE and (
                        row.id != brief and row.source != sub_sessions.BRIEF_SOURCE
                        and not row.content.startswith(untrusted.USER_FRAMES))]
            asked = [(message, line, sites) for message, how in sent if how[1] for line in dict.fromkeys(
                how[0][start:end] for start, end in _quotes(*how)) if (sites := _brought(line))]
            replies = await _quotable(db, conversation_id) if asked else []
    except Exception:  # noqa: BLE001 — fails closed: messages that can't be read name no host, and may hold any
        return _Named(pasted=None)
    pointers = _pointers(asked, replies)
    read = back + [_read(*how, pointers.get(message, set())) for message, how in sent]
    named = _Named(frozenset().union(*(one.sites for one in read)), frozenset().union(*(one.pasted for one in read)))
    _named_cache[conversation_id] = ((count, last or 0), named)
    return named


async def _trusted_device(name: str) -> bool:
    """⓪Plan's carve-out (b): a device the user trusted in the SBX settings counts as listed. An address by
    `trusted_address`'s rule; a name by the name it was trusted under (the proxy's own check still pins its address)."""
    from server.services import sandbox_proxy
    trusted = await sandbox_proxy._trusted()
    if _ip(name) is not None:
        return sandbox_proxy.trusted_address(name, trusted) is not None
    return any(entry.get("host") == name for entry in trusted)


# ── the judgement ────────────────────────────────────────────────────────────

async def judge(host: str, conversation_id: str | None, *, turn_seen: bool = False, port: int | None = None) -> str:
    """`allow`, `outside_only` or `unknown` for `host` in this conversation (the module says which is which), or `port`
    for one that is allowed, but not at `port` (None: a web port).
    `turn_seen`: the run's turn carried outside content in, which counts for an address as this conversation's
    record does."""
    return (await _judged(host, conversation_id, turn_seen=turn_seen, port=port))[0]


#: v0.1.69: why the proxy let a command through to a site, kept beside the site in the record of what it reached
#: (`Run.opened`): a built-in host; one the user named, listed, remembered or trusts, or whose publish, push or upload
#: card they clicked; one a card's yes for this conversation opened. An older step may hold a fourth, "unknown": a site
#: nobody had approved, which passed unasked before form D. For counting; nothing decides by it.
FREE, HIS, GRANT = "free", "his", "grant"
#: What a refusal rests on when it is for a text the user pasted alone (`_judged`); never why a site passed.
PASTED = "pasted"


async def _judged(host: str, conversation_id: str | None, *, turn_seen: bool = False, unread: bool = False,
                  asks: bool = True, sites: dict[str, int] | None = None,
                  port: int | None = None) -> tuple[str, int | None, str | None, bool]:
    """`judge`, and the remembered site's rule when that rule is what let it through (#1103 review P2: its use is
    counted): judged without the remembered sites first; one that covers it turns any other verdict into `allow`, and
    is named with it. One that covers it at the web ports alone leaves another port to ask for (`port`). Then what the
    verdict rests on (`FREE`, `HIS`, `PASTED`; None: none of them), for the record alone. Last, whether without that rule
    it is refused for a text the user pasted alone, which the card and the notes say."""
    verdict, by = await _judged_without_rules(host, conversation_id, turn_seen=turn_seen, unread=unread, asks=asks, port=port)
    name = normalize(host)
    if verdict != "allow" and name is not None:
        rules = sites if sites is not None else await _remembered_rules()
        for remembered, rule_id in rules.items():
            if _opens([remembered], port, name):
                return "allow", rule_id, HIS, by == PASTED
        if at_port(name, port) != name and _opens(rules, None, name) and not await _trusted_device(name):
            return "port", None, None, False
    return verdict, None, by, by == PASTED


async def _judged_without_rules(host: str, conversation_id: str | None, *, turn_seen: bool = False,
                                unread: bool = False, asks: bool = True, port: int | None = None,
                                below: tuple[str, ...] = ()) -> tuple[str, str | None]:
    """The verdict, and what it rests on. `asks`: someone can be asked, so a parent's grant counts (S1). `below`: the
    conversations whose parent this one is asked as (`_above`)."""
    if (name := normalize(host)) is not None and at_port(name, port) != name:
        # v0.1.69: a port that isn't a web port. What the user listed or typed with that port opens it, and a device
        # they trust is trusted at every port; any other allowed site is open at the web ports alone. One nothing
        # allows is judged as at a web port.
        if _opens(await _sites(), port, name) or await _opens_here(conversation_id, port, name):
            return "allow", HIS
        verdict, by = await _judged_without_rules(host, conversation_id, turn_seen=turn_seen, unread=unread, asks=asks,
                                                  below=below)
        return ("port", None) if by in (FREE, HIS) and not await _trusted_device(name) else (verdict, by)
    ip = _ip(name)
    if ip is not None and ip.is_loopback:
        return "allow", None                    # ⓪Plan's carve-out (a): the proxy's own check refuses it, as today
    if name in DOWNLOAD_HOSTS or name in (UNREAD_HOSTS if unread else PACKAGE_HOSTS | READ_HOSTS):
        return "allow", FREE                    # before the messages: a package's download waits for none of them
    if name is not None and (_opens(await _sites(), None, name) or await _opens_here(conversation_id, None, name)):
        return "allow", HIS
    # ⓪Plan (2026-11-14), the address rule: after outside content an address in any spelling (dotted, decimal, hex,
    # octal, short, IPv6, IPv4-mapped; and a name ending in a number, which some resolvers read as one) counts as
    # `outside_only` unless the user named that address or listed it. The named risk: the host record can't hold an
    # address no text spells out, so an injected `curl http://1572395042/` would be `unknown` and pass. The only
    # carve-outs (Codex round 1, F6): loopback (a, above), and the devices the user trusted (b), which count as listed.
    # A LAN address is none: one the user didn't name, list or trust is refused here first, and the proxy's own check
    # (which refuses an untrusted one and offers its device card) runs only once it is allowed here.
    # v0.1.69: before outside content it is `unknown`, which asks too, but one that isn't public (`_refused_anyway`).
    if name is not None and (ip is not None or not _address_like(name)) and await _trusted_device(name):
        return "allow", HIS
    # The user (2026-12-24): a site that stands in a text the user pasted is judged as one in outside content, an
    # address too. It marks neither the turn nor the conversation.
    named = await _named(conversation_id)
    read = _unapproved(name, conversation_id, turn_seen=turn_seen) == "outside_only"
    if read or named.pasted is None or (name is not None and _covers(named.pasted, name)):
        return "outside_only", None if read or named.pasted is None else PASTED
    return await _above(host, conversation_id, asks, below)


def _refused_anyway(name: str | None) -> bool:
    """Whether the proxy's own checks refuse `name` whatever the user answers, by its text alone (no lookup: a name
    nobody approved is never asked of a resolver): a local name, or an address that isn't public. No card asks about it;
    where it is a device, its own card does (`sandbox_proxy.offer`)."""
    from server.registry import net_pin
    if name is None:
        return False
    try:
        net_pin._judge_proxied_name(f"https://{f'[{name}]' if ':' in name else name}/")
    except (net_pin._BlockedHost, ValueError):
        return True
    return False


def _unapproved(name: str | None, conversation_id: str | None, *, turn_seen: bool = False) -> str:
    """What `name`, which nothing allows, is here: `outside_only` or `unknown`."""
    if _address_like(name):
        return "outside_only" if turn_seen or outside_seen(conversation_id) else "unknown"
    return "outside_only" if _outsides(conversation_id or "", name) else "unknown"


async def _above(host: str, conversation_id: str | None, asks: bool, below: tuple[str, ...]) -> tuple[str, str | None]:
    """For a host nothing in this conversation speaks of. A sub-session (and a side chat) works from what its parent's
    conversation holds, so a host that one would refuse now for what it read, or for what the user pasted there, is
    refused here for the same. One it wouldn't, or whose card was answered with a yes there, stays `unknown` and asks for
    itself: only what the user typed above a sub-session opens a site in it, which was asked before this (`_opens_here`)."""
    from server.db import session as db_session
    from server.db.models import ConversationContext
    from server.services import sub_sessions
    try:
        async with db_session.AsyncSessionLocal() as db:
            row = await db.get(ConversationContext, conversation_id) if conversation_id else None
    except Exception:  # noqa: BLE001 — fails closed: a parent that can't be read may refuse it
        return "outside_only", None
    if row is None or row.kind not in sub_sessions.UNDER or not row.parent_id or row.parent_id in below:
        return "unknown", None
    verdict, by = await _judged_without_rules(host, row.parent_id, asks=asks, below=(*below, conversation_id))
    if verdict == "outside_only" and not (asks and await _grant(row.parent_id, normalize(host) or host.lower())):
        return verdict, by
    return "unknown", None


def outside(site: str, conversation_id: str | None = None, *, turn_seen: bool | None = None) -> bool:
    """Whether only outside content named `site` (as a refusal names it) in this conversation (None: the one running).
    `turn_seen`: the turn's mark as a run keeps it, for the proxy, whose own task has no turn."""
    from server.orchestrator import untrusted
    from server.services import tool_outputs
    return _unapproved(split_port(site)[0], conversation_id or tool_outputs.conversation.get(),
                       turn_seen=untrusted.external_seen() if turn_seen is None else turn_seen) == "outside_only"


def _by_the_mark(site: str, conversation_id: str | None, *, unread: bool, mentioned: bool = False) -> bool:
    """v0.1.69 (`permissions.Request.mark_only`): for a site a card is about to ask about, whether none would come
    without the mark. Any site nobody approved asks, whatever was read. Left are the two that ask only once something
    read named them: one the command only mentions (`mentioned`, a card before the run), and one the proxy's own checks
    refuse (`_refused_anyway`), an address among them. Not where a tool's result that marks nothing had named it: that
    asks with no mark too."""
    if split_folder(site)[1] is not None:
        return False
    key, name = conversation_id or "", split_port(site)[0]
    if not _address_like(name) and _told(key, name) and name not in _used.get(key, ()):
        return False
    return mentioned or (not unread and _refused_anyway(name))


# ── the runs the proxy serves ────────────────────────────────────────────────

@dataclass(eq=False)
class Run:
    """One sandboxed command (or MCP server) while its token is registered."""
    token: str
    conversation_id: str | None
    job_id: str | None
    command: str
    seen: Callable[[], bool]                # its turn's outside-content mark as it stands (`untrusted.turn_so_far`)
    asks: bool                              # someone can be asked here: only then does a grant count (S1)
    judged: bool                            # False: an MCP server (design item 7)
    # v0.1.66 (loosening 2): a command Arslan can't read, run online: it may reach only `allow` hosts or this
    # conversation's grants; an `unknown` host is refused as `outside_only` is (`admits`), and the card follows the run
    unread: bool = False
    #: v0.1.69: its work folder (`folder_signins`): where that holds a sign-in for a built-in site that takes uploads,
    #: the site is no built-in one for this run (`_signs_in`). `sends`: where the user clicked this command's own card,
    #: the sites that click opens (`command_gate._opened_by_the_click`), by their exact names, to this run.
    folder: Folder | None = None
    sends: frozenset[str] = frozenset()
    refused: list[str] = field(default_factory=list)       # what the proxy refused it, for its note and card
    pasted: set[str] = field(default_factory=set)          # the sites judged by a text the user pasted alone
    #: #1104 audit follow-up: (host, case) for each allowed site whose connection the proxy closed because of what it
    #: sent (`UNREAD_CLOSED`), for its note only: the site was allowed, so there is no card
    closed: list[tuple[str, str]] = field(default_factory=list)
    #: v0.1.66-beta.4: (host, case) for each destination the proxy refused as closed whatever a grant says
    #: (`sandbox_proxy.DENIED`, by `DENIED_WHY`'s case), for its note only: no card can open one. Before, such a
    #: refusal reached the note only when the command printed the proxy's answer, and `curl -s` to a plain-http site
    #: behind fake-IP DNS exited 0 with a 403 and nothing said.
    denied: list[tuple[str, str]] = field(default_factory=list)
    granted: set[str] = field(default_factory=set)         # what a grant let through (one ledger row each)
    remembered: set[int] = field(default_factory=set)      # remembered sites' rules that let it through (one row each)
    #: the remembered sites as `start_run` read them, for every connection of this run (the #1103 audit: the proxy
    #: doesn't open the database per connection); None: read each time (a run not judged)
    sites: dict[str, int] | None = None
    root: int | None = None                 # its process, once started (`bind`): the token works for its run only
    started: asyncio.Event = field(default_factory=asyncio.Event)       # set with `root`
    connections: set = field(default_factory=set)          # the proxy's connections of it (their tasks): `end_run`
    #: beta.4 (item 7): the sites the proxy opened a connection to for it, as `normalize` writes them. In the workspace
    #: sandbox the proxy is the way out to the internet, so this is what the command reached through it; loopback
    #: stays open, so a local forwarder isn't in it (`untrusted.from_the_web` reads the command's text for that).
    reached: set[str] = field(default_factory=set)
    #: v0.1.69: the same connections, for the record on the command's step (`record_of`): (the site as in `reached`, why
    #: it was let through (`FREE` and the rest), whether at a web port), each once. None: not known. Nothing decides by
    #: it.
    opened: set[tuple[str, str | None, bool | None]] = field(default_factory=set)


_runs: dict[str, Run] = {}
_REFUSED_KEPT = 8
#: How long a connection waits for its run's process to be named (`bind`), which happens as that process starts.
_START_WAIT_S = 5


async def start_run(command: str = "", *, judged: bool = True, unread: bool = False, folder: Path | None = None,
                    sends: frozenset[str] = frozenset()) -> Run:
    """A run's token, registered until `end_run`, with what the proxy judges it by: this turn's conversation and job,
    its outside-content mark, whether someone can be asked, and its work `folder` (None: not known, which counts as
    holding a sign-in). `judged` False: an MCP server's (design item 7)."""
    from server.orchestrator import untrusted
    from server.services import background_jobs, folder_signins, permissions, tool_outputs
    run = Run(secrets.token_hex(16), tool_outputs.conversation.get(), background_jobs._inside_job.get(),
              command[:300], untrusted.turn_so_far(), permissions.current_asker() is not None,
              judged, unread=unread, folder=folder_signins.for_turn(folder), sends=sends)
    if run.judged:
        run.sites = await _remembered_rules()      # once a run: a rule given or taken back meanwhile counts next run
    _runs[run.token] = run
    return run


def bind(run: Run | None, pid: int | None) -> None:
    """Codex round 1, F1: `pid` is the process `run` was started for (a command, or an MCP server), which leads a session
    of its own. From now on its token works only for that process's run (`owns`)."""
    if run is not None and pid:
        run.root = pid
        run.started.set()


def end_run(run: Run | None) -> None:
    """Its token ends with it, and so does every connection the proxy holds for it, open or still being set up (Codex
    round 1, F2): nothing it started outlives it, a child left running included, and from now on it is refused."""
    if run is not None:
        _runs.pop(run.token, None)
        for connection in list(run.connections):
            connection.cancel()


#: How many of a command's sites its step's record keeps by name: a program can open any number, and a run's page is
#: sent its steps' records whole.
_OPENED_KEPT = 50


def note_reached(run: Run, host: str, port: int | None = None, by: str | None = None) -> None:
    """beta.4 (item 7): the proxy opened a connection to `host` for `run` (`Run.reached`). `port`, `by`: for the record
    (`Run.opened`)."""
    name = normalize(host) or host.lower()
    run.reached.add(name)
    run.opened.add((name, by, None if port is None else port in WEB_PORTS))


def record_of(records) -> list[dict]:
    """What a step keeps of the sites its command reached, by the records of its runs (`Run.opened`): each site once for
    each reason and kind of port, and no key where something isn't known. The program chooses the name, so only one that
    reads as a host is kept (`normalize`: 253 characters at most, of letters, digits, `-`, `_` and dots, or an address),
    and `_OPENED_KEPT` of them, those a card's yes opened first; of the others, for each reason and kind of port, how
    many they were (`more`)."""
    opened = set().union(*records)
    named = sorted((entry for entry in opened if normalize(entry[0]) == entry[0]),
                   key=lambda entry: (entry[1] != GRANT, *map(str, entry)))[:_OPENED_KEPT]
    others = Counter(entry[1:] for entry in opened.difference(named))
    kept = [("site", *entry) for entry in sorted(named, key=lambda entry: tuple(map(str, entry)))] + [
        ("more", count, *why) for why, count in sorted(others.items(), key=lambda item: tuple(map(str, item[0])))]
    return [{key: value for key, value in ((which, what), ("by", by), ("web", web)) if value is not None}
            for which, what, by, web in kept]


#: One for each command Arslan can't read that has network, in any conversation, from when Arslan's ports are about to be
#: read for its profile until it is over.
_ports_closed: set[object] = set()


@contextlib.contextmanager
def ports_closed():
    mark = object()
    _ports_closed.add(mark)
    try:
        yield
    finally:
        _ports_closed.discard(mark)


def unread_runs() -> bool:
    """Whether a command Arslan can't read runs with network, or is about to (`ports_closed`)."""
    return bool(_ports_closed)


def run_for(token: str | None) -> Run | None:
    return _runs.get(token) if token else None


async def owns(run: Run, client, server) -> bool:
    """Codex round 1, F1: whether the connection from `client` to the proxy at `server` ((host, port) each) comes from
    `run`'s own processes (`peer_process`). A connection that comes before its run's process is named waits for it."""
    from server.services import peer_process
    if run.root is None:
        try:
            await within(run.started.wait(), _START_WAIT_S)
        except TimeoutError:
            return False
    return await asyncio.to_thread(peer_process.held, run.root, client, server)


async def admits(run: Run, host: str, port: int | None = None, *, why: list[str | None] | None = None,
                 reachable: Callable[[bool], Awaitable[None]] | None = None) -> bool:
    """The proxy's question for one connection of `run` to `host`: let through when the host is built in (for a command
    Arslan can't read, `run.unread`, only a download host), the user approved it (`allow`: Settings › Permissions › Sites commands may always reach, sites named
    in the conversation, remembered sites), or this conversation has a yes for it; else refused, and kept on the run
    (`refused`). A remembered site's use is counted where its rule decided (#1103 P2). A site that the user's click on
    the command's own publish, push or upload card opened (`Run.sends`) passes.
    v0.1.69: at a `port` that isn't a web port an allowed site is refused too, and the run keeps, and its card names, the
    site with the port (`at_port`). `reachable`, the proxy's own checks of the destination, comes before a refusal: one
    it would refuse whatever the answer raises there, so no card asks for it. It looks the name up only for a site that
    is allowed at the web ports.
    `why` is given what let it through (`FREE` and the rest), for the record."""
    if not run.judged:
        return True
    verdict, rule_id, by, pasted = await _judged(host, run.conversation_id, turn_seen=run.seen(), unread=run.unread,
                                                 asks=run.asks, sites=run.sites, port=port)
    name = at_port(_asked_as(normalize(host) or host.lower()), port)
    if pasted:
        run.pasted.add(name)
    if name in run.sends:
        verdict, rule_id, by = "allow", None, HIS
    elif (key := await _signs_in(run, normalize(host))) is not None:
        listed, rule_id = await _his_to_open(run, normalize(host))
        if not listed and (verdict == "allow" or name == normalize(host)):
            # one question at the web ports, whoever had named the site: its card says so (`_card`)
            return await _opened_or_refused(run, key, why, reachable)
        if not listed and not await _opened_or_refused(run, key, None, reachable):
            return False                                                   # its port is asked about next
        by = HIS
    if rule_id is not None:
        await _remembered_use(run, name, rule_id)
    if verdict == "allow" or (verdict == "unknown" and not run.unread and _refused_anyway(normalize(host))):
        if why is not None:
            why.append(by)
        return True
    return await _opened_or_refused(run, name, why, reachable, look_up=verdict == "port")


async def _opened_or_refused(run: Run, name: str, why: list[str | None] | None,
                             reachable: Callable[[bool], Awaitable[None]] | None = None, *,
                             look_up: bool = False) -> bool:
    if run.asks and await _granted(run, name):
        if why is not None:
            why.append(GRANT)
        return True
    if name not in run.refused and len(run.refused) < _REFUSED_KEPT:
        if reachable is not None and (look_up or await _would_ask(run, name)):
            await reachable(look_up)
        if name not in run.refused:                     # not by another connection meanwhile
            run.refused.append(name)
    return False


async def _would_ask(run: Run, name: str) -> bool:
    """Whether refusing `name` brings a card, or with nobody to ask an entry in the Inbox: not where a no stands."""
    return not run.asks or not (await _still_to_ask([name], run.conversation_id))[1]


# ── a sign-in in the work folder ─────────────────────────────────────────────

_IN = " in "
#: Where a folder holds its sign-in, by the refused name (`in_folder`), for the card alone: in memory, never stored.
_places: dict[str, str] = {}
_PLACES_KEPT = 200


def in_folder(host: str, folder) -> str:
    """How a refused site, its card and its yes are named where the work folder holds a sign-in for it: with that
    folder, so a yes is no wider. A folder's name is free text: what doesn't print is written out."""
    return f"{host}{_IN}" + "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in str(folder or "?"))


def split_folder(name: str) -> tuple[str, str | None]:
    """`in_folder` read back: the host, and the folder or None. No host has a space."""
    host, _, folder = name.partition(_IN)
    return host, folder or None


def refused_for_a_sign_in(run: Run, host: str) -> bool:
    """Whether `run` is refused `host` because the work folder holds a sign-in for it: for the proxy's own line."""
    name = normalize(host)
    return any((name, True) == (site, folder is not None) for site, folder in map(split_folder, run.refused))


def _holds(key: str) -> str:
    """What the card, the note and the refused row say of the folder: "holds", or "may hold" where the look saw no
    sign-in but couldn't rule one out."""
    from server.services import folder_signins
    return "may hold" if _places.get(key) in folder_signins.UNSEEN else "holds"


async def _signs_in(run: Run, name: str | None) -> str | None:
    """The name `run` is asked about for `name`, a built-in site that takes uploads or a host under one, when the work
    folder holds a sign-in for it, else None."""
    from server.services import folder_signins
    folder = run.folder or folder_signins.Folder(None)
    if name is None:
        return None
    place = await folder.place(name)
    if place is None:
        return None
    key = in_folder(name, folder.root)
    if len(_places) >= _PLACES_KEPT and key not in _places:
        _places.pop(next(iter(_places)))
    _places[key] = place
    return key


async def _his_to_open(run: Run, name: str) -> tuple[bool, int | None]:
    """Whether the user listed or remembered the site for every folder, and the remembered one's rule. Its name in what
    he typed isn't that: it says which site he means, not that a command may use a sign-in there."""
    if _opens(await _sites(), None, name):
        return True, None
    rules = run.sites if run.sites is not None else await _remembered_rules()
    return next(((True, rule_id) for site, rule_id in rules.items() if _opens([site], None, name)), (False, None))


async def _granted(run: Run, name: str) -> bool:
    """This conversation's grant for `name` (its card's "In this conversation"). Its first use in a run writes the
    ledger row a standing answer writes."""
    from server.services import permissions
    grant = await _grant(run.conversation_id, name)
    if grant is None:
        return False
    if name not in run.granted:
        run.granted.add(name)
        await permissions.note_standing(request(name, run.command, pasted=name in run.pasted), permissions.Context(
            run.conversation_id, job_id=run.job_id), permissions.Standing(
            permissions.Decision(True, "grant", "conversation"), grant_id=grant.id))
    return True


async def _remembered_use(run: Run, name: str, rule_id: int) -> None:
    """#1103 review P2: a remembered site's rule let `run` reach `name`: counted once a run (its use count and last
    use, as an "Always" command rule is) with the ledger row a standing answer writes. A write that fails is logged
    by `note_standing`; the connection stands."""
    from server.services import permissions
    if rule_id in run.remembered:
        return
    run.remembered.add(rule_id)
    await permissions.note_standing(request(name, run.command, pasted=name in run.pasted), permissions.Context(
        run.conversation_id, job_id=run.job_id), permissions.Standing(
        permissions.Decision(True, "rule", "always"), rule_id=rule_id))


async def _grant(conversation_id: str | None, name: str):
    """This conversation's grant that opens `name`: for that site, one it stands under, or one of its group (`_yes_to`).
    None also when it can't be read: fails closed."""
    from server.db import session as db_session
    from server.services import permission_store
    try:
        async with db_session.AsyncSessionLocal() as db:
            for site in _yes_to(name):
                if (grant := await permission_store.find_grant(db, conversation_id, None, "network", f"network:{site}")):
                    return grant
            return None
    except Exception:  # noqa: BLE001 — fails closed: a grant that can't be read lets nothing through
        return None


# ── what the command and the user are told ───────────────────────────────────

#: #1104 audit follow-up: why the proxy closed a connection of a command Arslan can't read to a site it allowed (since
#: v0.1.69 also one of a command it reads, to a built-in site), by case, so the model reads which
#: case happened instead of retrying blindly (`closed_note`).
UNREAD_CLOSED: dict[str, str] = {
    "ech": "its TLS hello hid the site's name (Encrypted Client Hello or ESNI). Chromium-based browsers send ECH by "
           "default (possibly other TLS stacks too), so a browser a script starts is refused on every site until ECH "
           "is off (for Chromium, "
           "`--disable-features=EncryptedClientHello`)",
    "unreadable": "its TLS hello wasn't one whole ClientHello in the first record (split across records, or "
                  "malformed), which is all the proxy reads",
    "another host": "its TLS hello named another site than the one it connected to",
    "not tls": "it sent something other than TLS inside the tunnel",
    "host header": "its plain-HTTP request didn't have exactly one Host header naming the site it asked for",
    "body": "its plain-HTTP request body was chunked, or framed so the proxy couldn't forward it whole",
}
#: #1118 review: a case missing from `UNREAD_CLOSED` still reads as a closed connection, never a KeyError in `explain`
UNREAD_CLOSED_OTHER = "the proxy couldn't read where it was going"


def note_closed(run: Run, host: str, case: str) -> None:
    """The proxy closed `run`'s connection to `host` (a site it allowed) for `case` (`UNREAD_CLOSED`): kept once each,
    as `refused` is."""
    entry = (normalize(host) or host.lower(), case)
    if entry not in run.closed and len(run.closed) < _REFUSED_KEPT:
        run.closed.append(entry)


#: v0.1.66-beta.4: why the proxy refused a destination outright (`note_denied`), by case.
DENIED_WHY: dict[str, str] = {
    "fake_ip": "this Mac's DNS answers it with a stand-in address (a proxy app's fake-IP mode), and through such an "
               "address only https:// on port 443 is carried, since only TLS proves where it really went; use https://",
    "local": "it is this Mac, the local network or a link-local address (by its name or by what it resolves to), "
             "which the sandbox keeps closed",
    "leading_zero": "it is an address written with a leading zero, which one program reads as another address than the "
                    "next; write it without",
}


def note_denied(run: Run | None, host: str, case: str) -> None:
    """The proxy refused `run`'s connection to `host` outright (`sandbox_proxy.DENIED`) for `case` (`DENIED_WHY`): kept
    once each, as `refused` is, for the run's note."""
    if run is None:
        return
    entry = (None if case == "leading_zero" else normalize(host)) or host.strip("[]").lower(), case
    if entry not in run.denied and len(run.denied) < _REFUSED_KEPT:
        run.denied.append(entry)


def denied_note(denied) -> str:
    """What a run's result says for each (host, case) the proxy refused outright (`note_denied`)."""
    return " ".join(f"{host} was refused by Arslan's sandbox proxy: {DENIED_WHY.get(case, DENIED_WHY['local'])}."
                    for host, case in denied or ())


def closed_note(closed, *, unread: bool = True) -> str:
    """What a run's result says for each (host, case) the proxy closed (`note_closed`). `unread`: of a command Arslan
    couldn't read."""
    if not closed:
        return ""
    return " ".join(f"The connection to {host} was closed: {UNREAD_CLOSED.get(case, UNREAD_CLOSED_OTHER)}." for host, case in closed) + (
        " Arslan couldn't read this command, so its connections must show the site they go to; retrying the same way "
        "is closed again." if unread else
        " That site is on Arslan's built-in list, so a connection to it must show that site's own name, whoever allowed "
        "it; retrying the same way is closed again.")


def held(run: Run, host: str, port: int = 443) -> bool:
    """Whether a connection of `run` to `host` must show that site's own name: any of a command Arslan can't read, and
    one to a built-in site, whatever let it through. Those share their servers with other people's sites, so the name is
    all that tells which one it goes to. Not at a port that isn't a web port, where the user's yes may be for something
    other than TLS (git over ssh)."""
    return run.unread or (run.judged and port in WEB_PORTS and normalize(host) in HOST_SOURCES)


def refusal_note(hosts, *, asks: bool | None = None, unread: bool = False, pasted=(),
                 succeeded: bool = False) -> str:
    """What a refused run's result says, one sentence a host. `asks`: someone can answer the card (None: this turn
    says, `permissions.current_asker`). With nobody to ask (a scheduled run) the card was refused by policy, and a
    scheduled run's Inbox entry offers no grant (S1), so the model is pointed to Settings' list instead. `unread`
    (#1104 review): a command Arslan couldn't read, refused a site nobody approved, outside content or not. `pasted`:
    those of them that stand in a text the user pasted, and in nothing this conversation read. `succeeded`:
    the run ended with success, so nobody is asked (`tool_execute`)."""
    from server.services import permissions
    if asks is None:
        asks = permissions.current_asker() is not None
    asks = asks or succeeded            # what to do is the same with nobody to ask
    settings = (" The command ended with success, so the user isn't asked about it. If the site was needed, run the step "
                "that fetches from it by itself, so that its failure shows." if succeeded else
                " The user can allow it for this conversation." if asks else
                " Nobody could be asked in this run; the user can add it in Settings › Permissions › Sites commands may always reach.")

    def then(host: str) -> str:
        return (settings if asks else
                f"{settings[:-1]}, or {'type it themselves' if host in pasted else 'name it'} in a message in this conversation.")
    if signed := [(host, _holds(in_folder(host, folder))) for host, folder in map(split_folder, hosts)
                  if folder is not None]:
        return " ".join([*(f"{host} was refused: the work folder {holds} a sign-in for it, so a command could publish or push "
                           "there as the user, and the user hasn't allowed that in this folder." + settings + " Or the user "
                           "can move the sign-in to a place commands can't read, under the home folder or in the "
                           "keychain." for host, holds in signed),
                         *filter(None, [refusal_note([h for h in hosts if split_folder(h)[1] is None], asks=asks,
                                                     unread=unread, pasted=pasted, succeeded=succeeded)])])
    if unread:
        return " ".join(f"{host} was refused: Arslan couldn't read this command, so it may reach only sites the user "
                        "approved, and this isn't one." + then(host) for host in hosts)
    return " ".join(
        f"{host} was refused: " + ("without a question a command reaches only the web ports (80 and 443) of a site, and "
                                   "the user didn't type, list or allow this one with its port."
                                   if split_port(host)[1] is not None and host not in pasted else
                                    "it stands in text the user pasted or brought back, not in words they typed." if host in pasted else
                                   "after this conversation read outside content, only an address the user named or "
                                   "listed is allowed." if outside(host) and _address_like(normalize(host)) else
                                   "it was named only in something this conversation read (a page, a file or a "
                                   "tool's output), not by the user." if outside(host) else
                                   "a command reaches only the sites the user named in a message, listed or allowed, and hosts that "
                                   "installs read from, and this is none of them.") + then(host) for host in hosts)


#: NET-b (net-design §12): what the user can do besides answering the card.
SITES_HINT = "You can also add it in Settings › Permissions › Sites commands may always reach."


def _in_sub_session() -> bool:
    """#1103 CI (the coordinator's call for beta.1): the card is a sub-session's, asked in its parent's window
    (`approvals.SubSessionAsker`), or the run is one (`settings_service.run_sub_folder`)."""
    from server.services import approvals, permissions, settings_service
    return isinstance(permissions.current_asker(), approvals.SubSessionAsker) or settings_service.run_sub_folder() != ()


def signin_words(key: str) -> str:
    """What a card says of a site the work folder holds a sign-in for (`key`: `in_folder`), and of a yes to it: on the
    site's own card (`request`), and on a push's that asks for the site too (`asked_with_a_push`)."""
    (host, folder), place = split_folder(key), _places.get(key)
    return (f"The work folder {folder} {_holds(key)} a sign-in for that site"
            + (f" ({place})" if place else "") + ". Your yes lets commands in this conversation do there "
            "what that sign-in allows, publishing and pushing included, while they work in this folder. "
            "Or keep the sign-in where commands can't read it: under your home folder, where the tool looks for "
            f"it, or in the keychain. Settings › Permissions › Sites commands may always reach opens {host} for every folder.")


def request(host: str, command: str, *, before: bool = False, lang: str = "en", unread: bool = False,
            sub: bool = False, mark_only: bool | None = None, port: bool = False, outside: bool = False, pasted: bool = False):
    """The card for one site (`offer` after a refused run, `preflight` before one: `before`), and what a grant's use
    records: only what is known, the site and the command (none, for the Inbox's answer: `allow_from_inbox`), never
    what it would send (the proxy doesn't see it). NET-b (net-design §4, §12): what was blocked, why, what to do.
    `port`: the site is allowed, and only its port asks. `outside`: only outside content named it.
    ACM (SMART-8): its heading in `lang`, the user's (the web shows a `network` title as already in it); the model's
    texts name it in English. `pasted`: it stands in a text the user pasted, and in nothing this conversation read; the
    card says so in `lang`."""
    from server.services import card_purpose, permissions
    key, (host, folder) = host, split_folder(host)
    ran = f"`{command[:300]}`" if command else "A command"
    if folder is not None:
        return permissions.Request(
            kind="network", target=f"network:{key}", conversation_only=True, mark_only=mark_only,
            title=card_purpose.heading("netConnect", lang, host=host),
            model_title=card_purpose.heading("netConnect", "en", host=host),
            detail=f"{ran} tried to connect to {host}. "
                   + (f"{card_purpose._say(lang, 'card', 'netPasted', {})} " if pasted else
                      "Only something this conversation read named that site (a page, a file or a tool's output), not you. "
                      if outside else "") + signin_words(key),
            unseen_detail=f"{host} was refused: the work folder {_holds(key)} a sign-in for it"
                          + (", and only text you pasted or brought back names it, not your own words" if pasted else
                             ", and only a page, a file or a tool's output named it, not you" if outside else "") + ". Move the sign-in to where "
                          "commands can't read it, or add the site in Settings › Permissions › Sites commands may always reach, which opens it for every folder."
                          + (f" `{' '.join(command.split())[:50]}`" if command else ""))
    why = (f"{host}. The site is allowed, but only its web ports (80 and 443) are open without asking" if port else
           f"{host}, a site you haven't approved: Arslan can't fully read this command, so it may reach only sites you "
           "named, listed or remembered" if unread else host if pasted else
           f"the address {host}, which you didn't name, after this conversation read outside content"
           if outside and _address_like(normalize(host)) else
           f"{host}, a site named only in something this conversation read (a page, a file or a tool's output), not by "
           "you" if outside else
           f"{host}, a site you haven't named, listed or allowed")
    name, own = split_port(host)
    also = [at_port(one, own) for one in sorted(_together(name or "") - {name})]
    covered = [*(["its subdomains"] if name is not None and listable(name) else []),
               *([f"what is always asked for with it ({', '.join(also)})"] if also else [])]
    covers = f" That covers {' and '.join(covered)} too." if covered else ""
    known = KNOWN_FOR.get(name or "")
    about = f" {card_purpose._say('en', 'card', known, {'host': host})}" if known else ""
    tried = "wants to send to" if before else "tried to send to"
    return permissions.Request(
        # #1103 CI: a sub-session's card stays in-this-conversation only (beta.1): it works from a brief the model
        # wrote, and a site remembered for every conversation is the widest scope with the least context
        kind="network", target=f"network:{host}", conversation_only=True, mark_only=mark_only,
        always_label="" if sub else always_label(host, lang),
        title=card_purpose.heading("netConnect", lang, host=host),
        model_title=card_purpose.heading("netConnect", "en", host=host),
        detail=f"{ran} {tried} {why}.{about} " + (f"{card_purpose._say(lang, 'card', 'netPasted', {})} " if pasted else "")
               + f"Your answer decides whether commands may send data to {host}: in this "
               "conversation" + (", or with Always in every conversation" if always_label(host) and not sub else "")
               + f".{covers} {SITES_HINT}",
        # what the list of steps nobody could answer says of it (a scheduled run's outcome among them): short, since a
        # row keeps 500 characters for all the sites of one command
        unseen_detail=f"{host} was refused: " + (
            "only a site's web ports (80 and 443) are open without asking" if port else
            "Arslan can't fully read this command, so it reaches only sites you approved" if unread else
            "only text you pasted or brought back names it, not your own words" if pasted else
            "you didn't name this address, and outside content had been read"
            if outside and _address_like(normalize(host)) else
            "only a page, a file or a tool's output named it, not you" if outside else
            "only sites you listed, allowed or named in a message are open")
            + f". Add it in Settings › Permissions › Sites commands may always reach, or {'type it yourself in a message' if pasted else 'name it'} in that conversation."
            + (f" `{' '.join(command.split())[:50]}`" if command else ""))


def always_label(host: str, lang: str = "en") -> str:
    """v0.1.66 (remembered sites): what the site card's "Always" says it grants (the card shows it after "Always:"),
    in plain words in the user's `lang`
    (`card_purpose`'s `card.netAlways`), or "" where it isn't offered: only for a host a list can name (`listable`:
    never a public suffix, a bare TLD or an address). The card also shows for a host only outside content named, the
    injection case, so the label names its reach: the site and its subdomains (`_covers`), every conversation, until
    taken back; the hosts asked for together with it stand in the card's text (`request`). A non-ASCII name shows its punycode form too, the name the proxy matches. The host
    is cleaned as a name is and set in a bidi isolate (#1103 review P3), so a right-to-left label can't reorder the
    sentence around it."""
    from server.orchestrator import untrusted
    from server.services import card_purpose
    name, port = split_port(host)
    if name is None or not listable(name):
        return ""
    shown = _unicode_name(name)
    text = untrusted.clean_name(at_port(shown, port) + (f" ({name})" if shown != name else ""), card_purpose.HEADING_PART_MAX)
    known = KNOWN_FOR.get(name)
    return " ".join(filter(None, (
        card_purpose._say(lang, "card", "netAlways", {"host": f"\u2068{text}\u2069"}),
        known and card_purpose._say(lang, "card", known, {"host": f"\u2068{text}\u2069"}))))


def _unicode_name(name: str) -> str:
    """`name` as people read it: each punycode label decoded (UTS 46), else `name` itself."""
    try:
        return ".".join(label.encode("ascii").decode("idna") if label.startswith("xn--") else label
                        for label in name.split("."))
    except (UnicodeError, ValueError):
        return name


def _addresses(command: str) -> Iterator[tuple[str, str, int | None]]:
    """The scheme, host and port of each URL in a command's text, as `command_hosts` says; the host as written where it
    is an address with a leading zero (`leading_zero`)."""
    text = _host_text(command)
    for match in _AFTER_SCHEME.finditer(text):
        host = match.group(1).rstrip(".")           # a trailing dot names the same host (`normalize`)
        name = normalize(host) if _ip(normalize(host)) is not None else normalize(_typed_name(host, url=True) or "")
        if name is not None:
            own = _PORT.match(text, match.end())
            scheme = re.search(r"[a-z][a-z0-9.-]*$", text[:match.start()].lower())
            yield (scheme[0] if scheme else "", host if leading_zero(host) else name,
                   int(own.group(1)) if own else None)


def _site(host: str, port: int | None) -> str:
    return at_port(_asked_as(normalize(host)), split_port(f"x.example:{port}")[1] if port is not None else None)


def command_hosts(command: str) -> set[str]:
    """NET-b: the hosts a command's text names as a URL's host, for the gate's pre-flight (`preflight`), each as
    `normalize` writes it. Read as what the user typed is (`_typed_hosts`' URL reading), not as outside content
    (`hosts_in`): a command is text as written, never JSON, and `hosts_in`'s guesses at where a host in a spaceless
    script begins name hosts no command connects to, which a card would ask about for nothing. Only a URL's host:
    a bare name in a command is as often a file (`main.py`, `notes.md`: .py and .md are TLDs), which outside content
    names too. An address in a URL in any spelling counts (`curl http://1572395042/`), a bare number never (a version
    3.11.4 reads as one). What this misses the proxy still refuses, and NET-a's card follows the run (`offer`)."""
    return {_site(host, port) for _, host, port in _addresses(command)}


#: The programs that connect to the address in their own words, and git's verbs that do.
_CONNECTS, _GIT_CONNECTS = frozenset({"curl", "wget"}), frozenset({"clone", "fetch", "pull", "push", "ls-remote"})


def _connecting(program: str, args: list[str]) -> list[str]:
    """The words by which a command says what it connects to: all of `_CONNECTS`'s, and git's from its verb on, behind
    options of its own (`git -C sub clone …`). An option of git's that the policy doesn't know leaves its verb unknown.
    A program's name counts in any case, as the Mac's disk finds it."""
    program = program.lower()
    if program == "git":
        from server.services import terminal_policy as policy
        verb = policy._verb(args, policy._GIT_GLOBAL_VALUES)
        before = args[:len(args) - len(verb)]
        known = policy.RUN_LATER_UNKNOWN not in policy._git_targets(before, ())
        return verb if known and verb and verb[0] in _GIT_CONNECTS else []
    return args if program in _CONNECTS else []


def _connects_to(command: str) -> set[str]:
    """The sites a line will connect to by its plain words, as `command_hosts` names them: one Arslan reads, and one it
    would read but for a program's full path, which counts as the program's name here and nowhere else. Any other command
    that holds an address may only mention it (a commit message, a file it writes): its card follows the run."""
    from server.services import shell_grammar
    return {host for program, *args in shell_grammar.commands_by_name(command)
            for word in _connecting(program, args) for host in command_hosts(word)}


#: How long `only_https` waits for this Mac's DNS.
_DNS_WAIT_S = 5


async def only_https(scheme: str, host: str, port: int | None) -> bool:
    """v0.1.69: whether the proxy carries a connection to `host` by https on port 443 alone and this one is another: this
    Mac's DNS answers names with stand-in addresses (`net_pin._FakeIpOnlyHttps`). A yes to the site couldn't open it, so
    no card asks. Read without looking `host` up: a name nobody approved is never asked of a resolver. A lookup that
    fails or takes longer than `_DNS_WAIT_S` counts as ordinary DNS: the card comes, and nothing is let through by it."""
    from server.registry import net_pin
    name = normalize(host)
    if (scheme == "https" and port in (None, 443)) or _address_like(name) or _refused_anyway(name) \
            or await _trusted_device(name):
        return False
    try:
        return await within(asyncio.to_thread(net_pin._fake_ip_dns), _DNS_WAIT_S)
    except TimeoutError:
        return False                                    # not known: it asks


async def _none_can_open(command: str, sites: list[str]) -> set[str]:
    """Those of `sites` that no yes would open, for every URL `command` names them by (`leading_zero`, `only_https`): the
    proxy refuses them and its note says how to write them. A scheme other than http and https says nothing."""
    by: dict[str, list[tuple[str, str, int | None]]] = {}
    for scheme, host, port in _addresses(command):
        if (site := _site(host, port)) in sites:
            by.setdefault(site, []).append((scheme, host, port))
    return {site for site, named in by.items()
            if all([leading_zero(host) or scheme in ("http", "https") and await only_https(scheme, host, port)
                    for scheme, host, port in named])}


async def _said_no(conversation_id: str | None) -> set[str]:
    """The sites the user answered no to in this conversation."""
    from server.db import session as db_session
    from server.services import permission_store
    try:
        async with db_session.AsyncSessionLocal() as db:
            refused = await permission_store.refused_by_user(db, conversation_id, "network")
    except Exception:  # noqa: BLE001 — not known: it asks again
        return set()
    return {target.removeprefix("network:") for target in refused}


async def _still_to_ask(sites, conversation_id: str | None) -> tuple[list[str], list[str]]:
    """`sites` in two: those to ask about, and those the user's no in this conversation stands for: a site asks once, and
    a no to it is one to what its yes would have opened. They can still open one, by naming it or in Settings. A no to
    the site itself isn't asked round by a sign-in in the folder, until they have named the site since."""
    said_no = await _said_no(conversation_id) if sites else set()
    stands = []
    for site in dict.fromkeys(sites):
        host, folder = split_folder(site)
        if said_no & set(_yes_to(site)) or folder is not None and said_no & set(_yes_to(host)) \
                and (await _judged(host, conversation_id, unread=True))[0] != "allow":
            stands.append(site)
    return [site for site in dict.fromkeys(sites) if site not in stands], stands


def _no_stands(sites) -> str:
    """What the model is told of sites that ask no second time."""
    return (f"The user said no to {', '.join(split_folder(site)[0] for site in sites)} earlier in this conversation, "
            "so they weren't asked again. They can still open a site "
            + ("by naming it in a message or " if any(split_folder(site)[1] is None for site in sites) else "")
            + "in Settings › Permissions › Sites commands may always reach." if sites else "")


async def _due(command: str, conversation_id: str | None, *, clicked: frozenset[str] = frozenset(),
               folder: Path | None = None, unread: bool = False) -> tuple[set, list, set, set]:
    """The sites `command` will connect to, those of its text that ask before it runs (`preflight`), and of these the
    ones a text the user pasted named and the ones only outside content did."""
    from server.orchestrator import untrusted
    from server.services import folder_signins, permissions
    asks, seen = permissions.current_asker() is not None, untrusted.external_seen()
    held_in = folder_signins.for_turn(folder)
    connects, due, pasted, read = _connects_to(command) - clicked, [], set(), set()
    for site in sorted(command_hosts(command) - clicked):
        host, port = split_port(site)
        verdict, *_, his_paste = await _judged(host, conversation_id, turn_seen=seen, asks=asks, port=port,
                                               unread=unread and site in connects)
        if (verdict == "outside_only" or verdict == "unknown" and site in connects and not _refused_anyway(host)) \
                and not (asks and await _grant(conversation_id, site) is not None) \
                and (port is not None or await held_in.place(host) is None):
            due.append(site)
            if verdict == "outside_only":
                read.add(site)
            if his_paste:
                pasted.add(site)
    return connects, due, pasted, read


async def asked_with_a_card(command: str, conversation_id: str | None, *, folder: Path | None = None,
                            unread: bool = False) -> tuple[str, ...]:
    """The sites a command's own card asks about too, so that one card asks once: those `preflight` would ask about next
    because the line connects there and nobody approved them. Not one that only outside content or a pasted text named:
    its own card says so. None with nobody to ask."""
    from server.services import permissions
    if permissions.current_asker() is None or _in_sub_session():
        return ()
    connects, due, pasted, read = await _due(command, conversation_id, folder=folder, unread=unread)
    sites = [site for site in due if site in connects and site not in pasted | read]
    sites = (await _still_to_ask(sites, conversation_id))[0] if sites else []
    useless = await _none_can_open(command, sites) if sites else ()
    return tuple(_each_once(site for site in sites if site not in useless))[:3]


async def preflight(command: str, conversation_id: str | None, *, clicked: frozenset[str] = frozenset(),
                    folder: Path | None = None, unread: bool = False) -> dict:
    """NET-b: before a sandboxed command runs (command_gate), NET-a's card up front for each host its text names
    (`command_hosts`, with its port where that isn't a web port) that is `outside_only` here, and for one nobody
    approved that it will connect to (`_connects_to`; v0.1.69), where it isn't already allowed for this conversation, so
    a plain `curl https://evil.example` asks before it runs instead of failing at the proxy; not for one no yes would
    open (`_none_can_open`), and not for one the work `folder` holds a sign-in for (or may, None: not known).
    When that question comes, one rule: before the run where the line holds a push, on the push's own card, since the line
    will go there and that card is in front of the user anyway (`asked_with_a_push`); after it otherwise, since most lines
    never go there, and a card for each would be one for nothing. Either way it is asked once. `clicked`: the sites the user's click on the command's own card
    opened. The proxy stays the enforcement: this only asks earlier.
    {} when every such host is allowed. Else (a no, or with nobody to ask: a scheduled fire, where no grant counts, S1,
    and the card is refused by policy and listed, as `offer`'s is) the command still runs, without the grant (#949
    review 1: a command that only mentions the URL, an `echo` or a commit message, must run; a connection to the host is
    refused at the proxy): {"hosts": the hosts refused, "note": what the model is told}. The tool loop doesn't ask again
    after the run for those hosts (`offer`).

    At most three sites, those only outside content named first: their card says so. `unread`: the proxy holds this line
    to fewer sites (`_judged`), so a site it will connect to is judged that way here too."""
    from server.services import background_jobs, permissions
    asks = permissions.current_asker() is not None
    connects, due, pasted, read = await _due(command, conversation_id, clicked=clicked, folder=folder, unread=unread)
    if not due:
        return {}
    due, stands = await _still_to_ask(due, conversation_id) if asks else (due, [])
    useless = await _none_can_open(command, due)
    due = [site for site in due if site not in useless]
    if not due and not stands:
        return {}
    if not due:
        return {"hosts": stands, "note": f"{refusal_note(stands, asks=asks, pasted=pasted)} {_no_stands(stands)}"}
    due = [*_each_once(site for site in due if site in read), *_each_once(site for site in due if site not in read)][:3]
    decisions = await _card(due, command, permissions.Context(conversation_id,
                                                              job_id=background_jobs._inside_job.get()), before=True,
                            mentioned=frozenset(due) - connects)
    refused = next((decision for decision in decisions if not decision.allowed), None)
    if refused is None:
        return {}
    # With nobody to ask the decision's own text says the step "was not done": here the command runs, so it isn't used.
    said = f" {refused.model_text or 'The user did not allow it.'}" if asks else ""
    names, due = ", ".join(due), [*due, *stands]
    note = " ".join(filter(None, (f"{refusal_note(due, asks=asks, pasted=pasted)}{said}", _no_stands(stands))))
    return {"hosts": due, "note": f"{note} The command ran without it: any connection it makes to {names} is refused."}


async def asked_with_a_push(host: str, urls: list[str], conversation_id: str | None, folder: Path) -> str | None:
    """v0.1.69: the name (`in_folder`) under which the card of a push that isn't alone in its line asks for `host` too,
    where the site's own card would follow the run and say no more than `signin_words`: the work `folder` holds a sign-in
    for it, it isn't open yet, no no stands, it isn't something read or pasted alone that named it, and a yes could open
    one of the push's addresses there, `urls` (`_none_can_open`). None: that card says nothing of the site, and the site
    is asked about as for any command. So with nobody to ask, and in a sub-session."""
    from server.services import folder_signins, permissions
    if permissions.current_asker() is None or _in_sub_session():
        return None
    run = Run("", conversation_id, None, "", lambda: False, True, True, folder=folder_signins.for_turn(folder))
    key = await _signs_in(run, host)
    if key is None or (await _his_to_open(run, host))[0] or await _grant(conversation_id, key) is not None:
        return None
    verdict, *_ = await _judged(host, conversation_id, unread=True)
    if verdict == "outside_only" or (await _still_to_ask([key], conversation_id))[1]:     # a pasted site too
        return None
    return None if await _none_can_open(" ".join(urls), [host]) else key


async def offer(hosts, command: str, conversation_id: str | None, *, unread: bool = False) -> str:
    """NET-a's card after a run the proxy refused sites in: one card for up to three, "In this conversation" (one
    `network:<host>` grant each), "Always" on the Mac where each is listable (a rule each, v0.1.66), or no. What the
    model is told of the answer. With nobody to ask (a scheduled run) the card goes where every card goes there (Codex
    round 1, F7): refused by policy, with nothing granted, and listed in the Inbox, which offers it no grant (S1: such a
    run reads none)."""
    from server.services import background_jobs, permissions
    shown, stands = (await _still_to_ask(hosts, conversation_id) if permissions.current_asker() is not None else
                     (list(hosts), []))
    shown = _each_once(shown)[:3]
    if not shown:
        return _no_stands(stands)
    names = ", ".join(split_folder(site)[0] for site in shown)
    decisions = await _card(shown, command, permissions.Context(conversation_id,
                                                                job_id=background_jobs._inside_job.get()), unread=unread)
    refused = next((decision for decision in decisions if not decision.allowed), None)
    done = ("If a step of this line is done for good, such as a commit, leave it out the second time. Keep the rest, also "
            "a cd or an export: each command starts in the working folder again. "
            if re.search(r"[;\n]|&&", command.strip()) else "")
    said = (f"{done}The user allowed {names} for this conversation: run the command again." if refused is None else
            refused.model_text or f"The user did not allow {names}.")
    if unread and (refused is None or refused.by == "policy"):
        said += await _without_the_question(shown, conversation_id)
    return " ".join(filter(None, (said, _no_stands(stands))))


async def _without_the_question(hosts: list[str], conversation_id: str | None) -> str:
    """v0.1.69: how a command reaches without a card what one Arslan can't read was refused: only for the sites an
    install, a build or a clone reads from (the own names of `PACKAGE_HOSTS` and `READ_HOSTS`, not an upload host under
    one; not jsr.io and deno.land, since no `deno` line is read), and never round a no: not
    told after a card that wasn't answered yes (`offer`), nor for a site the user refused in this conversation."""
    refused = await _said_no(conversation_id)
    reached = (PACKAGE_HOSTS | READ_HOSTS) - {"jsr.io", "deno.land"}
    names = ", ".join(host for host in hosts if host in reached and host not in refused)
    return (" On a line of its own that Arslan can read, such as the install or the clone alone, a command reaches "
            f"{names} without this question." if names else "")


async def _card(sites: list[str], command: str, context, *, before: bool = False, unread: bool = False,
                judged: bool = True, mentioned: frozenset[str] = frozenset()) -> list:
    """The card itself, asked before the run (`preflight`), after it (`offer`), or answered from the Inbox
    (`allow_from_inbox`, for a card judged earlier: `judged` False). `mentioned`: the sites the command isn't seen to
    connect to, which ask up front only where outside content, or a text the user pasted, named them."""
    from server.orchestrator import untrusted
    from server.services import card_purpose, permissions
    lang, names = await card_purpose.language(), ", ".join(split_folder(site)[0] for site in sites)
    sub, someone = _in_sub_session(), permissions.current_asker() is not None
    brought = (await _named(context.conversation_id)).pasted
    seen, asks = judged and untrusted.external_seen(), []                   # the turn's mark, as `preflight` asks it
    for site in sites:
        name, folder = split_folder(site)
        host, port = split_port(site) if folder is None else (name, None)
        # a folder's card says who named the site for a built-in one too, which a command Arslan reads isn't asked about
        verdict, *_, pasted = await _judged(host, context.conversation_id, turn_seen=seen, asks=someone, port=port,
                                            unread=unread or folder is not None) if host else (None, False)
        alone = port is not None and verdict in ("port", "allow")
        # a text the user pasted is there with no mark, and one that can't be read may be
        his = pasted or brought is None or host is not None and _covers(brought, host)
        mark = not (alone or his) and _by_the_mark(site, context.conversation_id, unread=unread, mentioned=site in mentioned)
        asks.append(request(site, command, before=before, lang=lang, unread=unread, sub=sub, port=alone, pasted=pasted,
                            mark_only=mark if judged else None,
                            outside=(verdict == "outside_only" if folder is not None else
                                     outside(site, context.conversation_id))))
    return await permissions.decide_many(asks,
                                         context, title=card_purpose.heading("netConnect", lang, host=names),
                                         model_title=card_purpose.heading("netConnect", "en", host=names))


def _as_written(site: str) -> bool:
    """`site` is one as `at_port` writes it."""
    name, port = split_port(site)
    return name is not None and at_port(name, port) == site


def listed_sites(kind: str, target: str) -> list[str]:
    """Codex round 1, F7: the sites a ledger row of NET-a's card names, in its order: `request`'s target
    (`network:<host>`), or for a card that asked about several, theirs as `decide_many` joins them. What "In this
    conversation" on that card allows. [] for any other row: S2a-1's, verify's and a Shortcut's `network:*` among them,
    and a target no card of NET-a writes (a site in a spelling other than `at_port`'s)."""
    parts = target.split("\x1e") if kind == "network" else []
    sites = [part.removeprefix("network:") for part in parts if part.startswith("network:")]
    return sites if parts and len(sites) == len(parts) and all(
        site == host + _IN + folder and normalize(host) == host if folder is not None else _as_written(site)
        for site in sites for host, folder in [split_folder(site)]) else []


async def allow_from_inbox(row) -> list:
    """Codex round 1, F7: "In this conversation", given in the Inbox to a ledger row of NET-a's card the Inbox lists
    (never opened, or unanswered: `permission_store.LISTED`, never a scheduled run's), for that row's own
    conversation. Answered through the card's own path (`_card`) by that click, so it stores what a click on the card
    stores: one `network:<host>` grant a site (`listed_sites`), and its ledger row. The grants, for Undo. The caller
    (`POST /permissions/grants`) checked the row."""
    from server.db import session as db_session
    from server.services import permission_store, permissions
    sites = listed_sites(row.kind, row.target)

    async def click(frame: dict) -> dict:
        return {"approved": True, "scope": "conversation", "by": "inbox", "call_id": f"refused:{row.id}"}
    with permissions.asking_with(click):
        await _card(sites, "", permissions.Context(row.conversation_id, job_id=row.job_id), judged=False)
    async with db_session.AsyncSessionLocal() as db:
        return [await permission_store.find_grant(db, row.conversation_id, None, "network", f"network:{site}")
                for site in sites]


def _reset_for_tests() -> None:
    _runs.clear()
    _outside.clear()
    _shared.clear()
    _named_by_tools.clear()
    _used.clear()
    _replayed.clear()
    _places.clear()
    _named_cache.clear()

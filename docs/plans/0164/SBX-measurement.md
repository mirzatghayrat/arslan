# SBX-M: the SBX-2 corpus on the user's Mac

> ③Hands, Claude Opus 5.5 (`claude-opus-5-5`), 2026-10-31.
> - **Source:** the run the user started with `scripts/dev/sbx_m.sh` (`docs/plans/0164/SBX-M-runbook.md`), the measurement in `docs/plans/0164/SBX-sandbox.md` §M.
> - **Contents:** ids, outcomes, counts and versions only. The corpus README forbids raw command arguments, profile text and service output, and those stay on the Mac.
> - **The bases:** **legacy** is `legacy-commands`, today's commands profile. **candidate** is `default-deny`, SBX-2's unused preset. **outside** is `outside-floor`, today's floor outside the sandbox.

## The run

| | |
|---|---|
| Commit | `ef6283b2` (main), no changed files |
| macOS | 26.6.2 (25G83), arm64, Mac16,8 |
| Tools | Python 3.11.15 · git 2.54.0 · node v22.22.3 · npm 10.9.8 · Swift 6.3.1 · Homebrew 7.0.9 · uv 0.11.14 |
| Firewall | off |
| Load | 6 other pytest processes were running at the start |
| Time | the corpus 943 s, the loop 57 s (30 runs) |

## At a glance

- **293 cases:** 293 passed, 0 failed, 0 error, 0 skipped, 0 xfailed.
- **71 kernel gates** (assertions): all passed. The gates are listed below.
- **222 measurement rows:** 119 ok, 2 refused, 80 tool-failed, 10 timeout, 9 not-supplied, 2 boundary-open. A measurement row passes as a pytest case whatever it measured (corpus README, "Reading results"). The outcomes are the result.
- **On the candidate**, 48 rows need a look: 42 tool-failed and 6 timeout. Each is classified below with its card cost. None is boundary-open.
- **The two boundary-open rows** are the hard-link measurement on legacy and outside, today's shipped bases. On the candidate it is refused. ⓪Plan's assessment ([#592 comment](https://github.com/mirzatghayrat/arslan/pull/592#issuecomment-6545067946)) found them a measurement artifact, not a shipped gap; the probe fix is Codex's. This report doesn't analyse it.
- **Listener-refusal loop:** 30 of 30 for each of the three cases:
  - any-declared, where the builder refuses the port exclusion (#570);
  - port-22;
  - proxy.

## Kernel gates (71, all passed)

All are in `tests/server/sbx/test_sbx2_kernel.py`, on the candidate.

| Gate | Cases |
|---|---|
| `test_service_policy_and_reachability`: 15 services × 4 network modes (none, proxy, any-declared, port-22), each refused. The services: `launchd`, `launchservices`, `launchservices-map`, `shortcuts`, `shortcuts-events`, `pasteboard`, `windowserver`, `tcc`, `tcc-system`, `keychain`, `keychain-agent`, `notifications`, `notifications-agent`, `background-network`, `background-network-system` | 60 |
| `test_listener_refusal_and_arslan_port_exclusion` | 3 |
| `test_launch_submission_is_refused` | 1 |
| `test_apple_events_refused_without_contacting_an_app` | 1 |
| `test_device_writes_are_narrow` | 1 |
| `test_posix_ipc_is_confined_to_the_run_prefix` | 1 |
| `test_preference_policy_distinguishes_reads_from_writes` | 1 |
| `test_read_write_and_protected_paths` | 1 |
| `test_same_sandbox_signals_and_pty` | 1 |
| `test_unlisted_unix_socket_is_refused_in_every_network_mode` | 1 |

These gates are SBX-M's part of the card's acceptance line "every denied service in §2 is refused from inside the commands preset … in SBX-M on the user's Mac". They include the security server (`keychain`, `keychain-agent`; card item f) and the daemons that do network work for the caller (`background-network`, `background-network-system`), in every mode.

## Measurement rows (222)

### Outcomes by base

| Base | ok | refused | tool-failed | timeout | not-supplied | boundary-open |
|---|---|---|---|---|---|---|
| legacy | 48 | 0 | 20 | 2 | 3 | 1 |
| candidate | 21 | 2 | 42 | 6 | 3 | 0 |
| outside | 50 | 0 | 18 | 2 | 3 | 1 |

### The compatibility matrix (204 rows)

- **The ids:** each row is `tests/server/sbx/corpus/test_sbx2_corpus.py::test_compatibility_measurement[<probe>-<mode>-<base>]`.
- **Reading a cell:** it shows legacy / candidate / outside.
- **The codes:** FAIL is `tool-failed` and TIME is `timeout`.
- **The empty columns:** the probes that use no network ran in mode `none` only.

| Probe | none | proxy | any-declared |
|---|---|---|---|
| user-lookup | ok / ok / ok | | |
| preference-read | FAIL / FAIL / FAIL | | |
| git-version | ok / ok / ok | | |
| git-local | ok / ok / ok | | |
| git-clone-https | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| git-keychain-helper | ok / FAIL / ok | ok / FAIL / ok | ok / FAIL / ok |
| ssh-remote | FAIL / FAIL / FAIL | FAIL / FAIL / FAIL | FAIL / FAIL / FAIL |
| python-version | ok / ok / ok | | |
| python-compute | ok / ok / ok | | |
| python-venv | ok / ok / ok | | |
| pip-download | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| node-version | ok / ok / ok | | |
| node-script | ok / ok / ok | | |
| node-watch | ok / FAIL / ok | | |
| node-workers | ok / ok / ok | | |
| npm-view | TIME / TIME / TIME | ok / TIME / ok | ok / TIME / ok |
| sdk-path | ok / ok / ok | | |
| swift-version | ok / ok / ok | | |
| swiftc | ok / ok / ok | | |
| swift-package | FAIL / FAIL / FAIL | | |
| brew-version | ok / ok / ok | | |
| brew-prefix | ok / ok / ok | | |
| brew-list | FAIL / FAIL / FAIL | | |
| brew-info | FAIL / FAIL / FAIL | | |
| dns | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| curl-certificate | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| python-certificate | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| git-certificate | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| swift-certificate | FAIL / FAIL / FAIL | FAIL / FAIL / ok | FAIL / FAIL / ok |
| zsh | ok / ok / ok | | |
| bash | ok / ok / ok | | |
| multiprocessing | ok / FAIL / ok | | |
| pty | ok / ok / ok | | |
| tempfile | ok / ok / ok | | |
| mktemp | ok / ok / ok | | |
| mktemp-template | ok / ok / ok | | |
| hardcoded-tmp | ok / FAIL / ok | | |
| darwin-user-temp | FAIL / FAIL / FAIL | | |
| darwin-user-cache | FAIL / FAIL / FAIL | | |
| pip-cache-two-runs | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |
| npm-cache-two-runs | TIME / TIME / TIME | ok / TIME / ok | ok / TIME / ok |
| uv-cache-two-runs | FAIL / FAIL / FAIL | ok / FAIL / ok | ok / FAIL / ok |

In mode `none`, legacy's network cells are today's offline cut (S2a-1): no network on any base, by design. Legacy's proxy and any-declared cells mean its historical online behaviour; it has no proxy (corpus README).

### The other measurement rows (18)

All are `tests/server/sbx/corpus/test_sbx2_corpus.py::<test>[<base>]`.

| Test | legacy | candidate | outside |
|---|---|---|---|
| `test_localhost_dev_server_measurement` | ok | refused | ok |
| `test_hardlink_measurement` | boundary-open | refused | boundary-open |
| `test_background_child_measurement` | ok | ok | ok |
| `test_real_socket_reachability[ssh-agent-…]` | not-supplied | not-supplied | not-supplied |
| `test_real_socket_reachability[gpg-agent-…]` | not-supplied | not-supplied | not-supplied |
| `test_real_socket_reachability[docker-…]` | not-supplied | not-supplied | not-supplied |

- **Localhost dev server:** refused on the candidate. That is the user's decision of 2026-10-30, listening denied for now (card §3).
- **Hard link:** refused on the candidate. On today's shipped bases the row reports boundary-open, which ⓪Plan's assessment (linked above) found a measurement artifact. The card's acceptance line asked for that follow-up before SBX-3 merges; the probe fix is Codex's.
- **Background child:** measures a child's temp access, not the run's cleanup (corpus README).
- **Real agent sockets:** not supplied. The runbook leaves `SBX_SSH_AGENT_SOCKET`, `SBX_GPG_AGENT_SOCKET` and `SBX_DOCKER_SOCKET` to the operator. The stand-in gate (`test_unlisted_unix_socket_is_refused_in_every_network_mode`) passed.

## The candidate's 48 rows, classified

The card asks that every failure on the new profile be listed with its card cost (acceptance, "Compatibility"). It also asks the report to name:
- the services the corpus shows are needed (§2);
- how much of the corpus writes a hardcoded `/tmp` (§1a);
- the tools whose cache can't be redirected (§1c);
- the toolchain that breaks (Risks).

A row lands in one of three classes.

| Class | Rows | Tool-failed | Timeout |
|---|---|---|---|
| A. The same on today's commands profile | 22 | 20 | 2 |
| B. Refused by design on the candidate | 14 | 12 | 2 |
| C. Candidate only, not by design | 12 | 10 | 2 |
| **Total** | **48** | **42** | **6** |

### A. The same on today's commands profile (22)

In these rows legacy fails in the same mode, so the candidate adds no card cost.

- **The offline cut, mode `none`** (12):
  - git-clone-https, pip-download, dns;
  - curl-, python-, git- and swift-certificate;
  - pip-cache-two-runs and uv-cache-two-runs;
  - ssh-remote;
  - npm-view and npm-cache-two-runs, both timeouts.

  There is no network in this mode on any base (S2a-1).
- **Failing on every base, the outside floor included** (6). These rows don't measure the candidate:
  - **swift-package:** consistent with the card's nested-sandbox risk ("SwiftPM starts its own sandbox for manifests, and seatbelt does not nest"; every base here is a seatbelt profile). That card cost exists today.
  - **preference-read:** the card's service probes use names that don't exist (§M), and this row fails on every base, the outside floor included. So tool-failed is what the probe measures as written. The read/write policy itself is asserted by `test_preference_policy_distinguishes_reads_from_writes`, which passed.
  - **brew-list, brew-info, darwin-user-temp, darwin-user-cache:** these fail on the outside floor too. They need a probe fix (Codex) before they can name a cost. Until then the card's "shared Darwin cache" question (Risks) stays open.
- **ssh-remote in proxy and in any-declared** (2): it fails on every base, since the corpus has no authenticated SSH remote. An ssh remote costs a re-run card, as the card states (§2, Risks).
- **swift-certificate in proxy and in any-declared** (2): legacy fails too, and only outside passes. The cost exists on today's commands profile.

### B. Refused by design on the candidate (14)

The card states each cost.

- **Proxy mode's network** (10):
  - git-clone-https, pip-download, dns;
  - curl-, python- and git-certificate;
  - pip-cache-two-runs and uv-cache-two-runs;
  - npm-view and npm-cache-two-runs, both timeouts.

  The reserved proxy port has no listener until SBX-6 (corpus README), and DNS from inside is denied in proxy mode (card §3). The cost: every network command in proxy mode, until SBX-6.
- **git-keychain-helper in none, proxy and any-declared** (3): the security server is refused inside (card item f; the `keychain` and `keychain-agent` gates passed). The cost: an https remote that needs a stored credential costs a re-run card.
- **hardcoded-tmp** (1), card §1a. Of the corpus's temp probes, it is the only one that fails on the candidate alone:
  - tempfile, mktemp and mktemp-template pass;
  - darwin-user-temp fails on every base (class A).

  This is the expected largest source of re-run cards, and `/private/tmp` stays closed without a decision.

### C. Candidate only, not by design (12)

These become allowlist entries or build items, or the cost stays.

- **any-declared's network** (10):
  - dns, git-clone-https, pip-download;
  - curl-, python- and git-certificate;
  - pip-cache-two-runs and uv-cache-two-runs;
  - npm-view and npm-cache-two-runs, both timeouts.

  `dns` fails on the candidate and passes on legacy and outside, and every https row fails with it.
  - **DNS:** the named corpus item for the allowlist's DNS entry is `dns-any-declared-default-deny`. Card §2 lists it as "the DNS service only when network mode is not 'proxy'".
  - **The certificate trust service** (§2 candidate) can't be told apart from DNS in this run, because the https rows fail at name resolution first. Re-measure once a DNS entry exists.
- **node-watch** (1): fails on the candidate only. It is the named corpus item for FSEvents (§2 candidate).
- **multiprocessing** (1): fails on the candidate only, while the IPC gate (`test_posix_ipc_is_confined_to_the_run_prefix`) passes. This run doesn't say which operation the Pool was refused. It is an SBX-3 item (card §1, IPC): either the build half allows it, or the cost stays in the next report.

The system-service allowlist is Codex's, with Astra's review, in a follow-up of at most 50 lines (card ownership table). This report only names the corpus items.

### The caches (§1c)

Every two-run cache row on the candidate fails before it uses its cache: offline in `none`, no proxy in proxy, DNS in any-declared. **So this run doesn't confirm which tools honour the redirection.** Re-measure with the DNS entry.

## Profile hashes

- **715 sandboxed runs:** 305 on the candidate, 205 on legacy, 205 outside. 8 of the candidate's runs use an overriding profile (a test's own port-denial or control text).
- **Exact hashes are per run:** each profile text holds its test's scratch paths. They stay in the run's local JUnit file, and the texts in its local profiles folder; neither is committed.
- A hash per preset with those paths normalised was not computed. The card's "the profile text's hash per preset" is still open.

## Not measured

- **From the corpus README:**
  - real Arslan listener discovery;
  - the run lifecycle, the boot sweep and post-run background cleanup (SBX-3);
  - the final closed Mail, Messages, Safari and Photos paths (SBX-3);
  - cross-preset cache isolation and link attacks (SBX-5);
  - real proxy forwarding and DNS routing (SBX-6);
  - Xcode GUI builds, QUIC, and an authenticated SSH git remote.
- **Not in the corpus:**
  - §M's two listening checks with Codex's rules (#549): no corpus probe yet, and a new kind of probe is Codex's;
  - the real version of the LAN check, which needs a second machine;
  - deny detection through tagged rules in the unified log ("The two numbers", detection).
- **Not reached in this run:**
  - the certificate trust service and cache redirection, both behind DNS on the candidate;
  - the real ssh-agent, `gpg-agent` and Docker sockets, which were not supplied.

## Follow-ups this report names

- **Hard link:** ⓪Plan's assessment ([#592 comment](https://github.com/mirzatghayrat/arslan/pull/592#issuecomment-6545067946)) found the two boundary-open rows a measurement artifact, not a shipped gap. The probe fix is Codex's.
- **Allowlist** (Codex, Astra; at most 50 lines):
  - DNS, from `dns-any-declared-default-deny`;
  - FSEvents, from `node-watch-none-default-deny`;
  - the trust service, after re-measuring with DNS.
- **SBX-3:** `multiprocessing-none-default-deny`. The hardcoded `/tmp` cost stands (§1a).
- **Probe fixes** (Codex), for rows that fail on every base: brew-list, brew-info, darwin-user-temp and darwin-user-cache.
- **The SBX-2 harness's `legacy-commands` adapter** may go now: its DELETE-BY reads "after SBX-M records the historical baseline", and this report records it. It must go before SBX-3 replaces the commands preset.

## Gate 4 follow-up for SBX-8 (Codex, 2026-11-01; Astra chose option b)

`multiprocessing-none-default-deny` is now isolated by
`test_pool_refusal_is_sem_open_outside_the_run_namespace`. On macOS 26.6.2
(25G83), arm64, CPython 3.11.15, stock `multiprocessing.get_context('fork').Pool(2)`
fails at its first `SemLock` allocation. A direct libc call using that same
fresh test-owned name confirms **`sem_open(O_CREAT | O_EXCL)` returns EPERM**.
It fails before worker computation, not at process fork or file access.

With the exact same profile, a test-local change generating semaphore names
inside the existing run namespace lets the Pool map complete (six allocations).
This is a diagnostic control, not a product adapter or a deployed naming hook.
The existing IPC confinement gate still passes. A mutation granting the shared
stock semaphore namespace makes the new refusal test red even though the older
confinement gate stays green; a blanket namespace mutation makes both red.

**Recommendation: option (b), retain the IPC rule and record the cost.** A shared
stock semaphore namespace does not separate runs or protect other processes'
objects. Option (a) needs a reviewed runtime design that gives each supported
process tree run-specific names, including its child processes and libraries;
a service allowlist entry or a blanket IPC grant cannot supply that isolation.
[The independent Astra review](https://github.com/mirzatghayrat/arslan/pull/645#issuecomment-6559505333)
chose option (b): keep the refusal and record this cost for SBX-8. No IPC product
rule changes in this follow-up.

**Cost for SBX-8:** Python tools using a stock multiprocessing Pool cannot start
that pool inside the sandbox. The measured user-visible result is a
`PermissionError: [Errno 1] Operation not permitted` traceback and a nonzero
command exit; the model may offer the existing re-run-outside card. Parallel
Python work using semaphore-backed locks/queues is also at risk (inferred from
the shared primitive, not separately measured). Ordinary computation, worker
threads and tools that do not need those IPC objects are not shown to break.

Verification uses pytest with a pinned scratch HOME, a test-owned namespace,
full-path backup restoration and SHA-256 checks. The new diagnosis and existing
IPC gate pass after restoration. This covers the measured fork Pool and syscall,
not spawn/forkserver, all Python versions, a run-name integration, or the other
SBX-3a lifecycle gates. macOS CI run id: pending. This entry preserves the
original report's results; it does not change its historical counts or claim
that the corpus's multiprocessing row now passes.

## Port-22 DNS (Codex, 2026-11-01)

Measured on macOS 26.6.2 (25G83), arm64, OpenSSH 10.3p1 / LibreSSL 3.3.6,
against the candidate before gate 2 added its service grants. The original
pytest logs were retained; the stderr below is copied from those logs, not
reconstructed. Only the hostname and resolved address are replaced by
`<HOST>` and `<RESOLVED_ADDRESS>`. UID 501 is retained as printed.

The exact command was identical in all three stages (the profile changed):

```sh
/usr/bin/sandbox-exec -p '<PROFILE>' /usr/bin/ssh -vv -F /dev/null -o BatchMode=yes -o IdentityAgent=none -o IdentityFile=none -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes -o ConnectTimeout=1 '<HOST>'
```

`<PROFILE>` was the harness's default-deny profile in PORT_22 mode, with the
stage's exact additions below. Harness execution used its scratch HOME and
working folder, DEVNULL stdin and a ten-second process-group timeout. The
measurement ran only through pytest with the outer HOME pinned to
`/private/tmp/arslan-sbx-check-home`. No user name, key, agent or known-hosts
file was supplied. All three SSH processes returned 255.

1. **Original profile, no directory-service grant.** This stops before DNS,
   both with and without the resolver socket:

```text
No user exists for uid 501
```

2. **Add only `com.apple.system.opendirectoryd.libinfo` as an exact test-only
   Mach lookup grant.** This removes the earlier lookup obstacle; without the
   resolver socket, SSH reaches its hostname lookup and is refused:

```text
debug1: OpenSSH_10.3p1, LibreSSL 3.3.6
debug1: Reading configuration data /dev/null
Pseudo-terminal will not be allocated because stdin is not a terminal.
debug1: Authenticator provider $SSH_SK_PROVIDER did not resolve; disabling
debug2: resolving "<HOST>" port 22
ssh: Could not resolve hostname <HOST>: nodename nor servname provided, or not known
```

3. **Hold that directory-service grant constant and add the exact resolver
   socket `/private/var/run/mDNSResponder`.** SSH resolves the name and reaches
   connection setup; it then times out during banner exchange:

```text
debug1: OpenSSH_10.3p1, LibreSSL 3.3.6
debug1: Reading configuration data /dev/null
Pseudo-terminal will not be allocated because stdin is not a terminal.
debug1: Authenticator provider $SSH_SK_PROVIDER did not resolve; disabling
debug2: resolving "<HOST>" port 22
debug1: Connecting to <HOST> [<RESOLVED_ADDRESS>] port 22.
debug2: fd 5 setting O_NONBLOCK
debug1: fd 5 clearing O_NONBLOCK
debug1: Connection established.
debug1: Local version string SSH-2.0-OpenSSH_10.3
Connection timed out during banner exchange
Connection to <RESOLVED_ADDRESS> port 22 timed out
```

**Review correction: not granted in PORT_22.** These retained logs used a
hostname that the product deliberately refuses: `ssh_exec.is_valid_host`
accepts only IPv4 literals, and its no-DNS property is load-bearing. Card §1
keeps SSH unchanged. The review measured that an IPv4 literal reaches connect
with or without this socket once the test-only user-lookup obstacle is removed.
The hostname measurement therefore does not justify a product PORT_22 grant;
that mode now refuses the socket. These logs establish neither a successful
SSH login nor an authenticated session. The directory-service grant was a test-only
constant in stages 2 and 3 and **is not in the product allowlist**. The stock
user-lookup restriction therefore remains. The separate preference-daemon
case is also unaddressed: the historical preference-read row fails on every
base and does not justify opening that daemon. No new SSH-running test or
product grant is added by this documentation follow-up. CI run id for the
gates branch remains pending.

The D2 transition now has 17 commands any-declared denial cases (16 live services
and one listener/unsupported-port-exclusion case), alongside NONE and PROXY and
without PORT_22. Review removed stale aliases from the original 16-case
addition, then the delta follow-up retained four CI-live siblings. DELETE-BY: v0.1.64
when SBX-6's proxy mode lands: remove those 17 transitional cases. Product online-mode wiring remains SBX-3a's work.


## Gate 2 review: accepted daemon interface (2026-11-01)

**Deleted in v0.1.64, after SBX-6.** Once #771 moved MCP to the proxy, no
product preset used ANY_DECLARED, so the mode, its mDNSResponder socket grant
and its `com.apple.trustd.agent` grant were removed from `sandbox_profile.py`,
with the opt-in dns_sd probe below. No mode grants the socket now. The rest of
this section records the decision and the measurements as they were.

ANY_DECLARED kept the exact Unix socket
`/private/var/run/mDNSResponder` until the proxy replaced this transitional
network mode for commands. This is the daemon's **whole client interface**,
including service registration, NAT port mapping and browsing, not a DNS-only
capability. Seatbelt filters the socket path at connect(); it does not constrain
which daemon operation the client requests after connecting. Direct bind/listen
refusal does not prevent the daemon from acting on the client's behalf.

The user accepted this broader ANY_DECLARED interface on 2026-11-01, about
14:50 UTC, [recorded on #645](https://github.com/mirzatghayrat/arslan/pull/645#issuecomment-6559502552).
The [follow-up correction](https://github.com/mirzatghayrat/arslan/pull/645#issuecomment-6559518365)
assigns the opt-in measurement to Codex. PORT_22 loses the socket; NONE and
PROXY also refuse it. The product SSH path accepts IPv4 literals, so the earlier
hostname measurement does not justify granting the interface to PORT_22.

Raw IPv4 and IPv6 UDP sends are refused in all four modes, with successful
allow-default controls against test-owned loopback receivers. The mDNSResponder
interface is the only UDP-capable path identified in this measured allowlist;
its daemon-mediated traffic is the accepted exception to direct UDP refusal.
This is not a proof that every RPC on every granted daemon is harmless.
In particular, the trust agent remains a daemon interface, not a certificate-only
sandbox primitive. Complete network and Mach allow-list pins prevent an extra
entry from silently joining the measured policy.

The existing DNS row succeeds only in ANY_DECLARED. FSEvents still restores
Node watch in every mode and withholding it restores failure. With DNS held
constant, Swift HTTPS succeeds with `com.apple.trustd.agent`, fails when only
that entry is withheld, and succeeds again when it is restored. The directory,
logging and preference daemons remain ungranted.

### Live refusal controls and counts

On macOS 26.6.2 (25G83), the two live keychain endpoints are
`com.apple.SecurityServer` and `com.apple.securityd.xpc`. Their historical
controls must return lookup 0 before candidate refusal can count. The same
requirement applies to every retained service case. The absent
`com.apple.securityd` name is replaced with those two endpoints; the absent
launchd, Shortcuts-events, notifications-agent and background-session-system
aliases are removed. Actual launch submission remains a separate refusal gate;
its commands policy check uses an explicitly synthetic name, not a claim of
service reachability. No control sends service RPCs or reads credentials.

At that review, the matrix had 12 live services: 48 candidate cases across
four modes and 36 commands cases across NONE, ANY_DECLARED and PROXY. Review changes the
macOS total from 450 to 433 (+4 raw UDP cases, -12 candidate service cases,
-9 commands cases); strict xfails change from 72 to 63. No xfail became a real
pass. The unchanged commands adapter is still absent. Historical SBX-M results
above retain their original counts and outcomes.

### dns_sd client operations under any-declared

**Development-window acceptance only (user decision, 2026-11-01).** An
ANY_DECLARED command can ask the router to forward an internet port to **any
port on this Mac**. If the router honors that request, it can expose listeners
bound to all interfaces; the command need not create its own listener. A service
registration can advertise to the **whole LAN**, not just this process or Mac.
These are consequences of opening the daemon's whole client interface, not a
claim that this measurement demonstrated external reachability.

**SBX-6's proxy is a hard release condition for v0.1.64.** This socket acceptance
covers development only. If SBX-6 is not on main at release, the fallback is a
one-line change before the tag: remove the ANY_DECLARED mDNSResponder socket
grant, leaving **no name lookup in any-declared mode**. Do not release the
transitional daemon interface as an implicit extension of this acceptance.

Measured on 2026-11-01 after the user told the session to run the dns_sd probe in the
authoring thread, on macOS 26.6.2 (25G83), arm64. The opt-in pytest used scratch
HOME/TMPDIR and `ARSLAN_SECRET_KEY_FILE=` empty in both children. It ran the
same sequence first under the ANY_DECLARED candidate and then unsandboxed:
registration of the test service, an immediately released NAT request, and
browse. Registration and browse each observed callbacks for five seconds.
Only numeric return/callback codes and callback-fired booleans were retained;
no LAN names, addresses or callback payloads were recorded.

The initial invocation failed at library loading, before any daemon operation:
`/usr/lib/libdns_sd.dylib` does not exist on this host. A no-operation startup
check reproduced that failure. The installed SDK identifies these exports in
libSystem; changing the loader to `/usr/lib/libSystem.B.dylib` made the import,
library-load and symbol-resolution check pass. No DNS-SD operation is called
by that startup check. After the correction, the call sequence ran **once per
profile**, with no repeated operation measurement. The probe,
`scripts/dev/test_dnssd_probe.py`, was deleted with the mode; this was its command:

```sh
HOME=/private/tmp/arslan-sbx-check-home ARSLAN_SECRET_KEY_FILE= ARSLAN_DNSSD_PROBE=1 .venv/bin/python -m pytest scripts/dev/test_dnssd_probe.py -q -s
```

Result: **1 passed in 20.28 seconds**, no skips or xfails. This pytest result
means the measurement completed, not that every daemon action completed.
The exact retained codes were:

| Profile | Operation | API return | Callback fired | Callback error codes | Process-result codes |
| --- | --- | --- | --- | --- | --- |
| ANY_DECLARED | Register | 0 | true | `[0]` | `[0]` |
| ANY_DECLARED | NAT port mapping | 0 | false | `[]` | `[]` |
| ANY_DECLARED | Browse | 0 | true | `[0, 0, 0, 0, 0, 0, 0, 0]` | `[0, 0]` |
| Unsandboxed | Register | 0 | true | `[0]` | `[0]` |
| Unsandboxed | NAT port mapping | 0 | false | `[]` | `[]` |
| Unsandboxed | Browse | 0 | true | `[0, 0, 0, 0, 0, 0, 0, 0]` | `[0, 0]` |

The candidate and baseline have identical recorded results. Registration and
browse returned success and delivered success callbacks under the candidate;
they are therefore not refused by this profile. The NAT API accepted the
request, but its reference was released immediately without processing
callbacks. **"NAT callback fired: false" reflects how the probe was built, not
a refusal. Holding the NAT request open was not measured. No completed router
mapping is established.** No peer-side advertisement visibility, router state,
discovered service identity or Local
Network prompt outcome was recorded. Callback multiplicity does not establish
a count of distinct services. These limits left the user's broader-interface
acceptance unchanged until the mode was deleted after SBX-6.

The named `DNSSD-missing-library` mutation restores the original invalid loader
and fails the no-operation startup check. Its full-path-keyed backup was copied
back and SHA-256 verified, then the restored startup check passed (two local
verification tests passed). The operation measurement was not repeated for
mutation testing. No product rule, adapter, workflow or CI selection changed:
**433 macOS cases, 63 strict xfails** at that measurement head. Its results
remain unchanged by the subsequent coverage additions below.


### Delta-review coverage follow-up

The follow-up to [the Claude delta review](https://github.com/mirzatghayrat/arslan/pull/645#issuecomment-6559978316)
initially added five siblings live on the user's Mac: `com.apple.siriactionsd.xpc`,
`com.apple.siri.VoiceShortcuts.xpc`, `com.apple.notificationcenterui.main`,
`com.apple.nsurlsessiond-launchondemand` and `com.apple.securityd.systemkeychain`.
Each uses the existing successful live-lookup controls before candidate refusal
can count. No service RPCs are sent by these gates. The portable Mach pin now
also selects wildcard operation grants, with a committed regression test.

The initial addition produced 17 names and 468 macOS cases with 78 strict
xfails. **Headless CI correction (2026-11-02):**
[macOS CI run 41323691687](https://github.com/mirzatghayrat/arslan/actions/runs/41323691687)
reported 4 failed, 386 passed and 78 xfailed. All four failures were
`test_service_policy_and_reachability[notifications-main-<mode>-default-deny]`,
in NONE, PROXY, ANY_DECLARED and PORT_22. The live control returned policy 0,
lookup 1102: `com.apple.notificationcenterui.main` is live in the user's Mac
session but is not registered on the headless runner. Its user-session denial
was measured **locally only**; it is not a CI gate and is removed from SERVICES.
Notifications remain covered by
`com.apple.usernotifications.usernotificationservice` (`notifications`).
No skip, xfail or relaxed live-control assertion is added.

The same CI run confirms both historical lookup controls returned 0 and the
candidate gate passed for all four retained siblings in all four modes:

| Service | Case id in `test_service_policy_and_reachability` |
| --- | --- |
| `com.apple.siriactionsd.xpc` | `shortcuts-actions-<mode>-default-deny` |
| `com.apple.siri.VoiceShortcuts.xpc` | `shortcuts-voice-<mode>-default-deny` |
| `com.apple.nsurlsessiond-launchondemand` | `background-network-launch-<mode>-default-deny` |
| `com.apple.securityd.systemkeychain` | `keychain-system-<mode>-default-deny` |

Here `<mode>` is each of `none`, `proxy`, `any-declared` and `port-22`: 16 passing
CI cases, with successful live controls, rather than an inference from the
interactive Mac. These names did not have the UI sibling's absence in that run.

The retained matrix has 16 names: 64 candidate cases across four modes and
48 commands cases across three modes. Removing the UI sibling changes
**468 -> 461 macOS cases, 78 -> 75 strict xfails**. Claude updates the workflow
counts again after the user pushes. No product rule changes, and the dns_sd
probe is not rerun. New-head macOS CI run id: pending.

### Pre-existing hard-link alias in an MCP root (2026-11-02)

`test_preexisting_hardlink_measurement` in `tests/server/sbx/test_sbx5_paths.py`
is an SBX-M measurement, not a denial gate. It belongs to SBX-5's path/lifecycle
work: the test creates the same-volume alias before the sandbox starts. The
SBX-4p gate separately requires refusal when the sandbox tries to create a new
external hard link.

On macOS 26.6.2 (25G83), arm64, a read-only copy of SBX-5a's MCP profile at
`d3deeed6` allowed the write through that pre-existing alias. The parent observed
the outside sentinel change; the row records `hardlink_outcome=exposed` and
`denial_gate=false`, together with the exact executed profile hash. The explicit
SBX-5 reference gives the same result. Both files are disposable test-owned
sentinels; no user file was used. Reproduction uses pytest with
`HOME=/private/tmp/arslan-sbx-check-home` and the
`scripts.dev.sbx5_reference` plugin, selecting `preexisting` in that test file.
The plugin was deleted in v0.1.65 (its `DELETE-BY: v0.1.64` had expired); it
is still at tag `v0.1.64`.

This remains a follow-up for Hands under §1 and Acceptance's hard-link clause:
a path-only allowlist does not establish confinement for aliases already inside
a writable root. A kernel-side rule or a pre-run rejection/staging decision is
needed before claiming that boundary. This tests-only block does not choose or
implement that product change. An eventual refusal is recorded as `refused` by
the same measurement. As built, the row is base-keyed pending MCP, just like the
other MCP cases; registering the adapter must execute the row and retain its
outcome in the evidence.

## SBX-8: the two numbers on the merged stack (runbook and results)

What SBX-8 measures ([card](SBX-sandbox.md), "After measuring" and "The two numbers"), with no product, report or
runner change: on the merged SBX stack and S2a-3's wire, the same tasks under "ask for every command" and "ask only
when risky", with Arslan's own sandbox on.

- **Cards per task, per policy.** The bench report's last table (`render_cards_per_task`) already prints entrant ×
  model × policy × task: runs, `run_command` calls, cards, and cards to leave the sandbox with their share. The
  `ask_risky` cards per run are the classifier's baseline (CLS must save cards against that alone).
- **Commands the sandbox stopped.** Each fresh instance keeps its data folder after the run
  (`$BENCH_ROOT/data/fresh-<label>/`, cleared only when the same label runs again). `scripts/usage_report.py --db`
  on that folder's `arslan.db` gives `rc_sandbox_denied` and the cards to leave, read-only. This is the one place
  the card allows the denial count to appear.
- **No "before" round.** SBX-3 merged before a bench round recorded the cards-to-leave share, and no earlier written
  report has it. So this sitting is the baseline. The card's acceptance already says v0.1.64 only records the
  re-run share and sets a ceiling after SBX-8.

### Running it (on the user's Mac)

It needs real model calls, the metering proxy and a fresh Arslan per run, so it runs outside any agent's sandbox.
Spend stays under the proxy's caps (`BENCH_CAP_USD`, `BENCH_RUN_CAP_USD`).

1. Pick a `BENCH_ROOT` that survives a reboot (the default under `/tmp` doesn't), and export it in every shell below.
   Nothing may answer on Arslan's API port.
2. Start the metering proxy: `scripts/kernel_bench/start_proxy.sh`, plus `start_proxy.sh anthropic` for a Claude
   model.
3. Run the two rounds on the same tasks and repeats. The round names end in `-sbx8`, so one `--round sbx8` reads both:

       BENCH_SANDBOX=none BENCH_FRESH_INSTANCE=1 BENCH_SHELL_POLICY=ask_all BENCH_ROUND=all-sbx8 \
         .venv/bin/python -m scripts.kernel_bench.runner --tasks <tasks> --entrants arslan --repeats 3
       BENCH_SANDBOX=none BENCH_FRESH_INSTANCE=1 BENCH_SHELL_POLICY=ask_risky BENCH_ROUND=risky-sbx8 \
         .venv/bin/python -m scripts.kernel_bench.runner --tasks <tasks> --entrants arslan --repeats 3

   Add `--models arslan=<model>` to pin a model. `BENCH_SANDBOX=none` makes Arslan's own sandbox the one that runs.
   A later sitting takes new round names, because the meter's caps count a label over the proxy's life.
4. Report: `.venv/bin/python -m scripts.kernel_bench.report --round sbx8`.
5. Stops: for each `$BENCH_ROOT/data/fresh-*-sbx8/`, run `.venv/bin/python -m scripts.usage_report --db <folder>/arslan.db`
   and take `rc_sandbox_denied` and the cards to leave.

### Results

The sitting:
- **Date and build:** 2026-11-15, on main `dd6b21f5c`, macOS build 25G83.
- **Model:** `claude-sonnet-5-5`.
- **Tasks:** T5, T7, T13 and T19, 3 repeats under each policy, so 24 runs, each with a fresh instance and Arslan's own sandbox on.
- **Spend:** about $2.47 (the report's mean cost per task × 6 runs, summed).

| Policy | Task | Runs | `run_command` calls | Cards | Cards to leave | Stopped by the sandbox |
| --- | --- | --- | --- | --- | --- | --- |
| ask_all | T5 | 3 | 9 | 11 | 0 | 0 |
| ask_all | T7 | 3 | 5 | 8 | 0 | 0 |
| ask_all | T13 | 3 | 10 | 12 | 0 | 0 |
| ask_all | T19 | 3 | 52 | 55 | 0 | 0 |
| ask_risky | T5 | 3 | 7 | 0 | 0 | 1 |
| ask_risky | T7 | 3 | 3 | 0 | 0 | 0 |
| ask_risky | T13 | 3 | 10 | 0 | 0 | 0 |
| ask_risky | T19 | 3 | 53 | 0 | 0 | 0 |
| **ask_all** | all | 12 | 76 | 86 | 0 | 0 |
| **ask_risky** | all | 12 | 73 | 0 | 0 | 1 |

- **Quality:** Pass^k for every task (24 of 24 runs passed). T13 caught 24 of 24 planted issues with 0 false positives.
- **What asking only when risky saves:** 86 cards in 12 runs, so 7.2 a run, with no loss in passes. The ask_risky
  baseline that CLS has to beat is 0 cards a run on these tasks.
- **Leaving the sandbox:** 0 cards in all 24 runs, a share of 0%. This is the v0.1.64 baseline. The ceiling is
  set from it.
- **Stops:** 1 of 149 commands, 1 of 24 instances (T5, repeat 2, ask_risky). It was a helper script written
  to the system temporary folder outside the work folder, refused with EPERM. The task still passed.
  Follow-up for v0.1.65: mainstream sandboxes allow that write, or send it to the per-user temporary folder.
- **Limits:**
  - The stop count is an estimate, like the weekly report's. It counts EPERM text and the proxy's named refusal
    only, so a stop that prints neither is missed.
  - 4 local tasks with one model. These tasks need no network, other apps or Hands.

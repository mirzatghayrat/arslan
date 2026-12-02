"""Write spec/mobile-bridge/vectors/*.json from the reference implementation.

    .venv/bin/python spec/mobile-bridge/make_vectors.py

Deterministic: every key, nonce and ephemeral key is a fixed TEST input (never use them on
a device). tests/test_mobile_bridge_vectors.py regenerates and compares, so the committed
files cannot drift from the reference. The first four crypto vectors are byte-identical to
the iOS proposal's (arslan-ios BridgeKit SecurityVectors, 2026-10-03).
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reference as r  # noqa: E402

CONTRACT = "arslan-bridge-v1"
OUT = HERE / "vectors"


def identity(name: str, offset: int) -> dict:
    return {"deviceID": name, "signingKey": r.b64(bytes(range(offset, offset + 32))),
            "exchangeKey": r.b64(bytes(range(offset + 32, offset + 64))), "storageKey": r.b64(bytes([0xAA]) * 32)}


PHONE, MAC = identity("iphone-vector", 0), identity("mac-vector", 64)
EPHEMERAL = bytes(range(160, 192))
NONCE, ASSET_NONCE = bytes(range(12)), bytes(range(12, 24))
PSK = bytes([0xD3]) * 32
PAIRING_ID = "CCCCCCCC-CCCC-4CCC-8CCC-CCCCCCCCCCCC"
ID = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
TS = "2026-10-03T00:00:00Z"
FILE_DATA = b"Independent encrypted result fixture\n"


def raw(device: dict, key: str) -> bytes:
    return base64.b64decode(device[key])


def envelope(sender: dict, recipient: dict, type_: str, body: dict, seq: int = 42, id_: str = ID) -> dict:
    return {"v": 1, "id": id_, "seq": seq, "ts": TS, "from": sender["deviceID"], "to": recipient["deviceID"],
            "type": type_, "body": body}


def crypto_vector(name: str, sender: dict, recipient: dict, env: dict, *, pair: bool = False, asset: bytes | None = None,
                  signing_key_in_header: bool = False, note: str = "") -> dict:
    sealed = r.seal(env, kind=r.kind_of(env["type"]), notify=r.should_notify(env), sender_signing=raw(sender, "signingKey"),
                    recipient_exchange_public=r.public_exchange(raw(recipient, "exchangeKey")), ephemeral=EPHEMERAL,
                    nonce=NONCE, psk=PSK if pair else b"", pairing_id=PAIRING_ID if pair else None,
                    signing_key_in_header=signing_key_in_header, asset=asset, asset_nonce=ASSET_NONCE if asset else None)
    out = {"contract": CONTRACT, "name": name, "note": note, "sender": sender, "recipient": recipient,
           "ephemeral_private": r.b64(EPHEMERAL), "nonce": r.b64(NONCE), "psk": r.b64(PSK if pair else b""),
           "plaintext": r.b64(sealed.plaintext), "header_bytes": r.b64(sealed.header_bytes), "packet": sealed.packet}
    if asset is not None:
        out.update(asset=r.b64(sealed.asset), asset_plaintext=r.b64(asset), asset_nonce=r.b64(ASSET_NONCE))
    return out


def positives() -> list[dict]:
    hello = {"app_version": "0.1.0", "protocol_version": 1, "capabilities": ["cloudkit", "files"]}
    file_body = {"id": "vector-file", "name": "result.txt", "size": len(FILE_DATA), "mime_type": "text/plain",
                 "sha256": hashlib.sha256(FILE_DATA).hexdigest()}
    pair_body = {"device_name": "Vector iPhone", "signing_public_key": r.b64(r.public_signing(raw(PHONE, "signingKey"))),
                 "exchange_public_key": r.b64(r.public_exchange(raw(PHONE, "exchangeKey")))}
    accept_body = {"phone_device_id": PHONE["deviceID"], "mac_device_id": MAC["deviceID"], "device_name": "Vector Mac",
                   "signing_public_key": r.b64(r.public_signing(raw(MAC, "signingKey"))),
                   "exchange_public_key": r.b64(r.public_exchange(raw(MAC, "exchangeKey")))}
    approval = {"approval_id": "appr-1", "action": "Delete 3 files", "target": "~/Arslan/old", "risk": "delete",
                "task_id": "task-1", "task_title": "Tidy downloads", "expires_at": "2026-10-03T00:05:00Z"}
    # Sealing fixtures: the `pocket` in the bodies below is sample text, kept so the vectors stay byte-identical.
    # The conversation itself is retired (protocol §5.12), and the Mac never sends a frame naming it.
    return [
        crypto_vector("phone-message", PHONE, MAC, envelope(PHONE, MAC, "chat.send", {
            "text": "Vector request", "attachments": [], "client_msg_id": "BBBBBBBB-BBBB-4BBB-8BBB-BBBBBBBBBBBB"}),
            note="iOS proposal vector, unchanged"),
        crypto_vector("mac-message", MAC, PHONE, envelope(MAC, PHONE, "chat.event", {
            "conversation_id": "pocket", "kind": "message", "message_id": "reply-1", "text": "Vector reply",
            "final": True}), note="iOS proposal vector, unchanged; a final reply sets notify"),
        crypto_vector("pair-request", PHONE, MAC, envelope(PHONE, MAC, "pair.request", pair_body), pair=True,
                      signing_key_in_header=True, note="iOS proposal vector, unchanged; the pairing key is the HKDF salt"),
        crypto_vector("file-asset", MAC, PHONE, envelope(MAC, PHONE, "file.offer", file_body), asset=FILE_DATA,
                      note="iOS proposal vector, unchanged; the encrypted file's sha256 is bound in the header"),
        crypto_vector("pair-accept", MAC, PHONE, envelope(MAC, PHONE, "pair.accept", accept_body, seq=1), pair=True,
                      note="the Mac's answer, under the same pairing_id and salt"),
        crypto_vector("hello", PHONE, MAC, envelope(PHONE, MAC, "hello", hello, seq=43)),
        crypto_vector("ack", MAC, PHONE, envelope(MAC, PHONE, "ack", {"ids": [ID.lower()]}, seq=2,
                                                     id_="DDDDDDDD-DDDD-4DDD-8DDD-DDDDDDDDDDDD"),
                      note="kind ack, notify 0"),
        crypto_vector("approval-request", MAC, PHONE, envelope(MAC, PHONE, "approval.request", approval, seq=3),
                      note="notify 1"),
        crypto_vector("approval-answer", PHONE, MAC, envelope(PHONE, MAC, "approval.answer", {
            "approval_id": "appr-1", "decision": "approve", "auth": "faceid", "ts": TS}, seq=44)),
        crypto_vector("job-progress", MAC, PHONE, envelope(MAC, PHONE, "job.event", {
            "id": "job-1", "conversation_id": "pocket", "state": "running", "title": "Tidy downloads",
            "current_step": "Sorting by type", "completed": 1, "total": 3, "plan": [], "files": []}, seq=4),
            note="progress: notify 0"),
        crypto_vector("job-done", MAC, PHONE, envelope(MAC, PHONE, "job.event", {
            "id": "job-1", "conversation_id": "pocket", "state": "done", "title": "Tidy downloads",
            "current_step": "", "completed": 3, "total": 3, "plan": [], "summary": "Moved 41 files", "files": []},
            seq=5), note="terminal state: notify 1"),
    ]


def resign(vector: dict, header_change: dict) -> dict:
    """A packet whose header was changed and then validly re-signed by the sender: the
    signature passes, so the receiver must catch the change later (AEAD or agreement)."""
    import reference as ref
    from cryptography.hazmat.primitives.asymmetric import ed25519
    packet = copy.deepcopy(vector["packet"])
    packet["header"].update(header_change)
    hb = ref.header_bytes(packet["header"])
    key = ed25519.Ed25519PrivateKey.from_private_bytes(raw(vector["sender"], "signingKey"))
    packet["signature"] = ref.b64(key.sign(hb + base64.b64decode(packet["sealed"])))
    return packet


def negatives(pos: dict[str, dict]) -> list[dict]:
    phone_msg, mac_msg, asset_v = pos["phone-message"], pos["mac-message"], pos["file-asset"]
    out = []

    def case(name, base, packet, expect, note, **extra):
        out.append({"contract": CONTRACT, "name": name, "base": base["name"], "note": note, "packet": packet,
                    "expect_error": expect, **extra})
    p = copy.deepcopy(mac_msg["packet"])
    p["header"]["notify"] = False
    case("notify-flipped", mac_msg, p, "bad_signature", "the clear-text notify bit is signed")
    p = copy.deepcopy(phone_msg["packet"])
    sealed = bytearray(base64.b64decode(p["sealed"]))
    sealed[20] ^= 1
    p["sealed"] = r.b64(bytes(sealed))
    case("sealed-bit-flip", phone_msg, p, "bad_signature", "the signature covers the ciphertext")
    p = copy.deepcopy(phone_msg["packet"])
    p["header"]["seq"] = 43
    case("seq-changed", phone_msg, p, "bad_signature", "the sequence number is signed")
    case("resigned-seq-changed", phone_msg, resign(phone_msg, {"seq": 43}), "decrypt_failed",
         "re-signed by the sender, but the header is also the AEAD's associated data")
    p = copy.deepcopy(phone_msg["packet"])
    p["header"]["to"] = "mac-other"
    case("not-for-me", phone_msg, p, "not_for_me", "a packet addressed to another device")
    p = copy.deepcopy(phone_msg["packet"])
    p["header"]["v"] = 2
    case("unsupported-version", phone_msg, p, "unsupported_version", "an unknown protocol version")
    p = copy.deepcopy(phone_msg["packet"])
    p["header"]["kind"] = "data"
    case("unknown-kind", phone_msg, p, "malformed", "kind is msg, ack or control")
    case("wrong-signer", phone_msg, phone_msg["packet"], "bad_signature",
         "a valid packet checked against another device's key", signer="mac-vector")
    case("asset-swapped", asset_v, asset_v["packet"], "asset_mismatch",
         "the encrypted file does not match the hash in the header",
         asset=r.b64(base64.b64decode(asset_v["asset"])[:-1] + b"\x00"))
    # A packet whose plaintext disagrees with its header, sealed and signed properly.
    env = json.loads(base64.b64decode(phone_msg["plaintext"]))
    env["type"] = "hello"
    env["body"] = {"app_version": "0.1.0", "protocol_version": 1, "capabilities": []}
    lying = r.seal(env, kind="msg", notify=False, sender_signing=raw(PHONE, "signingKey"),
                   recipient_exchange_public=r.public_exchange(raw(MAC, "exchangeKey")),
                   ephemeral=EPHEMERAL, nonce=NONCE)
    case("kind-disagrees", phone_msg, lying.packet, "header_mismatch",
         "a hello (control) sent under kind msg: the clear-text kind must match the real type")
    return out


def replay() -> dict:
    seqs = [5, 3, 5, 1030, 6, 7, 1029, 1028, 2000, 976, 977, 1500]
    window = r.ReplayWindow()
    return {"contract": CONTRACT, "window": r.REPLAY_WINDOW, "note": "one sender; in arrival order",
            "steps": [{"seq": s, "accept": window.accept(s)} for s in seqs]}


def qr() -> dict:
    container = "iCloud.vector.arslan"
    base = {"v": 1, "pairing_id": PAIRING_ID.lower(), "mac_device_id": MAC["deviceID"], "device_name": "Vector Mac",
            "signing_public_key": r.b64(r.public_signing(raw(MAC, "signingKey"))),
            "exchange_public_key": r.b64(r.public_exchange(raw(MAC, "exchangeKey"))),
            "pairing_key": r.b64(PSK), "container_id": container, "zone": "ArslanBridge",
            "issued_at": "2026-10-03T00:00:00Z", "expires_at": "2026-10-03T00:10:00Z"}
    now = 1790985600 + 60          # 2026-10-03T00:01:00Z
    cases = [("valid", base, None, None)]

    def variant(name, change, expect, uri=None):
        cases.append((name, {**base, **change}, expect, uri))
    variant("expired", {}, "pairing_expired")
    cases[-1] = ("expired", base, "pairing_expired", None)
    variant("validity-over-600s", {"expires_at": "2026-10-03T00:10:01Z"}, "pairing_invalid")
    variant("issued-in-the-future", {"issued_at": "2026-10-03T00:01:31Z", "expires_at": "2026-10-03T00:05:00Z"},
            "pairing_invalid")
    variant("wrong-container", {"container_id": "iCloud.other.arslan"}, "wrong_container")
    variant("wrong-zone", {"zone": "Other"}, "malformed")
    variant("short-key", {"pairing_key": r.b64(bytes(31))}, "malformed")
    variant("version-2", {"v": 2}, "unsupported_version")
    out = []
    for name, payload, expect, uri in cases:
        u = uri or r.encode_pair_uri(payload)
        at = now if name != "expired" else 1790985600 + 600
        if expect is None:
            r.decode_pair_uri(u, now=at, container_id=container)
        else:
            try:
                r.decode_pair_uri(u, now=at, container_id=container)
                raise AssertionError(name)
            except r.BridgeError as exc:
                assert exc.code == expect, (name, exc.code)
        out.append({"name": name, "uri": u, "now": at, "expect_error": expect})
    extra = r.QR_SCHEME + "x&payload=y"
    out.append({"name": "two-payloads", "uri": extra, "now": now, "expect_error": "malformed"})
    return {"contract": CONTRACT, "container_id": container, "cases": out}


QUICK = "phone-0b0c1d2e-3f40-4152-8a6b-7c8d9e0fa1b2"     # §5.8: `phone-` and a lowercase UUID v4


#: §5.9 (IPB): the most finished tasks one `outcomes` set lists; server/services/phone_stats.py's TASK_CAP,
#: which a test pins to this vector.
TASK_CAP = 50
WEEK = [{"day": f"2026-{day}", "counts": counts} for day, counts in zip(
    ("09-27", "09-28", "09-29", "09-30", "10-01", "10-02", "10-03"),
    ([3, 0, 1], [0, 0, 0], [5, 1, 2], [2, 2, 0], [0, 0, 0], [1, 0, 0], [4, 1, 1]))]
DONE_TASK = {"conversation_id": "task-ab12", "title": "Q3 report", "state": "done", "checks_passed": 2, "checks_total": 2,
             "spent_usd": 0.42, "needed_you": True}
UNFINISHED_TASK = {"conversation_id": "task-cd34", "title": "Turn the invoices in Downloads into one table by month",
                   "state": "unfinished", "checks_passed": 0, "checks_total": 1, "needed_you": False}
CAPPED = [{"conversation_id": f"task-{k:04d}", "title": f"Task {k}", "state": "done", "checks_passed": 1, "checks_total": 1,
           "spent_usd": 0.01, "needed_you": False} for k in range(TASK_CAP)]


SAID_CARD = {"approval_id": "said-1", "action": "Outside the sandbox: Push main to origin", "target": "git push origin main",
             "risk": "install", "task_id": "c1", "task_title": "Release", "expires_at": "2026-10-03T00:30:00Z",
             "perm_kind": "outside"}


CAPABILITY_CARD = {"approval_id": "cap-1", "action": "Add “excel-mcp-server”",
                   "target": "https://github.com/example/excel-mcp-server", "risk": "install", "task_id": "c1",
                   "task_title": "Budget", "expires_at": "2026-10-03T00:30:00Z", "perm_kind": "capability",
                   "source": "https://github.com/example/excel-mcp-server",
                   "abilities": ["Uses the network", "Needs the key EXCEL_TOKEN"],
                   "checks": [{"name": "osv", "result": "pass", "detail": "No known advisories in 12 packages"},
                              {"name": "lock", "result": "pass", "detail": "Locked, sha256 0123456789ab…, 12 packages"},
                              {"name": "signature", "result": "not_run"},
                              {"name": "provenance", "result": "a-value-from-later", "detail": "kept as it is"}]}
SUB_TREE = [{"id": "sub-1", "title": "Draft the outline", "state": "running", "depth": 1, "parent_id": "c3"},
            {"id": "sub-3", "title": "Check the figures", "state": "waiting", "depth": 2, "parent_id": "sub-1"},
            {"id": "sub-2", "title": "Find venues", "state": "done", "depth": 1, "parent_id": "c3"}]


def messages() -> dict:
    """One plaintext envelope per type, with the kind and notify bit it travels under."""
    s, m = PHONE, MAC
    examples = [
        envelope(s, m, "pair.request", {"device_name": "Vector iPhone", "signing_public_key": "…", "exchange_public_key": "…"}),
        envelope(m, s, "pair.accept", {"phone_device_id": s["deviceID"], "mac_device_id": m["deviceID"], "device_name": "Vector Mac",
                                       "signing_public_key": "…", "exchange_public_key": "…"}),
        envelope(m, s, "pair.reject", {"reason": "declined_on_mac"}),
        envelope(s, m, "hello", {"app_version": "0.1.0", "protocol_version": 1, "capabilities": ["cloudkit", "files"]}),
        envelope(m, s, "ack", {"ids": [ID.lower()]}),
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "working", "device_name": "Vector Mac",
                                           "last_seen": TS, "jobs": [{"id": "job-1", "conversation_id": "c1",
                                           "state": "running", "title": "Tidy downloads", "current_step": "Sorting",
                                           "completed": 1, "total": 3, "plan": [], "files": []}],
                                           "waiting_approvals": 0, "high_risk_mac_only": False,
                                           "activity": {"hours": [[0, 0, 0]] * 9 + [[2, 1, 0], [1, 0, 1]] + [[0, 0, 0]] * 13,
                                                        "done": 3, "files": 2, "waiting": 0}}),
        # §5.9: the week and the task results; one task priced, one not (no spent_usd), and some use unpriced.
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "idle", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False, "week": WEEK,
                                           "outcomes": {"today": {"tasks": [DONE_TASK], "spent_usd": 0.61, "other_spent_usd": 0.19},
                                                        "week": {"tasks": [DONE_TASK, UNFINISHED_TASK], "spent_usd": 3.05,
                                                                 "other_spent_usd": 2.63, "spent_partial": True}}}),
        # §5.11: the Mac's own state, with the week and the results: a full block; a desktop Mac (no battery,
        # fewer than 12 five-minute averages, a fair wired link); one just started (`last_hour: []`, an unknown
        # pressure word, no network yet); and a block missing `taken_at`, which a phone drops on its own.
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "working", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False, "week": WEEK,
                                           "outcomes": {"today": {"tasks": [DONE_TASK], "spent_usd": 0.42, "other_spent_usd": 0.0},
                                                        "week": {"tasks": [DONE_TASK], "spent_usd": 0.42, "other_spent_usd": 0.0}},
                                           "mac": {"taken_at": TS, "battery": {"level": 76, "charging": False, "minutes_left": 214},
                                                   "cpu": {"now": 37, "last_hour": [12, 18, 22, 30, 41, 35, 28, 25, 31, 44, 39, 37]},
                                                   "memory": {"used_gb": 18.4, "total_gb": 32.0, "pressure": "normal"},
                                                   "disk": {"free_gb": 412.3, "total_gb": 994.7},
                                                   "network": {"kind": "wifi", "quality": "good"},
                                                   "sleep": {"kept_awake": True}, "os_version": "macOS 26.1"}}),
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "idle", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False,
                                           "mac": {"taken_at": TS, "cpu": {"now": 3, "last_hour": [4, 6, 5]},
                                                   "memory": {"used_gb": 41.2, "total_gb": 48.0, "pressure": "warn"},
                                                   "disk": {"free_gb": 96.4, "total_gb": 994.7},
                                                   "network": {"kind": "ethernet", "quality": "fair"},
                                                   "sleep": {"kept_awake": False}, "os_version": "macOS 26.1.2"}}),
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "idle", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False,
                                           "mac": {"taken_at": TS, "battery": {"level": 100, "charging": True},
                                                   "cpu": {"now": 64, "last_hour": []},
                                                   "memory": {"used_gb": 7.9, "total_gb": 8.0, "pressure": "elevated"},
                                                   "network": {"kind": "other", "quality": "poor"}}}),
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "idle", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False, "week": WEEK,
                                           "mac": {"memory": {"used_gb": 7.9, "total_gb": 8.0, "pressure": "normal"}}}),
        # §5.9: a set at the cap (TASK_CAP), newest first.
        envelope(m, s, "status.snapshot", {"presence": "online", "mascot": "idle", "device_name": "Vector Mac", "last_seen": TS,
                                           "jobs": [], "waiting_approvals": 0, "high_risk_mac_only": False, "week": WEEK,
                                           "outcomes": {"today": {"tasks": [], "spent_usd": 0.0, "other_spent_usd": 0.0},
                                                        "week": {"tasks": CAPPED, "spent_usd": 0.5, "other_spent_usd": 0.0}}}),
        envelope(s, m, "conversations.list", {"limit": 20}),
        envelope(m, s, "conversations.result", {"conversations": [
            {"id": "c1", "title": "Trip", "updated_at": TS},
            {"id": "task-ab12", "title": "Q3 report", "updated_at": TS, "kind": "task", "state": "working", "origin": "phone",
             "preview": "Running make_report.py", "files": 1, "job": {"id": "job-1", "step": "run_command python make_report.py",
                                                                      "done": 1, "total": 3}}]}),
        envelope(s, m, "chat.history", {"conversation_id": "c1", "limit": 50}),
        envelope(m, s, "chat.history.result", {"conversation_id": "c1", "messages": [
            {"id": "m1", "role": "user", "text": "Hi", "ts": TS, "attachments": []}]}),
        # §5.10: a conversation's details, full (no context in v1), and with no connectors (`[]`, required).
        envelope(m, s, "chat.history.result", {"conversation_id": "c1", "messages": [
            {"id": "m1", "role": "user", "text": "Hi", "ts": TS, "attachments": []}],
            "details": {"folder": "~/Arslan/Projects/Trip", "model": "claude-sonnet-5-5", "mode": "standard",
                        "connectors": [{"name": "Hands", "kind": "hands", "on": True},
                                       {"name": "Calendar", "kind": "mcp", "on": True},
                                       {"name": "PDF tools", "kind": "skill", "on": False}],
                        "changes": {"files": 3, "added": 168, "removed": 2, "last_run_id": 87}, "spent_usd": 0.84}}),
        envelope(m, s, "chat.history.result", {"conversation_id": "c2", "messages": [],
                                               "details": {"model": "claude-sonnet-5-5", "connectors": []}}),
        envelope(s, m, "chat.send", {"conversation_id": "c1", "text": "Find flights", "attachments": [],
                                     "client_msg_id": "BBBBBBBB-BBBB-4BBB-8BBB-BBBBBBBBBBBB"}),
        # §5.8 (2026-10-29): a quick question, a new ordinary conversation, the quick list's next page, a quick
        # question turned into a chat, and the two new error codes.
        envelope(m, s, "hello", {"app_version": "mac", "protocol_version": 1,
                                 "capabilities": ["chat", "files_in", "new_conversation", "quick"]}),
        envelope(s, m, "chat.send", {"new_conversation_id": QUICK, "conversation_kind": "quick", "text": "Ramen near me?",
                                     "attachments": [], "client_msg_id": "DDDDDDDD-DDDD-4DDD-8DDD-DDDDDDDDDDDD"}),
        envelope(s, m, "chat.send", {"new_conversation_id": "phone-1b0c1d2e-3f40-4152-8a6b-7c8d9e0fa1b2",
                                     "text": "Plan a trip", "attachments": [],
                                     "client_msg_id": "EEEEEEEE-EEEE-4EEE-8EEE-EEEEEEEEEEEE"}),
        envelope(s, m, "conversations.list", {"limit": 20, "kind": "quick", "before": TS}),
        envelope(m, s, "conversations.result", {"conversations": [
            {"id": QUICK, "title": "Ramen near me?", "updated_at": TS, "kind": "quick"}], "has_more": True}),
        envelope(s, m, "conversation.update", {"conversation_id": QUICK, "kind": "chat"}),
        envelope(m, s, "conversation.updated", {"conversation_id": QUICK, "kind": "chat"}),
        envelope(m, s, "error", {"code": "conversation_exists", "message": "That conversation is already on the Mac.",
                                 "related_id": ID.lower()}),
        envelope(m, s, "error", {"code": "bad_request", "message": "The Mac could not read that request.",
                                 "related_id": ID.lower()}),
        # Two codes every phone handles that had no vector (2026-10-30): not_found, which also answers every frame
        # naming the retired pocket (Q1 card, #4), and mac_busy.
        envelope(m, s, "error", {"code": "not_found", "message": "That conversation is no longer on the Mac.",
                                 "related_id": ID.lower()}),
        envelope(m, s, "error", {"code": "mac_busy", "message": "The Mac could not do that right now.",
                                 "related_id": ID.lower()}),
        envelope(m, s, "chat.event", {"conversation_id": "c1", "kind": "progress", "message_id": "reply-1",
                                      "text": "Searching flights", "final": False}),
        envelope(m, s, "chat.event", {"conversation_id": "c1", "kind": "message", "message_id": "reply-1",
                                      "text": "Three options…", "final": True}),
        envelope(m, s, "chat.event", {"conversation_id": "task-ab12", "kind": "message", "message_id": "412",
                                      "text": "The report is ready.", "final": True, "job_id": "job-1", "run_id": 87}),
        envelope(m, s, "chat.event", {"conversation_id": "c1", "kind": "error", "message_id": "reply-1",
                                      "text": "The model is unreachable", "final": True}),
        envelope(m, s, "job.event", {"id": "job-1", "conversation_id": "c1", "state": "running", "title": "Tidy",
                                     "current_step": "Sorting", "completed": 1, "total": 3, "plan": [], "files": [],
                                     "run_id": 87, "origin": "phone",
                                     "criteria": [{"text": "One row per invoice", "status": "passed"},
                                                  {"text": "Totals by month", "status": "pending"},
                                                  {"text": "Saved as a CSV", "status": "failed"}]}),
        envelope(m, s, "job.event", {"id": "job-1", "conversation_id": "c1", "state": "partial", "title": "Tidy",
                                     "current_step": "", "completed": 2, "total": 3, "plan": [], "summary": "2 of 3", "files": []}),
        envelope(m, s, "approval.request", {"approval_id": "appr-1", "action": "Delete 3 files", "target": "~/Arslan/old",
                                            "risk": "delete", "task_id": "task-1", "task_title": "Tidy",
                                            "expires_at": "2026-10-03T00:05:00Z"}),
        envelope(s, m, "approval.answer", {"approval_id": "appr-1", "decision": "approve", "auth": "faceid", "ts": TS}),
        envelope(s, m, "approval.answer", {"approval_id": "appr-1", "decision": "deny", "auth": "none", "ts": TS}),
        envelope(m, s, "approval.result", {"approval_id": "appr-1", "outcome": "done"}),
        envelope(m, s, "approval.result", {"approval_id": "appr-1", "outcome": "expired",
                                           "detail": "The card timed out on the Mac"}),
        # §5.13 (CAP11a, 2026-11-15): a capability card, view-only. (a) all three fields and the Mac's no; (b) the same
        # card with a yes (step b, not sent in v0.1.64); (c) an old Mac's card: no field, `perm_kind` capability, so
        # not approvable; (d) the phone's no to it. `not_run` and a result named nowhere yet: receivers keep both.
        envelope(m, s, "approval.request", {**CAPABILITY_CARD, "phone_can_approve": False}),
        envelope(m, s, "approval.request", {**CAPABILITY_CARD, "phone_can_approve": True}),
        envelope(m, s, "approval.request", {k: v for k, v in CAPABILITY_CARD.items()
                                            if k not in ("source", "abilities", "checks")}),
        envelope(s, m, "approval.answer", {"approval_id": CAPABILITY_CARD["approval_id"], "decision": "deny",
                                           "auth": "none", "ts": TS}),
        # §5.13 (v0.1.66): a card whose heading is the code's reading carries Arslan's reason as `said`, its own row.
        # (a) present; (b) empty, which a receiver drops (the Mac leaves it out; a phone treats empty as absent).
        envelope(m, s, "approval.request", {**SAID_CARD, "said": "Ship the fix the user asked for"}),
        envelope(m, s, "approval.request", {**SAID_CARD, "approval_id": "said-2", "said": ""}),
        # §5.13 (SUB5f): the counts on the list, the tree in a conversation's details, one sub-session read
        # view-only (and one the envelope budget cut), and the Mac's hello that says it does.
        envelope(m, s, "conversations.result", {"conversations": [
            {"id": "c3", "title": "Launch plan", "updated_at": TS, "kind": "chat", "state": "working",
             "sub": {"total": 3, "running": 1, "waiting": 1}}]}),
        envelope(m, s, "chat.history.result", {"conversation_id": "c3", "messages": [],
                                               "details": {"model": "claude-sonnet-5-5", "connectors": [],
                                                           "sub_sessions": SUB_TREE}}),
        envelope(s, m, "sub_session.history", {"conversation_id": "c3", "sub_session_id": "sub-1", "limit": 50}),
        envelope(m, s, "sub_session.history.result", {"conversation_id": "c3", "sub_session_id": "sub-1", "messages": [
            {"id": "m7", "role": "user", "text": "Draft the outline", "ts": TS, "attachments": [], "source": "commander"},
            {"id": "m8", "role": "assistant", "text": "Outline ready.", "ts": TS, "attachments": []}],
            "view_only": True}),
        envelope(m, s, "sub_session.history.result", {"conversation_id": "c3", "sub_session_id": "sub-2", "messages": [],
                                                      "truncated": True, "view_only": True}),
        envelope(m, s, "hello", {"app_version": "mac", "protocol_version": 1,
                                 "capabilities": ["chat", "approvals", "history", "sub_sessions"]}),
        envelope(m, s, "file.offer", {"id": "f1", "name": "jobs.csv", "size": 2048, "mime_type": "text/csv",
                                      "sha256": "0" * 64}),
        envelope(s, m, "file.get", {"file_id": "f1"}),
        envelope(s, m, "run.get", {"run_id": 87}),
        envelope(m, s, "run.result", {"run_id": 87, "conversation_id": "task-ab12", "title": "Make a one-page Q3 report",
                                      "state": "done", "started_at": TS, "duration_ms": 138000, "total": 3, "steps": [
            {"kind": "command", "tool": "run_command", "ok": True, "ms": 4200, "target": "python make_report.py", "summary": "exit 0",
             "terminal": {"command": "python make_report.py", "exit": 0, "lines": ["Loaded 1,204 rows", "PDF written: report.pdf"]}},
            {"kind": "edit", "tool": "edit_file", "ok": True, "ms": 12, "target": "make_report.py", "summary": "ok",
             "diff": {"path": "make_report.py", "added": 1, "removed": 1, "new_file": False, "lines": [
                 [" ", 11, 11, "def load(path):"], ["-", 12, None, "    df = pd.read_csv(path)"],
                 ["+", None, 12, "    df = pd.read_csv(path, parse_dates=[\"date\"])"], ["fold", None, None, "24"]]}},
            {"kind": "write", "tool": "write_file", "ok": True, "ms": 8, "target": "report.md", "summary": "ok",
             "file_id": "run_87_0123456789abcdef_report.md",
             "diff": {"path": "report.md", "added": 2, "removed": 0, "new_file": True,
                      "lines": [["+", None, 1, "# Q3"], ["+", None, 2, "Revenue ¥4.2M"]]}}],
            "files": [{"id": "run_87_0123456789abcdef_report.md", "name": "report.md", "size": 22, "mime_type": "text/markdown",
                       "sha256": "1" * 64}]}),
        envelope(s, m, "task.start", {"goal": "Turn the invoices in Downloads into one table by month",
                                      "criteria": ["One row per invoice"], "client_task_id": "CCCCCCCC-CCCC-4CCC-8CCC-CCCCCCCCCCCC"}),
        envelope(m, s, "task.started", {"conversation_id": "task-ab12", "job_id": "job-1",
                                        "client_task_id": "CCCCCCCC-CCCC-4CCC-8CCC-CCCCCCCCCCCC"}),
        envelope(s, m, "task.stop", {"job_id": "job-1", "conversation_id": "task-ab12"}),
        envelope(m, s, "device.revoked", {"reason": "removed_on_mac"}),
        envelope(m, s, "error", {"code": "approval_expired", "message": "That card expired", "related_id": ID.lower()}),
    ]
    for e in examples:
        r.check_body(e)
    # Test-only, never on the wire (#652, ①iOS): the body keys a part-B phone drops by design, here the `mac`
    # block without `taken_at`. The phone's round-trip test strips the listed keys, checks they decoded to nil,
    # and still fails on any drop that isn't listed.
    def phone_drops(e):
        body = e["body"]
        if e["type"] == "approval.request" and body.get("said") == "":
            return ["said"]                     # v0.1.66: an empty `said` is absent; the phone drops it
        return ["mac"] if e["type"] == "status.snapshot" and "taken_at" not in body.get("mac", {"taken_at": None}) else []
    return {"contract": CONTRACT, "examples": [{"envelope": e, "kind": r.kind_of(e["type"]), "notify": r.should_notify(e),
                                                **({"phone_drops": drops} if (drops := phone_drops(e)) else {})}
                                               for e in examples]}


def build() -> dict[str, dict]:
    pos = {v["name"]: v for v in positives()}
    files = {f"crypto/{name}.json": v for name, v in pos.items()}
    files.update({f"negative/{n['name']}.json": n for n in negatives(pos)})
    files["replay-window.json"] = replay()
    files["pairing-qr.json"] = qr()
    files["messages.json"] = messages()
    return files


def main() -> None:
    for rel, data in build().items():
        path = OUT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(f"wrote {len(build())} files to {OUT}")


if __name__ == "__main__":
    main()

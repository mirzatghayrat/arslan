/**
 * #1369 (owner, 2026-12-15): a card answered at the end of the conversation folds into one row there (D6). That row belongs to the turn
 * it was answered in. The end block is drawn after the newest message, so the row must not stay in it once you send the next message:
 * it stays before that message, and the next turn's live area (between your new message and "Thinking…") shows no answered card.
 * A card that still waits keeps its place at the end, as before.
 */
import { useMemo } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import OrchestratorChat from "../components/OrchestratorChat";
import ConversationStage from "../components/conversation/ConversationStage";
import { toUiMessages } from "../api/adapters";
import { ANSWER_GUARD_MS } from "../components/kit";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useCardRecords } from "../stores/cardRecords";

beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => { useArslanStore.setState(initialArslanState(), true); useCardRecords.getState().reset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
const say = (text: string) => act(() => { useArslanStore.getState().addUserMessage(text); });
let messageId = 100;
const reply = (text: string) => frame({ type: "message", message_id: ++messageId, role: "arslan", content: text, run_id: null });
// Placeholders only: never a real machine's name or address.
const ENROL = (id: string) => ({ type: "propose_enroll_node", call_id: id, name: "box", host: "192.0.2.10", user: "me",
  fingerprints: ["SHA256:abc"] });
const resolved = (id: string) => frame({ type: "card_resolved", call_id: id, outcome: "approved" });

/** App's composition: the conversation drawn from the store, inside the stage that places the cards. */
function Window() {
  const items = useArslanStore((s) => s.items);
  const history = useMemo(() => toUiMessages(items), [items]);
  return (
    <ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer }) => (
        <OrchestratorChat chatHistory={history} setChatHistory={vi.fn()} onSendMessage={vi.fn()} spawns={[]} currentStyle="linear"
          setCurrentStyle={vi.fn()} activeThread={null} conversationId="c1" footer={footer} />
      )}
    </ConversationStage>
  );
}
const endBlock = () => screen.getByTestId("cards-end");
const bubble = (text: string) => screen.getByText(text);
const before = (a: Node, b: Node) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

describe("#1369: an answered card stays in the turn it was answered in", () => {
  it("after your next message its row is not in the live area; it stays after its turn's reply, before your next message", () => {
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    resolved("n1");
    // In its own turn the row is where the card was: the end of the conversation.
    expect(within(endBlock()).getByTestId("card-folded")).toHaveAttribute("data-call", "n1");
    reply("first answer");

    say("second question");
    act(() => { useArslanStore.setState({ thinking: true }); });           // the new turn's live area: "Thinking…"
    expect(within(endBlock()).queryByTestId("card-folded")).toBeNull();
    const rows = screen.getAllByTestId("card-folded");
    expect(rows).toHaveLength(1);
    expect(before(bubble("first question"), rows[0])).toBe(true);
    expect(before(rows[0], bubble("second question"))).toBe(true);

    // And it stays there on the turn after.
    reply("second answer");
    say("third question");
    expect(screen.getAllByTestId("card-folded")).toHaveLength(1);
    expect(before(screen.getByTestId("card-folded"), bubble("second question"))).toBe(true);
    expect(within(endBlock()).queryByTestId("card-folded")).toBeNull();
  });

  it("a card that still waits keeps its place at the end after your next message", () => {
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    reply("first answer");
    say("second question");
    expect(within(endBlock()).getByTestId("enroll-node-card")).toBeInTheDocument();
    expect(screen.queryByTestId("card-folded")).toBeNull();
  });

  it("answered in a later turn than it was asked, the row stays in the turn it was answered in", () => {
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    reply("first answer");
    say("second question");                                   // the card still waits, drawn at the end of this turn
    resolved("n1");
    expect(within(endBlock()).getByTestId("card-folded")).toHaveAttribute("data-call", "n1");
    reply("second answer");
    say("third question");
    const row = screen.getByTestId("card-folded");
    expect(before(bubble("second question"), row)).toBe(true);
    expect(before(row, bubble("third question"))).toBe(true);
  });

  it("answered while another conversation was open, the row keeps the turn it was asked in", () => {
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    // Another conversation is open when the answer comes: the store then holds that conversation's messages (three of yours).
    const c1 = useArslanStore.getState().items;
    act(() => {
      useCardRecords.getState().setConversation("c2");
      useArslanStore.setState({ items: [1, 2, 3].map((n) => ({ id: 900 + n, kind: "message" as const, role: "user" as const,
        content: `elsewhere ${n}` })) });
    });
    resolved("n1");
    act(() => { useCardRecords.getState().setConversation("c1"); useArslanStore.setState({ items: c1 }); });
    reply("first answer");
    say("second question");
    expect(within(endBlock()).queryByTestId("card-folded")).toBeNull();
    expect(before(screen.getByTestId("card-folded"), bubble("second question"))).toBe(true);
  });

  it("answered here in its turn, the server's word that lands after your next message keeps the row in that turn", () => {
    vi.useFakeTimers();
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    act(() => { vi.advanceTimersByTime(ANSWER_GUARD_MS); });
    fireEvent.click(screen.getByTestId("enroll-cancel"));            // answered here, in turn 1
    expect(useCardRecords.getState().records.n1).toMatchObject({ outcome: "declined", turn: 1 });
    reply("first answer");
    say("second question");
    frame({ type: "card_resolved", call_id: "n1", outcome: "declined" });   // the server's end arrives in turn 2
    expect(useCardRecords.getState().records.n1).toMatchObject({ fromServer: true, turn: 1 });
    expect(within(endBlock()).queryByTestId("card-folded")).toBeNull();
    const row = screen.getByTestId("card-folded");
    expect(before(bubble("first question"), row)).toBe(true);
    expect(before(row, bubble("second question"))).toBe(true);
  });

  it("a row of another conversation is not drawn in this one", () => {
    render(<Window />);
    say("first question");
    frame(ENROL("n1"));
    resolved("n1");
    act(() => { useCardRecords.setState((s) => ({ records: { ...s.records, n1: { ...s.records.n1, conversationId: "other" } } })); });
    say("second question");
    expect(screen.queryByTestId("card-folded")).toBeNull();
  });
});

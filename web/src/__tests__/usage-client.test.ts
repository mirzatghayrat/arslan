import { describe, it, expect, vi, beforeEach } from "vitest";
import { api } from "../api/client";

beforeEach(() => {
  global.fetch = vi.fn(async () => ({
    ok: true,
    status: 200,
    json: async () => ({}),
  })) as never;
});

describe("usage client (S3-M3)", () => {
  it("getConversationUsage hits GET /conversations/:id/usage", async () => {
    await api.getConversationUsage("c9");
    const [url] = (global.fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toContain("/conversations/c9/usage");
  });
});

import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { request } from "../api/client";
import DeletionRecordLine from "../components/settings/DeletionRecordLine";

vi.mock("../api/client", () => ({ request: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
beforeEach(() => vi.clearAllMocks());
const settled = async () => { await Promise.resolve(); await new Promise((done) => setTimeout(done, 0)); };

it("draws nothing while the record is right, and asks for no export", async () => {
  vi.mocked(request).mockResolvedValue({ status: "current", database_epoch: 2, saved_epoch: 2 });
  const { container } = render(<DeletionRecordLine />);
  await settled();
  expect(vi.mocked(request).mock.calls).toEqual([["/memory/deletion-record-status", { cache: "no-store" }]]);
  expect(container).toBeEmptyDOMElement();
});

it.each([
  [{ status: "current", database_epoch: 2, saved_epoch: 1 }, "Attention"],
  [{ status: "current" }, "Attention"],
  [{ status: "ahead", database_epoch: 1, saved_epoch: 2 }, "Ahead"],
  [{ status: "missing" }, "Attention"],
  [{ status: "stale" }, "Attention"],
  [{ status: "unavailable" }, "Attention"],
])("says so by itself when the record is not right: %j", async (result, suffix) => {
  vi.mocked(request).mockResolvedValue(result);
  render(<DeletionRecordLine />);
  expect(await screen.findByRole("status")).toHaveTextContent(`companion.deletionRecord${suffix}`);
});

it("a request that fails is no sign of a broken record, and shows no private text", async () => {
  vi.mocked(request).mockRejectedValue(new Error("private record path"));
  const { container } = render(<DeletionRecordLine />);
  await settled();
  expect(request).toHaveBeenCalledOnce();
  expect(container).toBeEmptyDOMElement();
});

it("drops an answer that comes after the page is closed", async () => {
  let answer!: (value: unknown) => void;
  vi.mocked(request).mockReturnValue(new Promise((done) => { answer = done; }));
  const view = render(<DeletionRecordLine />);
  view.unmount(); answer({ status: "missing" });
  await settled();
  expect(screen.queryByRole("status")).toBeNull();
});

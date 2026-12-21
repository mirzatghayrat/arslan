/** The window's fetch of a pasted picture: by its id only, to Arslan's own route, with the token, and only a picture
 *  type is taken (never SVG or anything else the response claims). */
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { useAuthStore } from "../stores/authStore";

const ID = "conv1/20261201-101500-0a1b2c3d-shot.png";
afterEach(() => { vi.unstubAllGlobals(); });

function answer(type: string, status = 200) {
  const fetchMock = vi.fn(async () => new Response("bytes", { status, headers: { "content-type": type } }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("api.pastedPicture", () => {
  it("fetches the id from Arslan's route with the token", async () => {
    useAuthStore.setState({ token: "synthetic" } as never);
    const fetchMock = answer("image/png");
    const blob = await api.pastedPicture(ID);
    expect(blob.type).toBe("image/png");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/api\/v1\/pasted-pictures\/conv1\/20261201-101500-0a1b2c3d-shot\.png$/);
    expect(init.headers).toEqual({ Authorization: "Bearer synthetic" });
  });

  it.each(["image/svg+xml", "text/html", "application/octet-stream"])("refuses a %s answer", async (type) => {
    answer(type);
    await expect(api.pastedPicture(ID)).rejects.toThrow();
  });

  it.each(["../x.png", "/abs/x.png", "conv1/..", "conv1/a/b.png", "conv1", "c d/x.png"])("never asks for %s", async (id) => {
    const fetchMock = answer("image/png");
    await expect(api.pastedPicture(id)).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

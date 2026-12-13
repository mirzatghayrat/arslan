import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { companionError, companionErrorParams } from "../components/companion/errors";
import { companionMessages } from "../locales/companion";
import { projectsMessages } from "../locales/projects";

// #1193: a project folder the rule never records is refused at the save with the real path it leads to, and the
// project page says when a folder is there but no longer reopened. Every language has the three messages.
describe("project folder refusals (#1193)", () => {
  it("maps a link refusal to its message and keeps the real path", () => {
    const error = new ApiError("project_folder_through_link", 422,
      { code: "project_folder_through_link", real: "/Volumes/Work/realproj", message: "…" });
    expect(companionError(error)).toBe("companion.folderThroughLink");
    expect(companionErrorParams(error)).toEqual({ real: "/Volumes/Work/realproj" });
  });

  it("maps a protected folder to its own message", () => {
    const error = new ApiError("project_folder_protected", 422, { code: "project_folder_protected", real: "/x" });
    expect(companionError(error)).toBe("companion.folderProtected");
  });

  it("has every message in every language, the link one naming the real path", () => {
    for (const [lang, messages] of Object.entries(companionMessages)) {
      const m = messages as Record<string, string>;
      expect(m.folderThroughLink, lang).toContain("{{real}}");
      expect(m.folderProtected, lang).toBeTruthy();
    }
    for (const [lang, messages] of Object.entries(projectsMessages)) {
      expect((messages as Record<string, string>).folderChanged, lang).toBeTruthy();
    }
  });
});

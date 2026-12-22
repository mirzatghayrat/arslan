/** The frosted file icons: the right picture for a name, drawn once, and nothing of the user's in it but a plain ending. */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import FileIcon from "../components/workbench/FileIcon";
import { artOf, filePictures, folderPictures } from "../components/kit/fileIconArt";

afterEach(cleanup);
const svg = (address: string) => {
  const text = decodeURIComponent(address.replace("data:image/svg+xml,", ""));
  const doc = new DOMParser().parseFromString(text, "image/svg+xml");
  expect(doc.querySelector("parsererror")).toBeNull();
  return { text, doc };
};

describe("which picture a file gets", () => {
  it.each([["r/Week.md", "note"], ["log.txt", "text"], ["a.HTML", "web"], ["a.pdf", "pdf"], ["a.jpeg", "image"], ["a.mov", "video"], ["a.wav", "audio"],
    ["a.csv", "table"], ["a.xlsx", "table"], ["a.xls", "table"], ["a.docx", "doc"], ["a.pptx", "slides"], ["a.py", "code"], ["a.json", "code"],
    ["a.tar.gz", "archive"], ["a.psd", "other"], ["Makefile", "other"], ["", "other"]])("%s is %s", (name, art) => expect(artOf(name)).toBe(art));
});

describe("the pictures", () => {
  it.each(["a.md", "a.txt", "a.html", "a.pdf", "a.png", "a.mp4", "a.mp3", "a.csv", "a.docx", "a.pptx", "a.py", "a.zip", "a.psd"])("%s is a whole drawing for each ground", (name) => {
    const { light, dark } = filePictures(name);
    expect(light).not.toBe(dark);
    for (const address of [light, dark]) {
      const { doc, text } = svg(address);
      // every part another part refers to is there
      for (const [, id] of text.matchAll(/url\(#(\w+)\)|href="#(\w+)"/g)) if (id) expect(doc.getElementById(id), id).not.toBeNull();
    }
  });

  it("two files of one kind share one picture; another kind has its own", () => {
    expect(filePictures("a.csv").light).toBe(filePictures("other/b.xlsx").light);
    expect(filePictures("a.csv").light).not.toBe(filePictures("a.pdf").light);
    expect(svg(folderPictures().light).doc.querySelector("use")).not.toBeNull();
  });

  it("an unknown kind shows its own short ending; anything else in a name never reaches the drawing", () => {
    expect(svg(filePictures("logo.psd").light).doc.querySelector("text")?.textContent).toBe("PSD");
    for (const name of ["x.longending", "x.<b>", 'x."/>', "Makefile"]) expect(svg(filePictures(name).light).doc.querySelector("text")).toBeNull();
  });
});

it("stands beside a name: hidden from a screen reader, the size its place asks for", () => {
  render(<FileIcon name="a.md" size={26} />);
  const icon = screen.getByTestId("file-icon");
  expect(icon).toHaveAttribute("aria-hidden", "true");
  expect(icon).toHaveStyle({ width: "38px", height: "38px" });
  expect(icon.querySelectorAll("img")).toHaveLength(2);
});

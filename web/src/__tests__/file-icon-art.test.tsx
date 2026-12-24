/** The file icons: the right picture for a name and a size, drawn once, and nothing of the user's in it but a plain ending. */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import FileIcon from "../components/workbench/FileIcon";
import { artOf, filePictures, folderPictures, WORD_FROM } from "../components/kit/fileIconArt";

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

const LARGE = WORD_FROM;
const SMALL = WORD_FROM - 1;
const word = (name: string, width: number) => svg(filePictures(name, width).light).doc.querySelector("text")?.textContent ?? null;

describe("the pictures", () => {
  it.each(["a.md", "a.txt", "a.html", "a.pdf", "a.png", "a.mp4", "a.mp3", "a.csv", "a.docx", "a.pptx", "a.py", "a.zip", "a.psd"])("%s is a whole drawing for each ground and size", (name) => {
    for (const width of [SMALL, LARGE]) {
      const { light, dark } = filePictures(name, width);
      expect(light).not.toBe(dark);
      for (const address of [light, dark]) expect(svg(address).doc.querySelectorAll("path").length).toBeGreaterThan(1);
    }
  });

  it("large, a file shows its own ending; in a row, where that can't be read, its kind's sign", () => {
    expect(["Q3.pdf", "a.CSV", "b.xlsx", "c.jpeg", "d.md", "logo.psd"].map((name) => word(name, LARGE))).toEqual(["PDF", "CSV", "XLSX", "JPEG", "MD", "PSD"]);
    for (const name of ["Q3.pdf", "b.xlsx", "logo.psd"]) expect(word(name, SMALL)).toBeNull();
  });

  it("in a row, two files of one kind share one picture; another kind and another size have their own", () => {
    expect(filePictures("a.csv", SMALL).light).toBe(filePictures("other/b.xlsx", SMALL).light);
    expect(filePictures("a.csv", SMALL).light).not.toBe(filePictures("a.pdf", SMALL).light);
    expect(filePictures("a.csv", SMALL).light).not.toBe(filePictures("a.csv", LARGE).light);
    expect(filePictures("a.csv", LARGE)).toBe(filePictures("other/b.csv", LARGE + 20));
  });

  it("anything in a name but a short plain ending never reaches the drawing", () => {
    for (const name of ["x.longending", "x.<b>", 'x."/>', "Makefile", ""]) expect(word(name, LARGE)).toBeNull();
  });

  it("a folder is drawn in the same hand, whole and without a word", () => {
    for (const width of [SMALL, LARGE]) for (const address of Object.values(folderPictures(width))) {
      const { doc } = svg(address);
      expect(doc.querySelectorAll("path")).toHaveLength(2);
      expect(doc.querySelector("text")).toBeNull();
    }
  });
});

it("stands beside a name: hidden from a screen reader, the size its place asks for", () => {
  render(<FileIcon name="a.md" size={26} />);
  const icon = screen.getByTestId("file-icon");
  expect(icon).toHaveAttribute("aria-hidden", "true");
  expect(icon).toHaveStyle({ width: "38px", height: "38px" });
  expect(icon.querySelectorAll("img")).toHaveLength(2);
});

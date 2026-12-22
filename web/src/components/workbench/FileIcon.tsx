import { filePictures, folderPictures } from "../kit/fileIconArt";

/**
 * A file's (or folder's) icon: frosted glass, with a colour and a sign for its kind (kit/fileIconArt). It stands beside
 * the file's name, so a screen reader skips it. `size` is the old sign's; the icon is 12 px larger, as before.
 */
export default function FileIcon({ name, folder = false, size = 14 }: { name: string; folder?: boolean; size?: number }) {
  const pictures = folder ? folderPictures() : filePictures(name);
  const box = { width: size + 12, height: size + 12 };
  return (
    <span className="inline-flex shrink-0" style={box} aria-hidden data-testid="file-icon">
      <img src={pictures.light} alt="" draggable={false} className="file-icon__light h-full w-full object-contain" />
      <img src={pictures.dark} alt="" draggable={false} className="file-icon__dark h-full w-full object-contain" />
    </span>
  );
}

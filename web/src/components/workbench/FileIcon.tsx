import { filePictures, folderPictures } from "../kit/fileIconArt";

/**
 * A file's (or folder's) icon: a sheet in its kind's colour, with the file's ending or a sign on it (kit/fileIconArt). It
 * stands beside the file's name, so a screen reader skips it. `size` is the old sign's; the icon is 12 px larger, as before.
 */
export default function FileIcon({ name, folder = false, size = 14 }: { name: string; folder?: boolean; size?: number }) {
  const width = size + 12;
  const pictures = folder ? folderPictures(width) : filePictures(name, width);
  const box = { width, height: width };
  return (
    <span className="inline-flex shrink-0" style={box} aria-hidden data-testid="file-icon">
      <img src={pictures.light} alt="" draggable={false} className="file-icon__light h-full w-full object-contain" />
      <img src={pictures.dark} alt="" draggable={false} className="file-icon__dark h-full w-full object-contain" />
    </span>
  );
}

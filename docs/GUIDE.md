# Scanning from the web page

Start the service with `zx serve`, or as [Running the service](DEPLOY.md) describes, and open
`http://localhost:8420`. The page works on a phone as well.

## The first scan

![The scan view, with a preview and a region drawn on it](images/scan.png)

1. **Pick the scanner.** Under *Find scanners*, look on the network, or give an address if yours does not
   announce itself. The one used last is picked by itself.
2. **Say what it is for**, with a preset, or choose *How* to scan and set the rest yourself. Only what your
   scanner can do is offered. If a combination does not work, the page says why and offers the nearest that
   does.
3. **On the glass**, *Preview* shows what lies there. Draw around what you want; draw again for more regions.
   Without a region the whole glass is scanned. A region can be moved and resized with the pointer, with the
   arrow keys (with Shift to resize), or by its numbers.
4. **Scan.** Pages show up as they arrive. Drag them into order or use the arrows below each, turn them, or
   take them out. Pages that look blank are marked and stay until you remove them.

Keep the page open while it scans: closing it cancels the scan. Reloading it is fine.

## When something goes wrong

![A jam in the middle of a batch](images/jam.png)

After a jam, an empty feeder or an open cover, put it right and press *Go on*: the batch continues in the same
document. Pages scanned before it are kept. The *Log* has every scan, how it ended and what the scanner said
if it failed; a batch that a jam has stopped can go on from there too. What a document still needs, such as the
backs of a stack, is offered when it is opened, also another day.

## Both sides

A scanner that reads both sides offers *Both sides*. With any other feeder, choose *Both sides, turning the
stack*: scan the fronts, turn the stack over as it lies in the tray, scan the backs. The two are put together
in the right order. If the numbers differ, a sheet was missed or two went through together; scan the backs
again, or keep the pages as they were scanned and sort them by hand.

## Several photos at once

Lay them on the glass with a little space between, and choose *Several photos at once*. Click any that should
be left out; each of the others becomes a page, cut out and straightened. Photos with white edges are hard to
find on a white lid: lay a dark sheet over them.

## Documents

![A document with its recipe and the page before and after](images/document.png)

A **recipe** is what is done to the pages. Pick one, change its stages, and compare the page before and after.
Nothing happens to the scan itself, so you can always change your mind. *Use for all pages* keeps the change;
*Only for this page* makes an exception. A recipe worth having again can be saved under a name.

Below each stage stands what it did to this page. If it could not do its work, such as reading text without
Tesseract installed, it says so and leaves the page as it is.

**Export** makes a PDF, PDF/A, TIFF, PNG or JPEG to download, and can leave a copy at one of the destinations
in the service's configuration. Give languages (`pl, de, en`) for a PDF that can be searched.

## True colours

A scanner sees colours in its own way. With an IT8.7/2 colour target, a card with 264 patches that comes with a
file of what each one measures, zxanner can learn how yours differs. Scan the card in colour with every
adjustment left alone, then give its page and the file to `zx profile make <page> --reference <file>`. From then on
the stage *Color profile*, part of the recipe *Photo color*, corrects what that scanner delivers from that source.

## Less noise, and printed pictures

For a photo worth the time, `zx average <scanner> --passes 8` scans it several times and averages: four passes halve
the noise, sixteen quarter it. Nothing may move on the glass meanwhile. Scans that do not lie exactly right are laid
over each other, and any that cannot be is left out; the report says how many, and how much noise is left.

Pictures from magazines and books are printed as dots, which make ugly patterns when scanned. The recipe stage
*Descreen* finds how the picture was printed and takes the dots out. It needs to see them: scan at 600 dpi.

## Presets

![A preset and what it comes to on the chosen scanner](images/presets.png)

A preset says what you want rather than how: about 300 dpi, grey, both sides if possible. The settings are
worked out for whichever scanner you use, and the preset shows what they are and why. Saving a preset that came
with zxanner makes a copy of your own; delete it to have the original back.

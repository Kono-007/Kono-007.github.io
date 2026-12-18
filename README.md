# Kono-007.github.io

Interactive Windows 7 style web experience built with plain HTML, CSS, and JavaScript.

## Overview

This project includes:

- A lock-style landing page (`index.html`) with a folder rename/password interaction.
- A desktop page (`windows.html`) with:
	- Windows-like taskbar
	- Desktop app icons
	- Draggable in-page app popups
	- Live 24h clock
	- Start menu style Windows popup with open/close animations

## How It Works

### Login flow

On `index.html`, you type text in the input and press Enter:

- First entry stores the value.
- If the next entry matches the previous one, it redirects to `windows.html`.

### Desktop behavior

On `windows.html`:

- Clicking taskbar or desktop app icons opens popups.
- Multiple different app popups can be open at the same time.
- Clicking the same app focuses its existing popup.
- Windows button toggles the Start menu popup.
- Popups are draggable by their title bars.

## App Popups

- Windows: Start menu style popup anchored at bottom-left.
- Chrome: Browser-style popup with design links (from `web_demo/design.html`) and site logos.
- Spotify: Popup with profile link and album embeds.
- Letterboxd: Popup with profile info and dynamically loaded recent poster feed.

## Project Structure

- `index.html`: Entry/login page.
- `windows.html`: Desktop UI and popup/window logic.
- `styles.css`: Shared styling used by pages.
- `Source/`: Icons, wallpaper, and profile image assets.

## Run Locally

1. Open the folder in VS Code.
2. Open `index.html` in your browser (or with Live Server).
3. Enter the same text twice to access the desktop page.

## Notes

- The Letterboxd section uses an RSS-to-JSON endpoint and may fail if the service is unavailable.
- External embeds (Spotify/links) require internet access.

## Movie listings and RSS

`movie-folder.html` displays the generated listings from `data/cartelera.json`.
The RSS 2.0 feed is published at `https://kono-007.github.io/cartelera.xml` and can
be subscribed to from Vivaldi's feed reader or another RSS-compatible program.

The `Update movie listing` GitHub Actions workflow runs daily at 03:00 UTC
(midnight in Argentina) and can also be started manually from the Actions tab.
It reads CentralTicket, Alternativa Teatral, MALBA, and Lumiton, preserves
future screenings between successful fetches, removes screenings after their
start time, and keeps movies without published showtimes while they remain
listed at the source. When MALBA provides only a recurring weekday and time,
the listing shows that source text without inventing calendar dates. When a
source has no usable poster, the updater searches Wikimedia Commons and only
uses images with a free license, showing the attribution and license link.
The page and RSS feed are ordered by the next showtime; entries without a date
appear after scheduled screenings.
The workflow needs permission to write repository contents so it can publish
the updated JSON and RSS files.
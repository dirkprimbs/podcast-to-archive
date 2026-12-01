---
name: podcast-to-archive
description: Retire a finished podcast to the Internet Archive (archive.org) - episodes, artwork and a working feed - with redirects for existing subscribers and a Wayback Machine copy of the website. Use when someone wants to archive, retire, move or stop paying for a podcast that no longer publishes, or asks how to keep an old show online for free.
---

# Retire a podcast to archive.org

The script `podcast_to_archive.py` sits next to this file. It does the mechanical work in six subcommands; your part is the decisions around it. Run `python3 podcast_to_archive.py <command> --help` for every option.

## 1. Find out what you're working with

Ask for, or find:
- **The current feed URL.** Check it answers and is the show's real feed: the one listed in Apple Podcasts or the site's `<link rel="alternate" type="application/rss+xml">`.
- **Who controls the old address,** and for how long: their own domain (any web host), WordPress, or a podcast hoster (Libsyn, Podbean, Buzzsprout...). Most hosters have a "redirect feed" or "move podcast" setting. This decides how subscribers get moved. If nobody can redirect the old feed, say plainly that existing subscriptions will end; the archive still serves new listeners.
- **Whether the show is really finished.** archive.org suits finished shows. For an active show, recommend a podcast host instead.
- **An item identifier** for archive.org: letters, digits, `_` and `-` only, globally unique. Check it's free: `ia metadata <identifier>` prints `{}` for an unused one.
- **License:** ask. Creative Commons BY-NC-ND 4.0 is a common choice for personal shows; leaving it out is also fine.

Check that `ia` is installed and logged in (`ia --version`, then `ia metadata` on any item). If not, the user runs `pipx install internetarchive` and `ia configure` themselves; the second asks for their password.

## 2. Build the bundle

```bash
python3 podcast_to_archive.py fetch <feed-url>
python3 podcast_to_archive.py build --identifier <id> --site <website-url>
```

- `fetch` keeps going when a file fails and prints which ones did. Run it again to retry. If an episode is gone from the web, ask whether the user has it locally; put it into `bundle/media/` under the name `manifest.json` gives it.
- If the audio lives on another host than the website (a hoster, a CDN), that's fine: `fetch` downloads from wherever the feed points.
- Leave out `--site` if the show had no website of its own, or it's a hoster's page.
- Read the start of `bundle/media/feed.rss` and one `<item>`. Confirm the enclosures point at `archive.org/download/<id>/` and the GUIDs are unchanged.

## 3. Upload and check

Show the user the command from `upload --dry-run` first, with the title, description and license. **Uploading publishes the show under their account, so get their go-ahead.**

```bash
python3 podcast_to_archive.py upload --identifier <id> --title ... --creator ... --language eng ...
python3 podcast_to_archive.py check --identifier <id>
```

The upload is large: run it in the background. Afterwards archive.org processes the item in a queue. `check` returns 403 or 404 until that's done; `ia tasks <id>` shows the queue. Don't redirect anything until `check` passes.

## 4. Preserve the website

```bash
python3 podcast_to_archive.py wayback --site <website-url> --dry-run   # what it would capture
python3 podcast_to_archive.py wayback --site <website-url>
```

It needs the archive.org keys from `ia configure`, and takes about a minute per page, four at a time. Run it in the background **while the old site is still live**. Use `--recapture` if pages changed since their last capture.

## 5. Move the subscribers

1. Print the redirect rules: `python3 podcast_to_archive.py redirects --identifier <id> --style apache` (or `nginx`). Add `--old-feed <url>` for every other feed address the show ever had: old WordPress `/feed/mp3/`, a Feedburner-era URL, a hoster's feed. Rules go *above* any existing rewrite rules.
   - On WordPress: use the rules in `.htaccess`, or a redirect plugin with the same source and target addresses.
   - At a hoster: use its own redirect setting, with the new feed URL.
2. After deploying, check the old feed address answers `301` with the new feed URL as its `Location`: `curl -sI <old-feed-url>`.
3. The user changes the feed URL in Apple Podcasts Connect, Spotify for Creators and Podcast Index. They have to log in themselves.

## 6. Decide when the old address can go

The old domain or hosting has to stay up, with a valid certificate, until the subscribers have moved. If the user has access logs, count requests for the old feed address by user agent, setting aside crawlers and directories (Googlebot, Podscan, Podmon, Feedspot...).

- Apple's iPhone app (`Podcasts/... CFNetwork ... Darwin/...`) tends to keep using the old address despite the 301. Those listeners are lost when the domain goes.
- A podcast app's requests come several times a day per device. Logs with anonymised IPs only allow a rough estimate: distinct app versions × typical polling rate.
- Give the user a number and a recommendation (another year of the domain, or a note to listeners asking them to subscribe again). The decision is theirs.

## Watch out for

- Never change episode GUIDs or the show's `podcast:guid`: apps would show everything as new.
- `ia upload` takes the options in the script; don't add `--verbose`, the CLI rejects it.
- Don't delete the old files until `check` passes and the redirects are verified.
- The feed's copyright line and the item's license should agree; mention it when they don't.

# podcast-to-archive

Retire a finished podcast to the [Internet Archive](https://archive.org) and keep it listenable: every episode, the artwork, and a working podcast feed, for free and without a hosting bill. Existing subscribers are moved over by redirects, and the show's website is preserved in the Wayback Machine.

It is one Python file using only the standard library, plus the Internet Archive's own `ia` command for the upload. It also ships as a [Claude Code skill](#use-it-with-claude-code), for people who would rather have an assistant walk them through it.

## When this is for you

- The show is finished, or on a break long enough that you'd rather stop paying for it.
- You want it to stay findable and playable, not deleted.
- You can still control the old feed address for a while (a domain, a WordPress site, a hoster that allows a feed redirect). That is what moves current subscribers. Without it the archive still works for new listeners, but existing subscriptions simply stop.

It is not for active shows. archive.org is an archive, not a podcast host: it's free and has been dependable for years, but it promises no uptime and no download statistics.

## What you need

- Python 3.8 or newer
- An archive.org account and the `ia` tool: `pipx install internetarchive`, then `ia configure`
- The show's current feed URL

## The steps

```bash
# 1. Download the feed, every episode, the cover and the episode artwork
python3 podcast_to_archive.py fetch https://example.com/feed/podcast.xml

# 2. Write the archive.org version of the feed
python3 podcast_to_archive.py build --identifier MyShowPodcast --site https://example.com

# 3. Upload everything into one archive.org item
python3 podcast_to_archive.py upload --identifier MyShowPodcast \
    --title "My Show" --creator "Your Name" --language eng --date 2018-04-06 \
    --description "What the show was about." --subject Podcast \
    --license https://creativecommons.org/licenses/by-nc-nd/4.0/

# 4. Once archive.org has processed the upload (minutes to an hour): test it
python3 podcast_to_archive.py check --identifier MyShowPodcast

# 5. Preserve the show's website
python3 podcast_to_archive.py wayback --site https://example.com

# 6. Print the redirects for the old host, then install them
python3 podcast_to_archive.py redirects --identifier MyShowPodcast --style apache
```

Everything is kept in a `bundle/` folder. `fetch` can be run again and only downloads what's missing; `upload --dry-run` prints the `ia` command without running it; `wayback --dry-run` lists the pages it would capture.

### What `build` changes in the feed

- Episode files, cover, episode images (and images in the show notes, unless `fetch --no-notes-images`) point to `https://archive.org/download/<identifier>/...`.
- The feed's own address becomes `https://archive.org/download/<identifier>/feed.rss`, and the show's home link becomes the archive.org item page.
- With `--site`, every other link to the old website points to its Wayback Machine copy.
- It adds `<itunes:complete>Yes</itunes:complete>`, so apps and directories know no new episodes are coming.
- It copies the show's cover to `__ia_thumb.jpg`. Without that, archive.org picks the item's thumbnail itself, often a random image from the show notes.
- **It keeps every episode GUID and the show's `podcast:guid`.** That is what stops apps from downloading the whole back catalogue again, or showing every episode twice.

### After the upload

1. **Install the redirects** on the old host. The feed redirect is the one that matters: a 301 from the old feed address to the new one. Most podcast apps follow it and quietly update the subscription. On WordPress, a redirect plugin does the same job as the `.htaccess` lines.
2. **Change the feed URL in the directories** you are listed in: Apple Podcasts Connect, Spotify for Creators, and [Podcast Index](https://podcastindex.org) (it also feeds many smaller apps). Most other directories follow the redirect on their own.
3. **Keep the old address alive for a while.** Six months to a year is a good target; see below.

## Lessons from real migrations

- **Redirects don't move everyone.** In one migration, months after the 301s went in and the Apple Podcasts listing was corrected, iPhones were still fetching the old feed address several times a day and following the redirect each time. Apple's app doesn't seem to update a stored subscription on a 301. Once the old domain is gone, those listeners stop getting episodes and nobody gets an error. Telling your audience ("if you listen on an iPhone, unsubscribe and subscribe again") is the only fix.
- **The old domain must keep working**, including a valid TLS certificate. Podcast apps won't follow a redirect through a certificate error, and they don't report it.
- **Your access logs tell you when it's safe to stop.** Look at requests for the old feed address by app (user agent). When only crawlers are left, the move is done.
- **The Wayback Machine is slow but generous.** Each capture takes a minute or more because it also fetches each page's images and styles. `wayback` runs four at a time and skips pages that already have a capture this year. Use `--recapture` after fixing broken pages.
- **archive.org needs time after an upload.** The files are processed in a queue; until then the feed and some files answer with 403 or 404. `check` tells you when it's done.
- **Pick a license on purpose.** archive.org items carry one; Creative Commons BY-NC-ND is a common choice for a personal show. Leave `--license` out to publish without one.

## Use it with Claude Code

`skill/SKILL.md` is a [Claude Code](https://claude.com/claude-code) skill. It runs the same script, and also covers the judgment calls: which redirects fit your host, reading your logs to see who still uses the old address, and when it's safe to switch the old domain off.

To install it, copy the folder and the script:

```bash
mkdir -p ~/.claude/skills/podcast-to-archive
cp skill/SKILL.md podcast_to_archive.py ~/.claude/skills/podcast-to-archive/
```

Then ask Claude Code something like "retire my podcast to archive.org", with your feed URL.

## License

MIT. See `LICENSE`.

#!/usr/bin/env python3
"""Retire a finished podcast to the Internet Archive without losing its listeners.

Steps, each its own subcommand, run in this order:

  fetch      download the feed, every episode file and the artwork
  build      write a copy of the feed that points at archive.org
  upload     put everything into one archive.org item (needs the `ia` CLI)
  check      confirm the new feed and every episode on archive.org answer
  wayback    have the Wayback Machine capture the show's website
  redirects  print the 301 rules that send the old addresses to the new ones

Only the Python standard library is needed. `upload` calls the `ia` command
from the `internetarchive` package; `wayback` uses the same archive.org keys
(`ia configure` writes them).

Run `podcast_to_archive.py <command> --help` for each step's options.
"""
import argparse
import configparser
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.dom.minidom
from concurrent.futures import ThreadPoolExecutor

UA = "podcast-to-archive/1.0 (+https://github.com/dirkprimbs/podcast-to-archive)"
MANIFEST = "manifest.json"
ORIGINAL = "original-feed.xml"
MEDIA = "media"


# --- helpers -----------------------------------------------------------------

def http(url, data=None, headers=None, method=None, timeout=60):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def read_url(url):
    if os.path.exists(url):
        with open(url, "rb") as f:
            return f.read()
    with http(url) as r:
        return r.read()


def safe_name(name):
    """A filename archive.org serves cleanly: no spaces, no odd bytes."""
    name = urllib.parse.unquote(name)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_.")
    return name or "file"


def unescape_xml(s):
    return (s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
             .replace("&quot;", '"').replace("&apos;", "'"))


def load_manifest(bundle):
    path = os.path.join(bundle, MANIFEST)
    if not os.path.exists(path):
        sys.exit(f"{path} not found: run `fetch` first")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_manifest(bundle, manifest):
    with open(os.path.join(bundle, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def ia_keys():
    """archive.org S3 keys: environment first, then the files `ia configure` writes."""
    access, secret = os.environ.get("IA_ACCESS_KEY"), os.environ.get("IA_SECRET_KEY")
    if access and secret:
        return access, secret
    for path in ("~/.config/internetarchive/ia.ini", "~/.config/ia.ini", "~/.ia"):
        cfg = configparser.ConfigParser()
        if cfg.read(os.path.expanduser(path)) and cfg.has_section("s3"):
            return cfg["s3"]["access"], cfg["s3"]["secret"]
    sys.exit("No archive.org keys found. Run `ia configure`, or set IA_ACCESS_KEY and IA_SECRET_KEY.")


# --- fetch -------------------------------------------------------------------

MEDIA_PATTERNS = [
    # (kind, regex whose group 1 is the URL)
    ("audio", r'<enclosure\b[^>]*\burl="([^"]+)"'),
    ("image", r'<itunes:image\b[^>]*\bhref="([^"]+)"'),
    ("image", r'<image>\s*<url>([^<]+)</url>'),
    ("image", r'<podcast:images\b[^>]*\bsrcset="([^" ,]+)'),
    ("text", r'<podcast:transcript\b[^>]*\burl="([^"]+)"'),
    ("text", r'<podcast:chapters\b[^>]*\burl="([^"]+)"'),
]
IMG_IN_NOTES = r'<img\b[^>]*\bsrc=(?:"|&quot;)([^"&]+)(?:"|&quot;)'


def collect_media(xml_text, notes_images):
    urls = []
    for _, pat in MEDIA_PATTERNS:
        urls += [unescape_xml(u).strip() for u in re.findall(pat, xml_text)]
    if notes_images:
        urls += [unescape_xml(u).strip() for u in re.findall(IMG_IN_NOTES, xml_text)]
    seen, out = set(), []
    for u in urls:
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def download(url, dest):
    """Download url to dest; skip when a complete copy is already there."""
    tmp = dest + ".part"
    try:
        with http(url, timeout=120) as r:
            size = r.headers.get("Content-Length")
            if size and os.path.exists(dest) and os.path.getsize(dest) == int(size):
                return "kept"
            with open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
        os.replace(tmp, dest)
        return "downloaded"
    except (urllib.error.URLError, OSError) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return f"FAILED ({e})"


def cmd_fetch(a):
    os.makedirs(os.path.join(a.bundle, MEDIA), exist_ok=True)
    raw = read_url(a.feed)
    with open(os.path.join(a.bundle, ORIGINAL), "wb") as f:
        f.write(raw)
    text = raw.decode("utf-8", errors="replace")
    urls = collect_media(text, not a.no_notes_images)
    if a.limit:
        urls = urls[: a.limit]

    manifest = {"feed": a.feed, "files": {}}
    old = os.path.join(a.bundle, MANIFEST)
    if os.path.exists(old):
        with open(old, encoding="utf-8") as f:
            manifest["files"] = json.load(f).get("files", {})
    used = {v for v in manifest["files"].values()}
    for url in urls:
        if url in manifest["files"]:
            continue
        base = safe_name(os.path.basename(urllib.parse.urlparse(url).path))
        name, n = base, 1
        stem, ext = os.path.splitext(base)
        while name in used:
            n += 1
            name = f"{stem}-{n}{ext}"
        used.add(name)
        manifest["files"][url] = name

    failed = 0
    for i, (url, name) in enumerate(manifest["files"].items(), 1):
        result = download(url, os.path.join(a.bundle, MEDIA, name))
        failed += result.startswith("FAILED")
        print(f"[{i}/{len(manifest['files'])}] {result}: {name}")
    save_manifest(a.bundle, manifest)
    total = sum(os.path.getsize(os.path.join(a.bundle, MEDIA, n))
                for n in manifest["files"].values()
                if os.path.exists(os.path.join(a.bundle, MEDIA, n)))
    print(f"\n{len(manifest['files'])} files, {total / 1e6:.0f} MB in {a.bundle}/{MEDIA}")
    if failed:
        sys.exit(f"{failed} downloads failed. Run fetch again to retry them, or find those files elsewhere.")


# --- build -------------------------------------------------------------------

def cmd_build(a):
    manifest = load_manifest(a.bundle)
    with open(os.path.join(a.bundle, ORIGINAL), encoding="utf-8", errors="replace") as f:
        xml_text = f.read()
    dl = f"https://archive.org/download/{a.identifier}"
    details = f"https://archive.org/details/{a.identifier}"
    feed_url = f"{dl}/{a.feed_name}"

    # Media: every downloaded URL, in either spelling the feed uses.
    for url, name in sorted(manifest["files"].items(), key=lambda kv: -len(kv[0])):
        new = f"{dl}/{name}"
        xml_text = xml_text.replace(url.replace("&", "&amp;"), new).replace(url, new)

    # The feed's own address, and the show's home.
    xml_text = re.sub(r'(<atom:link\b[^>]*\brel="self"[^>]*\bhref=")[^"]*', r"\g<1>" + feed_url, xml_text)
    xml_text = re.sub(r'(<atom:link\b[^>]*\bhref=")[^"]*("[^>]*\brel="self")', r"\g<1>" + feed_url + r"\2", xml_text)
    xml_text = re.sub(r"(<channel>.*?<link>)[^<]*(</link>)", r"\g<1>" + details + r"\2",
                      xml_text, count=1, flags=re.S)
    # A feed that moved before may still announce its previous move.
    xml_text = re.sub(r"\s*<itunes:new-feed-url>[^<]*</itunes:new-feed-url>", "", xml_text)

    # Pages of the old website: point them at their Wayback Machine copies.
    if a.site:
        site = a.site.rstrip("/")
        host = re.escape(urllib.parse.urlparse(site).netloc)
        wb = f"https://web.archive.org/web/{a.wayback_year}/"
        xml_text = re.sub(r"(?<![/\w])https?://" + host + r"(/[^\"'<> ]*)?",
                          lambda m: wb + site + (m.group(1) or "/"), xml_text)

    # The show is finished.
    if "<itunes:complete>" not in xml_text:
        xml_text = re.sub(r"(<channel>\s*)", r"\g<1><itunes:complete>Yes</itunes:complete>\n    ",
                          xml_text, count=1)
    if "xmlns:itunes=" not in xml_text:
        xml_text = xml_text.replace("<rss ", '<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" ', 1)

    xml.dom.minidom.parseString(xml_text.encode("utf-8"))  # fail loudly on broken XML

    # archive.org picks an item's thumbnail from whatever image it sees first,
    # often a random picture from the show notes. A file called __ia_thumb.jpg
    # overrides that, so the show's cover becomes the thumbnail.
    with open(os.path.join(a.bundle, ORIGINAL), encoding="utf-8", errors="replace") as f:
        channel = f.read().split("<item", 1)[0]
    m = (re.search(r'<itunes:image\b[^>]*\bhref="([^"]+)"', channel)
         or re.search(r"<image>\s*<url>([^<]+)</url>", channel))
    cover = manifest["files"].get(unescape_xml(m.group(1)).strip()) if m else None
    if cover and cover.lower().endswith((".jpg", ".jpeg")):
        shutil.copyfile(os.path.join(a.bundle, MEDIA, cover), os.path.join(a.bundle, MEDIA, "__ia_thumb.jpg"))
        print(f"Cover {cover} will be the item's thumbnail (__ia_thumb.jpg).")
    elif cover:
        print(f"Note: the cover {cover} isn't a JPEG; archive.org will pick its own thumbnail. "
              "Save the cover as bundle/media/__ia_thumb.jpg to choose it yourself.")

    out = os.path.join(a.bundle, MEDIA, a.feed_name)
    with open(out, "w", encoding="utf-8") as f:
        f.write(xml_text)

    leftover = sorted(set(u for u in manifest["files"] if u in xml_text))
    items = xml_text.count("<item>") + xml_text.count("<item ")
    print(f"Wrote {out}: {items} episodes, feed address {feed_url}")
    if leftover:
        print("Warning: some original media URLs are still in the feed:", *leftover, sep="\n  ")
    if a.site is None:
        print("Note: links to the old website were left as they are. Pass --site to point them at the Wayback Machine.")


# --- upload ------------------------------------------------------------------

def cmd_upload(a):
    media = os.path.join(a.bundle, MEDIA)
    if not os.path.exists(os.path.join(media, a.feed_name)):
        sys.exit(f"{a.feed_name} not found in {media}: run `build` first")
    files = sorted(os.listdir(media))
    cmd = ["ia", "upload", a.identifier, *files,
           "--metadata=mediatype:audio",
           f"--metadata=collection:{a.collection}",
           f"--metadata=title:{a.title}",
           f"--metadata=creator:{a.creator}",
           "--retries=10", "--checksum"]
    if a.language:
        cmd.append(f"--metadata=language:{a.language}")
    if a.date:
        cmd.append(f"--metadata=date:{a.date}")
    if a.license:
        cmd.append(f"--metadata=licenseurl:{a.license}")
    for s in a.subject or []:
        cmd.append(f"--metadata=subject:{s}")
    desc = a.description or ""
    desc += (f'<br /><br />Podcast feed: <a href="https://archive.org/download/{a.identifier}/{a.feed_name}">'
             f"{a.feed_name}</a>")
    cmd.append(f"--metadata=description:{desc}")
    print("cd " + shlex.quote(media) + " && \\\n  " + " ".join(shlex.quote(c) for c in cmd), "\n")
    if a.dry_run:
        print("(dry run: nothing uploaded)")
        return
    sys.exit(subprocess.call(cmd, cwd=media))


# --- check -------------------------------------------------------------------

def cmd_check(a):
    feed_url = f"https://archive.org/download/{a.identifier}/{a.feed_name}"
    try:
        text = read_url(feed_url).decode("utf-8", errors="replace")
        xml.dom.minidom.parseString(text.encode("utf-8"))
    except Exception as e:
        sys.exit(f"Feed {feed_url} is not readable yet: {e}\n"
                 "archive.org needs a while after an upload; try again in a few minutes.")
    urls = collect_media(text, True)
    print(f"Feed OK: {feed_url} ({len(urls)} media links)")

    def probe(url):
        try:
            with http(url, headers={"Range": "bytes=0-0"}, timeout=60) as r:
                return url, r.status, ""
        except urllib.error.HTTPError as e:
            return url, e.code, ""
        except Exception as e:
            return url, 0, str(e)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(probe, urls))
    bad = [(u, s, e) for u, s, e in results if s not in (200, 206)]
    for u, s, e in bad:
        print(f"  {s or 'ERR'} {u} {e}")
    print(f"{len(urls) - len(bad)} of {len(urls)} media files answer.")
    if bad:
        sys.exit(1)


# --- wayback -----------------------------------------------------------------

def site_urls(site, sitemap, feed_file):
    """The pages to capture: a sitemap if there is one, plus the feed's own links."""
    urls = set([site.rstrip("/") + "/"])
    sm = sitemap or site.rstrip("/") + "/sitemap.xml"
    try:
        body = read_url(sm).decode("utf-8", errors="replace")
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
        for loc in locs:  # one level of sitemap index
            if loc.endswith(".xml"):
                try:
                    sub = read_url(loc).decode("utf-8", errors="replace")
                    urls.update(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sub))
                except Exception:
                    pass
            else:
                urls.add(loc)
    except Exception:
        print(f"No sitemap at {sm}; using the links in the feed only.")
    if feed_file and os.path.exists(feed_file):
        host = urllib.parse.urlparse(site).netloc
        text = open(feed_file, encoding="utf-8", errors="replace").read()
        for u in re.findall(r"<link>([^<]+)</link>", text):
            if urllib.parse.urlparse(u.strip()).netloc == host:
                urls.add(unescape_xml(u.strip()))
    return sorted(urls)


def captured_since(site, year):
    host = urllib.parse.urlparse(site).netloc
    q = urllib.parse.urlencode({"url": host + "/*", "from": str(year), "fl": "original",
                                "collapse": "urlkey", "filter": "statuscode:200"})
    try:
        body = read_url("https://web.archive.org/cdx/search/cdx?" + q).decode()
    except Exception:
        return set()
    norm = lambda u: urllib.parse.unquote(u).replace("http://", "https://").replace(":443", "")
    return {norm(l.strip()) for l in body.splitlines() if l.strip()}


def cmd_wayback(a):
    urls = site_urls(a.site, a.sitemap, os.path.join(a.bundle, ORIGINAL) if a.bundle else None)
    if not a.recapture:
        have = captured_since(a.site, a.since)
        urls = [u for u in urls if urllib.parse.unquote(u).replace("http://", "https://") not in have]
    print(f"{len(urls)} pages to capture.")
    if a.dry_run or not urls:
        print(*urls, sep="\n")
        return
    access, secret = ia_keys()
    headers = {"Authorization": f"LOW {access}:{secret}", "Accept": "application/json"}
    lock = threading.Lock()
    ok = 0

    def call(url, data=None):
        with http(url, data=data, headers=headers) as r:
            return json.load(r)

    def save(item):
        nonlocal ok
        i, url = item
        status, detail = "error", ""
        for _ in range(3):
            try:
                body = urllib.parse.urlencode({"url": url, "skip_first_archive": "1"}).encode()
                job = call("https://web.archive.org/save", body)
                jid = job.get("job_id")
                if not jid:
                    detail = job.get("message", str(job))
                    time.sleep(30)
                    continue
                st = {}
                for _ in range(60):
                    time.sleep(6)
                    st = call(f"https://web.archive.org/save/status/{jid}")
                    if st.get("status") != "pending":
                        break
                status, detail = st.get("status", "?"), st.get("timestamp") or st.get("message", "")
                break
            except Exception as e:  # 429s and network hiccups: back off
                detail = str(e)
                time.sleep(30)
        with lock:
            ok += status == "success"
            print(f"[{i}/{len(urls)}] {status} {url} {detail}", flush=True)

    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(save, enumerate(urls, 1)))
    print(f"\n{ok} of {len(urls)} pages captured.")


# --- redirects ---------------------------------------------------------------

def cmd_redirects(a):
    manifest = load_manifest(a.bundle)
    dl = f"https://archive.org/download/{a.identifier}"
    feed_url = f"{dl}/{a.feed_name}"
    old_feed = urllib.parse.urlparse(manifest["feed"]).path or "/"
    feeds = [old_feed] + [urllib.parse.urlparse(f).path for f in a.old_feed or []]
    # Episode files: one rule per file, because the archive names may differ.
    files = [(urllib.parse.urlparse(u).path, n) for u, n in manifest["files"].items()
             if urllib.parse.urlparse(u).netloc == urllib.parse.urlparse(manifest["feed"]).netloc]

    if a.style == "apache":
        # Matched against %{REQUEST_URI}, not the per-directory path. On hosts
        # with MultiViews (most shared hosting) a request for /feed/mp3/ is
        # resolved to a file called feed.* before a plain RewriteRule sees it,
        # and the feed redirect silently never fires.
        def uri(path):
            # Both spellings of anything outside plain ASCII: clients send
            # "my%20episode.mp3", old links in the wild say "my episode.mp3".
            out = []
            for ch in path:
                if re.match(r"[A-Za-z0-9/_.~-]", ch):
                    out.append(re.escape(ch))
                else:
                    enc = "".join(f"%{b:02X}" for b in ch.encode("utf-8"))
                    out.append(f"(?:{re.escape(ch)}|{enc})")
            return "".join(out)

        print("# .htaccess in the old site's document root, above any other rules")
        print("RewriteEngine On")
        for f in dict.fromkeys(feeds):
            # A prefix: /feed/mp3/ also covers /feed/mp3 and /feed/mp3/index.xml.
            prefix = f.rstrip("/")
            print(f"RewriteCond %{{REQUEST_URI}} ^{uri(prefix)}" if prefix else "RewriteCond %{REQUEST_URI} ^/$")
            print(f"RewriteRule ^ {feed_url} [R=301,L]")
        for path, name in files:
            print(f"RewriteCond %{{REQUEST_URI}} ^{uri(urllib.parse.unquote(path))}$")
            print(f"RewriteRule ^ {dl}/{name} [R=301,L]")
        if a.site_to:
            print(f"RewriteRule ^ {a.site_to} [R=301,L]")
    else:
        print("# inside the old site's server { } block")
        for f in dict.fromkeys(feeds):
            print(f"location = {f} {{ return 301 {feed_url}; }}")
        for path, name in files:
            print(f"location = {urllib.parse.unquote(path)} {{ return 301 {dl}/{name}; }}")
        if a.site_to:
            print(f"location / {{ return 301 {a.site_to}; }}")
    print(f"\n# Feed rules: {len(set(feeds))}, episode and image rules: {len(files)}", file=sys.stderr)
    if not files:
        print("# The media lived on another host (a podcast hoster or CDN): redirect there if you can,"
              " or it simply ends with that host.", file=sys.stderr)


# --- main --------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("fetch", help="download feed, episodes and artwork")
    s.add_argument("feed", help="the podcast's current feed URL (or a local file)")
    s.add_argument("--bundle", default="bundle", help="working folder (default: bundle)")
    s.add_argument("--no-notes-images", action="store_true", help="skip images embedded in show notes")
    s.add_argument("--limit", type=int, help="only the first N files (for a trial run)")
    s.set_defaults(func=cmd_fetch)

    s = sub.add_parser("build", help="write the archive.org version of the feed")
    s.add_argument("--identifier", required=True, help="archive.org item identifier, e.g. MyShowPodcast")
    s.add_argument("--bundle", default="bundle")
    s.add_argument("--feed-name", default="feed.rss")
    s.add_argument("--site", help="the old website's address; its links become Wayback Machine links")
    s.add_argument("--wayback-year", default=time.strftime("%Y"),
                   help="year in the Wayback links; they open the snapshot nearest to it")
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("upload", help="create the archive.org item (calls `ia upload`)")
    s.add_argument("--identifier", required=True)
    s.add_argument("--bundle", default="bundle")
    s.add_argument("--feed-name", default="feed.rss")
    s.add_argument("--title", required=True)
    s.add_argument("--creator", required=True)
    s.add_argument("--description")
    s.add_argument("--language", help="e.g. eng, ger, fre")
    s.add_argument("--date", help="first episode, YYYY-MM-DD")
    s.add_argument("--subject", action="append", help="a keyword; repeat for more")
    s.add_argument("--license", help="license URL, e.g. https://creativecommons.org/licenses/by-nc-nd/4.0/")
    s.add_argument("--collection", default="opensource_audio")
    s.add_argument("--dry-run", action="store_true", help="print the command only")
    s.set_defaults(func=cmd_upload)

    s = sub.add_parser("check", help="test the new feed and every file on archive.org")
    s.add_argument("--identifier", required=True)
    s.add_argument("--feed-name", default="feed.rss")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("wayback", help="capture the old website in the Wayback Machine")
    s.add_argument("--site", required=True, help="the website's address")
    s.add_argument("--sitemap", help="sitemap URL (default: <site>/sitemap.xml)")
    s.add_argument("--bundle", default="bundle", help="also capture the episode pages the feed links to")
    s.add_argument("--since", type=int, default=int(time.strftime("%Y")),
                   help="pages captured since this year count as done (default: this year)")
    s.add_argument("--recapture", action="store_true", help="capture every page, even ones already archived")
    s.add_argument("--workers", type=int, default=4)
    s.add_argument("--dry-run", action="store_true", help="list the pages only")
    s.set_defaults(func=cmd_wayback)

    s = sub.add_parser("redirects", help="print 301 rules for the old host")
    s.add_argument("--identifier", required=True)
    s.add_argument("--bundle", default="bundle")
    s.add_argument("--feed-name", default="feed.rss")
    s.add_argument("--old-feed", action="append", help="another old feed URL to redirect; repeat for more")
    s.add_argument("--style", choices=["apache", "nginx"], default="apache")
    s.add_argument("--site-to", help="send every other page here (e.g. the archive.org item page)")
    s.set_defaults(func=cmd_redirects)

    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

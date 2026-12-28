# The part library: every goBILDA and REV part

Date: 2026-12-27. Asked for by Vlad: "have it easily bring in goBILDA and REV parts, the whole FTC parts library".
What isn't a quote or an earlier spec is a **[Call]**. This is the server's side; the app's search window is separate.

## 1. What it does

- Search both vendors' whole catalogues as a student types: "1120 288mm", "u channel 11 hole", "REV-31-1595".
- One click, a pasted part number or a pasted product link brings the part's official STEP into the server's file
  store. From there every laptop gets it with `GET /files/{sha256}`, and a robot places it like any imported STEP.
- A part that is here works with the vendor offline.

**Not:** downloading STEP files in bulk, prices or stock, other brands, vendor files outside the team's laptops, any
geometry on the Jetson.

## 2. What the vendors allow, and how the server behaves

Checked 2026-12-13 and 2026-12-27. robots.txt of both sites allows product pages and the sitemap, forbids `/search.php`,
`/viewfile.php` and the account and cart pages, and asks named AI crawlers for 10 s between requests. No written CAD
licence was found for either. So the server:

- says what it is (`ftc-cad-server/...` as User-Agent) and keeps no cookies;
- asks each vendor one thing at a time, at least 10 s after the last answer ended, for all laptops together. The time
  is in the database, so a restart doesn't shorten it;
- stops asking when told: after a 429 or 503 for as long as `Retry-After` says (1 minute to 1 day; 15 minutes without
  one), after a 403 for an hour. A 403 on an address that someone typed, and that the lists don't know, says something
  about that address only (a website's guard dislikes `/.git/config` from anyone): only it is not asked for for an hour;
- goes only to https pages of the vendor's own hosts, also when redirected, and never to a forbidden one
  (`vendors.allowed` is the one place that decides);
- downloads a part's file only when someone asks for that part, and once.

## 3. Where the names come from

| | goBILDA | REV |
|---|---|---|
| Sitemap, 2026-12-27 | 2,432 addresses: 2,104 parts and 328 `rd-...` addresses, which only lead to a category and are left out | 391 addresses |
| The address holds | the name (`1120-series-u-channel-11-hole-288mm-length`) | mostly the part number (`rev-31-1595`) |
| So | the name is made from it, and corrected when the part is fetched | product pages are read for the name |
| STEP file | a link on the page, `/content/step_files/<number>.zip` | links on the page, or `/content/cad/<number>.STEP` where the page has none (the Control Hub) |

- **The lists** are read at the first start, then weekly, by the running server. A list that fails, or is under 60% of
  the last one (or, the first time, under 1,000 and 150 parts), or has over 20,000 parts, is not taken. It is asked for
  again after 1 hour, then 2, 4 and so on, up to a day.
- **REV's pages** are read between 1:00 and 5:00 on the Jetson's clock, one a minute, at most 150 a night: three
  nights for all 391. Each is read again after half a year. Until then a REV part is found by its number.
- **A REV page with several parts** (sprockets of 15 to 40 teeth) gives each its own entry, with its number and name.
- A page also shows related products. Their files are only in the page's scripts, which are not read, so they are
  never taken for the part's own.

## 4. What is kept

- `data/parts/parts.db`: the lists, what pages said, and for each file its part, source address, SHA-256 and time. It
  is not in the main database because the lists can be made again: a broken `parts.db` is put aside and the server
  starts with a new one. If it can't be opened at all (another user's file, locked), the server starts without the part
  library and says so in its log. The nightly backup copies it, because it says which part each STEP file is.
- The STEP files are in the file store with the imported ones, once per SHA-256, and in its backup.

**A download is hostile until checked.** Only `.step` and `.stp` entries of a zip count. They are read, never unpacked to
the disk, and their names are only shown. Limits: 500 MB in all, 30 STEP files, 1,000 entries, a list of entries of
1 MB, and 100 times the packed size. Every file must start like a STEP file. A page's files are at most 6 at once.

**Pages and lists are too.** They are read in a thread, in time that grows with their size and never faster, because one
of 441 bytes could once stop the whole server. No pattern with a repeat inside a repeat, no text that grows piece by
piece without an end, no row or address gone through again for each other one; each new reader gets a test with large and
awkward input. Limits: 10 MB a page, 200 STEP files a page, 2,000 characters an address and 250 its end, 1,000 a name
before it is tidied, and 512 kB for a single tag, where the reading ends (`pages.py`; BenchCAD's page is read so too).

## 5. The API

`GET /parts/search?q=&vendor=gobilda|rev&limit=1..100` (default 50), for everyone with a laptop key. An empty `q` lists
the parts that are here, newest first.

```json
{ "results": [ { "key": "gobilda:1120-series-u-channel-11-hole-288mm-length", "vendor": "gobilda",
                 "name": "1120 Series U-Channel (11 Hole, 288 mm Length)", "sku": "1120-0011-0288",
                 "url": "https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/",
                 "files": [ { "name": "1120-0011-0288.STEP", "file": "<sha256>", "bytes": 4115738 } ] } ],
  "total": 1,
  "catalogue": [ { "vendor": "gobilda", "label": "goBILDA", "count": 2104, "read_on": "2026-12-27" },
                 { "vendor": "rev", "label": "REV", "count": 391, "read_on": "2026-12-27" } ] }
```

Every word must match, in any order; the start of a word is enough; "288mm" is "288 mm". First comes the very part
number, then numbers as typed (3 holes before 33), then parts that are here, then the rest by name and size. A pasted
product link finds its part.

`POST /parts/fetch` with exactly one of `{"key": ...}` and `{"text": ...}` answers with that part and its files. It
needs the right to keep a version (`keep`: Builders and up). It usually takes 10 to 25 s; a laptop waits at most 85 s,
and the download goes on after that. Laptops that ask for the same part share one download. At most 10 parts are in
line at once, so that nobody can have the whole catalogue downloaded, and at most 3 of one person, so that nobody can
fill the line for the others. Joining a download that is on its way takes no place.

| Status | Sentence |
|---|---|
| 400 | That is not a goBILDA or REV part number, or a link to one of their parts. |
| 400 | This REV page has 14 parts. Search for the one you need, such as REV-41-1717. (more than 6 files) |
| 403 | Builders and up can bring in parts. Your position: No position yet. |
| 404 | goBILDA has no such part. |
| 404 | goBILDA has no STEP file for this part. (remembered for a day) / REV has no STEP file for a part REV-99-9999. |
| 413 | goBILDA's file for this part is over 500 MB, the largest the server takes. |
| 502 | goBILDA did not answer. Try again in a few minutes. / What goBILDA sent for this part is not a STEP file. / goBILDA refused this address. Check the part number or the link. |
| 503 | goBILDA asked the server to wait. Try again in 10 minutes. / The server is bringing in other parts. Try again in a minute. / The server is already bringing in 3 parts for you. Try again when one of them is here. / The server is restarting. Try again in a minute. |
| 503 | The part library can't be used right now. Ask Vlad to look at the server's log. (search too) |
| 504 | goBILDA is slow right now. The server goes on with this part: try again in a minute. |
| 507 | The server is almost full, so it can't take new files. Ask Vlad to make room. |

## 6. Checked on 2026-12-27

On a Linux PC, against the real websites and a temporary data folder, 19 requests in all, development included:

| Check | Measured |
|---|---|
| Both lists, from the first start | 22 s (four requests), 2,104 and 391 parts |
| Search in memory | 2 ms, also for "1" with 1,536 hits |
| The 288 mm U-channel, from the search | 12 s; zip 0.67 MB, STEP 4.1 MB, 0.65 MB in the store |
| The Control Hub, by number | 22 s, with one request of the night's reading before it; STEP 22.8 MB, 4.1 MB in the store |
| The same parts again, four ways | no request |
| Between two requests to one vendor | 10.7 s or more |
| A number that doesn't exist | 404 at both vendors |

Not checked: on the Jetson, a whole night of REV's pages, goBILDA pages with several files or none, and what either
site answers when it wants fewer requests.

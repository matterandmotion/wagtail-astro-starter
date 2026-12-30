# Guide for content editors

You edit the website in the Wagtail admin (for example
`https://cms.example.com/admin/`). The public website is a separate, fast
copy that is rebuilt automatically after you publish.

## Pages

The page editor has two tabs that matter most:

- **Content**: the title and the page's own content.
- **Promote**: how the page appears in search engines and when shared.
  - *For search engines*: the address (slug), a title and a description for
    search results, with character counters and a live search result
    preview. The description stops at 160 characters, about what search
    engines show (`SEARCH_DESCRIPTION_MAX_LENGTH`). Leave them empty to use the defaults: the page title in the
    site's title template (the site name alone on the home page), and the
    page's intro or excerpt or the site's default description.
  - *For social media*: a title, text and image for when the page is shared,
    with a live card preview. Empty fields fall back to the search title
    (or the page title), the description, and the page's main image or the
    site's default share image.
  - *Indexing*: untick "show in search results" to keep a page out of
    search engines (it also leaves the sitemap and llms.txt); untick "let
    search engines follow links" for `nofollow`. The canonical URL is only
    for pages that duplicate another page.

A few addresses belong to the website itself and cannot be used as slugs
directly under the home page: `api`, `media`, `cdn-cgi`, `404`, `500`, and
anything starting with `_`.

## Images and documents

- Give every meaningful image a **description**: it becomes the alt text
  that screen readers and search engines use. An image block in a page can
  override it with its own *Alternative text* for that context.
- Set the **focal point** on images that will be cropped (cards, social
  images): crops are centred on it.
- Images can be at most **2560 × 2560 pixels** and **20 MB**: the website
  never shows anything larger. Bigger files (camera originals, drone shots,
  scans, photos saved as PNG) are refused, and the message links to a tool
  to resize them, by default https://image-optimizer.matterandmotion.studio/.
  Resize them there, then upload again. The website creates every smaller
  size it needs on demand.
- Documents can be PDF, DOCX, XLSX, PPTX, KEY, ODT, RTF, TXT, CSV or ZIP
  files, up to 50 MB.

## Previews

**Preview** in the page editor shows the page exactly as it will look on the
website, with a small "Preview" badge. Forms in previews cannot be submitted,
and no analytics run.

## Publishing: when does the website change?

- **Publish** saves the page and schedules a website rebuild. The website
  waits about a minute after your first change, so that changes you make
  in that minute go out together, then rebuilds. The rebuild itself usually
  takes a few minutes; only the pages that changed are rebuilt.
- **Save draft** never changes the website.
- **Scheduled publishing** (a go-live date set in the page's status panel)
  goes out within 5 minutes of the time you set, followed by a rebuild.
- Changing a shared item (an image, a person, the menu, the footer, a
  setting) updates every page that uses it. Menu, footer and site-wide
  settings rebuild every page, which takes longer.

## Deployments

**Deployments** in the main menu lists recent rebuilds: when they were
requested, why, and how they went. The dashboard shows the latest one, and
says "The website was not updated" when the latest rebuild failed.

| Status | Meaning |
| --- | --- |
| Scheduled | waiting for the short delay after the first change |
| Triggering, Queued, Building | the website is being rebuilt |
| Merged into a queued build | your change joined a rebuild that was already waiting |
| Waiting to retry | Cloudflare could not be reached; it tries again within 15 minutes |
| Included in a newer deployment | a later rebuild started while this one waited to retry, and includes its changes |
| Succeeded | the website shows your changes |
| Failed, Could not trigger | the website still shows the previous version; tell your developer |
| Status unknown | the rebuild was started, but this site cannot check how it went; tell your developer |
| Cancelled | the rebuild was stopped in Cloudflare |
| Skipped | no rebuild is set up for this environment |

Buttons (for users allowed to trigger rebuilds, which includes the Editors
and Moderators groups):

- **Rebuild now**: rebuild without waiting. Useful after a failed rebuild
  once the problem is fixed.
- **Full rebuild**: rebuild every page instead of only the changed ones. Use
  it if something on the website looks out of date.

**Redirects the website ignores** (on the same page) lists redirects that
cannot work, each with the reason: most often, a live page already has that
address. A page always wins over a redirect, as it does in the CMS itself;
delete the redirect or move the page. Addresses the website uses for itself
(such as `/robots.txt`, `/sitemap.xml` or anything under `/api/` and
`/media/`) cannot be redirected either.

## Staging and going live

A new site starts in **staging**: it runs on a test address, every page is
hidden from search engines and no analytics run. A banner at the top of the
admin says so. You can enter all content while the site is in staging; it
goes live as it is.

**Settings › Go-live checklist** shows what is ready and what is missing.
Required checks must pass before **Go live** works; the others are
recommendations (previews open on the production domain, organization name,
default description, default share image, analytics). Going live rebuilds
every page and tells search engines about all of them. **Return to
staging** hides the site again. Only users allowed to change the site
status see these buttons.

## Settings

| Setting | What it controls |
| --- | --- |
| Search & social | the title template, the home page title, the default description and share image, the X (Twitter) handle, verification codes for Google, Bing and Facebook |
| Organization | who runs the site, for search engines and AI assistants: type, names, logo, contact details, address, profiles, opening hours |
| AI & crawlers | whether AI search and answer bots may read the site (default yes), whether AI training bots may (default no), extra blocked paths, and the summary for llms.txt |
| Site status | staging or live (changed on the go-live checklist), the production address, the IndexNow key |
| Navigation | the main menu (one level of sub-menus) and the footer links |
| Footer | the footer text and social profiles |
| Tracking & consent | Google Analytics 4, Google Tag Manager and Meta Pixel IDs, and the optional consent banner |
| Images | image quality for resized images (default 85) |
| Redirects | old addresses that forward to new ones; moving a page creates one automatically (at most 2,000 in total). A redirect from the address of a live page is ignored: the page wins |

**Tracking.** Enter only the IDs (`G-…`, `GTM-…`, the numeric pixel ID).
If Google Tag Manager already loads GA4, leave the GA4 field empty, or every
visit is counted twice. Tracking never runs in staging or in previews. The
consent banner is off by default; when it is on, tracking starts only after
the visitor accepts.

## Forms

A **form page** holds its fields (built in the page editor), a thank-you
message and the email notification settings (recipients and subject).

- When a visitor submits, the website checks for spam, sends the
  notification email at once and stores the submission in the CMS shortly
  after. The visitor never waits for the CMS.
- Submissions appear under **Forms** in the main menu and on the form page
  itself. A submission may appear there a little later than its email.
- A form needs at least one field before it can be published.
- Changing a form's fields affects new submissions only. Submissions are
  usually stored within seconds, but one still on its way when you change,
  unpublish or delete the form may no longer fit it. It is stored anyway,
  with the data as the visitor sent it, and listed under **Reports › Form
  submissions to review** (the dashboard says how many are waiting). Check
  it, contact the visitor if needed, then **Mark as reviewed**. That deletes
  the copy of the data in this list; the submission itself stays under
  **Forms**, unless its form was deleted.
- If a recipient address cannot be used (stored by an import, for example),
  the dashboard lists it under **Needs attention**: no email goes to it until
  you correct it and publish the form.

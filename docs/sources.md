# Sources and evidence

## What counts as a source

`source_url` must be a plain `http(s)` URL (≤300 chars) on a public host name
(`localhost`, `127.0.0.1` and other non-public hosts are rejected). It can be
an HTML page, a text page, or an Atom/XML feed — the contract fetches raw bytes
with `GET` and searches them as text, so any source whose body is readable
UTF-8 text works.

Good sources: a published news article, a project status page, a public
dashboard, a GitHub Atom feed, an official announcement page. Bad sources: a
page you control (you can make it say anything), a page behind a login, a page
that changes every minute (a live ticker — validators may fetch different bytes
and disagree), a page that needs JavaScript to render its content (the contract
fetches raw bytes; it does not execute JavaScript).

## What counts as evidence

The `evidence` string (1–200 chars) is the thing the rule looks for. It is
normalized once at creation — whitespace collapsed, typographic quotes/dashes
folded to ASCII — and stored canonical. The match at resolve time is a
**case-insensitive substring test** on the normalized body.

Pick evidence that is:

- **short and distinctive** — a headline, a status word, a number
  ("Aurora-7 has launched", "Example Domain", "Mission status: SUCCESS").
- **contiguous in the raw source** — HTML markup can split a phrase across
  tags, so a phrase that spans a tag boundary will not match. Prefer a string
  that sits inside one element.
- **stable** — a string that will still be on the page when `resolve()` runs.
  A string on a page that is edited daily is a bad choice.

Do not pick evidence that is a substring of common text ("the", "2026") — it
will match almost anything and the question will resolve `YES` for the wrong
reason. The contract cannot tell a meaningful string from a trivial one; that
judgement is the asker's.

## Fixtures

`tests/fixtures/` holds hand-built synthetic pages for the direct-mode suite:

| Fixture | Contents |
| --- | --- |
| `page_yes.txt` | Aurora-7 update containing "Aurora-7 has launched" |
| `page_no.txt` | Same update, launch scheduled next month — evidence absent |
| `page_case.txt` | Same update in ALL CAPS — tests case-insensitive matching |
| `page_curly.txt` | Update with straight quotes around 'Aurora-7' — tests evidence normalization (evidence typed with curly quotes still matches) |
| `page_empty.txt` | Empty body — tests the `empty_page` unreadable reason |

No real external page is fetched in tests; all web responses are mocked by
`genlayer-test`. The demo question in the deploy script uses
`https://example.com` ("Example Domain"), a page whose content is stable by
design.

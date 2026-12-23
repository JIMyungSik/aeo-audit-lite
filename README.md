# aeo-audit (Lite)

Zero-dependency Python 3.9+ CLI that audits technical SEO and AI-search (AEO) crawlability signals for any public URL.

No `pip install`, no API keys, no headless browser, and no remote mutations. It runs purely on the Python standard library.

## Why this exists

Most lightweight SEO scripts break on two common 2026 AI-search checks:

1. **False positives on `robots.txt` AI rules.** Naive regex checks look for `User-agent: GPTBot` and flag the site as "blocking AI" even when the directive underneath is `Allow: /`. `aeo_audit.py` parses RFC 9309 `User-agent` groups with longest-match `Allow` / `Disallow` precedence for `*`, `GPTBot`, `OAI-SearchBot`, `ClaudeBot`, and `PerplexityBot`.
2. **False positives on `/llms.txt` for SPAs.** Single-page apps often return `HTTP 200` with `index.html` for unknown paths like `/llms.txt`. `aeo_audit.py` checks content type and HTML signatures so SPA catch-all pages are flagged as `[HTML fallback]` instead of passing.

## Requirements

- Python 3.9 or higher (standard library only)

## Quick Start

```bash
# Human-readable terminal summary
python3 aeo_audit.py https://sigong-demo.carjms.workers.dev/en/

# 1-page client-ready Markdown audit report
python3 aeo_audit.py --md https://sigong-demo.carjms.workers.dev/en/ --out audit-report.md

# Structured JSON for CI or downstream scripts
python3 aeo_audit.py --json https://sigong-demo.carjms.workers.dev/en/
```

### CLI Options

| Flag | Description |
| :--- | :--- |
| `url` | Target URL to audit (`https://` is added if omitted) |
| `--md` | Output a 1-page Markdown report with priority fixes |
| `--json` | Output full structured JSON including raw extracted signals |
| `--out FILE` | Write rendered output to `FILE` instead of stdout |
| `--timeout N` | HTTP timeout in seconds (default: `15`) |
| `--version` | Print CLI version and exit |

## Example Output

Actual output from running against `https://sigong-demo.carjms.workers.dev/en/`:

```text
AEO & Local SEO Audit — https://sigong-demo.carjms.workers.dev/en/
Score: 13/13  |  HTTP: 200  |  Lang: en  |  Time: 5.11s
------------------------------------------------------------------------------
[PASS] HTTP 200 & Indexable               HTTP 200
[PASS] Title Tag (10-70 chars)            57 chars — "Crestline Remodeling & Demolition | Local Contractor Demo"
[PASS] Meta Description (50-160 chars)    134 chars
[PASS] Canonical URL Match                https://sigong-demo.carjms.workers.dev/en/
[PASS] Single H1 Heading                  1 found — "Crestline Remodeling & Demolition — Fast Ballpark Quotes, Clea..."
[PASS] Mobile Viewport Meta               width=device-width, initial-scale=1.0
[PASS] Open Graph (og:title + og:image)   og:title=OK, og:image=OK
[PASS] JSON-LD Structured Data            WebSite, HomeAndConstructionBusiness, Service, FAQPage
[PASS] robots.txt & AI Bot Access         HTTP 200, *=ALLOWED, GPTBot=ALLOWED, OAI-SearchBot=DEFAULT, ClaudeBot=ALLOWED, PerplexityBot=ALLOWED
[PASS] XML Sitemap                        HTTP 200, 12 URLs
[PASS] llms.txt AI Index                  HTTP 200, 3585 chars (https://sigong-demo.carjms.workers.dev/en/llms.txt)
[PASS] RSS / Atom Feed                    HTTP 200, 5 items (https://sigong-demo.carjms.workers.dev/feed.xml)
[PASS] Visible Content Depth (>= 800 chars) 12,290 chars (1,824 words)
------------------------------------------------------------------------------
AI Crawler Access (https://sigong-demo.carjms.workers.dev/robots.txt -> HTTP 200):
  *               ALLOWED  (Allow: /)
  GPTBot          ALLOWED  (Allow: /)
  OAI-SearchBot   DEFAULT  (Allow: / (via *))
  ClaudeBot       ALLOWED  (Allow: /)
  PerplexityBot   ALLOWED  (Allow: /)
```

## Signals Checked (13 Total)

| # | Signal | Pass Condition |
| :--- | :--- | :--- |
| 1 | HTTP 200 & Indexable | Returns HTTP 200 and `<meta name="robots">` does not contain `noindex` |
| 2 | Title Tag | `<title>` length between 10 and 70 characters (HTML-unescaped) |
| 3 | Meta Description | `<meta name="description">` length between 50 and 160 characters |
| 4 | Canonical URL Match | `<link rel="canonical">` resolves to the final audited URL |
| 5 | Single H1 Heading | Exactly one `<h1>` element on the page |
| 6 | Mobile Viewport Meta | `<meta name="viewport">` is present |
| 7 | Open Graph | Both `og:title` and `og:image` are present and non-empty |
| 8 | JSON-LD Structured Data | At least one valid `application/ld+json` block with zero parse errors |
| 9 | `robots.txt` & AI Bot Access | `/robots.txt` returns HTTP 200 and does not block `*`, `GPTBot`, `OAI-SearchBot`, `ClaudeBot`, or `PerplexityBot` |
| 10 | XML Sitemap | Sitemap declared in `robots.txt` or `/sitemap.xml` returns HTTP 200 with > 0 URLs (supports `<sitemapindex>`) |
| 11 | `llms.txt` AI Index | Subpath or root `llms.txt` returns HTTP 200 plain text/Markdown (>= 50 chars, not an HTML fallback) |
| 12 | RSS / Atom Feed | Linked feed or `/feed.xml` / `/rss.xml` / `/atom.xml` returns valid RSS/Atom XML |
| 13 | Visible Content Depth | Visible non-script/non-style HTML text is at least 800 characters |

## AI Crawler Status Semantics

- `ALLOWED`: Matched an explicit `User-agent` group that permits the target path.
- `BLOCKED`: Blocked by an explicit `Disallow` rule for that bot, or inherited from a blocking `*` wildcard rule.
- `DEFAULT`: No explicit `User-agent` block for that bot; falls back to a non-blocking `*` rule (or no `robots.txt`).

## Scope and Limitations

- Audits raw server HTML via HTTP GET; does not execute client-side JavaScript.
- Evaluates one URL per run (subpath `llms.txt` is checked before falling back to origin `/llms.txt`).
- Does not detect WAF-level bot challenges (e.g., Cloudflare Managed Challenge) that occur outside `robots.txt`.
- Exit code `0` means the audit completed (even if the site failed individual checks); exit code `1` means the target URL could not be reached.

## Pro Kit & Agency Bundle (Optional)

`aeo_audit.py` in this repository is complete for single-URL audits and stays MIT-licensed. If you audit multiple client domains or build static sites for local-service clients, an optional commercial bundle is available on Gumroad:

![Pro Kit white-label HTML/PDF client audit report showing 13/13 Grade A score, RFC 9309 AI crawler matrix, and 13-signal PASS checklist](docs/preview-whitelabel-report.png)
*Pro Kit ($29): White-label, print-to-PDF HTML client audit report generated by `aeo_audit_batch.py` (custom agency masthead, 13/13 score breakdown, RFC 9309 AI crawler matrix, and full checklist).*

![Agency Bundle 6-slide printable Audit-to-Build client deck showing cover brief, buyer comparison, quote estimator, and $450/$900 tiers](docs/preview-agency-deck.png)
*Agency Bundle ($49): 6-slide offline-ready HTML/PDF client presentation deck covering baseline gaps, mobile quote estimator, $0/mo Cloudflare static hosting, and fixed-scope $450 / $900 build tiers.*

- **Gumroad:** https://carjams.gumroad.com/l/aeo-audit-pro-kit
- **Pro Kit ($29):** Concurrent multi-URL `aeo_audit_batch.py`, white-label HTML/PDF client report generator with `summary.csv` and portfolio dashboard, sanitized `$0/mo` Cloudflare Workers static contractor template, and commercial license for up to 3 client deployments.
- **Agency Bundle ($49):** Everything in Pro Kit, plus outreach templates, scoped `$450/$900` proposal & pricing sheet, 6-slide printable HTML/PDF client deck, and unlimited client deployments for up to 10 team seats.

## License

MIT

---

Live static site demo audited above: https://sigong-demo.carjms.workers.dev/en/

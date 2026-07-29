# Gluecrawl Universal Scraper

Turn a public webpage into structured data without selectors. This Actor sends your URL and extraction request to Gluecrawl, then writes the completed rows to Apify's default dataset.

## Before you start

You need a Gluecrawl account with API access and available credits. Paste your personal Gluecrawl API key into the secret **Gluecrawl API key** input. Apify encrypts secret inputs; the Actor never adds your key to the dataset or logs.

Gluecrawl—not Apify—runs the extraction and charges the applicable Gluecrawl credits. This Actor does not support login-protected targets, cookies, custom proxies, schedules, or multi-URL batches in v1.

## Inputs

- **Target URL** — one public webpage or listing page.
- **Gluecrawl API key** — your personal Gluecrawl key, stored as an Apify secret.
- **Goal** — describe the data you want, for example: `Extract each travel book's title and price.`
- **Fields** — alternatively, provide reproducible field definitions such as `[{"name":"title","description":"Book title"}]`.
- **Maximum pages** — defaults to 2; choose 1–100 within your Gluecrawl plan limit.

Use **Goal** or **Fields**, not both.

## Output

Each extracted item is written unchanged to the default Apify dataset. A run succeeds only if Gluecrawl completes and returns at least one item. Mapping errors, scraping errors, expired/invalid keys, insufficient credits, timeouts, and zero-item results fail clearly instead of producing a misleading empty dataset.

## Example

Use `https://books.toscrape.com/catalogue/category/books/travel_2/index.html` with the goal `Extract each travel book's title and price.` The result dataset contains one row per book.

## API use

Run this Actor through the Apify Console, API, CLI, or an Apify task. Once complete, read its default dataset through Apify as you would any other Actor's output.

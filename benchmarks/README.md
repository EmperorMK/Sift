# Benchmarks

Every run below is a **single request**: the whole corpus goes into one prompt, no
chunking, no retrieval step. Token counts are the provider-reported `usage` from the
SubQ API response (`subq-savant-1.4`), never estimates. Citation counts come from the
mechanical verifier (`sift verify`): a quote must match the source text, normalized
for formatting only - a FAIL means the model paraphrased.

| Run | Corpus | Prompt tokens | Completion tokens | Outcome |
|---|---|---|---|---|
| 12 cross-document questions | 45 RFCs (1.49M tokens) | 1,490,199 | 10,745 (8,254 reasoning) | 27/28 citations verified |
| State query: termination fee, outside date | SEC merger packet, 370 files (~13M chars) | 2,849,303 | 9,946 | fee traced $28.8M -> $13,373,000 -> $15,290,488.66; outside date 2025-02-07, expired (merger closed 2025-02-06) |
| 5-document run | 5 SEC filings | 198,231 | not recorded | caught $6.66 vs $3.10 per share |

## Provenance

- **45 RFCs** - the corpus ships in `corpus/`; raw usage is in the `response.json` of the
  Contextmaxxing entry (`document-intelligence/` in EmperorMK/contextmaxxing), citation
  tally in `verification.log` (27 PASS / 1 FAIL of 28).
- **SEC packet** - real public filings of Revance Therapeutics (EDGAR CIK 0001479290),
  assembled with `User-Agent: Ceraa Research Admin admin@auxlo.xyz`. Command:
  `sift state --fields "termination fee, outside date" --dir packet --as-of 2026-01-01`.
  The conflict trail: $28.8M (10-Q) -> $13,373,000 (A&R Agreement) -> $15,290,488.66
  (Amendment No. 2, 2025-01-17).
- **5-document run** - earlier smaller packet; only the prompt-token count was kept.

## What is not measured here

Latency and cost per run are not kept: they drift with provider load, and the box that
ran these is ephemeral. Measure on your hardware with the CLI's timing, e.g.
`time sift state --fields ... --dir <corpus>`.

The unit suite (`python3 -m unittest discover -s tests`, 117 tests) covers behaviour,
not model quality, and is not a benchmark.

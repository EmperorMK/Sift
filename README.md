# sift - one-shot document intelligence over 45 RFCs

12 cross-document questions answered from **1,490,199 tokens of RFC text in a
single request** to SubQ Savant (`subq-savant-1.4`), then every citation
checked mechanically against the source.

No retrieval, no chunking, no embeddings, no tools. The whole corpus and every
question go into one prompt, and the answer is verified afterwards by exact
quote matching.

## Install

```sh
pip install -e .
```

## Use

```sh
export SUBQ_KEY=...
sift fetch --rfc 9110 8446 9000          # or use the corpus/ already here
sift ask                                 # ONE request: corpus + questions
sift verify                              # every citation checked
sift report                              # usage + verification summary
source <(sift completion bash)           # tab completion (zsh and fish too)
```

While `ask` waits on the API it shows a spinner on a TTY; `-q` silences it,
`--json` on `verify`/`report` gives machine-readable output.

`ask` sends the whole corpus (`corpus/`, 45 RFCs, 6.4 MB) plus
`questions.json`, and writes `response.json` (raw API response with usage)
and `answer.json` (the model's JSON answer).

`verify` checks each citation three ways: the RFC must be in the corpus, the
section heading must exist in it, and the quote must appear verbatim after
normalizing whitespace and RFC hard-wrap hyphens.

## Telegram

`sift telegram` long-polls the Telegram Bot API and answers text, document and
image messages with the same one-shot ask + verify pipeline; the reply carries
the verification score. No webhook, no public URL, no business verification.

```sh
export SIFT_TG_TOKEN=... SUBQ_KEY=...
sift telegram            # keep polling
sift telegram --once     # process pending updates and exit
```

Create the bot with @BotFather and paste its token. Documents are appended to
the prompt as one more source (text natively, PDFs with `pypdf` installed);
images go to Savant as an image part.

## Caching

`sift/cache.py` is the caching seam: a `Cache` interface with a `FileCache`
backend (one JSON file per key, atomic writes, TTL, default 24h under
`~/.cache/sift` or `$SIFT_CACHE_DIR`) and a `NullCache` that disables it without
changing call sites. It caches one-shot model responses (keyed by model and
prompt hash) and Telegram file downloads (keyed by file id), so a repeated
question or a re-read document costs nothing. Flags: `--cache-dir`,
`--cache-ttl`, `--no-cache`.

## Layout

| Path | What it is |
|---|---|
| `sift/` | the package: `corpus` (fetch), `ask` (one request), `verify` (citation check), `pipeline` (shared chat pipeline), `telegram` (Bot API), `cli` |
| `tests/` | unit tests for the verifier, the CLI, the cache and the Telegram handler (`python3 -m unittest discover -s tests`) |
| `corpus/` | 45 RFCs covering HTTP, TLS, QUIC, DNS, TCP, SMTP, MIME, DKIM, SPF, DMARC, IMAP, POP3, cookies, WebSocket, HPACK, ACME |
| `questions.json` | 12 questions that need several documents each, including one negative question |
| `answer.json` / `response.json` | the run this demo was measured on |
| `verification.log` | the verification output of that run |

## Result

- Prompt: 1,490,199 tokens in one request; completion: 10,745 tokens
  (8,254 reasoning); finish reason `stop`.
- 28 citations across 12 answers: **27 verified**. The one failure is a real
  model error, not a verifier artifact: it cited RFC 8446 §8.2 for a sentence
  that actually lives in RFC 9001 §4.2. The verifier caught it.

That is the point of the demo: at 1.5M tokens of context the answers are
mostly exact, and the ones that are not are caught by checking quotes
against the source instead of trusting them.

## Extract

```sh
sift extract --fields "vendor, total, due date" --csv
```

One request over the whole corpus; every value comes back with its source file,
section and a verbatim quote, and absent fields are `null` with a note. Also in
the chat as `/extract vendor, total`, or caption a document `/extract ...` to
extract from it.

## Redact

```sh
sift redact --in notes.txt --out notes.clean.txt
```

Masks emails, API keys, IBANs, SSNs, phone numbers and card numbers (card
candidates are Luhn-checked, so ordinary long numbers are left alone). Also in
the chat as `/redact <text>`, or caption a document `/redact`.

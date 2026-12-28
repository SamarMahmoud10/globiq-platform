# ADI-01/02 configuration

Source of truth: [`services/document-processor/adi/config.py`](../../../services/document-processor/adi/config.py) and [`.env.example`](../../../services/document-processor/.env.example) (no credentials; every value is the safe default).

How values are read:

- From the process environment (`$env:NAME = "value"` in PowerShell), or from a `KEY=VALUE` file that **you** name with `python -m adi --env-file <path>`. Nothing is read implicitly; the repository never reads or creates a `.env`.
- Keep the file outside the repository. `.env` and `.env.*` are already ignored by Git (`.gitignore`), and `.env.example` is the only allowed exception.
- A blank value in an env file never overrides a value that is already set in the environment.
- Credentials are held in a `Secret` wrapper: `repr()`, `str()`, `python -m adi config` and every error message show only `set` / `unset` or a scrubbed text.

| Name | Default | Meaning |
|---|---|---|
| `LLM_ENABLED` | `false` | Master switch for the LLM adapter. **No ADI-01/02 command calls an LLM**, whatever this says. |
| `LLM_PROVIDER` | `gemini` | Only `gemini` exists (official `google-genai` SDK, imported lazily). |
| `LLM_API_KEY` | empty | Needed only by ADI-03. Never printed. |
| `LLM_MODEL` | empty | **No default.** Model selection is evaluated separately; an enabled adapter without a model refuses to run. |
| `LLM_TIMEOUT_SECONDS` | `30` | 1 to 300. |
| `LLM_MAX_RETRIES` | `2` | 0 to 5; transient errors only (408, 429, 5xx, timeouts). |
| `NOTIFICATIONS_ENABLED` | `false` | When false, every send is refused with `SKIPPED_DISABLED`. |
| `NOTIFICATION_PROVIDER` | `dry_run` | `mock` (in-memory), `dry_run`, or `twilio_whatsapp`. |
| `NOTIFICATION_DRY_RUN` | `true` | **Wins over `NOTIFICATION_PROVIDER`**: while it is true, nothing is sent by any provider. |
| `NOTIFICATION_REQUIRE_APPROVAL` | `true` | A send needs an approval bound to the exact message text, recipient and data class. |
| `TWILIO_ACCOUNT_SID` | empty | Twilio Console, Account Info. |
| `TWILIO_AUTH_TOKEN` | empty | Twilio Console, Account Info. |
| `TWILIO_WHATSAPP_FROM` | empty | The sandbox sender, `whatsapp:+<number>`. |
| `TWILIO_WHATSAPP_TO` | empty | The **only** authorised recipient, `whatsapp:+<number>` (a bare `+<number>` is accepted and normalised). |
| `GLOBIQ_ADI_STATE_DIR` | `%LOCALAPPDATA%\globiq_adi` | Local send ledger (outside the repository). Holds hashes, masked numbers, message ids and states; never message text or credentials. |

## What it takes to send a real WhatsApp message

All of these, together; any one missing means nothing leaves the machine:

1. `NOTIFICATIONS_ENABLED=true`, `NOTIFICATION_DRY_RUN=false`, `NOTIFICATION_PROVIDER=twilio_whatsapp`
2. the four Twilio values set and well formed (the Account SID is `AC` followed by 32 hexadecimal characters; sender and recipient are different numbers), and the recipient equal to the message recipient
3. the report passes deterministic verification and the outbound privacy gate
4. `--approve <digest>` where the digest is the one printed for exactly that text
5. `--send` on the command line
6. no earlier send of the same text to the same recipient in the ledger (unless the operator resolved it)
7. a usable ledger folder (`GLOBIQ_ADI_STATE_DIR`): if the send cannot be claimed durably, nothing is sent (`LEDGER_UNAVAILABLE`)

`python -m adi config` prints the redacted settings and then either `LIVE SEND CONFIGURED (still needs an approved digest and --send; nothing has been sent)` or one line per blocker, by code: `NOTIFICATIONS_DISABLED`, `DRY_RUN`, `PROVIDER`, `MISSING_CREDENTIALS`, `INVALID_ACCOUNT_SID`, `MISSING_NUMBERS`, `SAME_NUMBER`. It checks the configuration offline; it does not contact Twilio and never prints a credential or a full number.

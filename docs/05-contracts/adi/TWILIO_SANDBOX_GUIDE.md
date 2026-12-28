# Twilio WhatsApp Sandbox: setup and the first live smoke test

Nothing here buys credit, upgrades the account or enables a billable resource. If the Twilio console asks you to upgrade or add funds at any step, stop and ask.

Twilio facts below were checked against Twilio's documentation ([sandbox](https://www.twilio.com/docs/whatsapp/sandbox), [error 63015](https://www.twilio.com/docs/api/errors/63015), [error 63016](https://www.twilio.com/docs/api/errors/63016), [message length](https://help.twilio.com/articles/360033806753-Maximum-Message-Length-with-Twilio-Programmable-Messaging)) while this was written. Twilio can change them; the console is authoritative.

| Sandbox rule | What it means for this test |
|---|---|
| Only phones that **joined** the sandbox can receive | the recipient must send the join phrase first, otherwise error **63015** |
| A join lasts about **three days** | rejoin if the test is on a later day |
| Free-form text is allowed only within **24 hours of the recipient's last message to the sandbox number** | send any message ("hi") from your phone to the sandbox number shortly before the test, otherwise error **63016** (a template would be needed; this layer does not use templates) |
| The sandbox sends **one message every three seconds** | a single report is fine |
| Message body: Twilio accepts up to 1600 characters; a 1024 limit is quoted for non-template WhatsApp text | reports stay at 1000 characters or fewer |
| Trial account | has its own limits and verification rules; the free trial is enough for this test |

## 1. One-time setup

1. Sign in to the Twilio Console with the **free trial** account.
2. Console, **Messaging, Try it out, Send a WhatsApp message**. Note the **sandbox number** (usually +1 415 523 8886) and your **join phrase** (`join` plus two words).
3. On the phone that will receive the reports, open WhatsApp, start a chat with the sandbox number and send exactly the join phrase. Wait for Twilio's confirmation reply.
4. Console home, Account Info: copy the **Account SID** and **Auth Token**. Do not paste them into chat, Git or screenshots.
5. Install the SDK in the Python you will use (this is the only package ADI-02 needs beyond the existing ones):

```powershell
D:\anaconda\python.exe -m pip install twilio
```

6. Create your settings file **outside the repository**, for example `C:\Users\<you>\adi.env`, by copying [`.env.example`](../../../services/document-processor/.env.example) and filling in the four Twilio values:

```
NOTIFICATIONS_ENABLED=true
NOTIFICATION_PROVIDER=twilio_whatsapp
NOTIFICATION_DRY_RUN=true
NOTIFICATION_REQUIRE_APPROVAL=true
TWILIO_ACCOUNT_SID=<your account sid>
TWILIO_AUTH_TOKEN=<your auth token>
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
TWILIO_WHATSAPP_TO=whatsapp:+<your number in international format>
```

Leave `NOTIFICATION_DRY_RUN=true` until step 3 below.

## 2. Check without sending anything

```powershell
Set-Location "<repository>\services\document-processor"
$py = "D:\anaconda\python.exe"
$env_file = "$env:USERPROFILE\adi.env"

& $py -m adi --env-file $env_file config                      # secrets show as set/unset; then each blocker by code, or "LIVE SEND CONFIGURED"
& $py -m adi --env-file $env_file preview excel --demo        # verification, the exact text, its digest
```

Dry run, which renders the message and sends nothing:

```powershell
& $py -m adi --env-file $env_file smoke-test --approve <digest from preview>
```

Expected: `outcome SIMULATED via dry_run ... NOT sent`.

## 3. The first live send (needs your explicit decision)

Do this only when you have decided to send the **synthetic** Excel report to your own phone.

1. From your phone, send "hi" to the sandbox number (opens the 24-hour window).
2. In `adi.env` set `NOTIFICATION_DRY_RUN=false`.
3. Preview, read the text, and approve **that exact text**:

```powershell
& $py -m adi --env-file $env_file preview excel --demo         # note the line: approve with  --approve <digest>
& $py -m adi --env-file $env_file smoke-test --kind excel --approve <digest> --send
```

4. Expected output: `outcome ACCEPTED via twilio_whatsapp`, a message id (`SM...`) and a ledger key. **ACCEPTED means Twilio took the request, not that the phone received it.**
5. Confirm delivery by status query (a few seconds later):

```powershell
& $py -m adi --env-file $env_file status --key <ledger key>   # prints "confirmed delivery: YES" only for delivered or read
& $py -m adi --env-file $env_file list
```

6. Running the same command again is refused as `DUPLICATE_BLOCKED`. To send a changed report, the new text needs its own digest and approval.

For the Arabic or the PDF report, or the detailed level, preview first (the digest is different for every variant): `--lang ar`, `--detail detailed`, or `preview pdf --demo`.

## 4. If something goes wrong

| What you see | Meaning | What to do |
|---|---|---|
| `63015` hint "has not joined the sandbox" | the phone is not in the sandbox, or the join expired | send the join phrase again |
| `63016` hint "outside the 24-hour window" | no inbound message in the last 24 hours | send "hi" to the sandbox number, then rerun (the failed attempt does not block a new one) |
| `20003` authentication failed | wrong SID or token | check both in the console; do not paste them anywhere |
| `MISSING_CREDENTIALS` / `SDK_MISSING` | nothing was sent | set the values / `pip install twilio` |
| `INVALID_ACCOUNT_SID` / `SAME_NUMBER` / `MISSING_NUMBERS` | found by `config` before any request: the SID is not `AC` + 32 hex characters (an API key SID or a message SID was pasted), or sender and recipient are the same, or a number is missing | correct the value in your env file; nothing was sent |
| `outcome AMBIGUOUS` | timeout, Ctrl+C or no definite answer: **the message may have been sent** | open Console, Monitor, Logs, Messaging. If it is there: `resolve --key <key> --sent`; if not: `resolve --key <key> --not-sent`. Never just run the send again |
| entry stuck in `ATTEMPTING` (`list`) | the process died after the request was claimed and before an answer was recorded: treated like AMBIGUOUS | same check in the console, then `resolve` |
| `ACCEPTED` but nothing arrives on the phone | Twilio took it; WhatsApp did not deliver (often the 24-hour rule, error 63016, reported a moment later) | `status --key <key>`: a `failed` or `undelivered` answer re-opens the key by itself. If the status stays `queued` or `sent` and the console shows nothing, `resolve --key <key> --not-sent` |
| `LEDGER_UNAVAILABLE` | the local ledger folder cannot be written, so nothing was sent (there would be no duplicate protection) | fix `GLOBIQ_ADI_STATE_DIR` or the folder's permissions |
| `DUPLICATE_BLOCKED` | the same text was already accepted or is unresolved | `list`, `status`; edit the content if a new message is really intended |

## 5. A paid Twilio account later

Nothing in the code depends on the trial: the same four values, the same commands and the same approval apply. What a paid account changes is Twilio's side, not this repository: trial restrictions are lifted, but the WhatsApp rules above do not go away. A sender other than the sandbox needs Twilio's and Meta's own onboarding and, for messages sent outside the 24-hour window, approved templates. **Templates are not implemented here**, so outside the window a send fails with 63016 exactly as in the sandbox. Check Twilio's current documentation before relying on any of this; upgrading, buying credit and registering a sender are manual decisions that nothing in this repository performs.

## 6. Real data

Reports built from real workbooks are sent only with `--data-class authorized_real`, after you decide that this disclosure to Twilio and WhatsApp is allowed for that data. The default `summary` detail level names no item, file or company. See [PRIVACY_AND_SECURITY.md](PRIVACY_AND_SECURITY.md).

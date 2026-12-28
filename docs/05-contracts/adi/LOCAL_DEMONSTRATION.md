# ADI-01 / ADI-02: running the local demonstration (Windows PowerShell)

Every command below was written against this repository's code. Commands marked **(verified)** were run during the engineering review on the machine that produced these documents; commands marked **(not run)** are taken from the existing READMEs and were not executed there. **Nothing here sends a WhatsApp message** until section 7, which needs your explicit decision.

Replace `D:\anaconda\python.exe` with the Python you use. The repository pins Python 3.12 to 3.13 for its harness; the ADI tests also passed on 3.10 and 3.14. Do not paste credentials into a terminal history you share; they belong only in the env file of section 5.

```powershell
$repo = "<path to your clone of globiq-platform>"
$svc  = "$repo\services\document-processor"
$py   = "D:\anaconda\python.exe"
Set-Location $svc
```

## 1. What has to be running

| Part | Needed for the ADI flow? | Command |
|---|---|---|
| ADI command line (`python -m adi`) | **yes**, it is the flow | nothing to start; run it from `$svc` |
| Local Document Agent (the existing PDF and Excel agent, loopback only) | only to produce a real `report.json` / `reconciliation.json` | `& $py -m local_agent serve --port 8765` **(verified: `/api/local/health` answers `ok`)** |
| Web app (the existing React frontend; talks to the agent on `127.0.0.1:8765`) | only if you want to drive the agent from the browser | `Set-Location "$repo\apps\web"; npm install; npm run dev`, then open `http://localhost:5173`, **Dashboard, Documents, Local agent** **(not run)** |
| Core Backend (`apps/api`, Django) | **no**. ADI never calls it, writes nothing to it and needs none of its secrets | not started for this demonstration. It needs `GLOBIQ_SECRET_KEY` and PostgreSQL of its own; follow `apps/api/README.md` if you want it **(not run)** |

Run the agent and the web app in two separate terminals. The agent keeps its runs in a private temporary workspace (`%TEMP%\globiq_local_agent`, or the folder in `GLOBIQ_LOCAL_AGENT_DIR`) and **deletes old runs at start-up**, so copy a result out before you restart it.

## 2. The Excel reconciliation case

### 2a. Synthetic reference-shaped case, no files needed (verified)

```powershell
& $py -m adi preview excel --demo
```

This builds two synthetic workbooks (101 items), runs the **existing, unchanged** reconciliation engine on them, verifies the result (18 checks including a re-check of every evidence cell against the workbook bytes) and prints the exact WhatsApp text, its digest and the line `approve with --approve <digest>`. Expected: `97 fully matched`, `Quantity: 2`, `Monetary: 2`, `+52.000 (2)`, `Verification: PASS (18/18 checks; evidence 24/24)`. The numbers come from the engine; the case is synthetic and shaped like the one observed by hand. It does **not** reproduce the real case; see [ACCEPTANCE_AND_LIMITATIONS.md](ACCEPTANCE_AND_LIMITATIONS.md).

### 2b. Your own workbooks through the existing agent

With the agent and the web app running, upload the two workbooks in **Local agent, Excel**, confirm the mapping (worksheet, column roles, currency, event kinds) and run. The run's folder holds `reconciliation.json`. Find the newest one and copy it somewhere you control:

```powershell
$run = Get-ChildItem "$env:TEMP\globiq_local_agent\xl_runs" -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Copy-Item "$($run.FullName)\reconciliation.json" "$env:USERPROFILE\recon_result.json"
```

Without the browser, the engine's own command line does the same given a confirmed `mapping.json` (not run on real files):

```powershell
& $py -m excel_reconciliation reconcile --a "A.xlsx" --b "B.xlsx" --mapping mapping.json --out-dir "$env:USERPROFILE\recon_out"
```

Then preview the report, passing the workbooks so every evidence cell is re-checked against them, and say what the data is. **`--data-class` is required for real results**: `synthetic` only for test data, `authorized_real` only when you have decided that this disclosure to Twilio and WhatsApp is allowed.

```powershell
& $py -m adi preview excel --result "$env:USERPROFILE\recon_result.json" --workbooks "A.xlsx" "B.xlsx" --data-class synthetic
```

If verification fails, no text exists and the failing check ids are printed (exit code 2). The verifier reads `xl-reconciliation-result/0.1` as it is on `main`; output of a different engine contract fails closed.

Other variants: `--lang ar`, `--detail detailed --max-findings 5`, `--opaque-refs` (item codes become `ITEM-001` tokens).

## 3. The PDF comparison case

Synthetic, no files needed (verified):

```powershell
& $py -m adi preview pdf --demo
& $py -m adi preview pdf --report adi\fixtures\pdf_report_matched.json --data-class synthetic            # clean match
& $py -m adi preview pdf --report adi\fixtures\pdf_report_refused_document.json --data-class synthetic   # the agent refused a document
```

Through the existing agent (verified; takes about half a minute because it runs the real NLP stages):

```powershell
& $py -m local_agent run --first-sample inv_base --second-sample ps_short9 --declare-synthetic --out-dir "$env:USERPROFILE\pdf_out"
& $py -m adi preview pdf --report "$env:USERPROFILE\pdf_out\report.json" --data-class synthetic
```

`& $py -m local_agent samples` lists the bundled synthetic documents and scenarios. A message may be labelled `synthetic` only when the agent itself recorded that the documents were declared synthetic.

## 4. Check that nothing can be sent (verified)

```powershell
& $py -m adi config
```

Prints the redacted settings and one line per reason a live send is blocked (`NOTIFICATIONS_DISABLED`, `DRY_RUN`, `PROVIDER`, `MISSING_CREDENTIALS`, `INVALID_ACCOUNT_SID`, `MISSING_NUMBERS`, `SAME_NUMBER`). With no configuration every default is the safe one.

## 5. Configure Twilio locally (credentials stay out of the repository)

1. Copy the template **outside the repository** and edit it there:

```powershell
Copy-Item "$svc\.env.example" "$env:USERPROFILE\adi.env"
notepad "$env:USERPROFILE\adi.env"
```

2. Fill in only these values, leaving `NOTIFICATION_DRY_RUN=true` for now. `LLM_ENABLED` stays `false`; no ADI command can reach a model whatever the file says:

```
NOTIFICATIONS_ENABLED=true
NOTIFICATION_PROVIDER=twilio_whatsapp
NOTIFICATION_DRY_RUN=true
NOTIFICATION_REQUIRE_APPROVAL=true
TWILIO_ACCOUNT_SID=<Account SID: AC and 32 hex characters>
TWILIO_AUTH_TOKEN=<auth token>
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
TWILIO_WHATSAPP_TO=whatsapp:+<your own number, international format>
```

3. Install the SDK only when you are about to send for real: `& $py -m pip install twilio`.
4. Check the file offline. It prints no secret and contacts nobody:

```powershell
& $py -m adi --env-file "$env:USERPROFILE\adi.env" config
```

Expected with dry run still on: `blocked by DRY_RUN`. A wrong Account SID or identical numbers are named here before any request exists.

## 6. Dry-run preview of the exact message (verified with the mock configuration, not with your file)

```powershell
$env_file = "$env:USERPROFILE\adi.env"
& $py -m adi --env-file $env_file preview excel --demo                       # note: approve with  --approve <digest>
& $py -m adi --env-file $env_file smoke-test --approve <digest>              # SIMULATED, "NOT sent"
```

The digest is bound to the exact text, the recipient and the data class; change the text, the language, the detail level or the recipient and the old approval no longer applies.

## 7. The explicitly authorised live smoke test

**Not run by this review. Do it only when you have decided to send the synthetic report to your own phone.** Prerequisites, from [TWILIO_SANDBOX_GUIDE.md](TWILIO_SANDBOX_GUIDE.md): your phone has joined the sandbox, and you sent "hi" to the sandbox number within the last 24 hours.

```powershell
# 1. In adi.env set NOTIFICATION_DRY_RUN=false, then:
& $py -m adi --env-file $env_file config                                     # expect: LIVE SEND CONFIGURED ... nothing has been sent
& $py -m adi --env-file $env_file preview excel --demo                       # read the text; copy its digest
& $py -m adi --env-file $env_file smoke-test --kind excel --approve <digest> --send
```

Expected: `outcome ACCEPTED via twilio_whatsapp`, a message id and a ledger key. **ACCEPTED is Twilio taking the request, not the phone receiving it.** Without `--approve` or without `--send` the command sends nothing and says why.

## 8. Check delivery status

```powershell
& $py -m adi --env-file $env_file status --key <ledger key>                  # asks Twilio for this message id; "confirmed delivery: YES" only for delivered or read
& $py -m adi --env-file $env_file list                                       # every send: state, masked recipient, message id
```

| State | Meaning |
|---|---|
| `ACCEPTED` | Twilio took the request; not proof of delivery |
| `DELIVERED` | Twilio reports delivered or read: the only confirmed state |
| `FAILED` | refused, or failed or undelivered after acceptance; a deliberate new send is allowed |
| `AMBIGUOUS` / `ATTEMPTING` | no definite answer, or the process was stopped mid-send: **never retried**; check the Twilio console, then `& $py -m adi --env-file $env_file resolve --key <ledger key> --sent` or `--not-sent` |
| `SIMULATED` | dry run; nothing left the machine |

## 9. Run the tests (all mocked; no network, no Twilio credit, no model)

```powershell
& $py -m unittest discover -s adi/tests -t .                                  # ADI: 204 tests
& $py -m unittest discover -s excel_reconciliation/tests -t .                 # existing Excel engine: 57
& $py -m unittest discover -s local_agent/tests -p "test_security_and_boundaries.py" -t .   # existing agent security: 33
& $py -m unittest discover -s local_agent/tests -p "test_excel_flow.py" -t .  # existing Excel flow: 11
& $py -m pytest ragab_nlp -q                                                  # existing NLP stages 01-08 (long); one known Stage 08 snapshot failure predates ADI
```

Repository checks before pushing (from the repository root; `CLAUDE.md`): the six `scripts\docs_integrity\check_*.py` scripts and `tests\harness\run.py`. The harness needs the pinned `.venv`; with another Python it exits `BLOCKED_ENV`, which is not a pass.

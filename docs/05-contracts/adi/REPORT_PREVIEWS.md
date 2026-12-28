# Report previews (generated from the code, synthetic data)

Produced by running the formatters on the synthetic inputs; nothing was sent anywhere. Every number comes from the structured result, never from a template. WhatsApp renders `*text*` as bold.

The Excel inputs mimic the SHAPE of the case observed by hand (many identical items, two quantity differences, two amount differences, a total of 52 in a three-decimal currency). They are **not** the real workbooks, and matching the shape proves nothing about the real case; see [ACCEPTANCE_AND_LIMITATIONS.md](ACCEPTANCE_AND_LIMITATIONS.md).

The PDF inputs are real `report.json` files written by the existing Local Document Agent from the bundled synthetic PDFs (`adi/fixtures/`). Every block below can be reproduced with the command printed under it, run from `services/document-processor`.

### Excel reconciliation, English, summary (default)

Input: the reference-shaped SYNTHETIC workbook pair (`adi/demo.py`), engine run on 101 items.

```text
*Globiq | Excel Reconciliation*
Local test result. Not an approval, a settlement or a confirmed financial loss.
Data: synthetic test data

*Items*: 97 fully matched
*Recorded discrepancies*: 4
- Quantity: 2
- Monetary: 2
*Recorded amount differences* (B - A, KWD)
- PO amount: +52.000 (2) / 0.000 (0); gross 52.000
- Not compared: Received amount, Outstanding amount
Recorded differences between the two workbooks, not confirmed shortages or losses. Positive and negative are not netted.
*Open for review*: none
Verification: PASS (18/18 checks; evidence 24/24)
Ref a4c3b0165d91
```

578 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `8832d37738dd9f844437ff1d5274a7ae3bf0cb1a400b05a01c9987951a6072cd`

Reproduce: `python -m adi preview excel --demo`

### Excel reconciliation, English, detailed

Same input; up to five findings with item code and the two compared values. Descriptions, file names and cells are never included.

```text
*Globiq | Excel Reconciliation*
Local test result. Not an approval, a settlement or a confirmed financial loss.
Data: synthetic test data

*Items*: 97 fully matched
*Recorded discrepancies*: 4
- Quantity: 2
- Monetary: 2
*Recorded amount differences* (B - A, KWD)
- PO amount: +52.000 (2) / 0.000 (0); gross 52.000
- Not compared: Received amount, Outstanding amount
Recorded differences between the two workbooks, not confirmed shortages or losses. Positive and negative are not netted.
*Open for review*: none

XF-0003 Amount REG-0005: A 18.750 | B 49.000 | +30.250
XF-0004 Amount REG-0006: A 20.000 | B 41.750 | +21.750
XF-0001 Qty REG-0003: A 13 | B 15 | +2
XF-0002 Qty REG-0004: A 14 | B 13 | -1
Verification: PASS (18/18 checks; evidence 24/24)
Ref a4c3b0165d91
```

767 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `adbb38b3286d8d959a19af997d2313240f1615ebf57fc894e250c0452b89462c`

Reproduce: `python -m adi preview excel --demo --detail detailed`

### Excel reconciliation, English, detailed with opaque references

Same input; item codes are replaced by `ITEM-001` style tokens whose reverse map stays on this machine.

```text
*Globiq | Excel Reconciliation*
Local test result. Not an approval, a settlement or a confirmed financial loss.
Data: synthetic test data

*Items*: 97 fully matched
*Recorded discrepancies*: 4
- Quantity: 2
- Monetary: 2
*Recorded amount differences* (B - A, KWD)
- PO amount: +52.000 (2) / 0.000 (0); gross 52.000
- Not compared: Received amount, Outstanding amount
Recorded differences between the two workbooks, not confirmed shortages or losses. Positive and negative are not netted.
*Open for review*: none

XF-0003 Amount ITEM-001: A 18.750 | B 49.000 | +30.250
XF-0004 Amount ITEM-002: A 20.000 | B 41.750 | +21.750
XF-0001 Qty ITEM-003: A 13 | B 15 | +2
XF-0002 Qty ITEM-004: A 14 | B 13 | -1
Verification: PASS (18/18 checks; evidence 24/24)
Ref a4c3b0165d91
```

767 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `12de7089f2939bee7dbb621fb65f9678e109e0f50bcc52c9051af628f63da24c`

Reproduce: `python -m adi preview excel --demo --detail detailed --opaque-refs`

### Excel reconciliation, Arabic, summary

Same verified numbers, Arabic labels. Amounts keep Western digits and the currency code.

```text
*Globiq | مطابقة ملفات Excel*
نتيجة اختبار محلية، وليست اعتمادًا أو تسوية أو خسارة مالية مؤكدة.
البيانات: بيانات اختبار تجريبية

*الأصناف*: 97 مطابق بالكامل
*الفروقات المسجّلة*: 4
- الكمية: 2
- القيمة المالية: 2
*فروقات المبالغ المسجّلة* (B - A، KWD)
- مبلغ أمر الشراء: +52.000 (2) / 0.000 (0) ؛ الإجمالي المطلق 52.000
- لم تتم مقارنته: المبلغ المستلم، المبلغ المتبقي
فروقات مسجّلة بين الملفين وليست نقصًا مؤكدًا أو خسائر مؤكدة. لا يتم جمع الفروقات الموجبة والسالبة معًا.
*بحاجة إلى مراجعة*: لا يوجد
التحقق: ناجح (18/18 فحصًا؛ الأدلة 24/24)
المرجع a4c3b0165d91
```

560 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `8ff65b1f99364fd8dfa6a13a5274a965704c803a54e1aa63c8f160799a282c38`

Reproduce: `python -m adi preview excel --demo --lang ar`

### PDF document comparison, English, summary

Input: invoice `inv_base` vs packing slip `ps_short9`, two bundled SYNTHETIC PDFs run through the existing Local Document Agent.

```text
*Globiq | Document Comparison*
Local test result, machine advice only. Not an approval or a compliance finding.
Data: synthetic test data

*Pair*: Invoice <-> Packing Slip (relationship declared by the tester, not verified)
*Result*: potential mismatch, needs human review
*Checks*: 9 | match 8 | mismatch 1 | for review 0
*Reasons*: QUANTITY_DIFFERS
Human review needed: yes
*Open items*: 1 (QUANTITY_DIFFERS)
Verification: PASS, open items (15/15 checks)
Ref 9fbae985e74c
```

473 characters. Verification: PASS_WITH_OPEN_ITEMS (15 of 15 checks passed, 1 open items). Digest: `abd4727950a3e28106dd21ab61b1064a9d50c281405830b4159238ed866471fb`

Reproduce: `python -m adi preview pdf --demo`

### PDF document comparison, English, detailed

Same input; non-matching findings with the two compared values. An empty side reads `(none)`; with `--opaque-refs` text values such as party names are withheld.

```text
*Globiq | Document Comparison*
Local test result, machine advice only. Not an approval or a compliance finding.
Data: synthetic test data

*Pair*: Invoice <-> Packing Slip (relationship declared by the tester, not verified)
*Result*: potential mismatch, needs human review
*Checks*: 9 | match 8 | mismatch 1 | for review 0
*Reasons*: QUANTITY_DIFFERS
Human review needed: yes
*Open items*: 1 (QUANTITY_DIFFERS)

IP-12 BK-R201 (Invoiced quantity versus shipped quantity): A 10 | B 9
Verification: PASS, open items (15/15 checks)
Ref 9fbae985e74c
```

544 characters. Verification: PASS_WITH_OPEN_ITEMS (15 of 15 checks passed, 1 open items). Digest: `7b2254d55e773d91b4e2247d3368367a8c624332bb19bdc80678e2fc88ca3f4b`

Reproduce: `python -m adi preview pdf --demo --detail detailed`

### PDF document comparison, Arabic, summary

Same verified result, Arabic labels.

```text
*Globiq | مقارنة المستندات*
نتيجة اختبار محلية وتوصية آلية فقط، وليست اعتمادًا أو حكمًا بالامتثال.
البيانات: بيانات اختبار تجريبية

*الزوج*: Invoice <-> Packing Slip (العلاقة بين المستندين أعلنها المختبِر ولم يتم التحقق منها)
*النتيجة*: عدم تطابق محتمل، يلزم مراجعة بشرية
*الفحوص*: 9 | مطابق 8 | غير مطابق 1 | للمراجعة 0
*الأسباب*: QUANTITY_DIFFERS
تلزم مراجعة بشرية: نعم
*بنود مفتوحة*: 1 (QUANTITY_DIFFERS)
التحقق: ناجح مع بنود مفتوحة (15/15 فحصًا)
المرجع 9fbae985e74c
```

469 characters. Verification: PASS_WITH_OPEN_ITEMS (15 of 15 checks passed, 1 open items). Digest: `18571190a2966368e7f030bf3daad0ca30956caf2af0138c8bacfc08f8b35c45`

Reproduce: `python -m adi preview pdf --demo --lang ar`

### PDF document comparison, clean match

Input: invoice `inv_base` vs packing slip `ps_base`. A match is stated only within the checked scope and still carries the no-approval line.

```text
*Globiq | Document Comparison*
Local test result, machine advice only. Not an approval or a compliance finding.
Data: synthetic test data

*Pair*: Invoice <-> Packing Slip (relationship declared by the tester, not verified)
*Result*: matched within the checked scope
*Checks*: 9 | match 9 | mismatch 0 | for review 0
Human review needed: no
*Open items*: none
Verification: PASS (15/15 checks)
Ref 3fbfa7e6dd4e
```

410 characters. Verification: PASS (15 of 15 checks passed, 0 open items). Digest: `8be7ddb22946d09fa387682ce94e9090393d82ae326658f5e1370a0f21b50129`

Reproduce: `python -m adi preview pdf --report adi/fixtures/pdf_report_matched.json --data-class synthetic`

### PDF document comparison, refused document

Input: a bundled non-trade PDF paired with a purchase order. The agent refuses to compare; the message says so and states no result, checks or review flag.

```text
*Globiq | Document Comparison*
Local test result, machine advice only. Not an approval or a compliance finding.
Data: synthetic test data

*No comparison was produced*: DOCUMENT_NOT_PROCESSED
Verification: PASS, open items (7/7 checks)
Ref 3a216a987065
```

252 characters. Verification: PASS_WITH_OPEN_ITEMS (7 of 7 checks passed, 1 open items). Digest: `2f2339e9ecfe001185b601a060401b9934c65d372c2e8a67f07305143c32713c`

Reproduce: `python -m adi preview pdf --report adi/fixtures/pdf_report_refused_document.json --data-class synthetic`

### PDF document comparison, unsupported pair

Input: a purchase order paired with an invoice, a combination the agent does not support.

```text
*Globiq | Document Comparison*
Local test result, machine advice only. Not an approval or a compliance finding.
Data: synthetic test data

*No comparison was produced*: PAIR_NOT_CONFIGURED
Verification: PASS, open items (7/7 checks)
Ref 9008b59b60c0
```

249 characters. Verification: PASS_WITH_OPEN_ITEMS (7 of 7 checks passed, 1 open items). Digest: `04666c1836ea105a8d72772416a4e80acdc4aa4d04e44e4bade1d24f7478cf0e`

Reproduce: `python -m adi preview pdf --report adi/fixtures/pdf_report_unsupported_pair.json --data-class synthetic`

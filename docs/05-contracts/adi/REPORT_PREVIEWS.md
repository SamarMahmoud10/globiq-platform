# Report previews (generated from the code, synthetic data)

Produced by running the formatters on the synthetic inputs; nothing was sent anywhere. Every number comes from the structured result, never from a template. WhatsApp renders `*text*` as bold.

The Excel inputs mimic the SHAPE of the case observed by hand (many identical items, two quantity differences, two amount differences, a total of 52 in a three-decimal currency). They are **not** the real workbooks, and matching the shape proves nothing about the real case; see [ACCEPTANCE_AND_LIMITATIONS.md](ACCEPTANCE_AND_LIMITATIONS.md).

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
Recorded differences between the two workbooks, not confirmed losses. Positive and negative are not netted.
*Open for review*: none
Verification: PASS (18/18 checks; evidence 24/24)
Ref a4c3b0165d91
```

565 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `12feafb9ff3460dbe1495e6d46485a633a172741554f0e61d22c909515283b14`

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
Recorded differences between the two workbooks, not confirmed losses. Positive and negative are not netted.
*Open for review*: none

XF-0003 Amount REG-0005: A 18.750 | B 49.000 | +30.250
XF-0004 Amount REG-0006: A 20.000 | B 41.750 | +21.750
XF-0001 Qty REG-0003: A 13 | B 15 | +2
XF-0002 Qty REG-0004: A 14 | B 13 | -1
Verification: PASS (18/18 checks; evidence 24/24)
Ref a4c3b0165d91
```

754 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `f5bd662a3a022c93ac3dcce704ca10fc6b005c16d0def186fbc6f18549277852`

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
فروقات مسجّلة بين الملفين وليست خسائر مؤكدة. لا يتم جمع الفروقات الموجبة والسالبة معًا.
*بحاجة إلى مراجعة*: لا يوجد
التحقق: ناجح (18/18 فحصًا؛ الأدلة 24/24)
المرجع a4c3b0165d91
```

544 characters. Verification: PASS (18 of 18 checks passed, 0 open items). Digest: `8f3e5bca9b2c178240f4276dccd816f16e757a19c63694b02141bc05f0354b8c`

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
Verification: PASS, open items (13/13 checks)
Ref 9fbae985e74c
```

473 characters. Verification: PASS_WITH_OPEN_ITEMS (13 of 13 checks passed, 1 open items). Digest: `0234fab906f165adfc5490b10516ec13190ca5a0987e378ea64f96b50883603e`

### PDF document comparison, English, detailed

Same input; non-matching findings with the two compared values.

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

IP-12 BK-R201 (Invoiced quantity versus shipped quanti…): A 10 | B 9
Verification: PASS, open items (13/13 checks)
Ref 9fbae985e74c
```

543 characters. Verification: PASS_WITH_OPEN_ITEMS (13 of 13 checks passed, 1 open items). Digest: `dbaa3e89df7754db171fb18bbde41451d7ab4b96ebde7980366b1289d2889418`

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
التحقق: ناجح مع بنود مفتوحة (13/13 فحصًا)
المرجع 9fbae985e74c
```

469 characters. Verification: PASS_WITH_OPEN_ITEMS (13 of 13 checks passed, 1 open items). Digest: `157b46dedbc0f9fedad1377c5a93054425b68edc64015b55716f3281167fa2c6`

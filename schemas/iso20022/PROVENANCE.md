# ISO 20022 XSD provenance

These are the official ISO 20022 message schemas for the eight message versions
pinned by Project Agora. They were downloaded **unchanged** from iso20022.org on
**2026-12-19 (UTC)** using `scripts/fetch_iso_schemas.sh`.

- Every download returned **HTTP 200**.
- Files were saved byte-for-byte with no re-serialization or hand edits.
- No download failed; all eight schemas are present.
- Tests compile and use these local files only. No network access is used at
  test time.
- `scripts/fetch_iso_schemas.sh` re-downloads each file and refuses to replace a
  local schema if the HTTP status is not 200 or the SHA-256 does not match the
  digest recorded below.

| Message version | Local file | Official source URL | Retrieved (UTC) | Bytes | SHA-256 |
| --- | --- | --- | --- | ---: | --- |
| `pain.001.001.09` | `pain.001.001.09.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pain/schemas/pain.001.001.09.xsd | 2026-12-19 | 56918 | `de038b373e47b0077b1832ddd81f4b2f1eb25d35721f62da1e38b7f5a09fda24` |
| `pain.002.001.10` | `pain.002.001.10.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pain/schemas/pain.002.001.10.xsd | 2026-12-19 | 60839 | `2f9f8d0e9891fa9f31ccf0576397afe501614384d688ae6e43ba694b3d24b0cf` |
| `pacs.008.001.08` | `pacs.008.001.08.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pacs/schemas/pacs.008.001.08.xsd | 2026-12-19 | 58040 | `cf048155f70cacd03f1f1dfadf66cba8752be93c249c267351782fd6adb023f7` |
| `pacs.009.001.08` | `pacs.009.001.08.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pacs/schemas/pacs.009.001.08.xsd | 2026-12-19 | 57089 | `2f695939eb9be156bf2f14a26fbeb0f3bead73037fb03fd219ad14ceb19905ec` |
| `pacs.002.001.10` | `pacs.002.001.10.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pacs/schemas/pacs.002.001.10.xsd | 2026-12-19 | 58000 | `d14da6304db5178b1afc7d8ed6cc6073e6e1a143fc79d9ba66d3246d4a654e90` |
| `pacs.004.001.09` | `pacs.004.001.09.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pacs/schemas/pacs.004.001.09.xsd | 2026-12-19 | 62278 | `e2b13023bed19429bd8347ed9e13d31e6dec33fa4a8ef07dd03138d5442826b9` |
| `pacs.028.001.03` | `pacs.028.001.03.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/pacs/schemas/pacs.028.001.03.xsd | 2026-12-19 | 54923 | `b683ae636887af4ff9d71e05b95e9a27aa54b96b4cb6d1858adc2e8d23b17499` |
| `camt.053.001.08` | `camt.053.001.08.xsd` | https://www.iso20022.org/sites/default/files/documents/messages/camt/schemas/camt.053.001.08.xsd | 2026-12-19 | 106100 | `338e9cb0c9989b5181802a7b773eece070d6815fc9d6483ac0579117bc24ccba` |

Each XSD declares the matching target namespace
`urn:iso:std:iso:20022:tech:xsd:<message version>`.

The official ISO 20022 schemas remain subject to ISO's terms of use. The
Project Agora default *business* checks live in `agora/iso20022.py` and are
explicitly synthetic; they are not part of these official schemas.

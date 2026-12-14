# Follow-up on missing source passages

The new bounded retrieval program answered **56 of 196** independent questions correctly. Its archived parent answered **70**. Both abstained correctly on all 56 unsupported questions. The new candidate also abstained on **all 140 answerable questions**, losing 14 correct citations without gaining any. It failed the preregistered improvement gate. It should be archived.

## Design

This was a separate CPU experiment after the original six Qwen campaigns. One researcher froze one new implementation using the previously approved retrieval instructions. A second researcher authored and sealed the fictional evaluation panel without seeing the candidate. The candidate author first accessed the new questions and outcomes after registration. The two prior studies' disclosed failures supplied the development evidence.

The candidate inherited graph and heading weights from archived Qwen finalist 4 and a corpus-association weight from finalist 44. It gave query terms and literal matches more weight, reduced the date-line bonus, raised minimum evidence coverage and changed its ordered pipeline to check identifiers, prioritize exact evidence, rank dates within equal support and abstain on ties. None of the original 114 recorded sources had this exact implementation. Each candidate and comparator ran in three fresh restricted CPU worker lifetimes against the same 28 fictional case families. The trial used no model calls and had zero API cost.

| Frozen source | Grounded answers / 140 | False answers / 56 | Overall correct / 196 | Median of three query p95s |
|---|---:|---:|---:|---:|
| Literal baseline | 0 | 0 | 56 | 0.101 ms |
| Archived graph parent, variant 4 | 14 | 0 | 70 | 0.280 ms |
| Archived conservative finalist, variant 44 | 0 | 0 | 56 | 0.784 ms |
| New composition | 0 | 0 | 56 | 0.743 ms |

The paired change versus the parent was **−7.14 percentage points**, with a descriptive family-bootstrap 95% interval from **−9.69 to −4.59**. All 14 lost answers were correctly attributed machine-authored catalog passages. All output structures were valid, and every query returned exactly the same judgments across all three passes. The candidate met the bounded lookup-latency allowance of parent p95 plus 0.50 ms. The study had one independent synthetic setting and measured retrieval only.

## A representational limit

A second, isolated test froze a six-note counterexample. The “Navir” index gives a resupply-contact pointer to “Pelag.” “Pelag” links to “Ledger U,” whose only answer line is “Tavi Arlen.” A similar separate index resolves to a different person. A direct query for the correct person's name found Ledger U inside each approved worker.

For the question “Navir resupply contact,” the target document has no matching local word or alias. Its only incoming heading is “Pelag,” which also has no query word. Both edges consist of bare wiki links, so the existing corpus-association method has no link-description words to learn. Four real restricted-worker probes covered both states of the link-postings option and both states of corpus expansion. None ever included Ledger U among its three returned documents. The literal baseline also missed it.

The pinned interpreter starts from a union of postings, then ranks or discards members. A weight change cannot admit a document missing from that union. This construction explains exactly why repeating the existing search can never solve this particular two-link request. It does not establish a cause for every failure in the 196-question panel.

## Smallest implementation for future review

The supplied `tools/genesis_followup_unique_leaf.py.txt` is inert source text. The proposed helper accepts an independently established, field-specific anchor, follows up to two unique visible wiki references, and emits one terminal note, its one unambiguous content line, and the terminal note's provenance. A cycle, an ambiguous title, competing links, an excluded note, an explicitly superseded record, or competing answer lines produces an empty result. The proposal needs reviewed anchor selection and date/version conflict handling before it can address broader questions. It has never been imported or executed.

An independent code review, a new worker projection fingerprint and a fresh unseen panel are required to test that helper. Useful acceptance cases include single and two-hop chains, a fork, cycles, duplicate titles, a sealed target, explicit supersession, conflicting terminal statements and correct authorship at the terminal note. A complete retrieval cycle should separately grade record identification, operative passage citation and warranted abstention.

## Audit trail

The directory `state/genesis-overnight/20261119/evidence/followup/` contains both registrations, the independently supplied panel, per-query outcomes, the evaluated scripts, the two-link witness and the unexecuted source draft. The historical Qwen database was opened in read-only mode.

| Pin | SHA-256 |
|---|---|
| Candidate and analysis contract | `589db0833e18c6799ed7fbf04cba987e4e95d863bd207aef31e2b92211f35bb9` |
| New validated retrieval program | `3ddd078575c846c8a77f283eb2e785e8b7e0d7be1a37b87197b656b531d27ee8` |
| Independent panel payload | `e1020919fd252d8e040bb2c387ac905a56da7962b3c90322dfffe8ae6d9ec7a0` |

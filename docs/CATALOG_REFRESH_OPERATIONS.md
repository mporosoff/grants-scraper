# Daily catalog refresh operations

The catalog release workflow requests starts at 10:17, 14:17, 18:17, and 22:17 UTC. GitHub may delay or drop a scheduled event; these are retry opportunities, not four paid refreshes.

A daily window begins at 10:17 UTC. Before that time, the previous window remains active. A scheduled run skips generation only after authenticating the current candidate, its completed publication and live-verification evidence, and its catalog source `generated_at` within that window. Pipeline, assembly, and verification times do not advance source freshness.

The existing coordinated release lock serializes refresh, publication, and live checks. A retained unfinished candidate is recovered with its original artifact and spending owner. An unchanged failed validation is reported without repeating its complete gate. A reservation without a candidate never authorizes a replacement allowance. The narrow automatic source-retry route below can resume a proved zero-provider transport stop; other incomplete owners remain held for diagnosis and recovery of that logical run.

Daily reporting distinguishes an already-current catalog, work due, recovery, and a hold. Publishing an older candidate does not satisfy the daily freshness check. Incomplete scheduled refreshes update the existing release incident. Email delivery depends on GitHub notification settings. If GitHub delivers none of the scheduled events, no Actions-based check can run or send an incident during that gap.

Team generation remains controlled separately by `config/offline_ai.json`; the schedule does not enable it or change any provider spending limit.

## December 3 non-production submission-test hold

Run `47107911163`, attempt 1, collected and persisted candidate
`2231c888e1ae3769c59187702d834e9cbe36fe334f97e0879912c7b2e8181cbb`.
Its source clock is `2026-12-03T12:44:01.421876Z`; generation and the original
validation used protected commit `8617b0ed5a500f25c4c2996ee83df731d4db3e6f`.
The seven original gates passed, but publication review #443 rejected Grants.gov
record `364331`, number `2028ENDTOENDTEST`. Its title identifies a test of the
grant-submission process, while its description copies legitimate NEA funding
text. The earlier agency/description-only exclusion missed it. Publication
stopped before Worker changes, provider smokes, merge, or Pages deployment.

The source classifier recognizes explicit non-production submission-test
identities as well as the existing test-agency and do-not-apply evidence. It
does not use generic scientific testing, testbed, or demonstration keywords.
The publication gate independently rejects a flagged canonical record even if
it came from retained or merged data rather than the XML admission path.

The existing protected `catalog-source-recovery` selector accepts this exact
candidate and `candidate_run=47107911163`. Omit validation/publication selectors
and keep qualification and final integration false. A finite, evidence-pinned
withdrawal removes only this unpublished test record and its derived entries.
The selector binds the original source inputs and the exact repaired builder
and classifier fingerprints; unchanged, reverted, or later different source
semantics cannot reuse this recovery identity.
It preserves all other records, source/evidence clocks, original generation
identity, completed scientific work, and original spending. Do not retry the
old publication bytes or start a replacement generation allowance.

The original ledger owns six completed vector requests costing 5,872 microUSD.
The recovery selects the unchanged, ordered native vector rows for the retained
1,373 passages from the original 1,374; it retains the original canaries,
model-space identity, and vector-generation receipt. It performs no new source,
document, team, or embedding requests. Compatibility must retain the package
actually published before this rejected candidate. Persist the complete child,
then obtain new exact-child validation, review, protected publication, and live
verification. The rejected parent's finding remains valid until a verified
replacement supersedes it.

The stale catalog also reflects delayed schedule delivery. GitHub reported
[an Actions/Webhooks incident on December 2](https://www.githubstatus.com/incidents/121bhnw0ptrb)
with unprocessed workflow-triggering events. That report does not establish
which individual catalog cron event was lost. The independent catalog watcher
correctly retained the freshness incident; HTTP availability alone does not
establish source freshness. Confirm the repaired source identity and cleared
incident clocks at the first natural hourly observation after publication.

## Recovery before a complete source catalog exists

A scheduled planner can queue recovery only after authenticating the original
failed generation job, every completed attempt, paired spending reservations and
state, and the exact source failure. The ledger must contain no provider requests
or events; no source stage, candidate, enrichment or document/team/vector output
may have completed. Source, team and semantic inputs and the generation job
contract must still match protected main. A changed source implementation needs
an operator's retry of the original plan job and its dependents so the new plan
selects the repaired protected code.

The separate `recover-generation.yml` workflow starts after the queueing release
has completed and released the coordinated lock. It reauthenticates the queue and
owner, saves durable intent and request artifacts, and submits one retry of the
exact failed generation job. There are at most two automatic requests per owner.
Missing evidence, an uncertain acknowledgement, provider work, changed inputs or
an already completed candidate prevent another request. The same logical ledger
and original allowance survive every admitted retry. Queuing a retry does not
claim freshness or close the release incident.

Do not rerun the retry executor itself: it rejects later attempts so a lost
acknowledgement cannot produce another request. Diagnose and resume the original
release owner through its authenticated checkpoints instead.

Grants.gov collection verifies HTTPS certificates and hostnames. Its scoped
transport supplies the missing public issuer certificate while requiring the
chain to terminate at an existing trusted root. Transient GET failures receive
bounded retries; archives are replaced only after a complete stream. Terminal
transport diagnostics distinguish incomplete collection from completed work.

The November 19, 2026 failure was a certificate verification error. Subsequent
inspection found Grants.gov serving a new leaf certificate without its required
HydrantID intermediate. Run `44593967977`, attempt 1, failed verification
before collection or any paid request. Seven later scheduled runs preserved its
reservation and held. The previous release audit had proved the retained
candidate, publication and same-day monitoring; it had not exercised the next
daily source handshake or unattended recovery from this early stop. Regression
coverage now exercises the downloader failure boundary and the original-owner
retry admission and dispatch boundaries.

The resumed attempt 2 passed collection and document extraction, then the link
checker reported 142 of 150 links broken. Its separate Grants.gov caller still
failed on the incomplete server chain. Its per-URL session now uses the same scoped
verified Grants.gov profile, including redirects, while retaining public-target
checks, HEAD/range-GET handling, confirmed-missing annotations and the systemic
failure threshold. The supported Grants.gov HTTP caller family was inspected
before this follow-up repair.

Attempt 2 retained the original zero-request ledger and complete public document
and subtopic checkpoint, but no complete catalog/source/enrichment output or
candidate. A retry restores those extraction inputs and original accounting.
Collection must run again when no complete safe source output survives; its new
source clock and generation SHA must remain truthful. Never infer retained
catalog bytes from a successful step, a source summary, or document cache alone.

Artifact IDs are opaque identities. Within an original generation run, choose
the greatest authenticated prior attempt and require its exact reservation/state
pair. Across task owners and release receipts, use the original authenticated
creation timestamp; the backup upload time does not order the original work.
Missing, conflicting or ambiguous newest evidence cannot revive an older ledger
or passing receipt. The November 23 native artifacts demonstrate why: attempt 3's
reservation ID was lower than attempt 2's even though it was created later.

## Retained source-topic correction

The protected manual `topic-area-revalidation` stage takes one exact native
`candidate_run` and `candidate_id`. It uses the existing modern continuation
framework and the parent's original logical allowance. It compares the original
protected source classifier with the repaired classifier against retained title,
description and funding-category inputs, and adds only newly supported topics.
All scientific facts, source/evidence clocks, document caches, team decisions and
original generation identity remain retained. Existing inline source-topic
baselines are updated only to match those same topic additions.

Facets, lexical indexes, complete managed feeds and the affected current change
snapshots are rebuilt; historical and closure events remain retained. This
projection requires the existing exact corpus and native vector bytes and allows
no appended provider requests. A corpus mismatch stops before provider dispatch.
The derived child is persisted before ordinary gates, exact-head review and
protected publication. Failed later stages resume that exact child.

November 23 publication review stopped candidate
`f6f896f6ebef0e0562b5c51e5536c26e39d1549e6b92e5c538cf5973d6cdc9a6`
before serving changes. Four HIV clinical-network notices lost their topics when
shorter posted summaries replaced their forecasts. Whole-word HIV classification
also repairs the same missing infectious-disease label on related retained
records, while generic uses of "aids" remain unrelated. This is a deterministic
projection repair; it does not claim another source collection.

## November 24 prerequisite review hold

Run `45483444447` persisted candidate
`9d7a00cada36b495e2633b9c1de2ab55409bcbff95e6a3ff1e3d2caf44ab4ab1`
and passed its seven gates. Publication PR #436 then received a terminal finding:
NASA E.3 exposed the March 19, 2027 full-proposal deadline without making the
mandatory January 8 Step-1 deadline actionable. Publication stopped before any
serving mutation. Eleven later refreshes held that rejected candidate; they did
not repeat collection or provider work. Source-transport recovery correctly
declined to retry a terminal data-review finding.

The affected source family includes explicit NASA Step-1 and mandatory-NOI
prerequisites in official synopses, and labeled preliminary dates in NASA's
Table 3. Preserve the full-proposal close date and the source citations. A bare
Step-1 label establishes a dated stage, but not that it is mandatory; keep its
obligation unknown unless the source explicitly establishes it. A passed
mandatory gate must qualify access for new proposers instead of displaying the
later full-proposal date as unrestricted. An ordinary Phase-1-only call or a
section heading is not evidence of a preliminary submission.

On November 30 the retained source clock is six days old. Keep its immutable
candidate, original ledger, and receipts for reproduction. After the bounded
source-parser repair passes exact-head review and protected merge, the current
daily source window requires a normal protected `generate` run. Preserve valid
native document, structure, team, and vector caches under their existing input
contracts. The November 24 ledger is not reset or relabeled, and a correction
audit timestamp cannot establish a November 30 source collection. Close the
rejected parent only after its replacement has passed review, publication, and
exact live verification; require the natural freshness monitor to observe the
replacement before calling the incident recovered.

The November 30 fresh run `46519787427` then persisted and validated candidate
`8f476a045623a652f802bbdeb0f80d2ab0db197dcac710123c6c5ef54f1c875c`.
Its full NASA population audit confirmed the original seven repairs, but found
three additional mandatory-NOI defects in A.14, A.16, and A.18. The acronym-only
audit had missed full-word Notices of Intent, a revised full-proposal date, and
an older undated briefing marker. Publication was cancelled during checkout;
review creation, serving changes, provider smokes, merge, and Pages never ran.

Use the existing exact `submission-revalidation` continuation for that current
candidate. Its original November 30 source/evidence clocks, six vector requests,
and spending owner remain authoritative. Add only preliminary events established
by the same record's explicit NASA source clauses, preserving its official full
deadline and all existing facts. The administrative projection checks both its
in-memory and serialized records against the source-derived schedule and retains
strict membership/citation checks for other records. It rebuilds the derived
indexes, feeds, and affected current change snapshots, leaving historical and
closure snapshots unchanged. Reuse the complete corpus and vector bytes when
their existing compatibility proof passes; do not collect or embed again merely
because this later interpretation audit held publication.

## Independent public freshness check

The Alerts Worker observes the public Pages marker, publication receipt, and exact catalog metadata once per hour on its existing Cloudflare retry schedule. Its read-only `/catalog-health` endpoint reports public publication availability, source freshness, and the age of the observation independently of Alerts delivery health. The source clock must fall in the current day's 10:17 UTC window by 6 p.m. Eastern. Before 6 p.m. the previous daily window is acceptable.

The watcher records the first observation of each ongoing availability or freshness problem and emits one structured Worker log event when it opens. Freshness remains unresolved during a failed publication probe. A confirmed recovery clears the incident, and duplicate or out-of-order observations cannot reopen it. The endpoint returns HTTP 503 for an unverified, stale, or overdue observation. Its response contains only public release identifiers, source time, and record count.

Deploy this check through the existing protected Alerts release. The first cron observation will populate the endpoint. It uses the additive `0008_catalog_watch.sql` migration and the existing Alerts database binding. A monitoring service can check the endpoint independently and group notifications by `publication_problem_since` or `stale_since`. Source coverage exceptions continue to be reported by the catalog workflow.

## September 28, 2026 incident

At 17:37 UTC, GitHub had created no September 28 repository workflow runs despite the active 10:17 UTC schedule. The public catalog and current main agreed on the September 27 source timestamp. Cache-busted reads and exact public asset hashes ruled out a stale browser/CDN copy. Previous daily events had arrived several hours late. GitHub reported no current Actions outage; the exact provider-side reason for this missing event was not established.

## Notice-processing time limits

The September 28 scheduled run reached the 75-minute generation cutoff inside notice extraction, before any provider request or candidate was produced. Its retained accounting recorded zero charges. The document wrapper now enforces the existing `max_seconds` budget, reserves time to save results, and limits each parsing/projection unit. Progress reports identify the phase and opportunity ID without logging source text or prompts.

Timed-out work remains explicitly incomplete. It cannot advance source-check timestamps or publish unchecked derived facts or subtopics. Any deadline-exhausted or deferred work blocks vector generation, candidate creation, and the independent publication gate. The completion marker clears only after the full document phase passes existing health checks. Completed evidence checkpoints remain local to the runner; they do not survive a failed runner teardown. The generation run retains its original spending identity and exact-response cache for recovery.

Before retrying, retain the original artifact ZIPs and their authenticated metadata/digests. Use a partial retry: rerun the specific failed generation job when the selected code is unchanged, or rerun the specific plan job and its dependent jobs when main contains a required repair. Avoid rerunning all jobs: during this incident it removed the previous attempt's spending artifacts. Publication readiness is bound to that run's authenticated release-plan artifact, including an inherited earlier plan when only failed jobs are retried. The run's original event SHA does not necessarily identify the code selected by a later plan.

The retained progress log identified NSF CAREER 22-586 (339594): a nested heading expression took longer than the per-notice deadline to reject an uppercase sentence ending with a period. The replacement checks the same heading language in linear time. A bounded diagnostic of the same public notice completed in about 1.3 seconds without provider requests. The IARPA adapter also now sends its truthful source identity and text-format preferences explicitly through the shared downloader; its prior document-oriented request profile returned HTTP 403.


## Retained program-area correction

Use protected manual `stage=program-area-revalidation` with the exact original
native `candidate_run` and full `candidate_id` when a bounded document-extractor
repair must remove unsupported program-area signals from a persisted candidate.
The generic route authenticates the candidate, actual generation checkout,
original reservation and complete spending state. Only the extractor source
dependency may change; team and embedding-semantic inputs must remain exact.
Arbitrary derived candidates and mixed recovery selectors are rejected.

The `program-area-revalidation-modern-1` receipt records the original identity,
affected projection, retained output hashes, ledger and vector origin. Cached
citations are revalidated without collection, document retrieval/AI or team
generation. Only the three derived discoverability fields may change on a
record. Catalog facets/indexes, metadata and complete managed feeds are rebuilt;
scientific facts, deadlines, source/evidence clocks, historical change events,
source cache and team outputs remain retained. Official notice content is not
rewritten.

The original $2/300-request ledger continues with every prior request, charge
and response cache. Same-corpus/configuration/preprocessor proof plus the sealed
native asset retains all four vector outputs with zero new calls. A changed
corpus runs the existing budgeted production vector wrapper within that same
remaining allowance. No replacement allowance is allocated. The operation's
reservation is uploaded before any vector dispatch; its private state is retained
after partial work and after the complete child is persisted.

Resume from the newest authenticated paired checkpoint. A complete child is
restored byte-for-byte before any projection, vector or package work; downstream
failures use that child's exact validation/publication selectors. Missing or
conflicting checkpoint/accounting evidence holds rather than restarting work.
Runtime-only changes use named `reuse`; after a completed child, another extractor
correction consumes the same retained ledger in a new dispatch. Ordinary gates, review, Worker
provenance, protected merge, Pages and live verification still apply. See
[the route and receipt contract](program-area-revalidation.md).

### Historical September 28 compatibility

The replacement refresh `36480049073` completed source and document work, then
publication review found administrative language classified as program scope.
Its immutable parent is
`85954ae156ca45aea2b6bac4db500f747e9e64725c230716087b085817c0c1de`.
Do not rerun source collection or replace this candidate with an unrelated run.

The historical compatibility branch of `program-area-revalidation` accepts only that exact
`candidate_run` and `candidate_id`. It authenticates the parent artifact and its
original spend evidence, revalidates retained citation excerpts, and keeps the
original source/evidence timestamps and all team outputs. The correction audit
has its own timestamp; it does not claim a new source fetch.

Search passages include program-area labels. A changed corpus therefore needs
one coherent vector pass under the existing builder limits, separately from the
unchanged document-AI ledger. A durable reservation is uploaded before any vector
request. A completed vector checkpoint is uploaded before package assembly and
must be reused on retry. A reservation without a complete verified checkpoint
blocks another pass; a retry must never reset its allowance. No document or team
provider credentials are passed to this job.

The child manifest retains the original generation identity and records typed
`program_area_revalidation` provenance for the affected outputs. Ordinary
validation, exact-head review, protected merge, Pages publication and live
verification still apply. Source collection and ordinary reuse remain unchanged.
Automatic paid work is held while the protected catalog still records the known
old extractor fingerprint; publication of the corrected candidate clears that
specific hold and restores normal daily planning.

## Retained October 8 source correction

Run `36896442720`, attempt 4, retained candidate
`5801e4912b642ad70e4383b0f805adc95aad7d892b85f8b7638aeca958da85e6`.
Its publication was stopped before deployment: the new consolidated DOE portal
marks CMMA Topic Area 1 closed, and the completed publication review found an
NSF digest duplicate. The bounded NSF identity audit found four duplicate digest
entries and one stale-edition conflict. The reviewed evidence is in
`evaluation/catalog_source_withdrawals_20261008.json`. This exact parent is
quarantined by ordinary validation, materialization and publication.

The protected manual `catalog-source-recovery` stage accepts only that run and
candidate ID. It authenticates the candidate ZIP, all 69 retained spending-state
files and the original reservation against pinned GitHub artifact hashes. The
original logical document allowance remains $2/300 requests, with 66 requests
and $0.441023 charged, including the conservative unknown-usage reservation.
The correction stage receives no provider credentials and reserves no allowance.

The derived catalog withdraws exactly the six evidenced records, removes them
from fallback records, preserves all surviving record payloads and source clocks,
and rebuilds indices, counts, metadata, feeds and page references. Historical
source failures remain failures; the correction audit does not claim a complete
source refresh. Closed-call and duplicate-correction events retain prior history.

Search derivation requires the complete original corpus and asset to validate,
then proves the new corpus is the exact ordered surviving subset. It copies
original binary rows, retains canaries and `reuse_permitted=false`, and keeps the
original six-request/$0.005978 vector-build receipt unchanged. Separate typed
provenance records zero new calls and the 1,463 retained passages. The allowlist
keeps the actual previously published generation, never the rejected parent.
Any changed surviving passage fails closed rather than being relabeled or embedded.

The child retains original generation identity with `source_recovery` provenance.
Persist it before ordinary validation, exact-head review and protected publication.
Reruns restore that exact child. Restore the temporarily disabled release workflow
only after this guarded route has merged; dispatch the exact recovery selector,
then confirm publication and normal daily planning before SAM activation.

DOE collection uses the consolidated public `exchange.energy.gov/Default.aspx`
listing with explicit ARPA-E/CMEI partitions and unchanged source IDs. Its measured
complete response was 24,636,245 bytes; a DOE-only 32 MiB limit accommodates that
source without changing the shared 8 MiB limit. A truncated or structurally
incomplete response is never accepted as a complete snapshot. NSF digest identity
requires exact official edition links or a current-day program-guidelines receipt
within the existing shared 20-GET identity budget; supplied conflicting editions
are withheld, not silently rewritten.


## Retained October 12 identity correction

Normal refresh `38275115281`, attempt 1, completed candidate
`75e383c2a4fe48ece7ca2e1afc4fc0a0470dfe9f3133654da9b306aefa8c41ff`.
Its publication review found that NASA solicitation `NNH25ZDA001N-SSF`
changed from a native NASA ID to Grants.gov `364039` without retaining the
previous ID. The resulting new/removed events were false. The same temporal
identity audit found one lost, previously proven VPR alias on Grants.gov `363829`.

Normal source merge now receives the accepted previous catalog as identity-only
input. It carries aliases through a unique sponsor/full-solicitation transition
or the unchanged canonical Grants record, validates existing official identity
proof, and rejects conflicting owners or ambiguous scopes. It never copies
historical science, deadlines, source observations or document evidence. The
next refresh retains these aliases even after the old adapter snapshot is empty.

The protected manual `catalog-identity-correction` selector accepts only the
exact run and candidate above. It authenticates that candidate, its original
spending state and reservation, and the previously published `309e3932...`
candidate against pinned GitHub artifact digests. Only the two reviewed alias
additions and two false-event removals are allowed. All 1,274 records retain their
source timestamps; all 1,476 scientific search passages and vector bytes, team
outputs, and the original six-request/$0.006010 estimated vector receipt remain
unchanged. Document-AI spending remains zero of the existing $2/300 allowance.
The correction receives no provider credentials and creates no new allowance.

The rejected parent is quarantined. Persist the corrected child, then use normal
exact-byte validation, exact-head review, protected publication and live checks.
The existing unfinished-owner safeguard holds competing automatic generation;
the refresh workflow stays enabled. After publication, the child's original
generation identity retires this owner through the ordinary daily generation
floor. Verify same-day no-op and next-window generation using authenticated
publication/live evidence; a policy prediction is not proof of future cron delivery.


## Retained October 12 NYSERDA navigation correction

Publication review of the persisted identity-corrected candidate
`051d6844ea23709628b9c9209f4a947e309d2427928b0dc19e8ffb8eb8f3cfc4`
(run `38280685194`, attempt 1) found malformed NYSERDA links containing
`? SolicitationId=`. Shared URL validation had applied prose sentence spacing
to correct official URLs, inserting the space. A current public HTTP check confirmed that the encoded
space redirects to a login page, whereas `?SolicitationId=` opens the intended
OSWPON26-1 notice. The affected family contains 41 current catalog records.
URL validation now preserves query punctuation without applying prose sentence
formatting. Existing HTML/entity cleanup and HTTP(S) validation remain. Focused
adapter-to-catalog checks cover the notice, deadline and contact paths; old
malformed-URL link-health results cannot match the corrected address.

The protected manual `catalog-url-correction` selector accepts only that exact
parent and run, and unconditionally pins the exact before/after semantic parser
fingerprints. A later parser change, unchanged parser, or reversion cannot reuse
this correction selector to claim new generation. It authenticates the complete parent candidate and prior identity
receipt, reauthenticates the original generation's spending state/reservation,
and applies a pinned navigation and public-evidence projection. It corrects navigation fields in the
catalog, source cache and retained feed snapshots without creating new events or
changing event times. Historical document acquisition evidence, signatures and
link-health observations retain their original bytes; they are not relabeled as
successful fetches of corrected URLs. The next normal acquisition can measure
those URLs independently.

The child preserves the alias correction receipt separately, the original
source clock, all 1,476 scientific passages and vectors, scientific teams and all
spending. No provider credentials or replacement allowance enter this stage.
Exact-byte gates, review, protected publication and live verification remain
required. The rejected parent's owner is held until an authenticated protected
URL child completes publication; only its exact failed attempt and artifact
identity may then retire. Keep the normal workflow enabled throughout.

The first URL child `3912542572b1e8d85fd5165940597a830f2f9dc122c1887fb760019b0034892a`
(run `38286330702`, attempt 1) failed notice-projection validation before
publication. Thirty-nine corrected NYSERDA records still attached document
receipts acquired from the old login URLs. The v2 projection performs ordinary
source-change invalidation: it sets `document_evidence_status` to `source_changed`,
sets `document_evidence` to null, and removes the stale check time and two empty
derived lists. All other record fields and the original catalog/evidence clocks
remain exact. The two already-pending NYSERDA records stay unchanged. Historical
acquisition files, signatures, source-cache content apart from the pinned URL
repairs, and historical evidence remain intact. The package independently checks
these five permitted fields and requires the complete ordered corpus to match.

Use a fresh provider-free dispatch of the same selector from the retained
`051d` parent. Do not rerun the failed job to create a second candidate in the
same run: recovery would first restore the failed child, and multiple candidates
must remain ambiguous. The v2 receipt authenticates the complete failed `3912`
manifest, candidate and receipt ZIPs, original lineage and latest terminal
attempt. Both failed candidates are quarantined. Only after protected publication
of the exact corrected sibling may their two narrowly authenticated owners
retire; an unpublished or unrelated sibling, changed attempt, missing/expired
artifact, or new spend reservation retains the hold. The normal refresh workflow
stays enabled. Rehearse the existing no-fetch notice projection and full corpus
checks before requesting the next protected validation run.

The public evidence summary is projected from the corrected published records as
part of the same batch. All eight record-derived counters are checked against
the original and corrected records: current evidence changes from 705 to 666 and
review-queue items from 1,414 to 1,364; the other six counters stay exact. The
historical acquisition, failure, parser, subtopic, remaining-work and processing
metrics are not recomputed from a zero-fetch replay. In particular, two retained
failed acquisitions remain represented as failed in the published records.

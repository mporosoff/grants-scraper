"""Recover static feeds for the exact December 7 catalog after its date rollover."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile

from scripts.build_feeds import build_feeds, load_catalog
from tools import catalog_smoke_receipt as auth
from tools import release_candidate as c
from tools.catalog_publication_evidence import static_feed_findings


VERSION = 'catalog-source-recovery-20261210-feeds-v1'
PARENT = '92c61cf8d48107c24a4d7582ce303d769fe074567f057a1f50dcc21074941859'
RUN = 47948344144
ATTEMPT = 1
GENERATION_SHA = '023ea05a9a07ef573ea200e67a83bccc62262724'
MANIFEST_SHA = '102cfc716289d3e3f8a7e4139b75a56ee3a90af558ea5df2f7d0399d9080a74f'
PREDECESSOR = '353eccf0c66bba3c254b32aa5c950b24656ab75dc8f0381e63d1d94a2e0fb982'
LEDGER_SHA = '0a37b21adfd342987443a80cd5d24d1edca8f2d050bbea834edbfbed51f69179'
REQUESTS = 6
CHARGED = 5907
PRIOR_LEDGER = 'cb7cbcef8bbbcea746689abe6c9b22dc9bbd404cd5e1328072f23b0439d24867'
VECTOR_TOKENS = 295152
ARTIFACTS = {
    'candidate': (16118686308, 'candidate-' + PARENT,
        'd98404d2db0d3a63a697464444c6bb2fcc8d50c8e20b435a920e009ef9bc46dc'),
    'state': (16117697390, f'generation-spend-state-{RUN}-{ATTEMPT}',
        'b647f188d9bbcee3000565f738d21534f10af279604b742ec9e552da0a1b9f21'),
    'reservation': (16118630389, f'generation-spend-reservation-{RUN}-{ATTEMPT}',
        'a8dfd8e5b2a815c5479b18ed8d9fd4ab9b734b01aabfb32ef6ddb3c4d6ac6cdc'),
    'plan': (16118345751, f'release-plan-{ATTEMPT}',
        'a9fdf8976dc36491e94bc78cdddfc21fac302d1bec0bf88491a765a6936f582f'),
}
VALIDATION_RUN = 48170996926
VALIDATION_ATTEMPT = 1
VALIDATION_ARTIFACT = (16224400185, f'validation-{PARENT}-{VALIDATION_ATTEMPT}',
    'd5611f47bb670602030cb5b2f88f2b80201162277115acf2ed7210d339b5a752')
VALIDATION_FILES = {
    'failure.json': '8cc6913411d5a864432bf4f8f9770afe134bbbdb38531ec227701b392625a93e',
    'notice-projection.json': 'e8dd6d5e25c5dceb102088b8f93ba7bb838529b940be8e2f7a3e4fddf23c4666',
    'validation-report.json': 'e4548c2bf37aa8274bb76eb1cf48e84b5c128010222b024d5a8be7d4c15607ca',
}
VALIDATION_DAY = date(2026, 12, 8)
VALIDATION_RECORDS = 15
VALIDATION_ENTRIES = 37
VALIDATOR_SHA = 'ddae8c46e916f7f12d61c5f88b597d1460b2334afb19e6a0c4bb7106f2086c5b'
SOURCE_CLOCK = '2026-12-07T23:54:23.878227Z'
EVIDENCE_CLOCK = '2026-12-07T23:55:50.844269Z'
RECORD_COUNT = 1172
INPUT_HASHES = {
    'data/opportunities.js': '5a482c3ccaaebaf2b98b7b3c6911f47b92ca0679a2a23096ab630e01531e76fa',
    'feeds/changes.json': '2c4d369a5da70048afa5f79cb648ebf0fe654267381aaf76ce1acf86ac9842f5',
    'feeds/changes.xml': '10cdafd31e5390a944893520227c6815222baaea45bde7a318f672305702b523',
}
STATIC_ROOT_FILES = frozenset({'feeds/all.xml', 'feeds/index.json', 'feeds/index.html'})


def require(ok, reason):
    if not ok:
        raise ValueError('catalog_feed_recovery_' + reason)


def retained_catalog(parent):
    c.verify_files(parent, INPUT_HASHES)
    catalog = load_catalog(parent / 'data/opportunities.js')
    records = catalog['opportunities']
    require(catalog['generated_at'] == SOURCE_CLOCK
        and catalog['document_evidence_generated_at'] == EVIDENCE_CLOCK
        and len(records) == catalog['record_count'] == RECORD_COUNT
        and len({str(row['opportunity_id']) for row in records}) == RECORD_COUNT, 'retained_catalog')
    return catalog


def validate_failure(original, parent, reports):
    """Bind the failed gate to all unchanged parent bytes and reproduce it."""
    require({name: c.digest(raw) for name, raw in reports.items()} == VALIDATION_FILES,
        'exact_validation_files')
    require(original['candidate_id'] == PARENT and original['generation_sha'] == GENERATION_SHA,
        'exact_failed_candidate')
    receipt = auth.json_value(reports['validation-report.json'])
    failure = auth.json_value(reports['failure.json'])
    report = auth.json_value(reports['notice-projection.json'])
    gates = {name: 'failed' if name == 'notice-projection' else 'passed' for name in c.GATES}
    require(receipt['candidate_id'] == PARENT and receipt['generation_sha'] == GENERATION_SHA
        and receipt['validation_sha'] == GENERATION_SHA and receipt['gates'] == gates
        and receipt['identity']['candidate_id'] == PARENT
        and receipt['identity']['candidate_hashes'] == original['files']
        and receipt['production_mutated'] is False and receipt['next_retry_stage'] == 'validate'
        and failure['candidate_id'] == PARENT and failure['validation_sha'] == GENERATION_SHA
        and failure['stage'] == 'validate' and failure['next_retry_stage'] == 'validate'
        and failure['production_mutated'] is False, 'exact_failed_gate')
    audit_day = VALIDATION_DAY.isoformat()
    rows = report['changes']
    require(report['candidate_id'] == PARENT and report['schema_version'] == 2
        and report['validator'] == 'notice-projection-idempotence'
        and report['validator_version'] == 'notice-publication-9'
        and report['validator_sha256'] == VALIDATOR_SHA
        and report['audit_day'] == report['feed_audit_day'] == audit_day
        and report['publication_ready'] is False
        and report['source_requests'] == report['provider_requests'] == 0
        and report['changed_records'] == len({row['opportunity_id'] for row in rows}) == VALIDATION_RECORDS
        and len(rows) == VALIDATION_ENTRIES
        and all(row['reason'] == 'static_feed_entry_is_not_current'
            and row['currentness_reason'] == 'expired' for row in rows)
        and all(report['feed_recovery'][k] == v for k, v in {
            'candidate_id': PARENT, 'audit_day': audit_day, 'source_requests': 0, 'provider_requests': 0,
        }.items()), 'feed_age_only_failure')
    parent = Path(parent)
    catalog = retained_catalog(parent)
    require(static_feed_findings(catalog, parent / 'feeds', VALIDATION_DAY) == rows,
        'exact_failure_replay')
    return {'validation_sha': GENERATION_SHA, 'audit_day': audit_day, 'gates': gates,
        'expired_entries': len(rows), 'affected_record_ids': sorted({row['opportunity_id'] for row in rows}),
        'report_hashes': dict(VALIDATION_FILES), 'production_mutated': False}


def authenticate_failure(original, parent_files, *, api=auth.existing.api):
    run = auth.json_value(api(f'actions/runs/{VALIDATION_RUN}/attempts/{VALIDATION_ATTEMPT}'))
    require(run.get('id') == VALIDATION_RUN and run.get('run_attempt') == VALIDATION_ATTEMPT
        and run.get('head_sha') == GENERATION_SHA and run.get('head_branch') == 'main'
        and run.get('path') == auth.REFRESH and run.get('event') == 'schedule'
        and run.get('status') == 'completed' and run.get('conclusion') == 'failure', 'validation_run')
    identifier, name, digest = VALIDATION_ARTIFACT
    raw, _ = auth.authenticated_zip(identifier, name, run, 'sha256:' + digest, api=api)
    with tempfile.TemporaryDirectory(prefix='catalog-feed-failure-') as directory:
        root = Path(directory)
        auth.unpack_public(raw, root)
        reports = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}
    return {'run': VALIDATION_RUN, 'attempt': VALIDATION_ATTEMPT,
        'artifact': {'id': identifier, 'name': name, 'sha256': digest},
        **validate_failure(original, parent_files, reports)}


def projection(parent_files, audit_at):
    """Rebuild only disposable static feed projections at one exact UTC date."""
    parent = Path(parent_files)
    audit = datetime.fromisoformat(audit_at)
    require(audit.tzinfo is not None and audit.utcoffset() == timedelta(0)
        and VALIDATION_DAY <= audit.date() and audit <= datetime.now(timezone.utc), 'audit_clock')
    catalog = retained_catalog(parent)
    with tempfile.TemporaryDirectory(prefix='catalog-feed-projection-') as directory:
        root = Path(directory)
        feeds = root / 'feeds'
        feeds.mkdir()
        # Keep the original change feed in the index; never emit new change
        # events or change the canonical catalog's source or evidence clocks.
        history = (parent / 'feeds/changes.xml').read_bytes()
        (feeds / 'changes.xml').write_bytes(history)
        build_feeds(catalog, feeds, as_of=audit.date())
        require((feeds / 'changes.xml').read_bytes() == history, 'unchanged_change_history')
        require(not static_feed_findings(catalog, feeds, audit.date()), 'current_static_feeds')
        require(c.read_json(feeds / 'index.json')['generated_at']
            == c.read_json(parent / 'feeds/index.json')['generated_at'], 'unchanged_feed_source_clock')
        outputs = {p.relative_to(root).as_posix(): p.read_text(encoding='utf-8').encode()
            for p in feeds.rglob('*') if p.is_file() and p != feeds / 'changes.xml'}
    require(STATIC_ROOT_FILES <= outputs.keys()
        and all(c.FACET_FEED_NAME.fullmatch(name) for name in outputs.keys() - STATIC_ROOT_FILES),
        'static_outputs_only')
    return outputs, {'audit_day': audit.date().isoformat(), 'retained_record_count': RECORD_COUNT,
        'original_generated_at': SOURCE_CLOCK, 'original_document_evidence_generated_at': EVIDENCE_CLOCK,
        'retained_input_hashes': dict(INPUT_HASHES), 'source_requests': 0, 'provider_requests': 0}

"""Authenticate bounded release-attempt history without resetting any allowance."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

import yaml

from tools import release_candidate as candidate
from tools.fetch_release_artifact import run_artifacts

WORKFLOW = '.github/workflows/refresh-opportunities.yml'
MAX_ATTEMPTS = 10
MAX_JOB_PAGES = 10
KNOWN_JOBS = frozenset({'plan', 'sam-preflight', 'generate', 'assemble', 'catalog-correction',
    'catalog-reconcile', 'program-area-revalidation', 'catalog-source-recovery', 'catalog-access-correction',
    'catalog-identity-correction', 'catalog-url-correction', 'candidate', 'validate', 'publish', 'pages',
    'verify-live', 'closeout'})
PRODUCERS = frozenset({'generate', 'assemble', 'catalog-correction', 'catalog-reconcile',
    'program-area-revalidation', 'catalog-source-recovery', 'catalog-access-correction',
    'catalog-identity-correction', 'catalog-url-correction'})
DOWNSTREAM = frozenset({'plan', 'candidate', 'validate', 'publish', 'pages', 'verify-live', 'closeout'})
TERMINAL = frozenset({'success', 'failure', 'cancelled', 'skipped', 'neutral', 'timed_out',
                      'action_required', 'stale', 'startup_failure'})


def require(ok, reason):
    if not ok:
        raise ValueError('Release attempt history rejected: ' + reason)


def _trusted_meta(meta):
    require(isinstance(meta, dict) and type(meta.get('id')) is int and meta['id'] > 0
        and type(meta.get('run_attempt')) is int and 1 <= meta['run_attempt'] <= MAX_ATTEMPTS
        and meta.get('path') == WORKFLOW and meta.get('head_branch') == 'main'
        and meta.get('event') in ('push', 'schedule', 'workflow_dispatch')
        and isinstance(meta.get('head_sha'), str) and re.fullmatch('[a-f0-9]{40}', meta['head_sha']),
        'protected workflow/run identity')


def authenticate_attempt(repository, run_meta, attempt, *, api):
    """Return the original immutable attempt, separately from the latest run."""
    _trusted_meta(run_meta)
    require(type(attempt) is int and 1 <= attempt <= run_meta['run_attempt'], 'attempt bound')
    value = json.loads(api(f'actions/runs/{run_meta["id"]}/attempts/{attempt}'))
    _trusted_meta(value)
    require(value.get('run_attempt') == attempt and all(value.get(key) == run_meta.get(key)
        for key in ('id', 'path', 'head_branch', 'head_sha', 'event'))
        and value.get('status') == 'completed' and value.get('conclusion') in TERMINAL,
        'completed matching attempt metadata')
    return value


def workflow_job_names(head_sha):
    """Use exact protected workflow bytes, including finite reusable Pages names."""
    require(isinstance(head_sha, str) and re.fullmatch('[a-f0-9]{40}', head_sha), 'workflow SHA')
    workflow = yaml.safe_load(candidate.git(candidate.ROOT, 'show', head_sha + ':' + WORKFLOW))
    jobs = workflow.get('jobs') if isinstance(workflow, dict) else None
    require(isinstance(jobs, dict) and {'plan', 'generate', 'assemble', 'closeout'} <= set(jobs)
            and set(jobs) <= KNOWN_JOBS, 'known protected workflow job inventory')
    for name, job in jobs.items():
        require(isinstance(job, dict) and job.get('name', name) == name, 'declared job name')
        if 'uses' in job:
            require(name == 'pages' and job['uses'] == './.github/workflows/pages.yml', 'known reusable job')
            pages = yaml.safe_load(candidate.git(candidate.ROOT, 'show', head_sha + ':.github/workflows/pages.yml'))
            require(isinstance(pages, dict) and set(pages.get('jobs') or {}) == {'deploy'}
                    and pages['jobs']['deploy'].get('name', 'deploy') == 'deploy', 'known Pages expansion')
    return frozenset(jobs)


def _jobs(run_meta, attempt_meta, *, api, full):
    expected = workflow_job_names(attempt_meta['head_sha'])
    rows, count = [], None
    for page in range(1, MAX_JOB_PAGES + 1):
        value = json.loads(api(f'actions/runs/{run_meta["id"]}/attempts/{attempt_meta["run_attempt"]}/jobs?per_page=100&page={page}'))
        batch, total = value.get('jobs'), value.get('total_count')
        require(isinstance(batch, list) and len(batch) <= 100 and type(total) is int
                and 0 <= total <= 100 * MAX_JOB_PAGES and (count is None or count == total),
                'complete stable job pagination')
        count = total
        rows.extend(batch)
        require(len(rows) <= count, 'duplicate/inconsistent job pages')
        if len(rows) == count:
            break
        require(bool(batch), 'missing job page')
    else:
        raise ValueError('Release attempt history rejected: job pagination bound')
    require(len(rows) == count, 'complete attempt jobs')
    result, ids = {}, set()
    for job in rows:
        require(isinstance(job, dict), 'job object')
        raw_name = job.get('name')
        # GitHub emits "pages" when skipped and "pages / deploy" when called.
        name = 'pages' if raw_name == 'pages / deploy' and 'pages' in expected else raw_name
        require(name in expected and name not in result and type(job.get('id')) is int
                and job['id'] > 0 and job['id'] not in ids
                and job.get('run_id') == run_meta['id']
                and job.get('run_attempt') == attempt_meta['run_attempt']
                and job.get('head_sha') == run_meta['head_sha']
                and job.get('head_branch') == 'main'
                and job.get('status') == 'completed' and job.get('conclusion') in TERMINAL,
                'unknown, duplicate, active or mismatched job')
        result[name] = job
        ids.add(job['id'])
    require(not full or set(result) == expected, 'missing declared workflow jobs')
    require(bool(result) or attempt_meta['conclusion'] == 'cancelled', 'empty noncancelled attempt')
    return result


def _execution_time(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result if result.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def _execution_trace(job):
    steps = job.get('steps')
    if not isinstance(steps, list) or not 1 <= len(steps) <= 150:
        return None
    names, numbers = set(), set()
    for step in steps:
        if (not isinstance(step, dict) or not isinstance(step.get('name'), str)
                or not step['name'] or step['name'] in names
                or type(step.get('number')) is not int or step['number'] <= 0 or step['number'] in numbers
                or step.get('status') != 'completed' or step.get('conclusion') not in TERMINAL
                or not {'started_at', 'completed_at'} <= step.keys()):
            return None
        if step['conclusion'] != 'skipped' and (
                _execution_time(step['started_at']) is None or _execution_time(step['completed_at']) is None):
            return None
        names.add(step['name']); numbers.add(step['number'])
    return {key: job.get(key) for key in ('name', 'status', 'conclusion', 'started_at', 'completed_at', 'steps')}


def executed_jobs(repository, run_meta, attempt_meta, *, api, full=False):
    """Exclude only authenticated inherited producer/preflight executions.

    GitHub gives a cached upstream result a new job ID and run_attempt when a
    downstream job is rerun. Keep downstream results and the complete raw job
    reader intact; absence-of-new-work guards need the actual execution view.
    """
    jobs = _jobs(run_meta, attempt_meta, api=api, full=full)
    boundary = _execution_time(attempt_meta.get('run_started_at'))
    if attempt_meta['run_attempt'] == 1 or boundary is None:
        return jobs
    prior = {}
    result = dict(jobs)
    for name, job in jobs.items():
        if name in DOWNSTREAM or job['conclusion'] == 'skipped':
            continue
        started, completed, created = (_execution_time(job.get(key))
            for key in ('started_at', 'completed_at', 'created_at'))
        trace = _execution_trace(job)
        if (trace is None or started is None or completed is None or created is None
                or not started <= completed < boundary <= created):
            continue
        origins = []
        for number in range(1, attempt_meta['run_attempt']):
            if number not in prior:
                meta = authenticate_attempt(repository, run_meta, number, api=api)
                prior[number] = (meta, _jobs(run_meta, meta, api=api, full=False))
            meta, earlier = prior[number]
            old = earlier.get(name)
            begin, end = _execution_time(meta.get('run_started_at')), _execution_time(meta.get('updated_at'))
            original_created = _execution_time(old.get('created_at')) if old is not None else None
            if (old is not None and begin is not None and end is not None and original_created is not None
                    and begin <= original_created <= started <= completed <= end
                    and _execution_trace(old) == trace):
                origins.append((number, old['id']))
        if len(origins) == 1:
            del result[name]
    return result


def _inventory(repository, run_meta, artifacts, *, api):
    require(isinstance(artifacts, list), 'complete artifact inventory required')
    def identities(rows):
        result, ids = [], set()
        for item in rows:
            require(isinstance(item, dict) and type(item.get('id')) is int and item['id'] > 0
                    and item['id'] not in ids and isinstance(item.get('name'), str), 'artifact identity')
            ids.add(item['id'])
            result.append((item['id'], item['name'], item.get('digest'), item.get('expired'),
                           json.dumps(item.get('workflow_run'), sort_keys=True)))
        return sorted(result)
    expected = identities(artifacts)
    actual = run_artifacts(run_meta['id'], api, repository=repository)
    require(identities(actual) == expected, 'incomplete or changing native/archive artifact inventory')
    return expected


def require_cancelled_before_planning(repository, run_meta, artifacts, *, api):
    """Prove a first cancelled attempt never reached its lifecycle planner."""
    from tools import release_checkpoint_archive as archive

    _trusted_meta(run_meta)
    require(run_meta['run_attempt'] == 1 and run_meta.get('status') == 'completed'
            and run_meta.get('conclusion') == 'cancelled', 'first cancelled attempt required')
    require(isinstance(artifacts, list) and not artifacts, 'cancelled attempt retained artifacts')
    pagination = {}

    def read(path):
        raw = api(path)
        match = re.fullmatch(r'(actions/(?:runs/[1-9][0-9]*/)?artifacts)\?per_page=100&page=([1-9][0-9]*)', path)
        if match:
            value = json.loads(raw)
            rows, total = value.get('artifacts'), value.get('total_count')
            page = int(match[2])
            previous = pagination.get(match[1], (0, 0, total)) if page > 1 else (0, 0, total)
            require(isinstance(rows, list) and len(rows) <= 100 and all(isinstance(row, dict) for row in rows)
                    and type(total) is int and total >= 0
                    and previous[0] == page - 1 and previous[2] == total,
                    'complete stable cancellation artifact pagination')
            count = previous[1] + len(rows)
            require(count <= total and (len(rows) == 100 or count == total),
                    'complete cancellation artifact inventory')
            pagination[match[1]] = (page, count, total)
            # Even an expired independent checkpoint is evidence of earlier work,
            # not permission to treat an empty native listing as zero spending.
            require(not any((pin := archive.BACKUP_NAME.fullmatch(str(row.get('name', ''))))
                            and pin[1] == str(run_meta['id']) for row in rows),
                    'cancelled attempt has preserved checkpoint evidence')
        return raw

    attempt = authenticate_attempt(repository, run_meta, 1, api=read)
    require(attempt['conclusion'] == 'cancelled', 'attempt cancellation changed')
    inventory = _inventory(repository, run_meta, artifacts, api=read)
    require(not inventory, 'cancelled attempt retained artifacts')
    jobs = _jobs(run_meta, attempt, api=read, full=False)
    raw = candidate.git(candidate.ROOT, 'show', attempt['head_sha'] + ':' + WORKFLOW)
    proof = {'version': 'cancelled-before-planning-1', 'run_id': str(run_meta['id']),
        'run_attempt': 1, 'head_sha': attempt['head_sha'],
        'workflow_sha256': hashlib.sha256(raw.encode()).hexdigest(),
        'artifact_inventory_sha256': hashlib.sha256(candidate.encoded(inventory)).hexdigest(),
        'jobs': {name: {'id': job['id'], 'conclusion': job['conclusion']} for name, job in sorted(jobs.items())},
        'prior_allowance_reserved': False, 'prior_provider_dispatch': False}
    if not jobs:
        return proof | {'kind': 'queued'}

    return proof | _planning_stop(raw, jobs, during_resolution=False)


def _planning_stop(raw, jobs, *, during_resolution):
    """Distinguish an interrupted read-only resolver from a setup cancellation."""
    workflow = yaml.safe_load(raw)
    declared = workflow['jobs']
    require(set(jobs) == set(declared), 'missing declared workflow jobs before planning')
    require(PRODUCERS <= set(declared), 'complete producer dependency graph')
    for name in PRODUCERS | {'sam-preflight'}:
        needs = declared[name].get('needs')
        require('plan' in ([needs] if isinstance(needs, str) else needs or []),
                'producer is not gated by plan')
    plan = declared['plan']
    steps = plan.get('steps')
    require(isinstance(steps, list) and len(steps) == 5
            and steps[0].get('uses') == 'actions/checkout@v6'
            and steps[1].get('uses') == 'actions/setup-python@v6'
            and steps[2].get('run') == 'python -m pip install -r requirements.txt'
            and steps[3].get('id') == 'plan'
            and steps[3].get('run') == 'python -m tools.catalog_correction_release plan'
            and isinstance(steps[3].get('name'), str)
            and steps[4].get('uses') == 'actions/upload-artifact@v4'
            and steps[4].get('with', {}).get('name') == 'release-plan-${{ github.run_attempt }}'
            and plan.get('outputs', {}).get('stage') == '${{ steps.plan.outputs.stage }}'
            and not any('if' in step or 'continue-on-error' in step for step in steps)
            and 'secrets.' not in json.dumps(plan), 'known non-provider planning prefix')
    names = [step.get('name') or 'Run ' + step.get('uses', step.get('run', '')) for step in steps]
    require(len(set(names)) == len(names), 'unique declared planning steps')
    native = jobs['plan'].get('steps')
    require(jobs['plan']['conclusion'] in ('cancelled', 'failure') and isinstance(native, list)
            and 1 <= len(native) <= 20, 'native planning stop evidence')
    by_name, numbers = {}, set()
    allowed = set(names) | {'Set up job', 'Complete job', 'Post Run actions/checkout@v6'}
    if during_resolution:
        allowed.add('Post Run actions/setup-python@v6')
    for step in native:
        require(isinstance(step, dict) and step.get('name') in allowed and step['name'] not in by_name
                and type(step.get('number')) is int and step['number'] > 0 and step['number'] not in numbers
                and step.get('status') == 'completed' and step.get('conclusion') in TERMINAL,
                'complete unambiguous planning step evidence')
        by_name[step['name']] = step
        numbers.add(step['number'])
    require(all(name in by_name for name in names), 'missing planning step evidence')
    ordered = [by_name[name]['number'] for name in names]
    require(ordered == sorted(ordered) and by_name[names[4]]['conclusion'] == 'skipped',
            'unordered planning steps or plan upload started')
    if during_resolution:
        require(all(by_name[name]['conclusion'] == 'success' for name in names[:3])
                and by_name[names[3]]['conclusion'] == jobs['plan']['conclusion'],
                'missing failed or cancelled resolver')
    else:
        require(by_name[names[3]]['conclusion'] == 'skipped'
                and any(step['number'] < ordered[3] and step['conclusion'] in ('failure', 'cancelled')
                        for step in native), 'planner started or no preceding setup stop')
    for name, job in jobs.items():
        if name not in ('plan', 'closeout'):
            require(job['conclusion'] in ('cancelled', 'skipped') and job.get('steps') == [],
                    'generation or downstream work started before planning')

    closeout = declared['closeout']
    reports = closeout.get('steps')
    public_environment = {'RESULTS', 'REQUESTED_STAGE', 'REQUESTED_CANDIDATE_ID', 'REQUESTED_CANDIDATE_RUN',
                          'REQUESTED_RECEIPT_RUN', 'REQUESTED_PUBLICATION_RUN', 'REQUESTED_PUBLICATION_ATTEMPT'}
    require(closeout.get('if') == 'always()' and not closeout.get('env')
            and isinstance(reports, list) and len(reports) == 1
            and reports[0].get('name') == 'Report the exact lifecycle checkpoint and allowed retry'
            and reports[0].get('uses') == 'actions/github-script@v8' and 'run' not in reports[0]
            and set(reports[0].get('with', {})) == {'script'}
            and set(reports[0].get('env', {})) == public_environment
            and reports[0]['env']['RESULTS'] == '${{ toJSON(needs) }}'
            and all(value == '${{ inputs.' + name.removeprefix('REQUESTED_').lower() + ' }}'
                    for name, value in reports[0]['env'].items() if name != 'RESULTS')
            and 'secrets.' not in json.dumps(closeout), 'known reporting-only closeout')
    closeout_steps = jobs['closeout'].get('steps')
    require(isinstance(closeout_steps, list), 'native closeout step evidence')
    seen, numbers = set(), set()
    for step in closeout_steps:
        require(isinstance(step, dict) and step.get('name') in
                {'Set up job', reports[0]['name'], 'Complete job'} and step['name'] not in seen
                and type(step.get('number')) is int and step['number'] > 0 and step['number'] not in numbers
                and step.get('status') == 'completed' and step.get('conclusion') in TERMINAL,
                'unexpected closeout execution')
        seen.add(step['name']); numbers.add(step['number'])
    return {'kind': 'plan-resolution' if during_resolution else 'plan-setup',
            'plan_steps_sha256': hashlib.sha256(candidate.encoded(native)).hexdigest()}


def _resolver_stop(attempt, jobs, artifacts):
    """Require the complete original attempt, never inherited job placeholders."""
    require(attempt['event'] == 'schedule' and attempt['conclusion'] in ('failure', 'cancelled')
            and jobs.get('plan', {}).get('conclusion') == attempt['conclusion'],
            'expected interrupted scheduled planner')
    require(not any(item['name'].endswith(f"-{attempt['run_attempt']}") for item in artifacts),
            'interrupted planner has conflicting artifacts')
    raw = candidate.git(candidate.ROOT, 'show', attempt['head_sha'] + ':' + WORKFLOW)
    return _planning_stop(raw, jobs, during_resolution=True)


def require_empty_planning_history(repository, run_meta, *, api):
    """No archive or retry request is due when every attempt stopped in planning."""
    _trusted_meta(run_meta)
    require(run_meta.get('status') == 'completed', 'unfinished planning history')
    for number in range(1, run_meta['run_attempt'] + 1):
        attempt = authenticate_attempt(repository, run_meta, number, api=api)
        if number == run_meta['run_attempt']:
            require(attempt['conclusion'] == run_meta['conclusion'], 'planning conclusion changed')
        _resolver_stop(attempt, _jobs(run_meta, attempt, api=api, full=True), [])


def _failed_restore(prior, job, declared, index, by_name):
    """Prove the local preparation failed before the durable reservation.

    Job logs can be unavailable to an active rerun. The protected workflow
    and authenticated native steps identify the actual dispatch boundary.
    The caller also verifies every later step and the full artifact history.
    """
    restore, reserve = declared[index:index + 2]
    require(prior['event'] == 'schedule' and prior['conclusion'] == job['conclusion'] == 'failure'
            and index == 7 and declared[0].get('uses') == 'actions/checkout@v6'
            and declared[1].get('uses') == './.github/actions/release-setup'
            and [s.get('id') for s in declared[2:index]] == ['restore', 'download-sam-preflight',
                'rerun-sam-preflight', 'retain-rerun-sam-preflight', 'verify-sam-preflight']
            and 'secrets.' not in json.dumps(declared[:index + 2])
            and restore['name'] == 'Restore the logical spend checkpoint'
            and restore['run'].strip() == ('python -m tools.generation_spend_checkpoint --mode "$TEAM_MODE" '
                '--state "$RUNNER_TEMP/offline-${GITHUB_RUN_ID}" --reservation "$RUNNER_TEMP/spend-reservation.json"')
            and reserve.get('uses') == 'actions/upload-artifact@v4'
            and reserve.get('with', {}).get('name') == 'generation-spend-reservation-${{ github.run_id }}-${{ github.run_attempt }}'
            and reserve['with'].get('path') == '${{ runner.temp }}/spend-reservation.json'
            and reserve['with'].get('if-no-files-found') == 'error'
            and by_name[reserve['name']]['number'] == by_name[restore['name']]['number'] + 1,
            'unrecognized restore or reservation boundary')
    names = [s.get('name') or 'Run ' + s['uses'] for s in declared]
    cleanup = {'Post Run ./.github/actions/release-setup', 'Post Run actions/checkout@v6', 'Complete job'}
    ordered = [s['name'] for s in sorted(by_name.values(), key=lambda s: s['number']) if s['name'] not in cleanup]
    require(ordered == ['Set up job', *names]
            and all(by_name[name]['conclusion'] in ('success', 'skipped') for name in names[:index])
            and all(by_name[names[i]]['conclusion'] == 'success' for i in (0, 1, 2, index - 1))
            and by_name[reserve['name']]['conclusion'] == 'skipped',
            'incomplete failed restore evidence or reservation started')
    return {'restore_step_number': by_name[restore['name']]['number'],
            'workflow_steps_sha256': hashlib.sha256(candidate.encoded(declared)).hexdigest()}


def _generate_stopped_before_allocation(prior, job):
    """Authenticate a failed public/setup prefix, never an uncheckpointed dispatch."""
    require(job.get('conclusion') in ('failure', 'cancelled'), 'generate was not a pre-allocation stop')
    workflow = yaml.safe_load(candidate.git(candidate.ROOT, 'show', prior['head_sha'] + ':' + WORKFLOW))
    declared = workflow['jobs']['generate']['steps']
    allocation = [index for index, step in enumerate(declared)
                  if 'python -m tools.generation_spend_checkpoint' in step.get('run', '')]
    require(len(allocation) == 1 and allocation[0] >= 3, 'known generation allocation boundary')
    tail = declared[allocation[0]:]
    require(len(tail) >= 20 and all(isinstance(step.get('name'), str) for step in tail),
            'complete named allocation and generation steps')
    # These existing always() steps only report or upload already-existing files.
    # The independently authenticated artifact inventory must still contain no
    # allowance, private state, source output or candidate from any attempt.
    diagnostics = {'Preserve source refresh diagnostics after any outcome',
                   'Report automatic team coverage and remaining work',
                   'Retain linked task accounting and exact completed responses',
                   'Retain spend and completed safe stages after any outcome'}
    require(all('always()' in step.get('if', '') for step in tail if step['name'] in diagnostics),
            'known bounded public diagnostics')
    steps = job.get('steps')
    require(isinstance(steps, list) and 1 <= len(steps) <= 150, 'native pre-allocation step evidence')
    by_name, numbers = {}, set()
    for step in steps:
        require(isinstance(step, dict) and isinstance(step.get('name'), str)
                and step['name'] not in by_name and type(step.get('number')) is int
                and step['number'] > 0 and step['number'] not in numbers
                and step.get('status') == 'completed' and step.get('conclusion') in TERMINAL,
                'complete unambiguous native pre-allocation steps')
        by_name[step['name']] = step
        numbers.add(step['number'])
    require(all(step['name'] in by_name for step in tail), 'missing allocation or generation step evidence')
    evidence = {}
    if by_name[tail[0]['name']]['conclusion'] == 'failure':
        evidence = _failed_restore(prior, job, declared, allocation[0], by_name)
        tail = tail[1:]
    require(all(by_name[step['name']]['conclusion'] == 'skipped'
                for step in tail if step['name'] not in diagnostics),
            'allocation, source or provider work started')
    boundary = by_name[tail[0]['name']]['number']
    require(all(by_name[step['name']]['number'] >= boundary for step in tail)
            and any(step['number'] < boundary and step['conclusion'] in ('failure', 'cancelled')
                    for step in steps), 'failure did not precede allocation')
    return {**evidence, 'job_id': job['id'], 'allocation_step_number': boundary,
            'native_steps_sha256': hashlib.sha256(candidate.encoded(steps)).hexdigest()}


def require_preflight_only_before_allocation(repository, run_meta, current_attempt, artifacts, *, api):
    """Prove the first reservation follows only planning or preflight stops."""
    _trusted_meta(run_meta)
    require(type(current_attempt) is int and 1 < current_attempt == run_meta['run_attempt'] <= MAX_ATTEMPTS
            and run_meta.get('status') == 'in_progress', 'current first-allocation attempt')
    inventory = _inventory(repository, run_meta, artifacts, api=api)
    require(len({item['name'] for item in artifacts}) == len(artifacts), 'conflicting preflight artifact names')
    for artifact in artifacts:
        name = artifact['name']
        match = re.fullmatch(r'release-plan-([1-9][0-9]*)|sam-preflight-' + str(run_meta['id']) + r'-([1-9][0-9]*)', name)
        require(match is not None and int(next(value for value in match.groups() if value)) <= current_attempt,
                'prior work or unknown artifact cannot initialize an allowance')
    attempts, inherited, generate_stop = [], {}, None
    for number in range(1, current_attempt):
        prior = authenticate_attempt(repository, run_meta, number, api=api)
        require(prior['conclusion'] in ('failure', 'cancelled'), 'prior attempt was not a preflight stop')
        # Failed-job retries omit successful prerequisite jobs from their native
        # attempt inventory. Only the first complete authenticated inventory can
        # seed inherited outcomes; each later returned job replaces its old row.
        jobs = _jobs(run_meta, prior, api=api, full=number == 1)
        inherited.update(jobs)
        evidence = {'attempt': number, 'head_sha': prior['head_sha'],
                    'jobs': {name: {'id': job['id'], 'conclusion': job['conclusion']}
                             for name, job in sorted(jobs.items())}}
        if jobs.get('plan', {}).get('conclusion') in ('failure', 'cancelled'):
            attempts.append(evidence | {'planning_stop': _resolver_stop(prior, jobs, artifacts)})
            generate_stop = None
            continue
        preflight = inherited.get('sam-preflight', {}).get('conclusion')
        if 'generate' in jobs:
            generate_stop = (_generate_stopped_before_allocation(prior, jobs['generate'])
                             if preflight == 'success' and jobs['generate']['conclusion'] in ('failure', 'cancelled') else None)
        generate = inherited['generate']['conclusion']
        require(inherited['plan']['conclusion'] == 'success'
                and ((preflight in ('failure', 'cancelled') and generate == 'skipped')
                     or (preflight == 'success' and generate in ('failure', 'cancelled') and generate_stop))
                and all(job['conclusion'] == 'skipped' for name, job in inherited.items()
                        if name not in ('plan', 'sam-preflight', 'generate', 'closeout')),
                'prior generation or downstream work started')
        if generate_stop:
            evidence['generate_preallocation_stop'] = generate_stop
        attempts.append(evidence)
    return {'version': 'first-allocation-after-preflight-1', 'run_id': str(run_meta['id']),
            'current_attempt': current_attempt, 'head_sha': run_meta['head_sha'], 'prior_attempts': attempts,
            'artifact_inventory_sha256': hashlib.sha256(candidate.encoded(inventory)).hexdigest(),
            'prior_allowance_reserved': False, 'prior_provider_dispatch': False}


def require_no_generation(repository, run_meta, artifacts, *, api):
    """Prove each attempt stopped during planning or only continued downstream."""
    _trusted_meta(run_meta)
    require(run_meta.get('status') == 'completed' and run_meta.get('conclusion') in TERMINAL,
            'latest downstream attempt is not terminal')
    _inventory(repository, run_meta, artifacts, api=api)
    require(len({item['name'] for item in artifacts}) == len(artifacts),
            'conflicting downstream artifact names')
    for artifact in artifacts:
        match = re.fullmatch(r'(?:release-plan|(?:validation|publication|live)-[a-f0-9]{64})-([1-9][0-9]*)',
                             artifact['name'])
        require(match is not None and int(match[1]) <= run_meta['run_attempt'],
                'generation accounting or unknown artifact in downstream history')
    for number in range(1, run_meta['run_attempt'] + 1):
        attempt = authenticate_attempt(repository, run_meta, number, api=api)
        jobs = _jobs(run_meta, attempt, api=api, full=number == 1)
        if not artifacts and run_meta['event'] == 'schedule' and jobs.get('plan', {}).get('conclusion') in ('failure', 'cancelled'):
            _resolver_stop(attempt, jobs, artifacts)
            continue
        require(all(job['conclusion'] == 'skipped' or name in DOWNSTREAM for name, job in jobs.items()),
                'generation, correction or preflight work started')


def require_downstream_only(repository, run_meta, producer_attempt, artifacts, *, api, allowed_candidate_ids=None):
    """Keep the original producer identity across later downstream-only retries."""
    original = authenticate_attempt(repository, run_meta, producer_attempt, api=api)
    require(run_meta.get('status') == 'completed' and run_meta.get('conclusion') in TERMINAL,
            'latest downstream attempt is not terminal')
    _inventory(repository, run_meta, artifacts, api=api)
    candidates = {item['id'] for item in artifacts if item['name'].startswith('candidate-')}
    require(len(candidates) <= 1 if allowed_candidate_ids is None else candidates == set(allowed_candidate_ids),
            'competing candidate evidence')
    for artifact in artifacts:
        name = artifact['name']
        if '-reservation-' in name or '-state-' in name:
            match = re.search(r'-' + str(run_meta['id']) + r'-([1-9][0-9]*)$', name)
            require(match is not None and int(match[1]) <= producer_attempt,
                    'later or unknown allowance/task accounting')
    for number in range(producer_attempt + 1, run_meta['run_attempt'] + 1):
        later = authenticate_attempt(repository, run_meta, number, api=api)
        jobs = executed_jobs(repository, run_meta, later, api=api, full=False)
        require(all(job['conclusion'] == 'skipped' or name in DOWNSTREAM for name, job in jobs.items()),
                'later generation or correction work started')
    return original

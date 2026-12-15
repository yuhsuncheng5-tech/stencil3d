import io
import os
import subprocess
import time
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import gpu4_campaign as campaign
import gpu4_worker as worker
from runner import TIME_LINE


CONFIG = {'partition': 'nvidia', 'gres': 'gpu:nvidia:1', 'cuda_module': '', 'repeat': 5,
          'chunks': [4, 8, 16]}


class FakeSlurm:
    def __init__(self, out, fail_gate=False, failed_job=None):
        self.out = out
        self.fail_gate = fail_gate
        self.failed_job = failed_job
        self.queries = 0
        self.jobs = {}
        self.submissions = []
        self.target = 'R01-temporal2-bz8'
        self.did_interrupt = False
        self.peak_jobs = 0

    def __call__(self, args):
        if args[0] == 'sacct' and self.failed_job is not None:
            assert args[-2:] == ['-j', self.failed_job]
            rows = f'{self.failed_job}|FAILED\n{self.failed_job}.batch|FAILED\n'
            return subprocess.CompletedProcess(args, 0, rows, '')
        if args[0] == 'squeue':
            self.queries += 1
            rows = ['1|other-1|RUNNING', '2|other-2|PENDING'] if self.queries <= 2 else []
            for job, (name, manifest, polls) in list(self.jobs.items()):
                if polls > 1:
                    plan = campaign.read_json(self.out / 'plan.json')
                    units = campaign.read_json(manifest)['units']
                    campaign.save_json(manifest.parent / 'started.json', units)
                    for unit in units:
                        if self.target == unit and not self.did_interrupt:
                            self.did_interrupt = True
                            continue
                        task = plan['tasks'][unit]
                        if task['kind'] == 'scan':
                            assert all(campaign.record_path(self.out, gate).exists()
                                       for gate in ('gate-0', 'gate-1'))
                        status = 'WA' if self.fail_gate and unit == 'gate-0' else 'AC'
                        campaign.save_json(campaign.record_path(self.out, unit),
                                           {'status': status, 'job': job, 'time_ms': 1.0, 'wall_s': 2.0})
                    campaign.save_json(manifest.parent / 'done.json', {'job': job})
                    del self.jobs[job]
                else:
                    self.jobs[job] = (name, manifest, polls + 1)
                    rows.append(f'{job}|{name}|RUNNING')
            return subprocess.CompletedProcess(args, 0, '\n'.join(rows), '')
        if args[0] == 'sbatch':
            assert self.queries > 2
            assert '--cpus-per-task=1' in args and '--gres=gpu:nvidia:1' in args
            assert '--time=00:05:00' in args
            assert len(self.jobs) < 2
            name = next(item.split('=', 1)[1] for item in args if item.startswith('--job-name='))
            manifest = Path(args[-2])
            record = campaign.read_json(manifest)
            job = str(10 + len(self.submissions))
            persisted = campaign.read_json(self.out / 'state.json')['active'][name]
            assert persisted['job'] is None and persisted['units'] == record['units']
            self.submissions.append(record['units'])
            self.jobs[job] = (name, manifest, 0)
            self.peak_jobs = max(self.peak_jobs, len(self.jobs))
            return subprocess.CompletedProcess(args, 0, f'{job};gpu4\n', '')
        raise AssertionError(args)


class CampaignTests(unittest.TestCase):
    def test_final_matrix_compares_fixed_dispatch_to_measured_choices(self):
        import csv
        plan = campaign.make_plan({**CONFIG, 'suite': 'full', 'layout_matrix': True, 'final_matrix': True})
        self.assertEqual(len(plan['tasks']), 597)
        records = {}
        for key, task in plan['tasks'].items():
            if task['kind'] == 'scan':
                records[key] = {'dispatch_bz': 0 if task['case'] == 'R01' else 16,
                                'time_ms': 1 if task['mode'] == 'c1-halo-fma' and task['bz'] == 8 else 2}
        self.assertEqual(len(records), 540)
        with TemporaryDirectory() as path:
            campaign.dispatch_summary(Path(path), plan, records)
            with (Path(path) / 'dispatcher.csv').open() as f:
                rows = {r['case']: r for r in csv.DictReader(f)}
        self.assertEqual(len(rows), 54)
        self.assertEqual(rows['R01']['current'], 'naive')
        self.assertEqual(rows['R14']['current'], 'c1-trim-bz16')
        self.assertEqual(rows['R14']['original_c1'], 'c1-bz16')
        self.assertEqual(rows['R14']['same_rule_fma'], 'c1-halo-fma-bz16')
        self.assertEqual(rows['R14']['best_fma_family'], 'c1-halo-fma-bz8')
        self.assertEqual(float(rows['R14']['fma_rule_loss_pct']), 100)

    def test_full_layout_matrix_covers_every_case_and_one_step_configuration(self):
        config = {**CONFIG, 'suite': 'full', 'layout_matrix': True}
        plan = campaign.make_plan(config)
        one_step = [name for name, case in plan['cases'].items() if case['steps'] == 1]
        self.assertEqual(len(plan['cases']), 54)
        self.assertEqual(list(plan['cases'])[:6], one_step)
        self.assertEqual(len(plan['tasks']), 1407)
        scans = [task for task in plan['tasks'].values() if task['kind'] == 'scan']
        expected = {('naive', None)} | {(mode, bz) for mode in campaign.LAYOUTS for bz in CONFIG['chunks']}
        for case in plan['cases']:
            selected = [task for task in scans if task['case'] == case]
            self.assertEqual({(task['mode'], task['bz']) for task in selected}, expected)
            if case in one_step:
                self.assertTrue(all(task['effective_depth'] == 1 for task in selected))

    def test_case_scratch_is_kept_until_the_last_owned_job_finishes(self):
        with TemporaryDirectory() as path:
            scratch = Path(path)
            config = {**CONFIG, 'suite': 'smoke', 'layout_matrix': True, 'scratch_dir': str(scratch)}
            plan = campaign.make_plan(config)
            case = next(iter(plan['cases']))
            active_unit = f'{case}-c4-bz16'
            previous = {unit: {'status': 'AC'} for unit, task in plan['tasks'].items()
                        if task.get('case') == case or 'case' not in task}
            ready = [unit for unit in plan['tasks'] if unit not in previous]
            ready.append(active_unit)
            case_dir = scratch / case
            case_dir.mkdir()
            payload = case_dir / f'{case}.ref64'
            payload.write_bytes(b'new generated reference')
            with redirect_stdout(io.StringIO()):
                active = {'active': {'batch': {'units': [active_unit]}}}
                self.assertEqual(campaign.matrix_ready(plan, active, previous, ready), [active_unit])
                self.assertTrue(payload.exists())
                ready.remove(active_unit)
                next_ready = campaign.matrix_ready(plan, {'active': {}}, previous, ready)
            self.assertFalse(payload.exists())
            self.assertTrue(next_ready)
            self.assertEqual(plan['tasks'][next_ready[0]]['case'], list(plan['cases'])[1])

    def test_entire_campaign_and_resume(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            fake = FakeSlurm(out)
            with patch.object(campaign, 'shell', fake), patch.object(campaign.time, 'sleep'), redirect_stdout(io.StringIO()):
                self.assertEqual(campaign.drive(out, CONFIG), 0)
                count = len(fake.submissions)
                self.assertEqual(campaign.drive(out, CONFIG), 0)
                self.assertEqual(len(fake.submissions), count)
            verdict = campaign.read_json(out / 'verdict.json')
            self.assertEqual((verdict['passed'], verdict['total']), (70, 70))
            self.assertEqual(fake.peak_jobs, 2)
            self.assertIn([fake.target], fake.submissions)
            self.assertEqual(fake.submissions[0], ['build'])
            self.assertTrue(out.joinpath('summary.csv').is_file())

    def test_failed_gate_blocks_reference_and_scan(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            fake = FakeSlurm(out, fail_gate=True)
            with patch.object(campaign, 'shell', fake), patch.object(campaign.time, 'sleep'), redirect_stdout(io.StringIO()):
                self.assertEqual(campaign.drive(out, CONFIG), 1)
            self.assertEqual(campaign.read_json(out / 'verdict.json')['passed'], 0)
            self.assertEqual(set(unit for b in fake.submissions for unit in b),
                             {'build', 'gate-0', 'gate-1'})

    def test_repair_resumes_legacy_build_failure_in_place(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            name = 'stencil3d-b2abcd3aa766'
            now = time.time()
            old_plan = campaign.make_plan(CONFIG)
            for file in campaign.CONTROLLER_FILES:
                old_plan['sources'][file] = 'original hash'
            old_state = {'active': {name: {'job': '417930', 'units': ['build'],
                                          'submitted': now - 120, 'missing_since': now - 100}},
                         'interruptions': {}, 'setup_failures': 0}
            campaign.save_json(out / 'plan.json', old_plan)
            campaign.save_json(out / 'state.json', old_state)
            batch_log = campaign.batch_dir(out, name) / 'slurm-417930.log'
            campaign.atomic_text(batch_log, 'cuda/13.3 unavailable\n')
            fake = FakeSlurm(out, failed_job='417930')
            output = io.StringIO()
            with patch.object(campaign, 'shell', fake), patch.object(campaign.shutil, 'which', return_value='/fake/sacct'), \
                    patch.object(campaign.time, 'sleep'), redirect_stdout(output):
                config = campaign.resume_config(out, None)
                self.assertEqual(config, CONFIG)
                self.assertEqual(campaign.read_json(out / 'state.json'), old_state)
                self.assertEqual(campaign.drive(out, config), 0)
            backup, = (out / 'controller-backups').iterdir()
            self.assertEqual(campaign.read_json(backup / 'plan.json'), old_plan)
            self.assertEqual(campaign.read_json(backup / 'state.json'), old_state)
            self.assertEqual(batch_log.read_text(), 'cuda/13.3 unavailable\n')
            self.assertIn(f'REAP {name} job=417930 worker_done=False slurm_state=FAILED', output.getvalue())
            self.assertEqual(fake.submissions[0], ['build'])
            self.assertEqual(campaign.read_json(out / 'verdict.json')['passed'], 70)

    def test_repair_rejects_changed_solver_source(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            old_plan = campaign.make_plan(CONFIG)
            old_plan['sources']['src/gpu/naive.cu'] = 'different solver hash'
            campaign.save_json(out / 'plan.json', old_plan)
            with self.assertRaisesRegex(RuntimeError, 'only the controller scripts'):
                campaign.resume_config(out, None)
            self.assertEqual(campaign.read_json(out / 'plan.json'), old_plan)

    def test_retry_build_archives_failed_build_and_blocked_tasks(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            old_plan = campaign.make_plan(CONFIG)
            for file in campaign.PRE_BUILD_FILES:
                old_plan['sources'][file] = 'original hash'
            campaign.save_json(out / 'plan.json', old_plan)
            state = {'active': {}, 'interruptions': {'build': 1}, 'setup_failures': 0}
            campaign.save_json(out / 'state.json', state)
            build = {'status': 'ERROR', 'error': "No module named 'numpy'", 'job': '417931'}
            campaign.save_json(campaign.record_path(out, 'build'), build)
            campaign.resolve_tasks(out, old_plan, campaign.get_records(out))
            failed = campaign.get_records(out)
            self.assertEqual(len(failed), 83)
            verdict = {'passed': 0, 'total': 70}
            campaign.save_json(out / 'verdict.json', verdict)
            attempt_log = out / 'attempts' / 'build' / '417931-attempt' / 'task.log'
            campaign.atomic_text(attempt_log, 'original build failure\n')

            with self.assertRaisesRegex(RuntimeError, '--retry-build'):
                campaign.resume_config(out, None)
            fake = FakeSlurm(out)
            with patch.object(campaign, 'shell', fake), patch.object(campaign.time, 'sleep'), redirect_stdout(io.StringIO()):
                config = campaign.resume_config(out, None, retry_build=True)
                self.assertEqual(campaign.get_records(out), {})
                self.assertFalse((out / 'verdict.json').exists())
                self.assertEqual(campaign.read_json(out / 'state.json')['interruptions'], {})
                self.assertEqual(campaign.drive(out, config), 0)
            backup, = (out / 'controller-backups').iterdir()
            self.assertEqual(campaign.get_records(backup), failed)
            self.assertEqual(campaign.read_json(backup / 'verdict.json'), verdict)
            self.assertEqual(campaign.read_json(backup / 'state.json'), state)
            self.assertEqual(attempt_log.read_text(), 'original build failure\n')
            self.assertEqual(fake.submissions[0], ['build'])
            self.assertEqual(campaign.read_json(out / 'verdict.json')['passed'], 70)

    def test_retry_build_preserves_a_successful_build(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            campaign.save_json(out / 'plan.json', campaign.make_plan(CONFIG))
            record = campaign.record_path(out, 'build')
            campaign.save_json(record, {'status': 'AC'})
            with self.assertRaisesRegex(RuntimeError, 'without a successful build'):
                campaign.resume_config(out, None, retry_build=True)
            self.assertEqual(campaign.read_json(record), {'status': 'AC'})

    def test_retry_output_errors_resubmits_only_matching_scan_failures(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            plan = campaign.make_plan(CONFIG)
            plan['sources'][campaign.WORKER_FILE] = 'original worker hash'
            campaign.save_json(out / 'plan.json', plan)
            retry = 'R01-temporal2-bz4'
            other = 'R01-temporal2-bz8'
            for unit in plan['tasks']:
                campaign.save_json(campaign.record_path(out, unit),
                                   {'status': 'AC', 'job': '1', 'time_ms': 1.0, 'wall_s': 2.0})
            for unit, message in ((retry, 'output write failed\n'), (other, 'CUDA error\n')):
                attempt = out / 'attempts' / unit / '1-abcdef00'
                campaign.atomic_text(attempt / 'task.log', message)
                campaign.save_json(campaign.record_path(out, unit),
                                   {'status': 'ERROR', 'attempt': str(attempt), 'job': '1'})
            before = campaign.get_records(out)
            campaign.save_json(out / 'verdict.json', {'passed': 68, 'total': 70})
            fake = FakeSlurm(out)
            with patch.object(campaign, 'shell', fake), patch.object(campaign.time, 'sleep'), redirect_stdout(io.StringIO()):
                config = campaign.resume_config(out, None, retry_output_errors=True)
                self.assertTrue(config['scratch_candidates'])
                self.assertEqual(campaign.get_records(out), {k: v for k, v in before.items() if k != retry})
                self.assertEqual(campaign.drive(out, config), 1)
            backup, = (out / 'controller-backups').iterdir()
            self.assertEqual(campaign.get_records(backup), {retry: before[retry]})
            self.assertEqual(campaign.read_json(backup / 'verdict.json')['passed'], 68)
            self.assertEqual(fake.submissions, [[retry]])
            self.assertEqual(campaign.read_json(out / 'verdict.json')['passed'], 69)

    def test_intent_recovers_job_id_from_queue(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            state = {'active': {'stencil3d-abc': {'job': None, 'units': ['build'], 'submitted': 0}},
                     'interruptions': {}, 'setup_failures': 0}
            with redirect_stdout(io.StringIO()):
                campaign.reap(out, state, {'123': 'stencil3d-abc'}, 10)
            self.assertEqual(state['active']['stencil3d-abc']['job'], '123')

    def test_queue_counts_array_items_and_suspended_jobs(self):
        output = '1_1|array|PENDING\n1_2|array|RUNNING\n2|other|SUSPENDED\n3|done|COMPLETED\n'
        with patch.object(campaign, 'shell', return_value=subprocess.CompletedProcess([], 0, output, '')) as call:
            self.assertEqual(campaign.queue(), {'1_1': 'array', '1_2': 'array', '2': 'other'})
            self.assertIn('--array', call.call_args.args[0])

    def test_timeout_leaves_checkpoint_for_retry(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            name = 'stencil3d-abc'
            batch = campaign.batch_dir(out, name) / 'batch.json'
            units = ['R01-naive', 'R01-streaming-bz8']
            campaign.save_json(batch, {'name': name, 'units': units})
            campaign.save_json(out / 'plan.json', campaign.make_plan({**CONFIG, 'scratch_candidates': True}))
            scratch = out / 'scratch'
            scratch.mkdir()
            env = {'SLURM_JOB_ID': '1', 'SLURM_JOB_NAME': name, 'STENCIL_BATCH_START': str(time.time()),
                   'SLURM_TMPDIR': str(scratch)}
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, env))
                stack.enter_context(patch.object(worker, 'cuda_gpu', return_value='RTX 5090'))
                popen = stack.enter_context(patch.object(worker.subprocess, 'Popen'))
                stop = stack.enter_context(patch.object(worker, 'stop_process'))
                stack.enter_context(redirect_stdout(io.StringIO()))
                popen.return_value.wait.side_effect = subprocess.TimeoutExpired('gpu', 1)
                worker.worker(out, batch)
                stop.assert_called_once()
                self.assertEqual(popen.call_args.args[0][-2], '--candidate')
                self.assertEqual(Path(popen.call_args.args[0][-1]).parents[1], scratch)
            self.assertEqual(list(scratch.iterdir()), [])
            self.assertEqual(campaign.read_json(batch.parent / 'started.json'), [units[0]])
            self.assertEqual(campaign.read_json(batch.parent / 'done.json')['deferred'], units)
            self.assertFalse(campaign.record_path(out, units[0]).exists())

    def test_timing_samples_match_median(self):
        self.assertEqual(worker.timings('SAMPLES_MS=2,4,3\nTIME_MS=3\n', 3, TIME_LINE),
                         (3.0, [2.0, 4.0, 3.0]))
        with self.assertRaises(RuntimeError):
            worker.timings('SAMPLES_MS=2,4,3\nTIME_MS=2\n', 3, TIME_LINE)

    def test_accounting_timeout_reaps_and_retries_an_incomplete_unit(self):
        with TemporaryDirectory() as path:
            out = Path(path)
            name = 'stencil3d-abc'
            now = time.time()
            campaign.save_json(campaign.batch_dir(out, name) / 'started.json', ['build'])
            state = {'active': {name: {'job': '123', 'units': ['build'], 'submitted': now - 60,
                                      'missing_since': now - 30}},
                     'interruptions': {}, 'setup_failures': 0}
            response = subprocess.CompletedProcess([], 0, '123|TIMEOUT\n123.batch|FAILED\n', '')
            with patch.object(campaign.shutil, 'which', return_value='/fake/sacct'):
                with patch.object(campaign, 'shell', return_value=response) as call:
                    with redirect_stdout(io.StringIO()):
                        campaign.reap(out, state, {}, now)
            self.assertEqual(call.call_args.args[0][-2:], ['-j', '123'])
            self.assertEqual(state['active'], {})
            self.assertEqual(state['interruptions'], {'build': 1})
            self.assertFalse(campaign.record_path(out, 'build').exists())


if __name__ == '__main__':
    unittest.main()

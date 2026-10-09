"""Offline concurrency: real orchestration/contracts, synthetic agent work."""
from typing import Any
from concurrent.futures import ThreadPoolExecutor
import importlib
import json
from pathlib import Path
from threading import Barrier, Event, Lock
import time
from unittest.mock import patch

import pytest
import yaml

from src.contracts.models.repo_discovery import DiscoverySpec, RepoDiscoveryAnalysis, RepoDiscoverySearchResult, RepoManifest
from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoIdentity, WorkflowAnalysis, WorkflowCandidate
from src.contracts.validation.test_repo_discovery_contracts import search_payload
from src.runtime.codex_runner import CodexRunControl, CodexRunCancelled
from src.stages.license_gate import batch, license_gate as single


discovery = importlib.import_module('src.stages.repo_discovery.discover')


def analysis():
    return RepoDiscoveryAnalysis.model_validate(dict(schema_version='0.2', repo_probe={},
        candidate_workflows=[WorkflowAnalysis(workflow_info=WorkflowCandidate(
            workflow_id='w1', name='workflow', summary='Synthetic workflow'))],
        paper_hints=[], dataset_hints=[], scan_scope=['README.md'], pending_checks=[]))


class FakeGitHub:
    def __init__(self, **kwargs):
        self.closed = False
        self.identities = []
    def get_repository(self, owner, repo):
        self.identities.append(repo)
        name = 'a' if repo == 'alias' else repo
        return dict(id=name, html_url=f'https://github.com/example/{name}',
                    owner=dict(login='example'), name=name, default_branch='main')
    def resolve_commit(self, *args, **kwargs):
        assert not self.closed
        return 'a' * 40
    def download_snapshot(self, *args, destination, **kwargs):
        assert not self.closed
        destination.write_bytes(b'archive')
        return destination
    def close(self):
        self.closed = True


def extract(archive, destination):
    destination.mkdir()
    (destination/'README.md').write_text('Synthetic repository')
    return destination


def search_result():
    payload = search_payload()
    candidate = payload['candidates'][0]
    payload['candidates'] = [{**candidate, 'repo_url': f'https://github.com/example/{name}'}
        for name in ('a', 'a.git', 'alias', 'b', 'c', 'overflow')]
    return RepoDiscoverySearchResult.model_validate(payload)


def discover_run(tmp_path, agent, **kwargs):
    client = FakeGitHub()
    with (patch.object(discovery, 'GitHubClient', return_value=client),
          patch.object(discovery, 'extract_snapshot', side_effect=extract),
          patch.object(discovery, 'analyze_repository', side_effect=agent)):
        result = discovery.discover(DiscoverySpec(venues=['Example'], max_candidates=3),
            run_dir=tmp_path/'discovery', snapshot_root=tmp_path/'snapshots',
            search_result=search_result(), **kwargs)
    return result, json.loads((tmp_path/'discovery/run.json').read_text()), client


def license_inputs(tmp_path):
    config = tmp_path/'license.yaml'
    config.write_text(yaml.safe_dump(dict(schema_version='0.2',policy_id='test',policy_version='1',
        required_uses=[dict(material_type='repo',scenario='academic',actions=['execute'])],
        runtime=dict(output_root=str(tmp_path/'output'), max_job_workers=2, max_codex_processes=2))))
    jobs=[]
    for i in range(3):
        workspace = tmp_path/f'snapshot-{i}'
        workspace.mkdir()
        manifest = RepoManifest.model_validate(dict(repo_identity=RepoIdentity.model_validate(dict(source_id=f'github:{i}',
            repo_url=f'https://github.com/example/repo{i}',owner='example',name=f'repo{i}')),
            commit_sha='a'*40,snapshot_ref=str(workspace),analysis=analysis(),
            discovery_config=DiscoverySpec(venues=['Example'])))
        path=tmp_path/f'manifest-{i}.json'
        path.write_text(manifest.model_dump_json())
        jobs.append(batch.LicenseGateJob(path))
    return config,jobs


def test_discovery_parallel_dedup_limit_failure_and_output_order(tmp_path):
    barrier=Barrier(2)
    lock=Lock()
    active=peak=0
    def agent(*, repo_identity,run_control,**kwargs):
        nonlocal active,peak
        with run_control.slot():
            with lock:
                active+=1
                peak=max(peak,active)
            try:
                if repo_identity.name in ('a','b'):
                    barrier.wait(timeout=3)
                if repo_identity.name=='a':
                    raise RuntimeError('one candidate failed')
                return analysis()
            finally:
                with lock: active-=1
    manifests,record,client=discover_run(tmp_path,agent,max_repo_workers=2,max_codex_processes=2)
    assert peak==2
    assert record['status']=='partial'
    assert [m.repo_identity.name for m in manifests]==['b','c']
    assert [i.get('reason') for i in record['candidates']]==[None,'duplicate_url','duplicate_source_id',None,None,'max_candidates']
    assert client.identities==['a','alias','b','c']
    assert client.closed
    assert record['failed_count']==1


def test_discovery_shared_runner_limit(tmp_path):
    active=peak=0
    lock=Lock()
    def agent(*,run_control,**kwargs):
        nonlocal active,peak
        with run_control.slot():
            with lock:
                active+=1
                peak=max(peak,active)
            time.sleep(0.02)
            with lock: active-=1
        return analysis()
    manifests,record,_=discover_run(tmp_path,agent,max_repo_workers=3,max_codex_processes=1)
    assert peak==1
    assert [m.repo_identity.name for m in manifests]==['a','b','c']
    assert record['status']=='completed'


def test_license_parallel_real_stage_failure_isolation_and_order(tmp_path):
    config,jobs=license_inputs(tmp_path)
    barrier=Barrier(2)
    writer_threads=[]
    original_write=single._write_json
    from threading import get_ident
    coordinator=get_ident()
    def write(path,value):
        if path.name=='batch.json': writer_threads.append(get_ident())
        return original_write(path,value)
    def agent(*,license_info,run_control,**kwargs):
        with run_control.slot():
            source=license_info.repo_identity.source_id
            if source in ('github:0','github:1'):
                barrier.wait(timeout=3)
            if source=='github:1':
                raise RuntimeError('one job failed')
            return license_info
    with patch.object(single,'analyze_license',side_effect=agent),patch.object(single,'_write_json',side_effect=write):
        report=batch.run_license_gate_batch(config,jobs)
    assert report['status']=='partial'
    assert report['counts']==dict(allow=0,review=2,reject=0,failed=1)
    assert [i['job_id'] for i in report['items']]==['job-0001','job-0002','job-0003']
    assert [i['status'] for i in report['items']]==['completed','failed','completed']
    assert set(writer_threads)=={coordinator}
    for i in (0,2):
        decision=json.loads(Path(report['items'][i]['decision_ref']).read_text())
        assert decision['license_info']['repo_identity']['source_id']==f'github:{i}'
    assert json.loads((Path(report['batch_dir'])/'batch.json').read_text())==report


def test_license_shared_runner_limit(tmp_path):
    config,jobs=license_inputs(tmp_path)
    active=peak=0
    lock=Lock()
    def agent(*,license_info,run_control,**kwargs):
        nonlocal active,peak
        with run_control.slot():
            with lock:
                active+=1
                peak=max(peak,active)
            time.sleep(.02)
            with lock: active-=1
        return license_info
    with patch.object(single,'analyze_license',side_effect=agent):
        report=batch.run_license_gate_batch(config,jobs,max_job_workers=3,max_codex_processes=1)
    assert peak==1
    assert report['counts']['review']==3


@pytest.mark.parametrize('stage',['discovery','license'])
def test_parent_cancel_stops_active_and_queued_jobs(tmp_path,stage):
    control=CodexRunControl(1)
    started=Event()
    stop=Event()
    def agent(*,run_control,**kwargs):
        with run_control.slot():
            started.set()
            while not stop.wait(.01):
                run_control.raise_if_cancelled()
            raise RuntimeError('test cleanup')
    config,jobs=license_inputs(tmp_path) if stage=='license' else (None,None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if stage=='discovery':
            future=pool.submit(discover_run,tmp_path,agent,max_repo_workers=2,run_control=control)
            context=patch.object(single,'analyze_license',side_effect=agent)
        else:
            context=patch.object(single,'analyze_license',side_effect=agent)
            context.start()
            assert config is not None and jobs is not None
            future=pool.submit(batch.run_license_gate_batch,config,jobs,run_control=control)
        try:
            assert started.wait(3)
            control.cancel()
            with pytest.raises(CodexRunCancelled): future.result(timeout=3)
        finally:
            control.cancel()
            stop.set()
            if stage=='license': context.stop()
    path=(tmp_path/'discovery/run.json') if stage=='discovery' else next((tmp_path/'output').glob('*/batch.json'))
    record=json.loads(path.read_text())
    assert record['status']=='cancelled'
    assert all(i['status'] not in ('queued','running') for i in record['candidates' if stage=='discovery' else 'items'])


def test_license_empty_and_invalid_jobs_remain_isolated(tmp_path):
    config,jobs=license_inputs(tmp_path)
    with patch.object(single,'analyze_license',side_effect=lambda **kw: kw['license_info']) as agent:
        report=batch.run_license_gate_batch(config,[])
        assert report['status']=='completed' and report['items']==[]
        agent.assert_not_called()
        report=batch.run_license_gate_batch(config,[batch.LicenseGateJob(tmp_path/'missing.json'),jobs[0]])
        assert report['status']=='partial'
        assert report['counts']['failed']==1 and report['counts']['review']==1


def test_parallel_parameters_reject_invalid_values_before_side_effects(tmp_path):
    config,jobs=license_inputs(tmp_path)
    invalid_values: tuple[Any, ...] = (0,-1,True,1.5)
    for bad in invalid_values:
        with pytest.raises(ValueError):
            batch.run_license_gate_batch(config,jobs,max_job_workers=bad)
        with pytest.raises(ValueError):
            discovery.discover(DiscoverySpec(venues=['Example']),run_dir=tmp_path/'never-created',max_repo_workers=bad)
    assert not (tmp_path/'output').exists()
    assert not (tmp_path/'never-created').exists()

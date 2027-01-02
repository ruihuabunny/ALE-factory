"""Offline registry persistence, recovery and concurrency integration checks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    ReproductionAttemptRecord, ReproductionBudgetSnapshot, ReproductionLoopState, ReproductionResumeContext,
)
from src.contracts.models.workspace import WorkspaceStateRef
from src.stages.env_building_and_baseline_reproduction import registry as r
from src.stages.env_building_and_baseline_reproduction.attempt_history import SavedAttemptOutput, build_attempt_record
from src.stages.env_building_and_baseline_reproduction.connect_reproduction_history_context import connect_reproduction_history_context
from src.stages.env_building_and_baseline_reproduction.stage_records import (
    LockTimeoutError, RecordPublicationError, local_reader, record_lock,
)


def ref(value):
    return DocumentRef.model_validate(value)


def competing_state(root, expected, state, documents, ready, go, queue):
    def reader(reference):
        return documents[reference.ref]
    ready.set()
    go.wait(10)
    try:
        result = r.register_workspace_state(Path(root), state_ref=WorkspaceStateRef.model_validate(state),
            expected_registry_ref=ref(expected), read_document=reader, timeout_s=5)
        queue.put(("ok", result.model_dump(mode="json")))
    except r.RegistryConflictError:
        queue.put(("conflict", None))
    except Exception as exc:
        queue.put(("error", repr(exc)))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)
        r.RUNS_ROOT.mkdir(exist_ok=True)
        temp = TemporaryDirectory(prefix="registry-test-", dir=r.RUNS_ROOT)
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.root = self.parent / "registry"
        self.initial = self.initialize()
        self.head = self.initial

    def initialize(self, **overrides):
        kwargs = dict(stage_input_ref=ref(self.f.history["stage_input_ref"]), workspace=model("workspace_ref", self.f.ws),
            constraints_ref=ref(self.f.history["budget"]["constraints_ref"]), read_document=self.f.reader)
        kwargs.update(overrides)
        return r.initialize_registry(self.root, **kwargs)

    def reader(self, reference):
        return self.f.reader(reference) if reference.ref.startswith("fixture:") else local_reader(self.parent)(reference)

    def state(self, value=None, expected=None):
        return r.register_workspace_state(self.root, state_ref=WorkspaceStateRef.model_validate(value or self.f.initial),
            expected_registry_ref=expected or self.head, read_document=self.f.reader, timeout_s=5)

    def start(self, index=1, *, input_ref=None, expected=None):
        if input_ref is None:
            input_ref = self.f.save({"worker_request": self.f.request(index=index)})
        return r.register_attempt_start(self.root, input_ref=ref(input_ref), request_pointer="/worker_request",
            expected_registry_ref=expected or self.head, read_document=self.f.reader, timeout_s=5)

    def end(self, record, expected=None):
        return r.register_attempt_end(self.root, record=ReproductionAttemptRecord.model_validate(record),
            expected_registry_ref=expected or self.head, read_document=self.f.reader, timeout_s=5)

    def record(self, status="valid"):
        return self.f.retain(status=status)

    def artifact(self, document=None, expected=None, directory=False):
        if document is None:
            art = dict(instance_id="artifact_1", artifact_id=None, content_kind="file", content_ref=self.f.save(b"payload"),
                repository_ids=["a", "helper"], captured_state_ref=None, source_record_ref=None, description="fixture")
            document = self.f.save({"artifacts": [art]})
        source = ReproductionRecordRef(document_ref=ref(document), pointer="/artifacts/0")
        result = r.register_artifact(self.root, source_record_ref=source, is_directory_manifest=directory,
            expected_registry_ref=expected or self.head, read_document=self.f.reader, timeout_s=5)
        return result, document

    def terminal(self, history):
        value = self.f.attempt()
        value.pop("schema_version")
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            value.pop(key)
        value.update(input_id=self.f.fixed["stage_input_id"], attempt_index_ref=history.model_dump(mode="json"),
            source_attempt_refs=[], provenance=[], plan_completion=None)
        for seq in value["sequences"]:
            for name in ("completion", "reproduction"):
                seq[name]["unmet_requirements"] = seq[name].pop("pending_checks")
        return self.f.save(value)

    def test_initial_binding_and_real_empty_history(self):
        history, records = r.read_attempt_history(self.initial, read_document=self.f.reader)
        self.assertEqual(records, [])
        self.assertEqual(json.loads(Path(history.ref).read_bytes()), [])
        self.assertEqual(self.initialize(), self.initial)
        with self.assertRaises(r.RegistryConflictError):
            self.initialize(constraints_ref=ref(self.f.save({"different": True})))
        self.assertEqual(r.load_registry(self.root, read_document=self.f.reader), self.initial)

    def test_complete_history_consumed_by_existing_connector(self):
        record = self.record()
        self.head = self.start(input_ref=record["input_ref"])
        start = self.head
        self.head = self.end(record)
        self.assertEqual(self.end(record, expected=start), self.head)
        history, records = r.read_attempt_history(self.head, read_document=self.f.reader)
        self.assertEqual(len(records[0].repository_states), 3)
        fixed, context, build, _ = self.f.inputs()
        connected = connect_reproduction_history_context(stage_input=fixed,
            stage_input_ref=ref(self.f.history["stage_input_ref"]), reproduction_context=context,
            env_build_result=build, history_index_ref=history, read_document=self.reader,
            resume=ReproductionResumeContext.model_validate(self.f.history["resume"]),
            budget=ReproductionBudgetSnapshot.model_validate(self.f.history["budget"]),
            loop=ReproductionLoopState.model_validate(self.f.history["loop"]),
            attempt_request_pointers={"attempt-1": "/worker_request"})
        assert connected.latest is not None
        self.assertEqual(connected.latest.attempt_id, "attempt-1")
        self.assertEqual(r.read_attempt_history(self.initial, read_document=self.f.reader)[1], [])

    def test_pending_dispatch_blocks_next_context_and_worker(self):
        self.head = self.start()
        with self.assertRaises(r.RegistryPendingAttemptError):
            r.read_attempt_history(self.head, read_document=self.f.reader)
        self.assertEqual(r.read_attempt_history(self.head, read_document=self.f.reader, allow_pending=True)[1], [])
        with self.assertRaises(r.RegistryPendingAttemptError):
            self.start(2)
        history, _ = r.read_attempt_history(self.head, read_document=self.f.reader, allow_pending=True)
        with self.assertRaises(r.RegistryPendingAttemptError):
            r.register_final_result(self.root, result_ref=ref(self.terminal(history)), validation_ref=None,
                expected_registry_ref=self.head, read_document=self.f.reader)

    def test_attempt_record_reuses_worker_summary_and_keeps_timeout_fallback(self):
        self.head = self.start()
        candidate = self.f.attempt()
        candidate["summary"] = "Prepared inputs; solver work remains."
        candidate_ref = ref(self.f.save(candidate))
        for has_result in (True, False):
            with self.subTest(has_result=has_result):
                saved = SavedAttemptOutput(candidate_ref, candidate_ref, ()) if has_result else SavedAttemptOutput(None, None, ())
                record = build_attempt_record(self.head, saved_output=saved,
                    contract_status="needs_revision" if has_result else "unavailable", validation_ref=None,
                    diagnostics=[], execution_status="completed" if has_result else "timed_out",
                    input_state_ref=WorkspaceStateRef.model_validate(self.f.initial), output_state_ref=None,
                    repository_states=[], execution_log_ref=None, summary="Worker timed out; checkpoint retained.",
                    read_document=self.reader)
                self.assertEqual(record.summary, candidate["summary"] if has_result else "Worker timed out; checkpoint retained.")
                self.assertEqual(record.contract_status, "needs_revision" if has_result else "unavailable")

    def test_timeout_without_result_and_bad_candidate_are_retained(self):
        first = self.record()
        first.update(result_ref=None, raw_output_ref=self.f.save(b"invalid JSON"), validation_ref=None,
                     contract_status="unavailable", execution_status="timed_out")
        self.head = self.start(input_ref=first["input_ref"])
        self.head = self.end(first)
        second = self.record("needs_revision")
        candidate = json.loads(self.f.documents[second["result_ref"]["ref"]])
        candidate.update(reproduction_id="wrong-candidate-identity")
        second["result_ref"] = self.f.save(candidate)
        second["diagnostics"] = [dict(category="semantics", source_ref=dict(document_ref=second["validation_ref"], pointer=""),
            message="Candidate reproduction_id differs from fixed input.")]
        self.head = self.start(2, input_ref=second["input_ref"])
        self.head = self.end(second)
        _, records = r.read_attempt_history(self.head, read_document=self.f.reader)
        self.assertEqual([x.contract_status for x in records], ["unavailable", "needs_revision"])
        self.assertEqual(records[1].result_ref, ref(second["result_ref"]))

    def test_foreign_record_rejected_but_partial_repo_observations_preserved(self):
        record = self.record()
        self.head = self.start(input_ref=record["input_ref"])
        changed = deepcopy(record)
        changed["stage_input_id"] = "foreign"
        with self.assertRaises(r.RegistryConflictError):
            self.end(changed)
        changed = deepcopy(record)
        changed["repository_states"].pop()
        self.assertEqual(r.load_registry(self.root, read_document=self.f.reader), self.head)
        self.head = self.end(changed)
        _, records = r.read_attempt_history(self.head, read_document=self.f.reader)
        self.assertEqual([row.repository.repo_id for row in records[0].repository_states],
                         [row["repository"]["repo_id"] for row in changed["repository_states"]])

    def test_idempotent_retry_and_stale_new_write(self):
        self.head = self.state()
        self.assertEqual(self.state(expected=self.initial), self.head)
        with self.assertRaises(r.RegistryConflictError):
            self.artifact(expected=self.initial)
        self.head, document = self.artifact()
        self.assertEqual(self.artifact(document, expected=self.initial)[0], self.head)

    def test_state_identity_conflicts_across_registration_and_attempt(self):
        self.head = self.state()
        altered = self.f.state("initial", git_changes={"a": {"head_commit_sha": "f" * 40}})
        with self.assertRaises(r.RegistryConflictError):
            self.state(altered)
        record = self.record("unavailable")
        record["result_ref"] = None
        record["input_state_ref"] = altered
        record["output_state_ref"] = altered
        for row in record["repository_states"]:
            row["input_state_ref"]["workspace_state_ref"] = deepcopy(altered)
            row["output_state_ref"]["workspace_state_ref"] = deepcopy(altered)
        self.head = self.start(input_ref=record["input_ref"])
        with self.assertRaises(r.RegistryConflictError):
            self.end(record)

    def test_same_instance_in_different_documents_is_distinct(self):
        self.head, _ = self.artifact()
        self.head, _ = self.artifact()
        self.assertEqual(len(r.read_registry(self.head, read_document=self.f.reader)["artifacts"]), 2)

    def test_directory_artifact_keeps_metadata_without_gating_children(self):
        directory = self.f.save(dict(schema_version="0.2", root_path="repos/a", entries=[dict(path="out.txt",kind="file",
            content_ref=self.f.save(b"result"),mode=0o644,symlink_target=None)], omitted_paths={}, capture_gaps=["Other output was unavailable."]))
        artifact = dict(instance_id="artifact_1",artifact_id=None,content_kind="manifest",content_ref=directory,
            repository_ids=["a"],captured_state_ref=None,source_record_ref=None,description="partial selection")
        doc = self.f.save(dict(artifact=artifact, capture_gaps=["Other output was unavailable."]))
        source = ReproductionRecordRef(document_ref=ref(doc),pointer="/artifact")
        self.head = r.register_artifact(self.root,source_record_ref=source,is_directory_manifest=True,capture_ref=ref(doc),
            expected_registry_ref=self.head,read_document=self.f.reader)
        row = r.read_registry(self.head,read_document=self.f.reader)["artifacts"][0]
        self.assertTrue(row["is_directory_manifest"])
        self.assertEqual(row["capture_ref"],doc)
        entry = json.loads(self.f.documents[directory["ref"]])["entries"][0]
        self.f.documents[entry["content_ref"]["ref"]] = b"tampered"
        self.assertEqual(r.register_artifact(self.root,source_record_ref=source,
            is_directory_manifest=True,capture_ref=ref(doc),
            expected_registry_ref=self.head,read_document=self.f.reader), self.head)

    def test_start_order_reuse_and_wrong_action(self):
        with self.assertRaises(r.RegistryConflictError):
            self.start(2)
        request = self.f.request()
        request["action"] = "finalise"
        with self.assertRaises(ValueError):
            self.start(input_ref=self.f.save({"worker_request":request}))
        input_doc=self.f.save({"worker_request":self.f.request()})
        self.head = self.start(input_ref=input_doc)
        self.assertEqual(self.start(input_ref=input_doc,expected=self.initial),self.head)
        with self.assertRaises(r.RegistryConflictError):
            self.start(input_ref=self.f.save({"worker_request":self.f.request()}))

    def test_failure_before_commit_leaves_history_unpublished_and_retryable(self):
        record = self.record()
        self.head = self.start(input_ref=record["input_ref"])
        started = self.head
        real = r.write_bytes
        def fail(path, raw, **kwargs):
            if path.parent.name == "revisions":
                raise OSError("injected pre-publication failure")
            return real(path,raw,**kwargs)
        with patch.object(r,"write_bytes",side_effect=fail), self.assertRaises(OSError):
            self.end(record)
        self.assertEqual(r.load_registry(self.root,read_document=self.f.reader),started)
        with self.assertRaises(r.RegistryPendingAttemptError):
            r.read_attempt_history(started,read_document=self.f.reader)
        self.head = self.end(record)
        self.assertEqual(len(r.read_attempt_history(self.head,read_document=self.f.reader)[1]),1)

    def test_post_publication_error_can_be_reconciled_without_duplicate(self):
        record=self.record()
        self.head=self.start(input_ref=record["input_ref"])
        started=self.head
        real=r.write_bytes
        def fail(path,raw,**kwargs):
            saved=real(path,raw,**kwargs)
            if path.parent.name=="revisions":
                raise RecordPublicationError(saved)
            return saved
        with patch.object(r,"write_bytes",side_effect=fail),self.assertRaises(RecordPublicationError):
            self.end(record)
        committed=r.load_registry(self.root,read_document=self.f.reader)
        self.assertNotEqual(committed,started)
        self.assertEqual(self.end(record,expected=started),committed)
        self.assertEqual(len(r.read_attempt_history(committed,read_document=self.f.reader)[1]),1)

    def test_interrupted_initialization_can_finish_with_same_binding(self):
        self.root = self.parent/'second-registry'
        real=r.write_bytes
        def fail(path,raw,**kwargs):
            if path.parent.name=='revisions':
                raise OSError('injected initialization failure')
            return real(path,raw,**kwargs)
        with patch.object(r,'write_bytes',side_effect=fail),self.assertRaises(OSError):
            self.initialize()
        with self.assertRaises(FileNotFoundError):
            r.load_registry(self.root,read_document=self.f.reader)
        completed=self.initialize()
        self.assertEqual(r.read_attempt_history(completed,read_document=self.f.reader)[1],[])

    def test_corrupt_head_never_falls_back_to_earlier_revision(self):
        self.head=self.state()
        Path(self.head.ref).write_text('{"broken": true}')
        with self.assertRaises(ValueError):
            r.load_registry(self.root,read_document=self.f.reader)

    def test_symlinks_and_outside_runs_are_rejected(self):
        linked=self.parent/'linked'
        linked.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(OSError):
            r.load_registry(linked,read_document=self.f.reader)
        with self.assertRaises(ValueError):
            r.load_registry(self.f.root/'registry',read_document=self.f.reader)
        target=self.root/'revisions'/'00000000.json'
        backup=self.parent/'backup.json'
        target.rename(backup)
        target.symlink_to(backup)
        with self.assertRaises(OSError):
            r.load_registry(self.root,read_document=self.f.reader)

    def test_thread_writers_cannot_lose_updates(self):
        states=[self.f.state('thread-one'),self.f.state('thread-two')]
        def worker(state):
            try:
                return self.state(state,expected=self.initial)
            except r.RegistryConflictError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(worker,states))
        self.assertEqual(sum(x is not None for x in results),1)
        head=r.load_registry(self.root,read_document=self.f.reader)
        self.assertEqual(len(r.read_registry(head,read_document=self.f.reader)['workspace_states']),1)
        loser=states[results.index(None)]
        head=self.state(loser,expected=head)
        self.assertEqual(len(r.read_registry(head,read_document=self.f.reader)['workspace_states']),2)

    def test_process_writers_and_bounded_record_lock(self):
        ctx=multiprocessing.get_context('spawn')
        queue=ctx.Queue()
        go=ctx.Event()
        ready=[ctx.Event(),ctx.Event()]
        states=[self.f.state('process-one'),self.f.state('process-two')]
        processes=[ctx.Process(target=competing_state,args=(str(self.root),self.initial.model_dump(mode='json'),
            state,self.f.documents,signal,go,queue)) for state,signal in zip(states,ready)]
        for process in processes: process.start()
        try:
            self.assertTrue(all(signal.wait(10) for signal in ready))
            go.set()
            outputs=[queue.get(timeout=15) for _ in processes]
            self.assertEqual(sorted(x[0] for x in outputs),['conflict','ok'])
        finally:
            for process in processes:
                process.join(10)
                if process.is_alive(): process.terminate();process.join()
            queue.close();queue.join_thread()
        with record_lock(self.root):
            with self.assertRaises(LockTimeoutError):
                with record_lock(self.root,timeout_s=0.01): pass

    def test_final_result_binds_history_and_closes_registry(self):
        record=self.record()
        self.head=self.start(input_ref=record['input_ref'])
        self.head=self.end(record)
        history,_=r.read_attempt_history(self.head,read_document=self.f.reader)
        wrong=self.terminal(r.read_attempt_history(self.initial,read_document=self.f.reader)[0])
        with self.assertRaises(r.RegistryConflictError):
            r.register_final_result(self.root,result_ref=ref(wrong),validation_ref=None,
                expected_registry_ref=self.head,read_document=self.f.reader)
        final=self.terminal(history)
        previous=self.head
        self.head=r.register_final_result(self.root,result_ref=ref(final),validation_ref=None,
            expected_registry_ref=self.head,read_document=self.f.reader)
        self.assertEqual(r.register_final_result(self.root,result_ref=ref(final),validation_ref=None,
            expected_registry_ref=previous,read_document=self.f.reader),self.head)
        with self.assertRaises(r.RegistryConflictError):
            self.start(2)


if __name__=='__main__':
    unittest.main()

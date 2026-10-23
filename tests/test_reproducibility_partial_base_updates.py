"""Local updates preserve omitted base objects without accepting invalid retirement."""
from dataclasses import replace
import unittest

import test_reproducibility_revision_context as fixtures

from src.contracts.models.reproducibility_analysis.plan import ReproductionPlan
from src.contracts.validation.reproducibility_analysis import run as validation


class PartialBaseUpdateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.RevisionContextTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def case(self, level):
        f = self.fixture
        seed = f.candidate(f.context('seed')).sequences[0]
        if level == 'sequence':
            objects = [seed.model_copy(update={'sequence_id': 'base:a'}),
                       seed.model_copy(update={'sequence_id': 'base:b'})]
            sequences = objects
        else:
            objects = seed.milestones
            sequences = [seed.model_copy(update={'sequence_id': 'new-parent'})]
        base = ReproductionPlan(plan_id='revision-plan', objective='Retain existing work', sequences=sequences)
        materials = replace(f.prepared.materials, base_plan=base,
                            base_plan_ref=f.document('base.json', base))
        context = f.context('repair-' + level, action='repair_' + level, materials=materials)
        field = 'base_' + level + '_ids'
        ids = [getattr(item, level + '_id') for item in objects]
        context = replace(context,
            worker_request=replace(context.worker_request, **{field: tuple(ids)}),
            routing=replace(context.routing, decision=context.routing.decision.model_copy(update={field: ids})))
        result = f.candidate(context).model_copy(update={field: ids, level + 's': objects})
        return context, result, objects

    def check(self, context, result):
        return validation.validate_run_output(result, context)

    def test_partial_sequence_update_matches_explicit_retention(self):
        context, result, objects = self.case('sequence')
        updated = objects[1].model_copy(update={'objective': 'Revised main benchmark'})
        partial = self.check(context, result.model_copy(update={'sequences': [updated]}))
        full = self.check(context, result.model_copy(update={'sequences': [objects[0], updated]}))
        self.assertTrue(partial.accepted, partial.issues)
        self.assertTrue(full.accepted, full.issues)
        self.assertEqual(partial.semantic_key, full.semantic_key)
        self.assertFalse(partial.complete)

    def test_partial_milestone_keeps_omitted_dependency(self):
        context, result, objects = self.case('milestone')
        self.assertEqual(objects[1].depends_on, [objects[0].milestone_id])
        updated = objects[1].model_copy(update={'operation': 'Recheck the prepared source'})
        partial = self.check(context, result.model_copy(update={'milestones': [updated]}))
        full = self.check(context, result.model_copy(update={'milestones': [objects[0], updated]}))
        self.assertTrue(partial.accepted, partial.issues)
        self.assertTrue(full.accepted, full.issues)
        self.assertEqual(partial.semantic_key, full.semantic_key)
        self.assertFalse(partial.complete)

    def test_empty_local_output_retains_base_without_completing_it(self):
        for level in ('sequence', 'milestone'):
            with self.subTest(level=level):
                context, result, _ = self.case(level)
                empty = self.check(context, result.model_copy(update={level + 's': []}))
                full = self.check(context, result)
                self.assertTrue(empty.accepted, empty.issues)
                self.assertEqual(empty.semantic_key, full.semantic_key)
                self.assertFalse(empty.complete)

    def test_return_and_retire_conflict_is_still_rejected(self):
        for level in ('sequence', 'milestone'):
            with self.subTest(level=level):
                context, result, objects = self.case(level)
                outcome = self.check(context, result.model_copy(update={
                    'retired_base_' + level + '_ids': [getattr(objects[0], level + '_id')]}))
                self.assertFalse(outcome.accepted)
                self.assertTrue(any('cannot also be retired' in i.message for i in outcome.issues))

    def test_unauthorized_retirement_is_still_rejected(self):
        for level in ('sequence', 'milestone'):
            with self.subTest(level=level):
                context, result, _ = self.case(level)
                outcome = self.check(context, result.model_copy(update={
                    'retired_base_' + level + '_ids': ['not-assigned']}))
                self.assertFalse(outcome.accepted)
                self.assertTrue(any('Cannot retire unassigned' in i.message for i in outcome.issues))

    def test_explicit_retirement_removes_only_named_objects(self):
        for level in ('sequence', 'milestone'):
            with self.subTest(level=level):
                context, result, objects = self.case(level)
                retained = self.check(context, result.model_copy(update={level + 's': []}))
                # Retire the final leaf; the unreturned first object must remain.
                retired = self.check(context, result.model_copy(update={level + 's': [],
                    'retired_base_' + level + '_ids': [getattr(objects[1], level + '_id')]}))
                self.assertTrue(retired.accepted, retired.issues)
                self.assertNotEqual(retained.semantic_key, retired.semantic_key)
                self.assertFalse(retired.complete)


if __name__ == '__main__':
    unittest.main()

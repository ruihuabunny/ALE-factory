# Agent prompt assets

This directory will hold versioned prompt templates for factory agents. No executable prompts are provided yet.

Each template should identify its owning agent, required input contracts, expected structured output, evidence requirements, and permitted context. Prompt versions belong in stage and rollout provenance. Candidate-facing prompts must contain only public task information; reference solutions and hidden verifier assets remain evaluator-only.

Model invocation belongs to `src/integrations/model_client.py`; stages validate outputs and own retries and acceptance. The evaluated candidate harness remains in `src/agents/candidate_rollouts.py`.
